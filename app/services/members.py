"""Member business logic and transaction boundaries (Member 1)."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Loan, Member
from app.repositories.fines import FineRepository
from app.repositories.members import MemberRepository
from app.services.errors import DomainError


def create_member(
    session: Session,
    *,
    name: str,
    phone: str | None = None,
) -> dict[str, UUID]:
    """Register and persist a new member with active status."""
    members_repo = MemberRepository(session)
    member = members_repo.add_member(name=name, phone=phone)
    try:
        session.commit()
    except Exception:
        session.rollback()
        raise

    return {"id": member.id}


def get_member(session: Session, member_id: UUID) -> Member:
    """Fetch member by public UUID or raise 404."""
    members_repo = MemberRepository(session)
    member = members_repo.get_member(member_id)
    if member is None:
        raise DomainError("MEMBER_NOT_FOUND", f"Member '{member_id}' not found")
    return member


def update_member(
    session: Session,
    member_id: UUID,
    **fields: Any,
) -> Member:
    """Apply partial update to member name or phone under row-level lock."""
    members_repo = MemberRepository(session)
    member = members_repo.lock_member(member_id)
    if member is None:
        raise DomainError("MEMBER_NOT_FOUND", f"Member '{member_id}' not found")

    if "name" in fields and fields["name"] is not None:
        member.name = fields["name"]
    if "phone" in fields:
        member.phone = fields["phone"]

    try:
        session.commit()
    except Exception:
        session.rollback()
        raise

    return member


def suspend_member(session: Session, member_id: UUID) -> Member:
    """Transition member to suspended status or raise 409 if already suspended."""
    members_repo = MemberRepository(session)
    member = members_repo.lock_member(member_id)
    if member is None:
        raise DomainError("MEMBER_NOT_FOUND", f"Member '{member_id}' not found")

    if member.status == "suspended":
        raise DomainError("ALREADY_SUSPENDED", f"Member '{member_id}' is already suspended")

    members_repo.set_member_status(member, "suspended")
    try:
        session.commit()
    except Exception:
        session.rollback()
        raise

    return member


def reactivate_member(session: Session, member_id: UUID) -> Member:
    """Transition member back to active status or raise 409 if not suspended."""
    members_repo = MemberRepository(session)
    member = members_repo.lock_member(member_id)
    if member is None:
        raise DomainError("MEMBER_NOT_FOUND", f"Member '{member_id}' not found")

    if member.status != "suspended":
        raise DomainError("NOT_SUSPENDED", f"Member '{member_id}' is not suspended")

    members_repo.set_member_status(member, "active")
    try:
        session.commit()
    except Exception:
        session.rollback()
        raise

    return member


def list_member_loans(
    session: Session,
    member_id: UUID,
    *,
    open_only: bool | None = None,
    limit: int = 20,
    offset: int = 0,
) -> dict[str, Any]:
    """Fetch paginated loans for a member with open/returned filter."""
    members_repo = MemberRepository(session)
    if members_repo.get_member(member_id) is None:
        raise DomainError("MEMBER_NOT_FOUND", f"Member '{member_id}' not found")

    stmt = select(Loan).where(Loan.member_id == member_id)
    if open_only is True:
        stmt = stmt.where(Loan.returned_at.is_(None))
    elif open_only is False:
        stmt = stmt.where(Loan.returned_at.is_not(None))

    stmt = stmt.order_by(Loan.due_at.asc(), Loan.id.asc()).limit(limit).offset(offset)
    loans = list(session.scalars(stmt).all())
    return {"items": loans, "limit": limit, "offset": offset}


def list_member_fines(
    session: Session,
    member_id: UUID,
    *,
    unpaid: bool | None = None,
    limit: int = 20,
    offset: int = 0,
) -> dict[str, Any]:
    """Fetch paginated fines for a member with paid_kobo and unpaid filter."""
    members_repo = MemberRepository(session)
    fines_repo = FineRepository(session)

    if members_repo.get_member(member_id) is None:
        raise DomainError("MEMBER_NOT_FOUND", f"Member '{member_id}' not found")

    all_fines = members_repo.list_fines_for_member(member_id, limit=1000, offset=0)
    items = []
    for fine in all_fines:
        paid = fines_repo.paid_total_kobo(fine.id)
        if unpaid is True and fine.amount_kobo <= paid:
            continue
        if unpaid is False and fine.amount_kobo > paid:
            continue
        items.append(
            {
                "id": fine.id,
                "loan_id": fine.loan_id,
                "amount_kobo": fine.amount_kobo,
                "paid_kobo": paid,
            }
        )

    paged_items = items[offset : offset + limit]
    return {"items": paged_items, "limit": limit, "offset": offset}
