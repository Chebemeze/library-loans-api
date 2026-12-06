"""Domain error definitions for Maple Street Library."""

from __future__ import annotations


class DomainError(Exception):
    """Base domain exception with contracted error code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
