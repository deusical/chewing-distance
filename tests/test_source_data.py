"""Source-data snapshots: round trip, conflict protection and verification against a fake bucket."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from chewing_distance import source_data as sd


@pytest.fixture
def bucket(tmp_path: Path, monkeypatch) -> Path:
    store = tmp_path / "bucket"

    def get(key: str, dest: Path, *, missing_ok: bool = False) -> bool:
        src = store / key
        if not src.is_file():
            if missing_ok:
                return False
            raise sd.SourceDataError(f"missing {key}")
        shutil.copyfile(src, dest)
        return True

    def put(key: str, src: Path) -> None:
        (store / key).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, store / key)

    monkeypatch.setattr(sd, "_get", get)
    monkeypatch.setattr(sd, "_put", put)
    monkeypatch.setattr(sd, "MIN_V2_BUNDLES", 1)
    return store


def _write(root: Path, rel: str, text: str) -> None:
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    (root / rel).write_text(text, encoding="utf-8")


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    root = tmp_path / "a"
    _write(root, "pipeline/manifests/collections.json", "{}")
    _write(root, "pipeline/manifests/taxonomy.json", "tracked code")
    _write(root, "pipeline/cache/v2_index.json", "{}")
    _write(root, "pipeline/cache/v2_bundles/x.json", "{}")
    _write(root, "research/targets/t/inventory.json", "[1]")
    return root


INV = "research/targets/t/inventory.json"


def test_round_trip_restore_and_history(bucket: Path, checkout: Path, tmp_path: Path) -> None:
    first = sd.push(checkout)
    assert "pipeline/manifests/taxonomy.json" not in first["files"]
    assert sd.push(checkout)["id"] == first["id"]  # unchanged: no new snapshot

    other = tmp_path / "b"
    sd.pull(other)
    assert sd.collect(other) == first["files"]

    _write(other, INV, "[1, 2]")
    second = sd.push(other)
    assert second["parent"] == first["id"]
    sd.pull(checkout)
    assert (checkout / INV).read_text() == "[1, 2]"
    sd.pull(checkout, snapshot=first["id"])
    assert (checkout / INV).read_text() == "[1]"


def test_never_overwrites_concurrent_or_unpushed_work(bucket: Path, checkout: Path, tmp_path: Path) -> None:
    sd.push(checkout)
    other = tmp_path / "b"
    sd.pull(other)
    _write(other, INV, "[1, 2]")
    sd.push(other)

    _write(checkout, INV, "[1, 3]")
    with pytest.raises(sd.SourceDataError, match="based on"):
        sd.push(checkout)
    with pytest.raises(sd.SourceDataError, match="unpushed"):
        sd.pull(checkout)
    assert (checkout / INV).read_text() == "[1, 3]"
    sd.pull(checkout, force=True)
    assert (checkout / INV).read_text() == "[1, 2]"


def test_rejects_incomplete_push_and_corrupt_archive(bucket: Path, checkout: Path, tmp_path: Path) -> None:
    snap = sd.push(checkout)
    (bucket / snap["archive"]).write_bytes(b"corrupt")
    with pytest.raises(sd.SourceDataError, match="checksum"):
        sd.pull(tmp_path / "b")
    (checkout / "pipeline/cache/v2_bundles/x.json").unlink()
    with pytest.raises(sd.SourceDataError, match="incomplete"):
        sd.push(checkout)
