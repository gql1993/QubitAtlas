"""Verify the 100 MiB streaming upload path without holding the file in memory."""

from __future__ import annotations

import asyncio
import hashlib
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.storage import ArtifactStore


CHUNK = b"x" * (1024 * 1024)
TOTAL_CHUNKS = 100


class ChunkedUpload:
    filename = "100MiB.bin"
    content_type = "application/octet-stream"

    def __init__(self) -> None:
        self.index = 0
        self.digest = hashlib.sha256()

    async def read(self, size: int = -1) -> bytes:
        if self.index >= TOTAL_CHUNKS:
            return b""
        self.index += 1
        self.digest.update(CHUNK)
        return CHUNK

    async def close(self) -> None:
        return None


async def run() -> None:
    upload = ChunkedUpload()
    with tempfile.TemporaryDirectory() as directory:
        store = ArtifactStore(Path(directory))
        started = time.perf_counter()
        stored = await store.save_upload(upload)  # type: ignore[arg-type]
        elapsed = time.perf_counter() - started
        path = store.path_for(stored.sha256)
        with path.open("rb") as stream:
            readback = hashlib.file_digest(stream, "sha256").hexdigest()
        print(
            f"sha256={stored.sha256} bytes={stored.byte_size} "
            f"elapsed={elapsed:.2f}s stored={path.is_file()} "
            f"expected={upload.digest.hexdigest()} readback={readback}"
        )
        assert stored.byte_size == 100 * 1024 * 1024
        assert stored.sha256 == upload.digest.hexdigest()
        assert readback == stored.sha256
        assert path.is_file()


if __name__ == "__main__":
    asyncio.run(run())
