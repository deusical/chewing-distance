"""The startup catalog and per-collection curve files must reproduce index.json."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from chewing_distance.catalog import CURVE_FIELDS, split_index, validate_catalog, write_catalog
from chewing_distance.r2_sync import (
    IMMUTABLE_SITE_CACHE_CONTROL,
    INDEX_CACHE_CONTROL,
    SITE_CACHE_CONTROL,
    sync_data_to_r2,
)


def _row(sid: str, collection: str, base: int) -> dict:
    curve = list(range(base, base + 26))
    return {
        "id": sid,
        "name": sid.upper(),
        "collection": collection,
        "collections": [collection, "extra"],
        "border_10m_broad": base,
        "curve_border_broad_0_25": curve,
        "curve_point_broad_0_25": curve,
        "curve_border_strict_0_25": curve,
        "curve_point_strict_0_25": curve,
        "domain_curves_border": {"food": curve},
        "domain_curves_point": {"food": curve},
    }


def _index() -> dict:
    rows = [_row("b", "universities", 9), _row("a", "hospitals", 5), _row("c", "universities", 1)]
    return {"schema_version": "3.0", "count": 3, "walk_speed_mps": 1.35, "sites": rows}


def _release(tmp_path: Path) -> Path:
    root = tmp_path / "data"
    root.mkdir()
    (root / "index.json").write_text(json.dumps(_index()), encoding="utf-8")
    write_catalog(root)
    return root


def test_catalog_drops_curves_and_partitions_by_primary_collection(tmp_path: Path) -> None:
    root = _release(tmp_path)
    catalog = json.loads((root / "catalog.json").read_bytes())

    assert [row["id"] for row in catalog["sites"]] == ["b", "a", "c"]
    assert not any(field in row for row in catalog["sites"] for field in CURVE_FIELDS)
    assert sorted(catalog["curves"]) == ["hospitals", "universities"]
    universities = json.loads(
        (root / "curves" / f"universities.{catalog['curves']['universities']}.json").read_bytes()
    )
    assert list(universities["sites"]) == ["b", "c"]
    assert validate_catalog(root, catalog, _index()) == []


def test_catalog_validation_catches_drift(tmp_path: Path) -> None:
    root = _release(tmp_path)
    catalog = json.loads((root / "catalog.json").read_bytes())

    changed = _index()
    changed["sites"][2]["curve_point_broad_0_25"][3] += 1
    assert any("[c] catalog and curves differ" in e for e in validate_catalog(root, catalog, changed))

    reordered = _index()
    reordered["sites"].reverse()
    assert validate_catalog(root, catalog, reordered)

    (root / "curves" / "old.00000000.json").write_text("{}", encoding="utf-8")
    assert any("unreferenced curve file" in e for e in validate_catalog(root, catalog, _index()))

    (root / "curves" / f"hospitals.{catalog['curves']['hospitals']}.json").write_text("{}", encoding="utf-8")
    assert any("hash differs" in e for e in validate_catalog(root, catalog, _index()))


def test_rewrite_removes_stale_curve_files(tmp_path: Path) -> None:
    root = _release(tmp_path)
    changed = _index()
    changed["sites"][1]["curve_border_broad_0_25"][0] = 0
    (root / "index.json").write_text(json.dumps(changed), encoding="utf-8")
    write_catalog(root)

    catalog = json.loads((root / "catalog.json").read_bytes())
    _, files = split_index(changed)
    assert sorted(f"curves/{p.name}" for p in (root / "curves").iterdir()) == sorted(files)
    assert validate_catalog(root, catalog, changed) == []


def test_publish_uploads_curves_before_catalog_before_index(tmp_path: Path) -> None:
    from test_r2_sync import _FakeS3Client

    root = _release(tmp_path)
    client = _FakeS3Client()
    sync_data_to_r2(root, bucket="bkt", client=client, workers=1, allow_partial=True)

    order = [key for key, _, _ in client.put_order]
    cache = {key: control for key, _, control in client.put_order}
    curves = [key for key in order if key.startswith("curves/")]
    assert len(curves) == 2
    assert max(order.index(k) for k in curves) < order.index("catalog.json") < order.index("index.json")
    assert all(cache[k] == IMMUTABLE_SITE_CACHE_CONTROL for k in curves)
    assert cache["catalog.json"] == INDEX_CACHE_CONTROL
    assert SITE_CACHE_CONTROL not in {cache[k] for k in [*curves, "catalog.json"]}


def test_built_release_has_valid_catalog_and_production_keeps_it(tmp_path, monkeypatch) -> None:
    from test_r2_sync import _FakeS3Client
    from test_type_metrics import _build_berkeley

    from chewing_distance.r2_sync import DEFAULT_R2_BUCKET
    from chewing_distance.validate import validate_data_dir

    root = _build_berkeley(tmp_path)
    assert (root / "catalog.json").is_file()
    assert b"\n  " not in (root / "index.json").read_bytes()
    report = validate_data_dir(root)
    assert report.ok, report.errors[:5]

    monkeypatch.setattr("chewing_distance.r2_sync.PIPELINE_DIR", tmp_path)
    client = _FakeS3Client({"index.json": (root / "index.json").read_bytes(), "catalog.json": b"{}"})
    (root / "catalog.json").unlink()


    with pytest.raises(RuntimeError, match="already includes catalog.json"):
        sync_data_to_r2(root, bucket=DEFAULT_R2_BUCKET, client=client, dry_run=True)
