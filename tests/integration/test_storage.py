"""ObjectStorage against real MinIO."""

import os
import uuid

import pytest

from app.infra.storage import ObjectStorage

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


async def test_stream_returns_whole_object_across_chunks(storage: ObjectStorage) -> None:
    # Regression: stream() called read(size) on the raw aiohttp response and crashed.
    data = os.urandom(200 * 1024)  # several 64 KiB chunks
    key = f"tests/{uuid.uuid4()}.bin"
    await storage.upload_bytes(key, data, "application/octet-stream")
    try:
        chunks = [chunk async for chunk in storage.stream(key)]
    finally:
        await storage.delete(key)

    assert len(chunks) > 1
    assert b"".join(chunks) == data
    assert not await storage.exists(key)
