"""Read-only T26 check on a quiescent SQLite snapshot and its artifact directory.

From platform/: python -X utf8 -m scripts.check_sq01_holdout path/to/platform_v2.sqlite3 NEW_REPORT.json
The artifacts/ directory must be adjacent to the snapshot. This script neither
initializes a project nor connects to the live application or writes to SQLite.
"""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile

from fastapi.encoders import jsonable_encoder
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.storage import ArtifactStore
from app.v2 import device_chain as chain, readiness_study as study
from app.v2.seed import DUMMY_SHA


class ReadableFiles:
    path_for = ArtifactStore.path_for

    def __init__(self, data):
        self.root = data / "artifacts"
        if not self.root.is_dir():
            raise ValueError("需要与快照配套的 artifacts 目录")


def inspect(filename):
    source = filename.resolve(strict=True)
    store = ReadableFiles(source.parent)
    def unchanged():
        for ext in ("-wal", "-journal"):
            sidecar = Path(str(source) + ext)
            if sidecar.is_file() and sidecar.stat().st_size:
                raise ValueError("请提供已完成一致性备份的独立 SQLite 副本")
        return source.stat().st_mtime_ns, source.stat().st_size

    stamp = unchanged()
    with tempfile.TemporaryDirectory() as temp:
        copy = Path(temp)/"holdout.sqlite3"
        shutil.copyfile(source, copy)
        fingerprint = sha256(copy.read_bytes()).hexdigest()
        if sha256(source.read_bytes()).hexdigest() != fingerprint or unchanged() != stamp:
            raise ValueError("源库正在变化，请使用独立一致性备份")
        db = create_engine("sqlite://", creator=lambda: sqlite3.connect(
            copy.as_uri()+"?immutable=1&mode=ro",uri=True))
        try:
            with Session(db,autoflush=False) as session:
                ctx = chain.context(session, store, chain.PROJECT)
                ctx["runs"] = chain.history(session, ctx)
                samples = study._samples(session)
                rows = [r for r in chain._sources(session, store)[1]
                        if r["sample_id"] in samples and r["object_id"] == "OBJ-Q1" and
                        r["kind"] == "spectroscopy" and r["sha256"] != DUMMY_SHA]
                group = study.group("T26", "标定与独立复验", study._holdout(session,store,ctx,rows))
        finally:
            db.dispose()
    return jsonable_encoder({"schema":"sq01-t26-v1","project_id":chain.PROJECT,
         "database_sha256":fingerprint,"eligible_samples":len(samples),"eligible_spectra":len(rows),
         "review":"pending","assessment":group})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot",type=Path)
    parser.add_argument("report",type=Path)
    args = parser.parse_args()
    result = inspect(args.snapshot)
    contents = json.dumps(result,ensure_ascii=False,allow_nan=False,indent=2)
    args.report.parent.mkdir(parents=True,exist_ok=True)
    with args.report.open("x",encoding="utf-8") as out:
        out.write(contents)
    print(args.report, result["assessment"]["counts"], "review pending")
