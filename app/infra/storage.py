"""S3-compatible object storage for datasets and generated artifacts."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import aioboto3
import structlog
from botocore.exceptions import ClientError

from app.core.config import Settings

logger = structlog.get_logger(__name__)

_MISSING_BUCKET_CODES = frozenset({"404", "NoSuchBucket", "NotFound"})


class ObjectStorage:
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


@asynccontextmanager
async def create_object_storage(settings: Settings) -> AsyncIterator[ObjectStorage]:
    session = aioboto3.Session()
    async with session.client(
        "s3",
        endpoint_url=settings.storage_endpoint_url,
        region_name=settings.storage_region,
        aws_access_key_id=settings.storage_access_key.get_secret_value(),
        aws_secret_access_key=settings.storage_secret_key.get_secret_value(),
    ) as client:
        yield ObjectStorage(client, settings.storage_bucket)
