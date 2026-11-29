"""Data-access layer (M8): typed SQLAlchemy queries, no business rules, no commits.

Ownership contract (build plan section 1):
- Routers (M6) do HTTP only. Services (M1) own business decisions AND the
  one commit/rollback per write operation. Repositories own SQL + row locks.
- A repository method may flush (autoflush is OFF in this project) but must
  NEVER commit or roll back. The service decides the transaction boundary.
- Lock order is fixed everywhere: MEMBER first, then COPY, then FINE.
  See LoanRepository.lock_borrow_pair. Deviating risks deadlocks.
"""

from __future__ import annotations

from .catalog import CatalogRepository
from .fines import FineRepository, compute_fine_kobo
from .loans import LoanRepository
from .members import MemberRepository

__all__ = [
    "CatalogRepository",
    "FineRepository",
    "LoanRepository",
    "MemberRepository",
    "compute_fine_kobo",
]
