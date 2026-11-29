"""Member queries: lookup, locking, status, per-member listings (M8)."""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.db.models import Fine, Loan, Member

DEFAULT_PAGE_SIZE = 20
MAX_PAGE_SIZE = 100


class MemberRepository:
    """Typed reads/writes for members. No commits (M1 owns those)."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def get_member(self, member_id: uuid.UUID) -> Member | None:
        """One member by public UUID, no lock (reads, 404 checks)."""
        return self.session.get(Member, member_id)

    def lock_member(self, member_id: uuid.UUID) -> Member | None:
        """Lock one member row (FOR UPDATE).

        This serializes the loan-limit check: two concurrent borrows for the
        same member queue here instead of both seeing '2 open loans'.
        FIRST lock in the member-then-copy order.
        """
        stmt = select(Member).where(Member.id == member_id).with_for_update()
        return self.session.scalars(stmt).first()

    def add_member(self, name: str, phone: str | None = None) -> Member:
        """Stage an active member. Flush pulls the server UUID back via
        RETURNING (autoflush is OFF, so this explicit flush is required)."""
        member = Member(name=name, phone=phone, status="active")
        self.session.add(member)
        self.session.flush()
        return member

    def set_member_status(self, member: Member, status: str) -> None:
        """Suspend / reactivate (service enforces the transition rules)."""
        member.status = status

    def list_loans_for_member(
        self,
        member_id: uuid.UUID,
        *,
        open_only: bool = True,
        limit: int = DEFAULT_PAGE_SIZE,
        offset: int = 0,
    ) -> list[Loan]:
        """Member's loans with copies eager-loaded (no N+1 in the router)."""
        stmt = (
            select(Loan)
            .options(selectinload(Loan.copy))
            .where(Loan.member_id == member_id)
        )
        if open_only:
            stmt = stmt.where(Loan.returned_at.is_(None))
        stmt = (
            stmt.order_by(Loan.due_at, Loan.id)
            .limit(min(max(limit, 1), MAX_PAGE_SIZE))
            .offset(max(offset, 0))
        )
        return list(self.session.scalars(stmt).all())

    def list_fines_for_member(
        self,
        member_id: uuid.UUID,
        *,
        limit: int = DEFAULT_PAGE_SIZE,
        offset: int = 0,
    ) -> list[Fine]:
        """All fines on the member's loans, newest last (stable order)."""
        stmt = (
            select(Fine)
            .join(Loan, Fine.loan_id == Loan.id)
            .where(Loan.member_id == member_id)
            .order_by(Fine.id)
            .limit(min(max(limit, 1), MAX_PAGE_SIZE))
            .offset(max(offset, 0))
        )
        return list(self.session.scalars(stmt).all())
