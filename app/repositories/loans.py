"""Loan queries: open-loan lookups, borrow-pair locking, add/close (M8).

Concurrency design (agreed with M1, verified with M2's race tests):
1. Lock MEMBER first, then COPY (fixed order — never reversed, no deadlocks).
2. Re-check rules AFTER locking (limit, availability) inside one transaction.
3. The partial unique index uq_loans_one_open_per_copy is the steel backstop:
   even if two writers slip past the locks, the second INSERT dies loudly.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.db.models import Copy, Loan, Member


class LoanRepository:
    """Typed reads/writes for loans. No commits (M1 owns those)."""

    def __init__(self, session: Session) -> None:
        self.session = session

    # -- the borrow gate (locks) ------------------------------------
    def lock_borrow_pair(
        self, member_id: uuid.UUID, barcode: str
    ) -> tuple[Member | None, Copy | None]:
        """Lock member THEN copy for one borrow/return attempt.

        Returns (member, copy); either may be None (service maps to 404
        BEFORE running conflict checks — contract rule: existence first).
        """
        member_stmt = (
            select(Member).where(Member.id == member_id).with_for_update()
        )
        member = self.session.scalars(member_stmt).first()
        copy_stmt = select(Copy).where(Copy.barcode == barcode).with_for_update()
        copy = self.session.scalars(copy_stmt).first()
        return member, copy

    # -- lookups -----------------------------------------------------
    def get_loan(self, loan_id: int) -> Loan | None:
        """One loan with member + copy eager-loaded (detail view)."""
        stmt = (
            select(Loan)
            .options(selectinload(Loan.member), selectinload(Loan.copy))
            .where(Loan.id == loan_id)
        )
        return self.session.scalars(stmt).first()

    def get_open_loan_for_copy(self, barcode: str) -> Loan | None:
        """The single open loan on a copy, if any (repeat-borrow → 409)."""
        stmt = select(Loan).where(
            Loan.copy_barcode == barcode, Loan.returned_at.is_(None)
        )
        return self.session.scalars(stmt).first()

    def count_open_loans_for_member(self, member_id: uuid.UUID) -> int:
        """Open-loan count for the 3-loan limit. Call AFTER lock_member."""
        stmt = (
            select(func.count())
            .select_from(Loan)
            .where(
                Loan.member_id == member_id, Loan.returned_at.is_(None)
            )
        )
        return int(self.session.scalar(stmt) or 0)

    # -- writes (staged; service commits) ----------------------------
    def add_loan(
        self,
        member_id: uuid.UUID,
        barcode: str,
        borrowed_at: datetime,
        due_at: datetime,
    ) -> Loan:
        """Stage an open loan. Flush assigns .id via RETURNING."""
        loan = Loan(
            member_id=member_id,
            copy_barcode=barcode,
            borrowed_at=borrowed_at,
            due_at=due_at,
            returned_at=None,
        )
        self.session.add(loan)
        self.session.flush()
        return loan

    def close_loan(self, loan: Loan, returned_at: datetime) -> None:
        """Mark returned. Caller also releases the copy + maybe adds a fine,
        all before the service's single commit (one atomic return)."""
        loan.returned_at = returned_at
