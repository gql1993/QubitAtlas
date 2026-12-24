"""The source and external database URL must remain untouched in a rehearsal."""
from hashlib import sha256

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.v2.models import Artifact, Base
from app.v2.seed import seed_golden_cases
from scripts.check_v2_audit import inspect


def test_only_backup_clone_can_be_migrated(tmp_path, monkeypatch):
    source = tmp_path / "test.db"
    untouched = tmp_path / "must-not-create.db"
    monkeypatch.setenv("PLATFORM_DATABASE_URL", f"sqlite:///{untouched.as_posix()}")
    monkeypatch.setenv("PLATFORM_V2_DATABASE_URL", f"sqlite:///{untouched.as_posix()}")
    engine = create_engine(f"sqlite:///{source.as_posix()}")
    Base.metadata.create_all(engine)
    contents = b"fixture"
    digest = sha256(contents).hexdigest()
    asset = tmp_path/"artifacts"/digest[:2]/digest
    asset.parent.mkdir(parents=True)
    asset.write_bytes(contents)
    with Session(engine) as session:
        seed_golden_cases(session)
        session.add(Artifact(sha256=digest, byte_size=len(contents), media_type="text/plain"))
        session.commit()
    engine.dispose()
    before = source.read_bytes()
    initial = inspect(source)
    assert initial["rehearsal"] is None and len(initial["source"]["missing_audit_triggers"]) == 2
    report = inspect(source, rehearse=True)
    trial = report["rehearsal"]
    assert trial["update_rejected"] and trial["delete_rejected"]
    assert trial["restored"]["at_head"] and not trial["restored"]["missing_audit_triggers"]
    assert trial["row_counts_match"] and trial["artifacts"]["restored_and_verified"] == 1
    assert initial == inspect(source)
    assert source.read_bytes() == before and not untouched.exists()
    asset.write_bytes(b"bad")
    with pytest.raises(ValueError, match="SHA-256"):
        inspect(source, rehearse=True)
    assert source.read_bytes() == before


def test_missing_database_is_never_created(tmp_path):
    db = tmp_path / "missing.sqlite3"
    with pytest.raises(FileNotFoundError):
        inspect(db, rehearse=True)
    assert not db.exists()
