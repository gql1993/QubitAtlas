"""Content-addressed storage: streaming, SHA-256, dedup and limits."""

from __future__ import annotations

import asyncio
import hashlib

import pytest
from fastapi import HTTPException

from app import storage as storage_module
from app.storage import ArtifactStore


class FakeUpload:
    def __init__(self, filename: str, chunks: list[bytes], content_type: str = "application/octet-stream"):
        self.filename = filename
        self._chunks = chunks
        self._index = 0
        self.content_type = content_type

    async def read(self, size: int = -1) -> bytes:
        if self._index >= len(self._chunks):
            return b""
        chunk = self._chunks[self._index]
        self._index += 1
        return chunk

    async def close(self) -> None:
        return None


def _chunks(data: bytes, size: int = 1024 * 1024) -> list[bytes]:
    return [data[index : index + size] for index in range(0, len(data), size)]


def test_streaming_upload_is_content_addressed_and_deduplicated(tmp_path):
    store = ArtifactStore(tmp_path)
    data = b"x" * (3 * 1024 * 1024 + 17)
    expected = hashlib.sha256(data).hexdigest()

    first = asyncio.run(store.save_upload(FakeUpload("first.dxf", _chunks(data))))
    assert first.sha256 == expected
    assert first.byte_size == len(data)
    assert store.path_for(expected).read_bytes() == data

    second = asyncio.run(store.save_upload(FakeUpload("second.dxf", _chunks(data))))
    assert second.sha256 == expected
    assert store.path_for(expected).read_bytes() == data
    assert not list(store.tmp.iterdir())


def test_upload_limit_aborts_and_cleans_temp(tmp_path, monkeypatch):
    monkeypatch.setattr(storage_module, "MAX_UPLOAD_BYTES", 3 * 1024 * 1024)
    store = ArtifactStore(tmp_path)
    chunks = [b"y" * (1024 * 1024) for _ in range(5)]

    with pytest.raises(HTTPException) as exc:
        asyncio.run(store.save_upload(FakeUpload("too-big.dxf", chunks)))
    assert exc.value.status_code == 413
    assert not list(store.tmp.iterdir())


def test_invalid_sha_path_is_rejected(tmp_path):
    store = ArtifactStore(tmp_path)
    with pytest.raises(ValueError):
        store.path_for("../not-a-hash")
    with pytest.raises(ValueError):
        store.path_for("z" * 64)
