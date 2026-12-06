"""Catalogue business logic and transaction boundaries (Member 1)."""

from __future__ import annotations

from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.repositories.catalog import CatalogRepository
from app.services.errors import DomainError


def search_books(
    session: Session,
    *,
    search: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> dict[str, Any]:
    """Search catalogue books by case-insensitive title or author query."""
    catalog_repo = CatalogRepository(session)
    query = search or ""
    books = catalog_repo.search_books(query, limit=limit, offset=offset)

    items = [
        {
            "isbn": book.isbn,
            "title": book.title,
            "authors": [author.name for author in sorted(book.authors, key=lambda a: a.position)],
        }
        for book in books
    ]
    return {"items": items, "limit": limit, "offset": offset}


def create_book(
    session: Session,
    *,
    isbn: str,
    title: str,
    authors: list[str],
) -> dict[str, str]:
    """Stage and commit a new book with its ordered author list."""
    catalog_repo = CatalogRepository(session)

    if catalog_repo.get_book(isbn) is not None:
        raise DomainError("DUPLICATE_ISBN", f"Book with ISBN '{isbn}' already exists")

    try:
        book = catalog_repo.add_book(isbn=isbn, title=title, authors=authors)
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise DomainError("DUPLICATE_ISBN", f"Book with ISBN '{isbn}' already exists") from exc
    except Exception:
        session.rollback()
        raise

    return {"isbn": book.isbn}


def get_book(session: Session, isbn: str) -> dict[str, Any]:
    """Fetch book details including ordered authors and physical copies."""
    catalog_repo = CatalogRepository(session)
    book = catalog_repo.get_book(isbn)
    if book is None:
        raise DomainError("BOOK_NOT_FOUND", f"Book with ISBN '{isbn}' not found")

    copies = catalog_repo.list_copies_for_book(isbn)
    return {
        "isbn": book.isbn,
        "title": book.title,
        "authors": [author.name for author in sorted(book.authors, key=lambda a: a.position)],
        "copies": [
            {
                "barcode": copy.barcode,
                "isbn": copy.book_isbn,
                "status": copy.status,
            }
            for copy in copies
        ],
    }


def add_copy(session: Session, isbn: str, *, barcode: str) -> dict[str, str]:
    """Stage and commit a new physical copy under an existing book."""
    catalog_repo = CatalogRepository(session)

    if catalog_repo.get_book(isbn) is None:
        raise DomainError("BOOK_NOT_FOUND", f"Book with ISBN '{isbn}' not found")

    if catalog_repo.get_copy(barcode) is not None:
        raise DomainError("DUPLICATE_BARCODE", f"Copy with barcode '{barcode}' already exists")

    try:
        copy = catalog_repo.add_copy(isbn=isbn, barcode=barcode)
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise DomainError("DUPLICATE_BARCODE", f"Copy with barcode '{barcode}' already exists") from exc
    except Exception:
        session.rollback()
        raise

    return {"barcode": copy.barcode}


def get_copy(session: Session, barcode: str) -> dict[str, Any]:
    """Fetch copy details by barcode."""
    catalog_repo = CatalogRepository(session)
    copy = catalog_repo.get_copy(barcode)
    if copy is None:
        raise DomainError("COPY_NOT_FOUND", f"Copy '{barcode}' not found")

    return {
        "barcode": copy.barcode,
        "isbn": copy.book_isbn,
        "status": copy.status,
    }
