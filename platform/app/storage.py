"""Immutable, content-addressed local artifact storage."""

from __future__ import annotations

import hashlib
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

from fastapi import HTTPException, UploadFile


MAX_UPLOAD_BYTES = 100 * 1024 * 1024


@dataclass(frozen=True)
class StoredUpload:
    sha256: str
    filename: str
    byte_size: int
    media_type: str


class ArtifactStore:
    def __init__(self, data_dir: Path):
        self.root = data_dir / "artifacts"
        self.tmp = data_dir / "tmp"
        self.root.mkdir(parents=True, exist_ok=True)
        self.tmp.mkdir(parents=True, exist_ok=True)

    def path_for(self, sha256: str) -> Path:
        if len(sha256) != 64 or any(c not in "0123456789abcdef" for c in sha256):
            raise ValueError("invalid SHA-256")
        return self.root / sha256[:2] / sha256

    def save_bytes(
        self,
        data: bytes,
        filename: str,
        media_type: str = "application/octet-stream",
    ) -> StoredUpload:
        if not isinstance(data, bytes):
            raise TypeError("data must be bytes")
        sha256 = hashlib.sha256(data).hexdigest()
        destination = self.path_for(sha256)
        destination.parent.mkdir(parents=True, exist_ok=True)
        if not destination.exists():
            temp_path: Path | None = None
            try:
                with tempfile.NamedTemporaryFile(
                    mode="wb", prefix="artifact-", suffix=".part",
                    dir=self.tmp, delete=False,
                ) as output:
                    temp_path = Path(output.name)
                    output.write(data)
                os.replace(temp_path, destination)
                temp_path = None
            finally:
                if temp_path is not None:
                    temp_path.unlink(missing_ok=True)
        safe_name = Path((filename or "unnamed").replace("\\", "/")).name[:255]
        return StoredUpload(
            sha256=sha256,
            filename=safe_name,
            byte_size=len(data),
            media_type=media_type,
        )

    async def save_upload(self, upload: UploadFile) -> StoredUpload:
        # The original filename is metadata only. It never determines a storage path.
        filename = Path((upload.filename or "unnamed").replace("\\", "/")).name[:255]
        digest = hashlib.sha256()
        total = 0
        temp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="wb", prefix="artifact-", suffix=".part",
                dir=self.tmp, delete=False,
            ) as output:
                temp_path = Path(output.name)
                while chunk := await upload.read(1024 * 1024):
                    total += len(chunk)
                    if total > MAX_UPLOAD_BYTES:
                        raise HTTPException(
                            status_code=413,
                            detail=f"file exceeds {MAX_UPLOAD_BYTES} byte limit",
                        )
                    digest.update(chunk)
                    output.write(chunk)
            sha256 = digest.hexdigest()
            destination = self.path_for(sha256)
            destination.parent.mkdir(parents=True, exist_ok=True)
            if destination.exists():
                # Same digest identifies the same bytes; the existing blob stays intact.
                temp_path.unlink()
            else:
                os.replace(temp_path, destination)
            temp_path = None
            return StoredUpload(
                sha256=sha256,
                filename=filename,
                byte_size=total,
                media_type=upload.content_type or "application/octet-stream",
            )
        finally:
            await upload.close()
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)
