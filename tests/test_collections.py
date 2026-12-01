"""Automated QA tests for multi-collection manifests, athletic conferences, LAC-50, and Bay Area HS."""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import pytest

pytest.importorskip("build_collections", reason="private source data not present (chewing-distance data pull)")

from build_collections import (  # noqa: E402
    LEGACY_SLUG_MAP,
    generate_all_manifests,
    resolve_canonical_slug,
)
from chewing_distance.geo import haversine_m

REPO_ROOT = Path(__file__).resolve().parent.parent
MANIFEST_DIR = REPO_ROOT / "pipeline" / "manifests"

SLUG_RE = re.compile(r"^[a-z0-9_]+$")


def _load_json(filename: str):
    return json.loads((MANIFEST_DIR / filename).read_text(encoding="utf-8"))


def test_zero_duplicate_ids_across_all_manifests_and_slug_aliases() -> None:
    sites_all = _load_json("sites_manifest_all.json")
    lac50 = _load_json("sites_manifest_lac50.json")
    hs_bay = _load_json("sites_manifest_hs_bay_area.json")

    raw_all_ids = [row["id"] for row in sites_all]
    canon_all_ids = [resolve_canonical_slug(i) for i in raw_all_ids]
    lac_ids = [row["id"] for row in lac50]
    hs_ids = [row["id"] for row in hs_bay]

    assert len(raw_all_ids) == len(set(raw_all_ids)) == 212
    assert len(canon_all_ids) == len(set(canon_all_ids)) == 212
    assert len(lac_ids) == len(set(lac_ids))
    assert 50 <= len(lac_ids) <= 52
    assert len(hs_ids) == len(set(hs_ids))
    assert 60 <= len(hs_ids) <= 70

    # Disjoint against both legacy slugs AND post-PR-#4 canonical slugs
    reserved_uni_and_mills = set(raw_all_ids) | set(canon_all_ids) | set(LEGACY_SLUG_MAP.keys()) | set(LEGACY_SLUG_MAP.values())
    assert reserved_uni_and_mills.isdisjoint(lac_ids)
    assert reserved_uni_and_mills.isdisjoint(hs_ids)
    assert set(lac_ids).isdisjoint(hs_ids)

    for sid in [*canon_all_ids, *lac_ids, *hs_ids]:
        assert SLUG_RE.match(sid), f"Invalid non-snake_case slug: {sid}"


def test_lac50_schema_us_bounds_enrollment_and_county_rels() -> None:
    lac50 = _load_json("sites_manifest_lac50.json")
    collections = _load_json("collections.json")
    lac_col = next(c for c in collections["collections"] if c["id"] == "liberal_arts")
    lac_col_ids = set(lac_col["site_ids"])

    assert len(lac_col_ids) == len(lac50)

    for row in lac50:
        sid = row["id"]
        assert sid in lac_col_ids
        assert 24.0 <= row["lat"] <= 49.5, f"LAC {sid} lat out of US bounds: {row['lat']}"
        assert -125.0 <= row["lon"] <= -66.5, f"LAC {sid} lon out of US bounds: {row['lon']}"
        assert isinstance(row["enrollment"], int) and row["enrollment"] > 0
        assert row["ug_enrollment"] == row["enrollment"]
        assert row["control"] in {"Private", "Public"}
        assert row["collection"] == "liberal_arts"
        assert row["rank_system"] == "usnews_lac"
        assert isinstance(row["rank"], int) and row["rank"] >= 1
        assert row["county_rels"], f"Empty county_rels for LAC {sid}"
        assert all(isinstance(r, str) and r.isdigit() for r in row["county_rels"])
        assert len(row["county_rels"]) == len(row["county_names"])

    # Specifically verify Virginia independent cities (Lexington & Richmond)
    by_id = {r["id"]: r for r in lac50}
    assert "206868" in by_id["washington_and_lee"]["county_rels"]
    assert "3864712" in by_id["richmond"]["county_rels"]


