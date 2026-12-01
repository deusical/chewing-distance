"""Unit & integration tests for the v3 raw ingest stage and shard adapters."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from chewing_distance.cli import main as cli_main
from chewing_distance.constants import EXPORT_WALK_RADIUS_M, TAXONOMY_DOMAINS
from chewing_distance.graph import FastGraphSnapper
from chewing_distance.ingest_v3 import (
    adapt_hs_bay_site,
    adapt_lac50_site,
    adapt_univ_site,
    format_qa_report_markdown,
    generate_qa_report,
    ingest_v3,
    load_all_site_manifests,
    resolve_v3_cache_dir,
    rings_to_shapely_poly,
)
from chewing_distance.validate import validate_data_dir

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures" / "v3_ingest"


def test_cache_resolution_is_portable_and_explicit(tmp_path, monkeypatch) -> None:
    local = tmp_path / "local"
    shared_pipeline = tmp_path / "another checkout" / "pipeline"
    shared = shared_pipeline / "cache" / "v3"
    shared.mkdir(parents=True)
    monkeypatch.setattr("chewing_distance.ingest_v3.DEFAULT_V3_CACHE_DIR", local)
    monkeypatch.delenv("CD_SHARED_PIPELINE_DIR", raising=False)
    with pytest.raises(FileNotFoundError, match="Fetch source data"):
        resolve_v3_cache_dir()
    monkeypatch.setenv("CD_SHARED_PIPELINE_DIR", str(shared_pipeline))
    assert resolve_v3_cache_dir() == shared
    local.mkdir()
    assert resolve_v3_cache_dir() == local
    assert resolve_v3_cache_dir(shared) == shared
    with pytest.raises(FileNotFoundError, match="Explicit raw cache"):
        resolve_v3_cache_dir(tmp_path / "absent")


def test_rings_to_shapely_poly_roundtrip() -> None:
    rings = [
        [
            [37.871, -122.260],
            [37.871, -122.258],
            [37.873, -122.258],
            [37.873, -122.260],
            [37.871, -122.260],
        ]
    ]
    poly = rings_to_shapely_poly(rings)
    assert not poly.is_empty
    assert poly.is_valid
    assert poly.geom_type in ("Polygon", "MultiPolygon")


def test_adapt_univ_site() -> None:
    v2_bundle = json.loads((FIXTURES_DIR / "v2_bundles" / "test_univ.json").read_text(encoding="utf-8"))
    osm_cache = json.loads((FIXTURES_DIR / "cache" / "v3" / "osm_univ" / "test_univ.json").read_text(encoding="utf-8"))
    site_meta = {
        "id": "test_univ",
        "name": "Test University",
        "short_name": "Test U",
        "city": "Berkeley",
        "state": "CA",
        "lat": 37.872,
        "lon": -122.259,
        "group": "Top 50",
        "usnews_rank": 10,
        "ug_enrollment": 20000,
        "control": "Public",
    }

    site_obj, net = adapt_univ_site("test_univ", site_meta, v2_bundle, osm_cache)
    assert site_obj["id"] == "test_univ"
    assert len(site_obj["nodes"]) > 0
    assert len(site_obj["edges"]) > 0
    assert len(site_obj["border_origins"]) == 1
    assert len(site_obj["border_origins"][0]["seeds"]) > 0
    assert len(site_obj["point_presets"]) == 1
    assert site_obj["point_presets"][0]["snap"]["snap_dist_m"] <= 350.0


def test_adapt_lac50_site() -> None:
    osm_cache = json.loads((FIXTURES_DIR / "cache" / "v3" / "osm_lac50" / "test_lac.json").read_text(encoding="utf-8"))
    site_meta = {
        "id": "test_lac",
        "name": "Test College",
        "short_name": "Test LAC",
        "city": "Amherst",
        "state": "MA",
        "lat": 42.370,
        "lon": -72.517,
        "group": "Top 50",
        "usnews_rank": 2,
        "ug_enrollment": 1800,
        "control": "Private",
    }

    site_obj, net = adapt_lac50_site("test_lac", site_meta, osm_cache)
    assert site_obj["id"] == "test_lac"
    assert len(site_obj["nodes"]) > 0
    assert len(site_obj["edges"]) > 0
    assert len(site_obj["border_origins"]) == 1
    assert len(site_obj["border_origins"][0]["seeds"]) > 0
    assert len(site_obj["point_presets"]) == 1
    assert site_obj["point_presets"][0]["snap"]["snap_dist_m"] <= 350.0


def test_adapt_hs_bay_site() -> None:
    osm_cache = json.loads((FIXTURES_DIR / "cache" / "v3" / "osm_hs_bay" / "test_hs.json").read_text(encoding="utf-8"))
    site_meta = {
        "id": "test_hs",
        "name": "Test High School",
        "short_name": "Test HS",
        "city": "San Francisco",
        "state": "CA",
        "lat": 37.730,
        "lon": -122.483,
        "group": "San Francisco",
        "usnews_rank": 50,
        "ug_enrollment": 2500,
        "control": "High School",
    }

    site_obj, net = adapt_hs_bay_site("test_hs", site_meta, osm_cache)
    assert site_obj["id"] == "test_hs"
    assert len(site_obj["nodes"]) > 0
    assert len(site_obj["edges"]) > 0
    assert len(site_obj["border_origins"]) == 1
    assert len(site_obj["border_origins"][0]["seeds"]) > 0
    assert len(site_obj["point_presets"]) == 1
    assert site_obj["point_presets"][0]["snap"]["snap_dist_m"] <= 350.0


def test_ingest_v3_synthetic_end_to_end(tmp_path: Path) -> None:
    """Run ingest_v3 end-to-end on synthetic fixtures and validate 3.0 split release."""
    out_dir = tmp_path / "data_out"
    manifests_dir = FIXTURES_DIR / "manifests"
    cache_dir = FIXTURES_DIR / "cache" / "v3"
    v2_bundles_dir = FIXTURES_DIR / "v2_bundles"

    res = ingest_v3(
        out_dir=out_dir,
        manifests_dir=manifests_dir,
        cache_dir=cache_dir,
        v2_bundles_dir=v2_bundles_dir,
        workers=1,
    )

    assert res["index"]["count"] == 3
    assert res["index"]["schema_version"] == "3.0"
    assert (out_dir / "index.json").is_file()
    assert (out_dir / "metrics_groups.json").is_file()
    assert (out_dir / "metrics_types.json").is_file()
    assert (out_dir / "collections.json").is_file()
    assert (out_dir / "taxonomy.json").is_file()

    # Validate all 3 synthetic sites under schema 3.0
    report = validate_data_dir(out_dir, allow_subset=True)
    assert report.ok, f"Validation failed: {report.errors}"
    assert report.sites_checked == 3

    # Check QA report
    qa = res["qa_report"]
    assert qa["site_count"] == 3
    assert "universities" in qa["collections"] or "liberal_arts" in qa["collections"]
    assert qa["total_pois_all_domains"] > 0

    qa_md = res["qa_markdown"]
    assert "## v3.0 Ingest QA Report" in qa_md


def test_cli_ingest_v3_subset(tmp_path: Path) -> None:
    """Test CLI subcommand `chewing-distance ingest-v3` with `--sites` and `--out`."""
    out_dir = tmp_path / "data_out"
    manifests_dir = FIXTURES_DIR / "manifests"
    cache_dir = FIXTURES_DIR / "cache" / "v3"
    v2_bundles_dir = FIXTURES_DIR / "v2_bundles"

    ret = cli_main(
        [
            "ingest-v3",
            "--out",
            str(out_dir),
            "--sites",
            "test_univ,test_lac",
            "--manifests-dir",
            str(manifests_dir),
            "--cache-dir",
            str(cache_dir),
            "--v2-bundles-dir",
            str(v2_bundles_dir),
            "--workers",
            "1",
        ]
    )
    assert ret == 0
    assert (out_dir / "index.json").is_file()
    idx = json.loads((out_dir / "index.json").read_text(encoding="utf-8"))
    assert idx["count"] == 2
    assert {s["id"] for s in idx["sites"]} == {"test_univ", "test_lac"}

    report = validate_data_dir(out_dir, allow_subset=True)
    assert report.ok, f"Validation failed: {report.errors}"
