"""S3-compatible object storage for datasets and generated artifacts."""

from collections.abc import AsyncIterator, Awaitable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Protocol

import aioboto3
import structlog
from botocore.config import Config as BotoConfig
from botocore.exceptions import ClientError

from app.core.config import Settings

logger = structlog.get_logger(__name__)

_MISSING_BUCKET_CODES = frozenset({"404", "NoSuchBucket", "NotFound"})
_STREAM_CHUNK_BYTES = 64 * 1024


class AsyncReadable(Protocol):
    def read(self, size: int = -1, /) -> Awaitable[bytes]: ...


class ObjectStore(Protocol):
    """What services need from storage. Tests substitute an in-memory fake."""

    async def upload_stream(self, key: str, source: AsyncReadable, content_type: str) -> None: ...

    async def upload_file(self, key: str, path: Path, content_type: str) -> None: ...

    async def upload_bytes(self, key: str, data: bytes, content_type: str) -> None: ...

    async def download_file(self, key: str, path: Path) -> None: ...

    def stream(self, key: str) -> AsyncIterator[bytes]: ...

    async def delete(self, key: str) -> None: ...


class ObjectStorage:
    """aioboto3-backed implementation of :class:`ObjectStore`, bound to one bucket."""

    def __init__(self, client: Any, bucket: str) -> None:
        self._client = client
        self._bucket = bucket

    @property
    def bucket(self) -> str:
        return self._bucket

    async def ping(self) -> None:
        """Raise if the bucket is unreachable."""
        await self._client.head_bucket(Bucket=self._bucket)

    async def ensure_bucket(self) -> None:
        """Create the bucket if it does not exist. Intended for local development only."""
        try:
            await self._client.head_bucket(Bucket=self._bucket)
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") not in _MISSING_BUCKET_CODES:
                raise
            await self._client.create_bucket(Bucket=self._bucket)
            logger.info("storage_bucket_created", bucket=self._bucket)

    async def upload_stream(self, key: str, source: AsyncReadable, content_type: str) -> None:
        """Upload from an async reader; large bodies go up as a multipart upload in chunks."""
        await self._client.upload_fileobj(
            source, self._bucket, key, ExtraArgs={"ContentType": content_type}
        )

    async def upload_file(self, key: str, path: Path, content_type: str) -> None:
        await self._client.upload_file(
            str(path), self._bucket, key, ExtraArgs={"ContentType": content_type}
        )

    async def upload_bytes(self, key: str, data: bytes, content_type: str) -> None:
        await self._client.put_object(
            Bucket=self._bucket, Key=key, Body=data, ContentType=content_type
        )

    async def download_file(self, key: str, path: Path) -> None:
        await self._client.download_file(self._bucket, key, str(path))

    async def stream(self, key: str) -> AsyncIterator[bytes]:
        response = await self._client.get_object(Bucket=self._bucket, Key=key)
        body = response["Body"]
        # `async with` releases the connection; iterate the StreamingBody itself, because
        # entering it yields the raw aiohttp response, whose read() takes no size.
        async with body:
            async for chunk in body.iter_chunks(_STREAM_CHUNK_BYTES):
                yield chunk

    async def delete(self, key: str) -> None:
        await self._client.delete_object(Bucket=self._bucket, Key=key)

    async def exists(self, key: str) -> bool:
        try:
            await self._client.head_object(Bucket=self._bucket, Key=key)
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") in {"404", "NoSuchKey", "NotFound"}:
                return False
            raise
        return True


@asynccontextmanager
async def create_object_storage(settings: Settings) -> AsyncIterator[ObjectStorage]:
    session = aioboto3.Session()
    # "standard" mode retries throttling and transient network/5xx errors with exponential
    # backoff and jitter; the timeouts stop a stalled connection from hanging a request.
    config = BotoConfig(
        retries={"mode": "standard", "max_attempts": settings.storage_max_attempts},
        connect_timeout=settings.storage_connect_timeout_s,
        read_timeout=settings.storage_read_timeout_s,
    )
    async with session.client(
        "s3",
        endpoint_url=settings.storage_endpoint_url,
        region_name=settings.storage_region,
        aws_access_key_id=settings.storage_access_key.get_secret_value(),
        aws_secret_access_key=settings.storage_secret_key.get_secret_value(),
        config=config,
    ) as client:
        yield ObjectStorage(client, settings.storage_bucket)
