"""Read-only QA integrity tests across all live exported campus bundles in `web/public/data/`."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from chewing_distance.cli import main as cli_main
from chewing_distance.validate import (
    LEGACY_MISNAMED_SLUGS,
    URBAN_BLOCK_ALLOWLIST,
    validate_data_dir,
    validate_index,
    validate_site_bundle,
)

LIVE_DATA_DIR = Path(__file__).resolve().parent.parent / "web" / "public" / "data"


needs_local_data = pytest.mark.skipif(
    not (LIVE_DATA_DIR / "index.json").is_file(), reason="no local v2 dataset in web/public/data"
)


@needs_local_data
def test_all_live_campus_bundles_pass_every_qa_invariant() -> None:
    """
    Strictly read-only check verifying that `web/public/data/index.json` (all 212 campuses)
    and all tracked git fixture bundles (`uc_berkeley`, `uop`, `mills_hs`) satisfy every
    schema, topological, monotonic-curve, `strict <= broad`, non-empty border-seed,
    mojibake-free, canonical-slug, and snap-distance invariant.
    """
    assert LIVE_DATA_DIR.exists(), f"Expected live data directory at {LIVE_DATA_DIR}"
    sites_dir = LIVE_DATA_DIR / "sites"

    report = validate_data_dir(LIVE_DATA_DIR, max_preset_snap_m=350.0, allow_subset=True)
    assert report.ok is True, "Live data validation failed:\n" + "\n".join(report.errors[:25])
    assert report.sites_checked >= 3
    assert report.total_pois >= 900
    assert report.total_nodes >= 4000
    assert report.total_edges >= 4000

    idx = json.loads((LIVE_DATA_DIR / "index.json").read_text(encoding="utf-8"))
    assert idx["count"] == len(idx["sites"]) == 212
    by_id = {r["id"]: r for r in idx["sites"]}
    for renamed in ("drake", "belmont", "butler", "wvu"):
        assert renamed in by_id
    for legacy in LEGACY_MISNAMED_SLUGS:
        assert legacy not in by_id

    ucsf = by_id["ucsf"]
    assert ucsf["ug_enrollment"] is None
    assert ucsf["border_10m_per_1k"] is None
    assert ucsf["point_10m_per_1k"] is None

    for sid, row in by_id.items():
        assert row["border_10m_broad"] >= row["point_10m_broad"], f"Inverted border < point on {sid}"
        assert 0 <= row["unique_brands_10m"] <= row["border_10m_broad"]
        assert 0 <= row["valid_until_min"] <= 25
        assert len(row["hash"]) == 8

    # When in slim 3-fixture git mode, strict full-release validation (allow_subset=False)
    # must detect the absent non-fixture bundles so incomplete directories are never published.
    if report.sites_checked < len(idx["sites"]):
        strict_report = validate_data_dir(LIVE_DATA_DIR, max_preset_snap_m=350.0, allow_subset=False)
        assert strict_report.ok is False
        assert any("missing site bundle file" in err for err in strict_report.errors)


@needs_local_data
def test_cli_validate_and_stats_read_only(capsys) -> None:
    rc_val = cli_main(["validate", "--data-dir", str(LIVE_DATA_DIR), "--allow-missing-non-fixture", "--json"])
    assert rc_val == 0
    out_val = capsys.readouterr().out
    assert '"ok": true' in out_val

    rc_stats = cli_main(["stats", "--data-dir", str(LIVE_DATA_DIR), "--top", "5"])
    assert rc_stats == 0
    out_stats = capsys.readouterr().out
    assert "NYU" in out_stats


def test_validator_catches_monotonicity_strict_vs_broad_and_seed_violations() -> None:
    bad_index = {
        "schema_version": "2.1",
        "count": 1,
        "walk_speed_mps": 1.35,
        "sites": [
            {
                "id": "broken_u",
                "name": "Broken U",
                "short_name": "Broken",
                "city": "Nowhere",
                "state": "CA",
                "lat": 37.0,
                "lon": -122.0,
                "group": "Test",
                "primary_border_label": "Border",
                "primary_point_label": "Center",
                "border_5m_broad": 5,
                "border_10m_broad": 4,  # Drops from 5 -> non-monotonic!
                "border_10m_strict": 9,  # strict > broad!
                "border_15m_broad": 10,
                "point_5m_broad": 2,
                "point_10m_broad": 4,
                "point_10m_strict": 2,
                "point_15m_broad": 6,
                "border_crow810_broad": 6,
                "point_crow810_broad": 5,
                "border_barrier_lost": 2,
                "point_barrier_lost": 1,
                "indie_pct_10m": 80.0,
                "total_pool_pois": 20,
                "ug_enrollment": 1000,
                "control": "Public",
                "border_10m_per_1k": 4.0,
                "point_10m_per_1k": 4.0,
                "curve_border_broad_0_25": [0] * 5 + [5] * 5 + [4] * 5 + [10] * 11,
                "curve_point_broad_0_25": [0] * 5 + [2] * 5 + [4] * 5 + [6] * 11,
                "curve_border_strict_0_25": [0] * 10 + [9] * 16,
                "curve_point_strict_0_25": [0] * 10 + [2] * 16,
            }
        ],
    }
    idx_errs = validate_index(bad_index)
    assert any("non-monotonic" in e for e in idx_errs)
    assert any("strict > broad" in e for e in idx_errs)

    bad_site = {
        "id": "broken_u",
        "nodes": [[37.0, -122.0], [37.001, -122.0]],
        "edges": [[0, 1, 111.0, 82.2, []]],
        "point_presets": [
            {
                "id": "p1",
                "lat": 37.0,
                "lon": -122.0,
                "snap": {"edge_idx": 0, "frac_from_u": 0.5, "snap_dist_m": 999.0, "seeds": [[0, 1.0, 1.0]]},
            }
        ],
        "border_origins": [
            {
                "id": "b1",
                "rings": [[[37.0, -122.0], [37.0, -121.99], [37.01, -121.99], [37.0, -122.0]]],
                "seeds": [],  # Empty border seeds!
            }
        ],
        "pois": [],
    }
    site_errs = validate_site_bundle(bad_site, max_preset_snap_m=350.0)
    assert any("exceeds max_preset_snap_m" in e for e in site_errs)
    assert any("empty seeds" in e for e in site_errs)


def test_validator_catches_mojibake_legacy_slugs_urban_block_and_inverted_border() -> None:
    assert URBAN_BLOCK_ALLOWLIST == frozenset({"pace", "suffolk", "new_school"})

    # 1. Legacy slug + mojibake in index.json + non-null ucsf enrollment
    bad_idx = {
        "schema_version": "2.1",
        "count": 2,
        "walk_speed_mps": 1.35,
        "sites": [
            {
                "id": "valparaiso",
                "name": "CafÃ© University",
                "short_name": "Valpo",
                "city": "Des Moines",
                "state": "IA",
                "lat": 41.6,
                "lon": -93.65,
                "group": "Top 200",
                "primary_border_label": "Border",
                "primary_point_label": "Center",
                "border_5m_broad": 2,
                "border_10m_broad": 4,
                "border_10m_strict": 2,
                "border_15m_broad": 6,
                "point_5m_broad": 1,
                "point_10m_broad": 2,
                "point_10m_strict": 1,
                "point_15m_broad": 4,
                "border_crow810_broad": 4,
                "point_crow810_broad": 2,
                "border_barrier_lost": 0,
                "point_barrier_lost": 0,
                "indie_pct_10m": 50.0,
                "unique_brands_10m": 3,
                "valid_until_min": 20,
                "total_pool_pois": 6,
                "ug_enrollment": 2875,
                "control": "Private",
                "border_10m_per_1k": 1.4,
                "point_10m_per_1k": 0.7,
                "hash": "0123abcd",
                "curve_border_broad_0_25": [0] * 5 + [2] * 5 + [4] * 5 + [6] * 11,
                "curve_point_broad_0_25": [0] * 5 + [1] * 5 + [2] * 5 + [4] * 11,
                "curve_border_strict_0_25": [0] * 10 + [2] * 16,
                "curve_point_strict_0_25": [0] * 10 + [1] * 16,
            },
            {
                "id": "ucsf",
                "name": "UC San Francisco",
                "short_name": "UCSF",
                "city": "San Francisco",
                "state": "CA",
                "lat": 37.76,
                "lon": -122.45,
                "group": "UC",
                "primary_border_label": "Border",
                "primary_point_label": "Center",
                "border_5m_broad": 1,
                "border_10m_broad": 2,
                "border_10m_strict": 1,
                "border_15m_broad": 3,
                "point_5m_broad": 1,
                "point_10m_broad": 1,
                "point_10m_strict": 1,
                "point_15m_broad": 2,
                "border_crow810_broad": 2,
                "point_crow810_broad": 1,
                "border_barrier_lost": 0,
                "point_barrier_lost": 0,
                "indie_pct_10m": 50.0,
                "unique_brands_10m": 2,
                "valid_until_min": 25,
                "total_pool_pois": 3,
                "ug_enrollment": 3200,  # Forbidden for graduate-only UCSF!
                "control": "Public",
                "border_10m_per_1k": 0.6,
                "point_10m_per_1k": 0.3,
                "hash": "deadbeef",
                "curve_border_broad_0_25": [0] * 5 + [1] * 5 + [2] * 5 + [3] * 11,
                "curve_point_broad_0_25": [0] * 5 + [1] * 10 + [2] * 11,
                "curve_border_strict_0_25": [0] * 10 + [1] * 16,
                "curve_point_strict_0_25": [0] * 10 + [1] * 16,
            },
        ],
    }
    idx_errs = validate_index(bad_idx)
    assert any("legacy misnamed campus slug" in e for e in idx_errs)
    assert any("mojibake" in e for e in idx_errs)
    assert any("graduate-only institution must have ug_enrollment=None" in e for e in idx_errs)

    # 2. Disallowed urban_core_block + mojibake POI + inverted border < point when p0 inside border
    bad_bundle = {
        "id": "msu",
        "nodes": [[42.7315, -84.4815], [42.7315, -84.4780]],
        "edges": [[0, 1, 286.0, 211.8, []]],
        "point_presets": [
            {
                "id": "msu_center",
                "lat": 42.7315,
                "lon": -84.4815,
                "snap": {"edge_idx": 0, "frac_from_u": 0.0, "snap_dist_m": 0.0, "seeds": [[0, 0.0, 0.0]]},
            }
        ],
        "border_origins": [
            {
                "id": "msu_campus",
                "osm_id": "urban_core_block",
                "rings": [
                    [
                        [42.7300, -84.4830],
                        [42.7300, -84.4800],
                        [42.7330, -84.4800],
                        [42.7330, -84.4830],
                        [42.7300, -84.4830],
                    ]
                ],
                "seeds": [[1, 900.0, 666.0]],  # Artificial penalty causing border_10m_broad < point_10m_broad!
                "interior_edges": [],
                "crossing_edges": [],
            }
        ],
        "pois": [
            {
                "id": "msu_0",
                "name": "Daveâ€™s Coffee",
                "lat": 42.7315,
                "lon": -84.4810,
                "cat": "broad",
                "tag": "cafe",
                "src": ["osm"],
                "e": 0,
                "f": 0.1,
                "sd": 5.0,
            }
        ],
    }
    b_errs = validate_site_bundle(
        bad_bundle,
        index_row={"id": "msu", "total_pool_pois": 1, "border_10m_broad": 0, "point_10m_broad": 1},
    )
    assert any("urban_core_block" in e for e in b_errs)
    assert any("mojibake" in e for e in b_errs)
    assert any("border_10m_broad (0) < point_10m_broad (1)" in e for e in b_errs)