def test_bay_area_hs_schema_bbox_lunch_bell_and_county_rels() -> None:
    hs_bay = _load_json("sites_manifest_hs_bay_area.json")
    collections = _load_json("collections.json")
    hs_col = next(c for c in collections["collections"] if c["id"] == "hs_bay_area")
    hs_col_ids = set(hs_col["site_ids"])

    # `mills_hs` (from `sites_manifest_all.json`) + all `sites_manifest_hs_bay_area.json` entries
    assert "mills_hs" in hs_col_ids
    assert len(hs_col_ids) == len(hs_bay) + 1

    valid_subregions = {"Peninsula", "San Francisco", "South Bay", "East Bay", "North Bay"}
    seen_subregions: set[str] = set()

    for row in hs_bay:
        sid = row["id"]
        assert sid in hs_col_ids
        assert row["state"] == "CA"
        assert 37.15 <= row["lat"] <= 38.15, f"HS {sid} lat outside Bay Area bbox: {row['lat']}"
        assert -122.60 <= row["lon"] <= -121.65, f"HS {sid} lon outside Bay Area bbox: {row['lon']}"
        assert isinstance(row["enrollment"], int) and row["enrollment"] > 0
        assert row["ug_enrollment"] == row["enrollment"]
        assert row["control"] == "High School"
        assert row["collection"] == "hs_bay_area"
        assert row["default_lunch_bell"] is True
        assert row["region_sub"] in valid_subregions
        seen_subregions.add(row["region_sub"])
        assert isinstance(row["district"], str) and len(row["district"]) >= 2
        assert row["county_rels"], f"Empty county_rels for HS {sid}"
        assert all(isinstance(r, str) and r.isdigit() for r in row["county_rels"])
        assert len(row["county_rels"]) == len(row["county_names"])

    assert seen_subregions == valid_subregions


def test_minimum_50m_pairwise_coordinate_separation() -> None:
    sites_all = _load_json("sites_manifest_all.json")
    lac50 = _load_json("sites_manifest_lac50.json")
    hs_bay = _load_json("sites_manifest_hs_bay_area.json")

    for label, dataset in [
        ("lac50", lac50),
        ("hs_bay_area", hs_bay),
        ("combined_all_330", [*sites_all, *lac50, *hs_bay]),
    ]:
        for i in range(len(dataset)):
            a = dataset[i]
            for j in range(i + 1, len(dataset)):
                b = dataset[j]
                dist_m = haversine_m(a["lat"], a["lon"], b["lat"], b["lon"])
                assert dist_m >= 50.0, (
                    f"Duplicate/overlapping pin (<50m) in {label}: "
                    f"{a['id']} vs {b['id']} ({dist_m:.1f} m)"
                )


def test_conference_tags_accuracy_and_pr4_forward_compatibility() -> None:
    sites_all = _load_json("sites_manifest_all.json")
    conf_tags = _load_json("conference_tags.json")

    assert len(conf_tags) == 212
    for row in sites_all:
        cid = resolve_canonical_slug(row["id"])
        assert cid in conf_tags, f"Missing conference_tags entry for {row['id']} -> {cid}"

    # Verify canonical PR #4 slugs
    assert conf_tags["drake"]["conference"] == "Missouri Valley"
    assert conf_tags["belmont"]["conference"] == "Missouri Valley"
    assert conf_tags["butler"]["conference"] == "Big East"
    assert conf_tags["wvu"]["conference"] == "Big 12"
    for legacy_slug in LEGACY_SLUG_MAP:
        assert legacy_slug not in conf_tags

    # Verify exact Ivy League (8), Big Ten (18), UC System (10), SEC (16), ACC (18), Big 12 (16)
    def tagged_with(tag: str) -> set[str]:
        return {cid for cid, meta in conf_tags.items() if tag in meta["tags"]}

    ivy_expected = {"brown", "columbia", "cornell", "dartmouth", "harvard", "princeton", "upenn", "yale"}
    big_ten_expected = {
        "indiana", "iowa", "msu", "nebraska", "northwestern", "oregon",
        "osu", "penn_state", "purdue", "rutgers", "ucla", "uiuc",
        "umd", "umich", "umn", "usc", "uw_madison", "uw_seattle",
    }
    uc_expected = {
        "uc_berkeley", "ucla", "ucsd", "uc_davis", "uci",
        "ucsb", "uc_merced", "ucsc", "ucr", "ucsf",
    }

    assert tagged_with("Ivy League") == ivy_expected
    assert len(tagged_with("Ivy League")) == 8

    assert tagged_with("Big Ten") == big_ten_expected
    assert len(tagged_with("Big Ten")) == 18

    assert tagged_with("UC System") == uc_expected
    assert len(tagged_with("UC System")) == 10

    assert len(tagged_with("SEC")) == 16
    assert len(tagged_with("ACC")) == 18
    assert len(tagged_with("Big 12")) == 16
    assert len(tagged_with("UAA")) == 8
    assert len(tagged_with("CSU System")) == 5
    assert len(tagged_with("SUNY")) == 5
    assert len(tagged_with("AAU")) == 69


