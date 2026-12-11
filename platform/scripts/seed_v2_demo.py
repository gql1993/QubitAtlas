"""Seed the V0.2 target database with the SQ-01 golden-case fixture.

Run from ``platform/``:

    python scripts/seed_v2_demo.py

Set ``PLATFORM_V2_DATABASE_URL`` to target a migrated PostgreSQL/SQLite
database. The script is safe to re-run: it exits if objects are already
present.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from sqlalchemy import select

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.v2.db import create_engine_for_url, create_schema, make_session_factory
from app.v2.models import Object
from app.v2.seed import seed_golden_cases


def main() -> None:
    url = os.getenv("PLATFORM_V2_DATABASE_URL", "sqlite:///data/platform_v2.sqlite3")
    engine = create_engine_for_url(url)
    create_schema(engine)
    sessions = make_session_factory(engine)
    with sessions() as session:
        if session.scalar(select(Object.id).limit(1)) is not None:
            print("已存在工程对象，跳过示例数据导入。")
            return
        data = seed_golden_cases(session)
        print(
            f"已导入 {len(data['objects'])} 个对象、{len(data['dependency_edges'])} 条依赖边、"
            f"{len(data['cases'])} 个黄金案例。"
        )
    engine.dispose()


if __name__ == "__main__":
    main()
