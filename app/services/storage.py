"""Storage adapters: local disk (dev) and S3-compatible / Cloudflare R2 (prod).

The publish flow needs a PUBLIC HTTPS URL for the rendered MP4. Local mode
builds a signed, expiring URL on this app's PUBLIC_BASE_URL — which must be a
real public HTTPS origin (tunnel or domain) before publishing. Never localhost.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Protocol

from app.config import settings
from app.security import sign_media

log = logging.getLogger("storage")


class Storage(Protocol):
    def put(self, relative_path: str, data: bytes) -> str: ...
    def put_file(self, relative_path: str, file_path: Path) -> str: ...
    def public_url(self, relative_path: str) -> str: ...
    def exists(self, relative_path: str) -> bool: ...
    def local_path(self, relative_path: str) -> Path | None: ...
    def download(self, relative_path: str, dest: Path) -> Path: ...


class LocalStorage:
    """Files under ./storage, exposed via /media/<path>?exp&sig (HMAC)."""

    def __init__(self) -> None:
        self.root = settings.storage_dir

    def _resolve(self, relative_path: str) -> Path:
        rel = Path(relative_path)
        if rel.is_absolute() or ".." in rel.parts:
            raise ValueError("Invalid storage path")
        return self.root / rel

    def put(self, relative_path: str, data: bytes) -> str:
        dest = self._resolve(relative_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        return relative_path

    def put_file(self, relative_path: str, file_path: Path) -> str:
        dest = self._resolve(relative_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(file_path.read_bytes())
        return relative_path

    def public_url(self, relative_path: str) -> str:
        base = settings.public_base_url.rstrip("/")
        return f"{base}/media/{sign_media(relative_path)}"

    def exists(self, relative_path: str) -> bool:
        return self._resolve(relative_path).exists()

    def local_path(self, relative_path: str) -> Path | None:
        p = self._resolve(relative_path)
        return p if p.exists() else None

    def download(self, relative_path: str, dest: Path) -> Path:
        src = self._resolve(relative_path)
        if not src.exists():
            raise FileNotFoundError(relative_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(src.read_bytes())
        return dest


class S3Storage:
    """S3-compatible store (AWS S3, Cloudflare R2, Wasabi…). Presigned GET."""

    def __init__(self) -> None:
        import boto3
        from botocore.client import Config

        if not settings.s3_bucket:
            raise RuntimeError("STORAGE_BACKEND=s3 requires S3_BUCKET")
        self.bucket = settings.s3_bucket
        self.client = boto3.client(
            "s3",
            endpoint_url=settings.s3_endpoint_url or None,
            aws_access_key_id=settings.s3_access_key_id,
            aws_secret_access_key=settings.s3_secret_access_key,
            region_name=settings.s3_region,
            config=Config(signature_version="s3v4"),
        )

    def put(self, relative_path: str, data: bytes) -> str:
        self.client.put_object(
            Bucket=self.bucket,
            Key=relative_path,
            Body=data,
            ContentType="video/mp4" if relative_path.endswith(".mp4") else "application/octet-stream",
            CacheControl="public, max-age=31536000, immutable",
        )
        return relative_path

    def put_file(self, relative_path: str, file_path: Path) -> str:
        extra = {
            "ContentType": "video/mp4" if relative_path.endswith(".mp4") else "application/octet-stream",
            "CacheControl": "public, max-age=31536000, immutable",
        }
        self.client.upload_file(str(file_path), self.bucket, relative_path, ExtraArgs=extra)
        return relative_path

    def public_url(self, relative_path: str) -> str:
        return self.client.generate_presigned_url(
            "get_object",
            Params={"Bucket": self.bucket, "Key": relative_path},
            ExpiresIn=settings.video_url_ttl_seconds,
        )

    def exists(self, relative_path: str) -> bool:
        try:
            self.client.head_object(Bucket=self.bucket, Key=relative_path)
            return True
        except Exception:
            return False

    def local_path(self, relative_path: str) -> Path | None:
        return None  # remote-only backend

    def download(self, relative_path: str, dest: Path) -> Path:
        dest.parent.mkdir(parents=True, exist_ok=True)
        self.client.download_file(self.bucket, relative_path, str(dest))
        return dest


_storage: Storage | None = None


def get_storage() -> Storage:
    global _storage
    if _storage is None:
        if settings.storage_backend == "s3":
            _storage = S3Storage()
            log.info("Storage: S3/R2 bucket=%s", settings.s3_bucket)
        else:
            _storage = LocalStorage()
            log.info("Storage: local %s", settings.storage_dir)
    return _storage


def reset_storage_cache() -> None:
    """Test helper."""
    global _storage
    _storage = None