def test_collections_registry_slices_and_reproducible_builder(tmp_path: Path) -> None:
    collections = _load_json("collections.json")
    assert collections["schema_version"] == "1.0"
    assert collections["legacy_slug_map"] == LEGACY_SLUG_MAP

    by_id = {c["id"]: c for c in collections["collections"]}
    assert {"universities", "liberal_arts", "hs_bay_area"} <= set(by_id.keys())

    # Check collection metric & denominator contracts
    assert by_id["universities"]["default_metric"] == "border_10m_broad"
    assert by_id["universities"]["denominator"] == "per_1k_ug"
    assert by_id["liberal_arts"]["default_metric"] == "border_10m_broad"
    assert by_id["liberal_arts"]["denominator"] == "per_1k_ug"
    assert by_id["hs_bay_area"]["default_metric"] == "lunch_bell_broad"
    assert by_id["hs_bay_area"]["denominator"] == "none"
    assert by_id["hs_bay_area"]["default_break_mins"] == 40
    assert by_id["hs_bay_area"]["default_dwell_mins"] == 15

    # Check required slices on each collection
    uni_slice_labels = {s["label"] for s in by_id["universities"]["slices"]}
    assert {"Big Ten", "SEC", "Ivy League", "ACC", "Big 12", "UC System", "Public", "Private"} <= uni_slice_labels

    lac_slice_labels = {s["label"] for s in by_id["liberal_arts"]["slices"]}
    assert {"NESCAC", "Claremont 5Cs", "Midwest", "Northeast", "West"} <= lac_slice_labels

    hs_slice_labels = {s["label"] for s in by_id["hs_bay_area"]["slices"]}
    assert {"San Francisco", "Peninsula", "South Bay", "East Bay", "North Bay", "SMUHSD", "PAUSD", "SFUSD", "FUHSD", "BUSD"} <= hs_slice_labels

    for col in collections["collections"]:
        col_set = set(col["site_ids"])
        assert col["count"] == len(col["site_ids"]) == len(col_set)
        for sl in col["slices"]:
            assert sl["count"] == len(sl["site_ids"]) > 0
            assert set(sl["site_ids"]) <= col_set

    # Verify builder determinism both BEFORE and AFTER PR #4 renames `sites_manifest_all.json`
    shutil.copy2(MANIFEST_DIR / "sites_manifest_all.json", tmp_path / "sites_manifest_all.json")
    # Collections the builder doesn't own (e.g. explicit-site collections) must survive a rebuild.
    shutil.copy2(MANIFEST_DIR / "collections.json", tmp_path / "collections.json")
    generate_all_manifests(manifest_dir=tmp_path, verify_qlever=False)

    for fname in [
        "collections.json",
        "conference_tags.json",
        "sites_manifest_lac50.json",
        "sites_manifest_hs_bay_area.json",
    ]:
        committed_bytes = (MANIFEST_DIR / fname).read_bytes()
        generated_bytes = (tmp_path / fname).read_bytes()
        assert b"\r\n" not in committed_bytes, f"CRLF detected in {fname}"
        assert committed_bytes == generated_bytes, f"Builder output drifted from committed {fname}"

    # Simulate post-PR-#4 `sites_manifest_all.json` with canonical slugs and re-run builder
    post_pr4_sites = json.loads((tmp_path / "sites_manifest_all.json").read_text(encoding="utf-8"))
    for row in post_pr4_sites:
        row["id"] = resolve_canonical_slug(row["id"])
    (tmp_path / "sites_manifest_all.json").write_text(json.dumps(post_pr4_sites, indent=2), encoding="utf-8")

    post_dir = tmp_path / "post_pr4"
    post_dir.mkdir()
    shutil.copy2(tmp_path / "sites_manifest_all.json", post_dir / "sites_manifest_all.json")
    shutil.copy2(MANIFEST_DIR / "collections.json", post_dir / "collections.json")
    generate_all_manifests(manifest_dir=post_dir, verify_qlever=False)

    assert (post_dir / "collections.json").read_bytes() == (MANIFEST_DIR / "collections.json").read_bytes()
    assert (post_dir / "conference_tags.json").read_bytes() == (MANIFEST_DIR / "conference_tags.json").read_bytes()
