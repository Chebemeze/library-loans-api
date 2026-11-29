"""Catalogue queries: books, ordered authors, physical copies (M8)."""

from __future__ import annotations

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.db.models import Book, BookAuthor, Copy

DEFAULT_PAGE_SIZE = 20
MAX_PAGE_SIZE = 100


class CatalogRepository:
    """Typed reads/writes for books and copies. No commits (M1 owns those)."""

    def __init__(self, session: Session) -> None:
        self.session = session

    # -- books ------------------------------------------------------
    def get_book(self, isbn: str) -> Book | None:
        """One book with authors in position order (detail view)."""
        stmt = (
            select(Book)
            .options(selectinload(Book.authors))
            .where(Book.isbn == isbn)
        )
        return self.session.scalars(stmt).first()

    def search_books(
        self, query: str, *, limit: int = DEFAULT_PAGE_SIZE, offset: int = 0
    ) -> list[Book]:
        """Title-OR-author search, case-insensitive, stable order, paged.

        Two steps on purpose: page over DISTINCT isbns first (a join would
        multiply rows per author and corrupt limit/offset), then load books
        with authors in one eager query (no N+1).
        """
        like = f"%{query.strip()}%"
        isbn_stmt = (
            select(Book.isbn)
            .outerjoin(Book.authors)
            .where(or_(Book.title.ilike(like), BookAuthor.name.ilike(like)))
            .group_by(Book.isbn, Book.title)
            .order_by(Book.title, Book.isbn)
            .limit(min(max(limit, 1), MAX_PAGE_SIZE))
            .offset(max(offset, 0))
        )
        isbns = list(self.session.scalars(isbn_stmt).all())
        if not isbns:
            return []
        stmt = (
            select(Book)
            .options(selectinload(Book.authors))
            .where(Book.isbn.in_(isbns))
            .order_by(Book.title, Book.isbn)
        )
        return list(self.session.scalars(stmt).all())

    def count_search_books(self, query: str) -> int:
        """Total DISTINCT books matching search_books (for page metadata)."""
        like = f"%{query.strip()}%"
        stmt = (
            select(func.count(func.distinct(Book.isbn)))
            .outerjoin(Book.authors)
            .where(or_(Book.title.ilike(like), BookAuthor.name.ilike(like)))
        )
        return int(self.session.scalar(stmt) or 0)

    def add_book(self, isbn: str, title: str, authors: list[str]) -> Book:
        """Stage a book + ordered authors. Flushes so CHECK/UNIQUE errors
        surface inside the service's try block (before ITS commit)."""
        book = Book(isbn=isbn, title=title)
        self.session.add(book)
        for position, name in enumerate(authors, start=1):
            self.session.add(
                BookAuthor(book_isbn=isbn, position=position, name=name)
            )
        self.session.flush()
        return book

    # -- copies -----------------------------------------------------
    def get_copy(self, barcode: str) -> Copy | None:
        """One copy by barcode (primary key), no lock."""
        return self.session.get(Copy, barcode)

    def lock_copy(self, barcode: str) -> Copy | None:
        """Lock one copy row (FOR UPDATE) for borrow/return.

        Always lock the MEMBER first (LoanRepository.lock_borrow_pair) —
        member-then-copy is the agreed global order.
        """
        stmt = select(Copy).where(Copy.barcode == barcode).with_for_update()
        return self.session.scalars(stmt).first()

    def get_copy_with_book(self, barcode: str) -> Copy | None:
        """Copy detail with its book (avoids a lazy query in the router)."""
        stmt = (
            select(Copy)
            .options(selectinload(Copy.book))
            .where(Copy.barcode == barcode)
        )
        return self.session.scalars(stmt).first()

    def add_copy(self, isbn: str, barcode: str) -> Copy:
        """Stage a new available copy of an existing book."""
        copy = Copy(barcode=barcode, book_isbn=isbn, status="available")
        self.session.add(copy)
        self.session.flush()
        return copy

    def set_copy_status(self, copy: Copy, status: str) -> None:
        """Move a copy between available/on_loan/withdrawn (service decides)."""
        copy.status = status

    def list_copies_for_book(
        self, isbn: str, *, limit: int = DEFAULT_PAGE_SIZE, offset: int = 0
    ) -> list[Copy]:
        stmt = (
            select(Copy)
            .where(Copy.book_isbn == isbn)
            .order_by(Copy.barcode)
            .limit(min(max(limit, 1), MAX_PAGE_SIZE))
            .offset(max(offset, 0))
        )
        return list(self.session.scalars(stmt).all())
