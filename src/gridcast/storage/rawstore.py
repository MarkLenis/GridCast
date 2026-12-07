"""Raw store: source responses saved as received, before any parsing.

A local directory for development and tests, Azure Blob Storage in the cloud.
Keys look like `elia/ods001/2026/12/07/080512Z-20261204.json`.
"""

from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol


class RawStore(Protocol):
    def put(self, key: str, data: bytes) -> str:
        """Store bytes under `key` and return a URI that locates them."""
        ...

    def get(self, key: str) -> bytes: ...


def raw_key(source: str, fetched_at: datetime, part: str = "") -> str:
    """Key for one fetch; `part` tells apart several slices of the same fetch."""
    moment = fetched_at.astimezone(UTC)
    name = f"{moment:%H%M%S}Z" + (f"-{part}" if part else "")
    return f"{source}/{moment:%Y/%m/%d}/{name}.json"


class LocalRawStore:
    def __init__(self, root: Path) -> None:
        self._root = root

    def put(self, key: str, data: bytes) -> str:
        path = self._root / key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path.resolve().as_uri()

    def get(self, key: str) -> bytes:
        return (self._root / key).read_bytes()


class BlobContainer(Protocol):
    """The part of azure.storage.blob.ContainerClient used here."""

    @property
    def url(self) -> str: ...

    def upload_blob(self, name: str, data: bytes, *, overwrite: bool) -> object: ...

    def download_blob(self, blob: str) -> "BlobDownload": ...


class BlobDownload(Protocol):
    def readall(self) -> bytes: ...


class BlobRawStore:
    def __init__(self, container: BlobContainer) -> None:
        self._container = container

    def put(self, key: str, data: bytes) -> str:
        self._container.upload_blob(key, data, overwrite=True)
        return f"{self._container.url.rstrip('/')}/{key}"

    def get(self, key: str) -> bytes:
        return self._container.download_blob(key).readall()


def open_raw_store(url: str) -> RawStore:
    """`https://<account>.blob.core.windows.net/<container>` or a local path."""
    if url.startswith("https://"):
        from azure.identity import DefaultAzureCredential
        from azure.storage.blob import ContainerClient

        container = ContainerClient.from_container_url(url, credential=DefaultAzureCredential())
        return BlobRawStore(container)
    return LocalRawStore(Path(url.removeprefix("file://")))
