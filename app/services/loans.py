"""Loan business logic and transaction boundaries."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.models import Loan
from app.repositories.catalog import CatalogRepository
from app.repositories.fines import FineRepository, compute_fine_kobo
from app.repositories.loans import LoanRepository
from app.services.errors import DomainError


def borrow_copy(session: Session, *, copy_barcode: str, member_id: UUID) -> dict[str, int]:
    """Borrow an available physical copy for an active, fine-free member."""
    loans_repo = LoanRepository(session)
    catalog_repo = CatalogRepository(session)
    fines_repo = FineRepository(session)

    # 1. Lock member then copy (agreed deadlock-free order)
    member, copy = loans_repo.lock_borrow_pair(member_id, copy_barcode)

    # 2. Existence checks (404) BEFORE conflict checks (409)
    if copy is None:
        raise DomainError("COPY_NOT_FOUND", f"Copy '{copy_barcode}' not found")
    if member is None:
        raise DomainError("MEMBER_NOT_FOUND", f"Member '{member_id}' not found")

    # 3. Conflict checks (409)
    if copy.status != "available":
        raise DomainError(
            "NO_COPY_AVAILABLE",
            f"Copy '{copy_barcode}' is currently {copy.status} and cannot be borrowed",
        )
    if member.status == "suspended":
        raise DomainError("MEMBER_BLOCKED", f"Member '{member_id}' is suspended")
    if fines_repo.member_has_unpaid_fines(member_id):
        raise DomainError("MEMBER_BLOCKED", f"Member '{member_id}' has outstanding unpaid fines")

    settings = get_settings()
    open_loans = loans_repo.count_open_loans_for_member(member_id)
    if open_loans >= settings.loan_limit_per_member:
        limit_val = settings.loan_limit_per_member
        raise DomainError(
            "LOAN_LIMIT",
            f"Member '{member_id}' has reached active loan limit of {limit_val}",
        )

    # 4. Stage loan & update copy status
    now = datetime.now(UTC)
    due_at = now + timedelta(days=settings.loan_period_days)

    try:
        loan = loans_repo.add_loan(
            member_id=member_id,
            barcode=copy_barcode,
            borrowed_at=now,
            due_at=due_at,
        )
        catalog_repo.set_copy_status(copy, "on_loan")
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise DomainError(
            "NO_COPY_AVAILABLE", f"Copy '{copy_barcode}' is already on loan"
        ) from exc
    except Exception:
        session.rollback()
        raise

    return {"id": loan.id}


def get_loan(session: Session, loan_id: int) -> Loan:
    """Fetch loan details or raise 404."""
    loans_repo = LoanRepository(session)
    loan = loans_repo.get_loan(loan_id)
    if loan is None:
        raise DomainError("LOAN_NOT_FOUND", f"Loan {loan_id} not found")
    return loan


def return_loan(session: Session, loan_id: int) -> dict[str, Any]:
    """Return an open loan, restore copy availability, and assess any late fine."""
    loans_repo = LoanRepository(session)
    catalog_repo = CatalogRepository(session)
    fines_repo = FineRepository(session)

    # 1. Loan lookup and validation
    loan = loans_repo.get_loan(loan_id)
    if loan is None:
        raise DomainError("LOAN_NOT_FOUND", f"Loan {loan_id} not found")
    if loan.returned_at is not None:
        raise DomainError("ALREADY_RETURNED", f"Loan {loan_id} was already returned")

    # 2. Lock copy & close loan
    copy = catalog_repo.lock_copy(loan.copy_barcode)
    now = datetime.now(UTC)

    loans_repo.close_loan(loan, now)
    if copy is not None:
        catalog_repo.set_copy_status(copy, "available")

    # 3. Fine calculation & creation
    settings = get_settings()
    fine_kobo = compute_fine_kobo(
        loan.due_at,
        now,
        per_late_day_kobo=settings.fine_per_late_day_kobo,
        cap_kobo=settings.fine_cap_per_loan_kobo,
    )

    if fine_kobo > 0:
        existing_fine = fines_repo.get_fine_for_loan(loan.id)
        if existing_fine is None:
            fines_repo.add_fine(loan.id, fine_kobo)

    # 4. Atomic commit
    try:
        session.commit()
    except Exception:
        session.rollback()
        raise

    return {"loan": loan, "fine_kobo": fine_kobo}
