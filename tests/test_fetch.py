"""Unit tests for the unified data fetch pipeline and raw layout.

Tests raw-layout read/write, meta/resume logic, manifest-driven collection behavior,
and CLI integration using isolated temporary directories and mock fixtures (no network).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from chewing_distance.cli import build_parser, main
from chewing_distance.fetch import (
    compute_manifest_hash,
    fetch_sites,
    is_site_fetch_complete,
    write_lf_json_atomic,
)
from chewing_distance.ingest_v3 import ingest_v3, load_all_site_manifests


def test_compute_manifest_hash_determinism_and_sensitivity() -> None:
    entry_a = {"id": "test_u", "name": "Test University", "lat": 37.8, "lon": -122.2}
    entry_b = {"lat": 37.8, "name": "Test University", "id": "test_u", "lon": -122.2}
    entry_c = {"id": "test_u", "name": "Test University", "lat": 37.85, "lon": -122.2}

    h_a = compute_manifest_hash(entry_a)
    h_b = compute_manifest_hash(entry_b)
    h_c = compute_manifest_hash(entry_c)

    assert len(h_a) == 16
    assert h_a == h_b  # Key-order invariant
    assert h_a != h_c  # Sensitive to coordinate or name changes


def test_write_lf_json_atomic_and_validation(tmp_path: Path) -> None:
    target = tmp_path / "site1" / "test.json"
    payload = {"key": "value", "list": [1, 2, 3]}

    write_lf_json_atomic(target, payload)

    assert target.is_file()
    raw_bytes = target.read_bytes()
    assert b"\r\n" not in raw_bytes
    assert raw_bytes.endswith(b"\n")
    assert json.loads(raw_bytes.decode("utf-8")) == payload


def test_is_site_fetch_complete(tmp_path: Path) -> None:
    site_dir = tmp_path / "raw" / "uc_test"
    site_dir.mkdir(parents=True)
    expected_hash = "abcdef0123456789"

    # Initially missing meta.json
    assert not is_site_fetch_complete(site_dir, expected_hash, ("osm", "overture"))

    meta_payload = {
        "site_id": "uc_test",
        "manifest_hash": expected_hash,
        "sources": {"osm": {}, "overture": {}},
    }
    write_lf_json_atomic(site_dir / "meta.json", meta_payload)

    # Missing osm.json and overture.json
    assert not is_site_fetch_complete(site_dir, expected_hash, ("osm", "overture"))

    # Write source files
    write_lf_json_atomic(site_dir / "osm.json", {"ways": []})
    assert not is_site_fetch_complete(site_dir, expected_hash, ("osm", "overture"))

    write_lf_json_atomic(site_dir / "overture.json", [])
    assert is_site_fetch_complete(site_dir, expected_hash, ("osm", "overture"))

    # Hash mismatch invalidates completion
    assert not is_site_fetch_complete(site_dir, "different_hash", ("osm", "overture"))


def test_fetch_sites_resume_and_force_logic(tmp_path: Path) -> None:
    manifest_file = tmp_path / "test_manifest.json"
    site_entry = {
        "id": "site_alpha",
        "name": "Alpha College",
        "short_name": "Alpha",
        "city": "Alpha City",
        "state": "CA",
        "lat": 37.5,
        "lon": -122.3,
        "collection": "universities",
    }
    manifest_file.write_text(json.dumps([site_entry]), encoding="utf-8")
    raw_dir = tmp_path / "raw"

    mock_osm_data = {"site_alpha": {"ways": [{"w": "1", "hw": "footway", "wkt": "LINESTRING(-122.3 37.5, -122.301 37.501)"}], "osm_pois": []}}
    mock_ov_data = {"site_alpha": []}
    mock_fsq_data = {"site_alpha": []}
    mock_atp_data = {"site_alpha": []}

    with patch("chewing_distance.fetch.runner.fetch_osm_for_sites", return_value=mock_osm_data) as m_osm, \
         patch("chewing_distance.fetch.runner.fetch_overture_for_sites", return_value=mock_ov_data) as m_ov, \
         patch("chewing_distance.fetch.runner.fetch_foursquare_for_sites", return_value=mock_fsq_data) as m_fsq, \
         patch("chewing_distance.fetch.runner.fetch_alltheplaces_for_sites", return_value=mock_atp_data) as m_atp:

        # Run 1: initial fetch
        res1 = fetch_sites(
            manifest_path=manifest_file,
            raw_dir=raw_dir,
            sources=("osm", "overture", "fsq", "atp"),
            force=False,
        )
        assert res1["total_sites"] == 1
        assert res1["fetched_count"] == 1
        assert res1["cached_count"] == 0
        assert m_osm.call_count == 1
        assert m_ov.call_count == 1
        assert m_fsq.call_count == 1
        assert m_atp.call_count == 1

        # Check raw files exist
        alpha_dir = raw_dir / "site_alpha"
        assert (alpha_dir / "osm.json").is_file()
        assert (alpha_dir / "overture.json").is_file()
        assert (alpha_dir / "fsq.json").is_file()
        assert (alpha_dir / "atp.json").is_file()
        assert (alpha_dir / "meta.json").is_file()

        # Run 2: resume should skip without calling fetchers
        res2 = fetch_sites(
            manifest_path=manifest_file,
            raw_dir=raw_dir,
            sources=("osm", "overture", "fsq", "atp"),
            force=False,
        )
        assert res2["total_sites"] == 1
        assert res2["fetched_count"] == 0
        assert res2["cached_count"] == 1
        assert m_osm.call_count == 1  # Not called again
        assert m_ov.call_count == 1

        # Run 3: force=True should re-fetch
        res3 = fetch_sites(
            manifest_path=manifest_file,
            raw_dir=raw_dir,
            sources=("osm", "overture", "fsq", "atp"),
            force=True,
        )
        assert res3["fetched_count"] == 1
        assert res3["cached_count"] == 0
        assert m_osm.call_count == 2
        assert m_ov.call_count == 2


def test_manifest_driven_collection_dispatch(tmp_path: Path) -> None:
    manifest_file = tmp_path / "mixed_manifest.json"
    rows = [
        {"id": "school_lac", "name": "Liberal Arts School", "lat": 42.0, "lon": -71.0, "collection": "liberal_arts"},
        {"id": "school_hs", "name": "Bay High School", "lat": 37.5, "lon": -122.2, "collection": "hs_bay_area", "default_lunch_bell": "11:50"},
        {"id": "school_univ", "name": "National Univ", "lat": 40.0, "lon": -80.0, "collection": "universities"},
    ]
    manifest_file.write_text(json.dumps(rows), encoding="utf-8")

    registry = load_all_site_manifests(manifest_path=manifest_file)
    assert registry["school_lac"][0] == "lac50"
    assert registry["school_hs"][0] == "hs_bay"
    assert registry["school_univ"][0] == "univ"


def test_ingest_v3_reads_unified_raw_layout(tmp_path: Path) -> None:
    """Verify that ingest-v3 discovers and reads files from <cache_dir>/raw/<site_id>/."""
    cache_dir = tmp_path / "cache" / "v3"
    raw_dir = cache_dir / "raw" / "test_univ"
    raw_dir.mkdir(parents=True)

    # Simple circular walk network around (37.87, -122.26)
    wkt1 = "LINESTRING(-122.2600 37.8700, -122.2610 37.8700)"
    wkt2 = "LINESTRING(-122.2610 37.8700, -122.2610 37.8710)"
    wkt3 = "LINESTRING(-122.2610 37.8710, -122.2600 37.8700)"

    ways = [
        {"w": "w1", "hw": "footway", "wkt": wkt1},
        {"w": "w2", "hw": "footway", "wkt": wkt2},
        {"w": "w3", "hw": "footway", "wkt": wkt3},
    ]
    border_poly_wkt = "POLYGON((-122.262 37.869, -122.259 37.869, -122.259 37.872, -122.262 37.872, -122.262 37.869))"

    osm_payload = {
        "ways": ways,
        "osm_pois": [
            {
                "osm_id": "n101",
                "osm_type": "node",
                "lat": 37.8702,
                "lon": -122.2605,
                "name": "Campus Cafe",
                "amenity": "cafe",
                "domain": "food",
                "group": "food.coffee",
                "type_code": 501,
                "type_path": "food.cafe.coffee",
                "secondary_type_code": 0,
                "is_generic": False,
                "legacy_cat": "broad",
                "is_strict": False,
                "is_broad": True,
                "is_bar_only": False,
            }
        ],
        "border_wkt": border_poly_wkt,
        "presets_spec": [
            {
                "id": "test_univ_quad",
                "label": "Test Quad",
                "short_label": "Quad",
                "description": "Central Quad",
                "lat": 37.8705,
                "lon": -122.2605,
            }
        ],
    }

    ov_payload: list[dict[str, Any]] = []
    fsq_payload: list[dict[str, Any]] = []
    atp_payload: list[dict[str, Any]] = []
    meta_payload = {"site_id": "test_univ", "manifest_hash": "dummyhash"}

    write_lf_json_atomic(raw_dir / "osm.json", osm_payload)
    write_lf_json_atomic(raw_dir / "overture.json", ov_payload)
    write_lf_json_atomic(raw_dir / "fsq.json", fsq_payload)
    write_lf_json_atomic(raw_dir / "atp.json", atp_payload)
    write_lf_json_atomic(raw_dir / "meta.json", meta_payload)

    # Create synthetic manifest
    manifest_path = tmp_path / "sites_manifest_test.json"
    manifest_rows = [
        {
            "id": "test_univ",
            "name": "Test University",
            "short_name": "Test Univ",
            "city": "Berkeley",
            "state": "CA",
            "lat": 37.8705,
            "lon": -122.2605,
            "group": "Top 10",
            "usnews_rank": 1,
            "ug_enrollment": 10000,
            "control": "Public",
            "collection": "universities",
            "county_rels": ["396499"],
            "county_names": ["Alameda County"],
        }
    ]
    manifest_path.write_text(json.dumps(manifest_rows), encoding="utf-8")

    out_dir = tmp_path / "data_out"
    res = ingest_v3(
        out_dir=out_dir,
        site_ids=["test_univ"],
        manifest_path=manifest_path,
        cache_dir=cache_dir,
        v2_bundles_dir=tmp_path / "no_v2_bundles",
        workers=1,
        force=True,
    )

    assert res["index"]["count"] == 1
    assert (out_dir / "sites" / "test_univ" / "graph.json").is_file()
    assert (out_dir / "sites" / "test_univ" / "pois.food.json").is_file()

    g_obj = json.loads((out_dir / "sites" / "test_univ" / "graph.json").read_text(encoding="utf-8"))
    assert len(g_obj["nodes"]) >= 2
    assert len(g_obj["border_origins"]) == 1
    assert len(g_obj["point_presets"]) == 1


def test_cli_fetch_and_update_subcommands(tmp_path: Path) -> None:
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps([{"id": "site1", "lat": 37.0, "lon": -122.0}]), encoding="utf-8")

    parser = build_parser()

    # Test argument parsing
    fetch_args = parser.parse_args(["fetch", "--manifest", str(manifest_path), "--sites", "site1", "--sources", "osm,overture"])
    assert fetch_args.command == "fetch"
    assert fetch_args.sites == "site1"
    assert fetch_args.sources == "osm,overture"

    update_args = parser.parse_args(["update", "--manifest", str(manifest_path), "--sites", "site1"])
    assert update_args.command == "update"
    assert not update_args.publish

    # Test CLI invocation with mock
    with patch("chewing_distance.fetch.fetch_sites") as mock_fetch:
        mock_fetch.return_value = {
            "total_sites": 1,
            "cached_count": 0,
            "fetched_count": 1,
        }
        ret = main(["fetch", "--manifest", str(manifest_path)])
        assert ret == 0
        assert mock_fetch.call_count == 1


def test_fetch_preserves_fixture_preset_and_border_identity() -> None:
    """Regression test: fetch output preserves preset/border IDs and labels exactly as legacy layout."""
    from chewing_distance.fetch.osm import fetch_lac_presets, fetch_osm_for_site
    from shapely.geometry import box

    # 1. University fixture (uc_berkeley)
    ucb_v2 = {
        "id": "uc_berkeley",
        "border_origins": [
            {
                "id": "ucb_central_campus",
                "label": "Central Academic Campus Border",
                "short_label": "Central Campus",
                "description": "Historical academic core of UC Berkeley",
                "osm_id": "relation/2814221 (Central Campus)",
                "mode": "open_perimeter",
                "rings": [[[-122.262, 37.869], [-122.256, 37.869], [-122.256, 37.875], [-122.262, 37.875], [-122.262, 37.869]]],
            }
        ],
        "point_presets": [
            {
                "id": "sather_gate",
                "label": "Sather Gate / Sproul",
                "short_label": "Sather Gate",
                "description": "Historical southern campus entrance",
                "lat": 37.87024,
                "lon": -122.259509,
            }
        ],
    }
    ways = [
        {"w": "w1", "hw": "footway", "wkt": "LINESTRING(-122.2600 37.8700, -122.2600 37.8710)"},
        {"w": "w2", "hw": "footway", "wkt": "LINESTRING(-122.2600 37.8710, -122.2590 37.8710)"},
    ]

    with patch("chewing_distance.fetch.osm.fetch_site_ways", return_value=ways), \
         patch("chewing_distance.fetch.osm.fetch_site_osm_pois", return_value=[]):
        osm_res = fetch_osm_for_site(
            {"id": "uc_berkeley", "lat": 37.87024, "lon": -122.259509, "collection": "universities"},
            v2_bundle=ucb_v2,
        )

    assert osm_res["border_origins"][0]["id"] == "ucb_central_campus"
    assert osm_res["border_origins"][0]["label"] == "Central Academic Campus Border"
    assert osm_res["border_origins"][0]["osm_id"] == "relation/2814221 (Central Campus)"
    assert osm_res["point_presets"][0]["id"] == "sather_gate"
    assert osm_res["point_presets"][0]["label"] == "Sather Gate / Sproul"
    assert osm_res["point_presets"][0]["short_label"] == "Sather Gate"

    # 2. Liberal Arts College fixture (williams)
    williams_poly = box(-73.205, 42.710, -73.201, 42.714)
    with patch("chewing_distance.fetch.osm.qlever_json", return_value=[]):
        lac_presets = fetch_lac_presets(
            {"id": "williams", "name": "Williams College", "short_name": "Williams", "lat": 42.71285, "lon": -73.20305},
            merged_poly=williams_poly,
        )

    assert lac_presets[0]["id"] == "williams_center"
    assert lac_presets[0]["label"] == "Williams Main Quad / Center"
    assert lac_presets[0]["short_label"] == "Campus Center"
    assert lac_presets[0]["description"] == "Central academic quad at Williams College"

