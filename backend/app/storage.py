"""File contents. Local folder for a first look; S3-compatible bucket otherwise."""
import os
import shutil
from typing import BinaryIO, Iterator

from .config import get_settings
from .security import make_jwt


class LocalStorage:
    def __init__(self, root: str):
        self.root = os.path.abspath(root)
        os.makedirs(self.root, exist_ok=True)

    def _path(self, key: str) -> str:
        path = os.path.abspath(os.path.join(self.root, key))
        if not path.startswith(self.root + os.sep):
            raise ValueError("bad key")
        return path

    def put(self, key: str, src: BinaryIO) -> None:
        path = self._path(key)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as out:
            shutil.copyfileobj(src, out)

    def open(self, key: str) -> BinaryIO:
        return open(self._path(key), "rb")

    def stream(self, key: str) -> Iterator[bytes]:
        with self.open(key) as f:
            while chunk := f.read(1024 * 1024):
                yield chunk

    def delete(self, key: str) -> None:
        try:
            os.remove(self._path(key))
        except FileNotFoundError:
            pass

    def path(self, key: str) -> str:
        return self._path(key)

    def signed_url(self, key: str, filename: str, mime: str, inline: bool = False) -> str:
        # A short-lived token for our own /api/files/raw endpoint.
        s = get_settings()
        token = make_jwt({"kind": "download", "key": key, "name": filename, "mime": mime, "inline": inline},
                         s.download_link_seconds)
        return f"/api/files/raw/{token}"


class S3Storage:
    def __init__(self):
        import boto3
        s = get_settings()
        self.bucket = s.s3_bucket
        self.client = boto3.client("s3", region_name=s.s3_region or None, endpoint_url=s.s3_endpoint_url or None)

    def put(self, key: str, src: BinaryIO) -> None:
        self.client.upload_fileobj(src, self.bucket, key, ExtraArgs={"ServerSideEncryption": "AES256"})

    def open(self, key: str) -> BinaryIO:
        return self.client.get_object(Bucket=self.bucket, Key=key)["Body"]

    def delete(self, key: str) -> None:
        self.client.delete_object(Bucket=self.bucket, Key=key)

    def signed_url(self, key: str, filename: str, mime: str, inline: bool = False) -> str:
        safe = filename.replace('"', "")
        return self.client.generate_presigned_url(
            "get_object",
            Params={"Bucket": self.bucket, "Key": key, "ResponseContentType": mime,
                    "ResponseContentDisposition": f'{"inline" if inline else "attachment"}; filename="{safe}"'},
            ExpiresIn=get_settings().download_link_seconds)


_storage = None


def get_storage():
    global _storage
    if _storage is None:
        s = get_settings()
        _storage = S3Storage() if s.storage_backend == "s3" else LocalStorage(s.local_storage_dir)
    return _storage
