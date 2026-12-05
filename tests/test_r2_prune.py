"""Pruning deletes only duplicates and old unreferenced objects, after approval."""

from __future__ import annotations

import hashlib
import io
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from chewing_distance.r2_prune import prune_r2

NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)


class _Client:
    def __init__(self, objects: dict[str, tuple[bytes, datetime]]) -> None:
        self.objects = dict(objects)
        self.deleted: list[str] = []

    def get_paginator(self, name: str) -> Any:
        client = self

        class _Pages:
            def paginate(self, Bucket: str) -> list[dict[str, Any]]:  # noqa: N803
                return [{"Contents": [
                    {"Key": k, "ETag": f'"{hashlib.md5(b).hexdigest()}"', "Size": len(b), "LastModified": t}
                    for k, (b, t) in sorted(client.objects.items())
                ]}]

        return _Pages()

    def get_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:  # noqa: N803
        return {"Body": io.BytesIO(self.objects[Key][0])}

    def delete_objects(self, *, Bucket: str, Delete: dict[str, Any]) -> dict[str, Any]:  # noqa: N803
        for item in Delete["Objects"]:
            self.deleted.append(item["Key"])
            self.objects.pop(item["Key"])
        return {}


def _bucket(tmp_path: Path) -> tuple[_Client, Path]:
    old, recent = NOW - timedelta(days=60), NOW - timedelta(days=5)
    index = {"sites": [{"id": "a", "hash": "dd22", "graph_hash": "aa22", "poi_hashes": {"food": "bb22"}}]}
    catalog = {"curves": {"universities": "cc22"}}
    objects = {
        "index.json": (json.dumps(index).encode(), recent),
        "catalog.json": (json.dumps(catalog).encode(), recent),
        "sites/a/graph.aa22.json": (b"graph v2", old),
        "sites/a/pois.food.bb22.json": (b"food v2", old),
        "curves/universities.cc22.json": (b"curves v2", recent),
        # Duplicate of the live graph, and a plain copy whose bytes differ.
        "sites/a/graph.json": (b"graph v2", recent),
        "sites/a/pois.food.json": (b"food OLD", recent),
        # Unreferenced: old enough, still in the grace period, and kept by a backup.
        "sites/a/graph.aa00.json": (b"graph v0", old),
        "curves/universities.cc11.json": (b"curves v1", recent),
        "sites/a/graph.aa11.json": (b"graph v1", old),
        "notes/readme.txt": (b"keep", old),
    }
    backups = tmp_path / "backups"
    (backups / "prev").mkdir(parents=True)
    (backups / "prev" / "index.json").write_text(json.dumps(
        {"sites": [{"id": "a", "graph_hash": "aa11", "poi_hashes": {"food": "bb22"}}]}), encoding="utf-8")
    return _Client(objects), backups


def test_dry_run_classifies_without_deleting(tmp_path: Path) -> None:
    client, backups = _bucket(tmp_path)
    plan, summary = prune_r2(client, "bkt", now=NOW, backups=backups)

    assert plan.duplicates == ["sites/a/graph.json"]
    assert plan.unreferenced == ["sites/a/graph.aa00.json"]
    assert plan.retained == {"curves/universities.cc11.json": "2026-12-26"}
    assert plan.kept_unknown == ["notes/readme.txt", "sites/a/pois.food.json"]
    assert summary["referenced"] == 4  # three live, one kept by the backup
    assert not client.deleted


def test_apply_requires_the_approved_digest_and_archives_first(tmp_path: Path) -> None:
    client, backups = _bucket(tmp_path)
    _, summary = prune_r2(client, "bkt", now=NOW, backups=backups)
    with pytest.raises(RuntimeError, match="differs from the approved dry run"):
        prune_r2(client, "bkt", expected="0" * 64, now=NOW, backups=backups)
    assert not client.deleted

    archive = tmp_path / "archive"
    _, applied = prune_r2(client, "bkt", expected=summary["digest"], now=NOW, backups=backups, archive=archive)
    assert sorted(client.deleted) == ["sites/a/graph.aa00.json", "sites/a/graph.json"]
    assert (archive / "sites/a/graph.aa00.json").read_bytes() == b"graph v0"
    assert applied["deleted"] == 2
    assert "sites/a/graph.aa22.json" in client.objects and "sites/a/graph.aa11.json" in client.objects


def test_apply_stops_if_the_bucket_changes(tmp_path: Path) -> None:
    client, backups = _bucket(tmp_path)
    _, summary = prune_r2(client, "bkt", now=NOW, backups=backups)
    client.objects["sites/a/graph.aa99.json"] = (b"new", NOW - timedelta(days=90))
    with pytest.raises(RuntimeError, match="differs from the approved dry run"):
        prune_r2(client, "bkt", expected=summary["digest"], now=NOW, backups=backups, archive=tmp_path / "x")
    assert not client.deleted


def test_refuses_when_the_live_release_is_incomplete(tmp_path: Path) -> None:
    client, backups = _bucket(tmp_path)
    del client.objects["sites/a/pois.food.bb22.json"]
    with pytest.raises(RuntimeError, match="missing 1 referenced"):
        prune_r2(client, "bkt", now=NOW, backups=backups)
