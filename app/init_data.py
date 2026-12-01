"""Repeat-safe database/directory initialization, separated from serving HTTP."""
from __future__ import annotations

from app.core.config import settings
from app.repositories.sqlite import Database


def initialize_database() -> None:
    settings.ensure_directories()
    Database(settings.database_path)  # Constructor creates schema with CREATE IF NOT EXISTS.


def main() -> int:
    settings.validate()
    initialize_database()
    print(f"Database schema is ready: {settings.database_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
