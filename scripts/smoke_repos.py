"""Throwaway M8 smoke check for app/repositories/ (NOT part of the suite).

M2 owns tests/. This script is YOUR personal proof that the repos work
end-to-end before you open the PR. It writes rows, asserts behaviour, then
ROLLS EVERYTHING BACK, so the database is untouched afterwards.

Run from the repo root (DATABASE_URL must be set BEFORE python starts,
because app/db/session.py builds its engine at import):

    DATABASE_URL="postgresql+psycopg://USER:PASS@127.0.0.1:5432/library" \\
        uv run python scripts/smoke_repos.py
"""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta

assert os.environ.get("DATABASE_URL"), "Set DATABASE_URL first (see docstring)."

from app.db.session import SessionLocal  # noqa: E402 - env check must run before engine import
from app.repositories import (  # noqa: E402 - env check must run before engine import
    CatalogRepository,
    FineRepository,
    LoanRepository,
    MemberRepository,
    compute_fine_kobo,
)

ISBN = "9780132350884"
BARCODE = "SMOKE-0001"


def main() -> None:
    with SessionLocal() as session:
        members = MemberRepository(session)
        catalog = CatalogRepository(session)
        loans = LoanRepository(session)
        fines = FineRepository(session)

        # -- seed ----------------------------------------------------
        member = members.add_member(name="Smoke Test (fictional)")
        assert member.id is not None, "server UUID should arrive via flush"
        catalog.add_book(ISBN, "Smoke Book", ["Smoke Author"])
        catalog.add_copy(ISBN, BARCODE)
        assert catalog.get_book(ISBN) is not None
        assert len(catalog.search_books("smoke")) >= 1

        # -- borrow gate ---------------------------------------------
        locked_member, locked_copy = loans.lock_borrow_pair(member.id, BARCODE)
        assert locked_member is not None and locked_copy is not None
        assert loans.count_open_loans_for_member(member.id) == 0
        assert fines.member_has_unpaid_fines(member.id) is False

        now = datetime.now(UTC)
        due = now + timedelta(hours=336)
        loan = loans.add_loan(member.id, BARCODE, now, due)
        assert loan.id is not None, "Identity PK should arrive via flush"
        catalog.set_copy_status(locked_copy, "on_loan")
        assert loans.get_open_loan_for_copy(BARCODE) is not None
        assert loans.get_open_loan_for_copy(BARCODE).id == loan.id  # type: ignore[union-attr]
        assert loans.count_open_loans_for_member(member.id) == 1

        # -- return + fine maths --------------------------------------
        assert compute_fine_kobo(due, due) == 0
        assert compute_fine_kobo(due, due + timedelta(seconds=1)) == 50
        assert compute_fine_kobo(due, due + timedelta(hours=24, seconds=1)) == 100
        assert compute_fine_kobo(due, due + timedelta(days=400)) == 2000

        loans.close_loan(loan, due + timedelta(seconds=1))
        catalog.set_copy_status(locked_copy, "available")
        fine = fines.add_fine(loan.id, 50)
        assert fines.get_fine_for_loan(loan.id) is not None
        assert fines.balance_kobo(fine) == 50
        fines.add_payment(fine.id, 20)
        assert fines.paid_total_kobo(fine.id) == 20
        assert fines.balance_kobo(fine) == 30
        assert fines.member_has_unpaid_fines(member.id) is True

        session.rollback()  # throw it all away — proof without pollution

    print("SMOKE OK: repos work end-to-end (all writes rolled back).")


if __name__ == "__main__":
    main()
