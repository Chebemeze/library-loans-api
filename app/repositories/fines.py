"""Fine + payment queries: lookup, locking, balance maths (M8).

Money facts (from migration 0001, enforced by Postgres):
- amounts are INTEGER kobo, CHECK 1..2000 on fines AND payments;
- one fine per loan (Fine.loan_id UNIQUE) — repeated returns must NOT
  create a second fine, so the service checks get_fine_for_loan first;
- paid-off = SUM(fine_payments.amount_kobo); overpayment must fail.
"""

from __future__ import annotations

import math
import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import Fine, FinePayment, Loan


def compute_fine_kobo(
    due_at: datetime,
    returned_at: datetime,
    *,
    per_late_day_kobo: int = 50,
    cap_kobo: int = 2000,
) -> int:
    """Pure late-fee rule in kobo. M1 owns it (may move to services/fines.py).

    At/before due -> 0. Any lateness costs per_late_day_kobo per 24h block
    started, capped at cap_kobo. Defaults match the contract AND M4's
    Settings (fine_per_late_day_kobo=50, fine_cap_per_loan_kobo<=2000);
    the service should pass the configured values explicitly.
    """
    late_seconds = (returned_at - due_at).total_seconds()
    if late_seconds <= 0:
        return 0
    started_days = math.ceil(late_seconds / 86400)
    return min(per_late_day_kobo * started_days, cap_kobo)


class FineRepository:
    """Typed reads/writes for fines + payments. No commits (M1 owns those)."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def get_fine(self, fine_id: int) -> Fine | None:
        return self.session.get(Fine, fine_id)

    def lock_fine(self, fine_id: int) -> Fine | None:
        """Lock one fine row (FOR UPDATE) to serialize payments: two
        simultaneous payments queue here so their SUM can never pass the
        balance. Re-check balance AFTER locking."""
        stmt = select(Fine).where(Fine.id == fine_id).with_for_update()
        return self.session.scalars(stmt).first()

    def get_fine_for_loan(self, loan_id: int) -> Fine | None:
        """Existing fine on a loan (repeat-return guard: if present, reuse)."""
        stmt = select(Fine).where(Fine.loan_id == loan_id)
        return self.session.scalars(stmt).first()

    def add_fine(self, loan_id: int, amount_kobo: int) -> Fine:
        """Stage a fine. Only call when amount > 0 (no zero-kobo fines)."""
        fine = Fine(loan_id=loan_id, amount_kobo=amount_kobo)
        self.session.add(fine)
        self.session.flush()
        return fine

    def add_payment(
        self, fine_id: int, amount_kobo: int, paid_at: datetime | None = None
    ) -> FinePayment:
        """Stage one immutable positive payment (service validated the math)."""
        payment = FinePayment(
            fine_id=fine_id, amount_kobo=amount_kobo,
            paid_at=paid_at or datetime.now(UTC),
        )
        self.session.add(payment)
        self.session.flush()
        return payment

    def paid_total_kobo(self, fine_id: int) -> int:
        """SUM of payments so far (0 when none)."""
        stmt = select(
            func.coalesce(func.sum(FinePayment.amount_kobo), 0)
        ).where(FinePayment.fine_id == fine_id)
        return int(self.session.scalar(stmt) or 0)

    def balance_kobo(self, fine: Fine) -> int:
        """Remaining kobo on a (locked) fine. Call AFTER lock_fine."""
        return fine.amount_kobo - self.paid_total_kobo(fine.id)

    def member_has_unpaid_fines(self, member_id: uuid.UUID) -> bool:
        """True if ANY of the member's fines has balance > 0 (-> MEMBER_BLOCKED).

        One query: fines whose amount exceeds their payments SUM. Call after
        the member lock so a racing payment cannot slip underneath.
        """
        stmt = (
            select(Fine.id)
            .join(Loan, Fine.loan_id == Loan.id)
            .outerjoin(FinePayment, FinePayment.fine_id == Fine.id)
            .where(Loan.member_id == member_id)
            .group_by(Fine.id, Fine.amount_kobo)
            .having(
                Fine.amount_kobo
                > func.coalesce(func.sum(FinePayment.amount_kobo), 0)
            )
            .limit(1)
        )
        return self.session.scalars(stmt).first() is not None
