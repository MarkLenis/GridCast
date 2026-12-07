from datetime import UTC, datetime
from pathlib import Path

from gridcast.storage.rawstore import BlobRawStore, LocalRawStore, open_raw_store, raw_key

MOMENT = datetime(2026, 12, 7, 8, 5, 12, tzinfo=UTC)


def test_raw_key() -> None:
    assert raw_key("elia/ods001", MOMENT) == "elia/ods001/2026/12/07/080512Z.json"
    assert raw_key("elia/ods001", MOMENT, "20261204").endswith("080512Z-20261204.json")


def test_local_store_roundtrip(tmp_path: Path) -> None:
    store = open_raw_store(f"file://{tmp_path}")
    assert isinstance(store, LocalRawStore)
    uri = store.put("a/b.json", b"{}")
    assert uri.startswith("file://")
    assert store.get("a/b.json") == b"{}"


class FakeDownload:
    def __init__(self, data: bytes) -> None:
        self._data = data

    def readall(self) -> bytes:
        return self._data


class FakeContainer:
    url = "https://acct.blob.core.windows.net/raw/"

    def __init__(self) -> None:
        self.blobs: dict[str, bytes] = {}

    def upload_blob(self, name: str, data: bytes, *, overwrite: bool) -> object:
        assert overwrite
        self.blobs[name] = data
        return None

    def download_blob(self, blob: str) -> FakeDownload:
        return FakeDownload(self.blobs[blob])


def test_blob_store_roundtrip() -> None:
    container = FakeContainer()
    store = BlobRawStore(container)
    assert store.put("x/y.json", b"1") == "https://acct.blob.core.windows.net/raw/x/y.json"
    assert store.get("x/y.json") == b"1"


def test_blob_url_selects_blob_store() -> None:
    store = open_raw_store("https://acct.blob.core.windows.net/raw")
    assert isinstance(store, BlobRawStore)
