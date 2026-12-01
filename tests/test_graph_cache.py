"""Unit tests for incremental graph rebuild cache key generation and invalidation."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from chewing_distance.ingest_v3 import (
    GRAPH_CODE_VERSION,
    compute_graph_cache_key,
    ingest_v3,
)


def test_graph_cache_key_determinism(tmp_path: Path):
    osm_file = tmp_path / "osm.json"
    osm_file.write_text(json.dumps({"ways": [{"id": 1}]}), encoding="utf-8")
    v2_file = tmp_path / "v2.json"
    v2_file.write_text(json.dumps({"center": [40.0, -75.0]}), encoding="utf-8")
    meta = {"id": "test_site", "name": "Test Site", "lat": 40.0, "lon": -75.0}

    k1 = compute_graph_cache_key("test_site", "univ", meta, str(v2_file), str(osm_file))
    k2 = compute_graph_cache_key("test_site", "univ", meta, str(v2_file), str(osm_file))
    assert k1 == k2
    assert len(k1) == 24


def test_graph_cache_key_invalidation_on_meta_change(tmp_path: Path):
    osm_file = tmp_path / "osm.json"
    osm_file.write_text(json.dumps({"ways": [{"id": 1}]}), encoding="utf-8")
    meta1 = {"id": "test_site", "name": "Test Site", "lat": 40.0, "lon": -75.0}
    meta2 = {"id": "test_site", "name": "Test Site Renamed", "lat": 40.0, "lon": -75.0}

    k1 = compute_graph_cache_key("test_site", "univ", meta1, None, str(osm_file))
    k2 = compute_graph_cache_key("test_site", "univ", meta2, None, str(osm_file))
    assert k1 != k2


def test_graph_cache_key_invalidation_on_osm_change(tmp_path: Path):
    osm_file = tmp_path / "osm.json"
    osm_file.write_text(json.dumps({"ways": [{"id": 1}]}), encoding="utf-8")
    meta = {"id": "test_site", "name": "Test Site", "lat": 40.0, "lon": -75.0}

    k1 = compute_graph_cache_key("test_site", "univ", meta, None, str(osm_file))

    # Alter OSM cache content
    osm_file.write_text(json.dumps({"ways": [{"id": 1}, {"id": 2}]}), encoding="utf-8")
    k2 = compute_graph_cache_key("test_site", "univ", meta, None, str(osm_file))
    assert k1 != k2


def test_graph_cache_key_invalidation_on_code_version(tmp_path: Path):
    osm_file = tmp_path / "osm.json"
    osm_file.write_text(json.dumps({"ways": [{"id": 1}]}), encoding="utf-8")
    meta = {"id": "test_site", "name": "Test Site", "lat": 40.0, "lon": -75.0}

    k1 = compute_graph_cache_key("test_site", "univ", meta, None, str(osm_file), graph_code_version="v1")
    k2 = compute_graph_cache_key("test_site", "univ", meta, None, str(osm_file), graph_code_version="v2")
    assert k1 != k2


FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures" / "v3_ingest"


def test_graph_cache_hit_and_rebuild_in_synthetic_ingest(tmp_path: Path):
    manifests_dir = FIXTURES_DIR / "manifests"
    cache_dir = tmp_path / "cache"
    shutil.copytree(FIXTURES_DIR / "cache" / "v3", cache_dir)
    v2_bundles_dir = FIXTURES_DIR / "v2_bundles"
    out_dir = tmp_path / "out"

    # Run 1: Cold build - populates graph_cache in cache_dir
    res1 = ingest_v3(
        out_dir=out_dir,
        site_ids=["test_univ"],
        cache_dir=cache_dir,
        v2_bundles_dir=v2_bundles_dir,
        manifests_dir=manifests_dir,
        workers=1,
        force=True,
        reuse_graphs=True,
        rebuild_graphs=False,
    )
    assert res1["index"]["count"] == 1
    graph_cache_file = cache_dir / "graph_cache" / "test_univ.json"
    assert graph_cache_file.is_file()
    cached_payload = json.loads(graph_cache_file.read_text(encoding="utf-8"))
    assert "cache_key" in cached_payload
    assert "site_obj" in cached_payload

    # Run 2: Warm build - hits graph_cache
    res2 = ingest_v3(
        out_dir=out_dir,
        site_ids=["test_univ"],
        cache_dir=cache_dir,
        v2_bundles_dir=v2_bundles_dir,
        manifests_dir=manifests_dir,
        workers=1,
        force=True,
        reuse_graphs=True,
        rebuild_graphs=False,
    )
    assert res2["index"]["count"] == 1

    # Run 3: Forced rebuild - rebuild_graphs=True
    res3 = ingest_v3(
        out_dir=out_dir,
        site_ids=["test_univ"],
        cache_dir=cache_dir,
        v2_bundles_dir=v2_bundles_dir,
        manifests_dir=manifests_dir,
        workers=1,
        force=True,
        reuse_graphs=True,
        rebuild_graphs=True,
    )
    assert res3["index"]["count"] == 1
