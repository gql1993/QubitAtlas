"""Standalone entry point for the V0.2 API.

Run from ``platform/``:

    uvicorn app.v2.main:app --host 127.0.0.1 --port 8766

Set ``PLATFORM_V2_DATABASE_URL`` to point at a migrated PostgreSQL or SQLite
database. With the default SQLite URL, the app creates the target schema on
startup for local development.
"""

from __future__ import annotations

from .api import create_v2_app


app = create_v2_app()
