"""v0.8.1 A5：统一对象存储抽象（默认 LocalBlobStorage + 标准 boto3 SigV4 S3/MinIO 适配器）。

兼容性与安全不变量：
1. 默认 `LocalBlobStorage` 兼容旧版直接保存绝对文件路径的既有库记录（R1 零破坏升级）；
2. `S3CompatibleBlobStorage` 在提供 `access_key` + `secret_key` 时通过标准 `boto3` SDK（AWS SigV4 + path-style）
   对接带鉴权的 MinIO / S3 兼容存储；无凭据时保留轻量 HTTP 路径风格兼容本地模拟测试；
3. 统一提供 `put_bytes` / `get_bytes` / `delete` / `exists` 及兼容既有 `save_path` 的 `read_ref` / `exists_ref` / `delete_ref`。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol

import httpx

from backend.core.config import Settings

BLOB_URI_PREFIX = "blob://"


class BlobStorage(Protocol):
    backend_name: str

    def put_bytes(self, key: str, data: bytes) -> str: ...
    def get_bytes(self, key: str) -> bytes: ...
    def delete(self, key: str) -> None: ...
    def exists(self, key: str) -> bool: ...
    def read_ref(self, ref: str) -> bytes: ...
    def exists_ref(self, ref: str) -> bool: ...
    def delete_ref(self, ref: str) -> None: ...


class LocalBlobStorage:
    backend_name = "local"

    def __init__(self, root_dir: Path):
        self.root = root_dir.resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _safe_path(self, key: str) -> Path:
        clean = key.replace("\\", "/").lstrip("/")
        target = (self.root / clean).resolve()
        if self.root not in target.parents and target != self.root:
            raise ValueError("非法的对象存储路径")
        return target

    def put_bytes(self, key: str, data: bytes) -> str:
        clean = key.replace("\\", "/").lstrip("/")
        p = self._safe_path(clean)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        return f"{BLOB_URI_PREFIX}{clean}"

    def get_bytes(self, key: str) -> bytes:
        return self._safe_path(key).read_bytes()

    def delete(self, key: str) -> None:
        self._safe_path(key).unlink(missing_ok=True)

    def exists(self, key: str) -> bool:
        return self._safe_path(key).is_file()

    def _resolve_ref_path(self, ref: str) -> Path:
        if ref.startswith(BLOB_URI_PREFIX):
            return self._safe_path(ref[len(BLOB_URI_PREFIX):])
        p = Path(ref)
        if p.is_absolute():
            return p
        return self._safe_path(ref)

    def read_ref(self, ref: str) -> bytes:
        return self._resolve_ref_path(ref).read_bytes()

    def exists_ref(self, ref: str) -> bool:
        try:
            return self._resolve_ref_path(ref).is_file()
        except Exception:
            return False

    def delete_ref(self, ref: str) -> None:
        try:
            self._resolve_ref_path(ref).unlink(missing_ok=True)
        except OSError:
            pass


class S3CompatibleBlobStorage:
    """标准 boto3 SigV4 S3/MinIO 适配器（提供凭据时使用 boto3 SigV4；空凭据时回退路径风格 HTTP）。"""

    backend_name = "s3"

    def __init__(
        self,
        *,
        endpoint_url: str,
        bucket: str,
        prefix: str = "wikivela",
        region: str = "us-east-1",
        access_key: str = "",
        secret_key: str = "",
    ):
        self.endpoint = endpoint_url.rstrip("/")
        self.bucket = bucket.strip("/")
        self.prefix = prefix.strip("/")
        self.region = region or "us-east-1"
        self.access_key = access_key
        self.secret_key = secret_key
        self._s3_client: Any = None
        if self.access_key and self.secret_key:
            try:
                import boto3
                from botocore.config import Config as BotoConfig

                self._s3_client = boto3.client(
                    "s3",
                    endpoint_url=self.endpoint,
                    aws_access_key_id=self.access_key,
                    aws_secret_access_key=self.secret_key,
                    region_name=self.region,
                    config=BotoConfig(
                        signature_version="s3v4",
                        s3={"addressing_style": "path"},
                        connect_timeout=10,
                        read_timeout=15,
                        retries={"max_attempts": 2},
                    ),
                )
            except ImportError as exc:
                raise RuntimeError("已配置 S3 凭据，请安装 boto3 以启用签名请求") from exc

    @property
    def uses_boto3_sigv4(self) -> bool:
        return self._s3_client is not None

    def _full_key(self, key: str) -> str:
        clean = key.replace("\\", "/").lstrip("/")
        if self.prefix and not clean.startswith(f"{self.prefix}/"):
            return f"{self.prefix}/{clean}"
        return clean

    def _url(self, key: str) -> str:
        return f"{self.endpoint}/{self.bucket}/{self._full_key(key)}"

    def _extract_key(self, ref: str) -> str | None:
        if ref.startswith("s3://"):
            rest = ref[len("s3://"):]
            if rest.startswith(f"{self.bucket}/"):
                return rest[len(self.bucket) + 1 :]
        url_prefix = f"{self.endpoint}/{self.bucket}/"
        if ref.startswith(url_prefix):
            return ref[len(url_prefix):]
        if ref.startswith(BLOB_URI_PREFIX):
            return self._full_key(ref[len(BLOB_URI_PREFIX):])
        return None

    def put_bytes(self, key: str, data: bytes) -> str:
        full_key = self._full_key(key)
        if self._s3_client is not None:
            self._s3_client.put_object(Bucket=self.bucket, Key=full_key, Body=data)
            return f"s3://{self.bucket}/{full_key}"
        url = f"{self.endpoint}/{self.bucket}/{full_key}"
        with httpx.Client(timeout=15.0) as client:
            r = client.put(url, content=data)
            r.raise_for_status()
        return url

    def get_bytes(self, key: str) -> bytes:
        full_key = self._full_key(key)
        if self._s3_client is not None:
            obj = self._s3_client.get_object(Bucket=self.bucket, Key=full_key)
            return obj["Body"].read()
        with httpx.Client(timeout=15.0) as client:
            r = client.get(f"{self.endpoint}/{self.bucket}/{full_key}")
            r.raise_for_status()
            return r.content

    def delete(self, key: str) -> None:
        full_key = self._full_key(key)
        if self._s3_client is not None:
            self._s3_client.delete_object(Bucket=self.bucket, Key=full_key)
            return
        with httpx.Client(timeout=15.0) as client:
            r = client.delete(f"{self.endpoint}/{self.bucket}/{full_key}")
            if r.status_code not in {200, 204, 404}:
                r.raise_for_status()

    def exists(self, key: str) -> bool:
        full_key = self._full_key(key)
        if self._s3_client is not None:
            try:
                self._s3_client.head_object(Bucket=self.bucket, Key=full_key)
                return True
            except Exception:
                return False
        with httpx.Client(timeout=10.0) as client:
            r = client.head(f"{self.endpoint}/{self.bucket}/{full_key}")
            return r.status_code == 200

    def read_ref(self, ref: str) -> bytes:
        extracted = self._extract_key(ref)
        if extracted is not None:
            return self.get_bytes(extracted)
        # 兼容切换至 S3 前已经保存在本地磁盘的历史旧文件（R1）
        p = Path(ref)
        if p.is_file():
            return p.read_bytes()
        raise FileNotFoundError(f"未找到对象：{ref}")

    def exists_ref(self, ref: str) -> bool:
        extracted = self._extract_key(ref)
        if extracted is not None:
            return self.exists(extracted)
        try:
            return Path(ref).is_file()
        except Exception:
            return False

    def delete_ref(self, ref: str) -> None:
        extracted = self._extract_key(ref)
        if extracted is not None:
            self.delete(extracted)
            return
        try:
            Path(ref).unlink(missing_ok=True)
        except OSError:
            pass


def build_blob_storage(settings: Settings) -> BlobStorage:
    if settings.blob_backend == "s3":
        if not settings.s3_endpoint_url.strip() or not settings.s3_bucket.strip():
            raise ValueError("选择 S3 存储时必须配置端点和桶名")
        if bool(settings.s3_access_key) != bool(settings.s3_secret_key):
            raise ValueError("S3 访问凭据必须成对配置")
        return S3CompatibleBlobStorage(
            endpoint_url=settings.s3_endpoint_url,
            bucket=settings.s3_bucket,
            prefix=settings.s3_prefix,
            region=settings.s3_region,
            access_key=settings.s3_access_key,
            secret_key=settings.s3_secret_key,
        )
    return LocalBlobStorage(settings.upload_path)
