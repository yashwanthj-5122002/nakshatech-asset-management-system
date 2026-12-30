
"""Secure object storage for BD AI workspace documents.

Mirrors the established per-module MinIO pattern (see
``app.modules.finance.attachments``). Storage credentials never leave the
backend; callers only ever receive opaque ``storage_key`` values.
"""

from __future__ import annotations

import re
from io import BytesIO
from pathlib import Path
from typing import Any, Iterator
from uuid import uuid4

from app.core.config import settings


WORKSPACE_DOCUMENT_CHUNK_BYTES = 64 * 1024


class WorkspaceStorageError(RuntimeError):
    pass


def _clean_filename(filename: str | None) -> str:
    raw = Path(filename or "document").name
    cleaned = re.sub(r"[\x00-\x1f\x7f]", "", raw).strip()
    return (cleaned or "document")[:255]


def _client() -> Any:
    from minio import Minio

    return Minio(
        settings.minio_endpoint,
        access_key=settings.minio_root_user,
        secret_key=settings.minio_root_password,
        secure=settings.minio_secure,
    )


def _ensure_bucket(client: Any) -> None:
    from minio.error import S3Error

    try:
        if not client.bucket_exists(settings.minio_bucket):
            client.make_bucket(settings.minio_bucket)
    except S3Error as exc:
        if exc.code not in {"BucketAlreadyExists", "BucketAlreadyOwnedByYou"}:
            raise WorkspaceStorageError(
                "Document storage is unavailable."
            ) from exc
    except Exception as exc:
        raise WorkspaceStorageError(
            "Document storage is unavailable."
        ) from exc


def store_workspace_document(
    workspace_id: int,
    *,
    filename: str,
    data: bytes,
    mime_type: str,
) -> str:
    extension = ""
    name = _clean_filename(filename)
    if "." in name:
        extension = "." + name.rsplit(".", 1)[-1].lower()

    client = _client()
    _ensure_bucket(client)

    storage_key = (
        f"bd-ai-workspaces/{int(workspace_id)}/"
        f"{uuid4().hex}{extension}"
    )

    try:
        client.put_object(
            settings.minio_bucket,
            storage_key,
            BytesIO(data),
            len(data),
            content_type=mime_type or "application/octet-stream",
        )
    except Exception as exc:
        raise WorkspaceStorageError(
            "The document could not be stored."
        ) from exc

    return storage_key


def delete_workspace_document_object(storage_key: str) -> None:
    try:
        _client().remove_object(settings.minio_bucket, storage_key)
    except Exception:
        return


def stream_workspace_document(storage_key: str) -> Iterator[bytes]:
    from minio.error import S3Error

    client = _client()
    try:
        response = client.get_object(settings.minio_bucket, storage_key)
    except S3Error as exc:
        if exc.code in {"NoSuchKey", "NoSuchObject", "NoSuchBucket"}:
            raise FileNotFoundError(storage_key) from exc
        raise WorkspaceStorageError(
            "Document storage is unavailable."
        ) from exc
    except Exception as exc:
        raise WorkspaceStorageError(
            "Document storage is unavailable."
        ) from exc

    def iterator() -> Iterator[bytes]:
        try:
            for chunk in response.stream(WORKSPACE_DOCUMENT_CHUNK_BYTES):
                if chunk:
                    yield chunk
        finally:
            response.close()
            response.release_conn()

    return iterator()
