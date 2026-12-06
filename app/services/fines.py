"""Fine payment business logic and transaction boundaries (Member 1)."""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.repositories.fines import FineRepository
from app.services.errors import DomainError


def record_payment(
    session: Session, fine_id: int, *, amount_kobo: int
) -> dict[str, int]:
    """Record an immutable partial or full payment against an open fine."""
    fines_repo = FineRepository(session)

    # 1. Lock fine row to serialize concurrent payments
    fine = fines_repo.lock_fine(fine_id)
    if fine is None:
        raise DomainError("FINE_NOT_FOUND", f"Fine {fine_id} not found")

    # 2. Check remaining balance
    balance = fines_repo.balance_kobo(fine)
    if amount_kobo > balance:
        raise DomainError(
            "OVERPAYMENT",
            f"Payment of {amount_kobo} kobo exceeds the {balance} kobo still owed",
        )

    # 3. Stage payment & commit atomically
    try:
        payment = fines_repo.add_payment(fine_id, amount_kobo)
        session.commit()
    except Exception:
        session.rollback()
        raise

    return {"id": payment.id}
