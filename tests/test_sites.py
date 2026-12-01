"""Generic sites: the registry's kinds, private interior paths, and explicit site specs."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from shapely.geometry import Point, box

from chewing_distance.fetch import osm
from chewing_distance.graph import build_compressed_walk_network
from chewing_distance.sites import (
    KIND_HIGH_SCHOOL,
    KIND_LIBERAL_ARTS,
    KIND_SITE,
    KIND_UNIVERSITY,
    load_site_registry,
    site_kind,
)

MANIFESTS = Path(__file__).resolve().parent.parent / "pipeline" / "manifests"


needs_manifests = pytest.mark.skipif(
    not (MANIFESTS / "collections.json").is_file(), reason="private source data not present (chewing-distance data pull)"
)


@needs_manifests
def test_registry_kinds_follow_collections() -> None:
    reg = load_site_registry(MANIFESTS)
    assert reg["uc_berkeley"][0] == KIND_UNIVERSITY
    assert reg["williams"][0] == KIND_LIBERAL_ARTS
    assert reg["burlingame_hs"][0] == KIND_HIGH_SCHOOL
    # mills_hs lives in the universities manifest with curated v2 geometry: it stays a university build.
    assert reg["mills_hs"][0] == KIND_UNIVERSITY
    assert reg["googleplex"][0] == KIND_SITE


def test_site_kind_resolution_order() -> None:
    kinds = {"hs_bay_area": KIND_HIGH_SCHOOL}
    assert site_kind({"id": "a"}, default_kind=KIND_UNIVERSITY, kinds_by_collection=kinds) == KIND_UNIVERSITY
    assert (
        site_kind({"id": "a", "collection": "hs_bay_area"}, default_kind=KIND_UNIVERSITY, kinds_by_collection=kinds)
        == KIND_HIGH_SCHOOL
    )
    assert (
        site_kind(
            {"id": "a", "collection": "hs_bay_area", "footprint": ["way/1"]},
            default_kind=KIND_UNIVERSITY,
            kinds_by_collection=kinds,
        )
        == KIND_SITE
    )
    with pytest.raises(ValueError):
        site_kind({"id": "a", "kind": "castle"}, default_kind=KIND_UNIVERSITY, kinds_by_collection=kinds)


@needs_manifests
def test_every_collection_has_a_kind_and_its_manifests_exist() -> None:
    cols = json.loads((MANIFESTS / "collections.json").read_text(encoding="utf-8"))["collections"]
    for c in cols:
        assert c.get("kind"), c["id"]
        for name in c.get("manifest_files") or []:
            assert (MANIFESTS / name).is_file(), name


def _line(*pts: tuple[float, float]) -> str:
    return "LINESTRING(" + ", ".join(f"{lon} {lat}" for lat, lon in pts) + ")"


def test_private_paths_walkable_only_inside_private_area() -> None:
    lat0, lon0 = 37.0, -122.0
    public = {"hw": "footway", "wkt": _line((lat0, lon0), (lat0, lon0 + 0.002))}
    # A private path continuing east, half of it inside the site.
    private = {
        "hw": "footway",
        "access": "private",
        "wkt": _line((lat0, lon0 + 0.002), (lat0, lon0 + 0.003), (lat0, lon0 + 0.004)),
    }
    area = box(lon0 + 0.0015, lat0 - 0.001, lon0 + 0.0031, lat0 + 0.001)

    without = build_compressed_walk_network([public, private], lat0, lon0, radius_m=2000)
    with_area = build_compressed_walk_network([public, private], lat0, lon0, radius_m=2000, private_area=area)

    def max_lon(net) -> float:
        return max(lon for _, lon in net.nodes)

    assert max_lon(without) == pytest.approx(lon0 + 0.002)
    assert max_lon(with_area) == pytest.approx(lon0 + 0.003)  # the segment outside the area stays excluded


def test_resolve_site_spec_orders_main_point_first_and_sizes_radius(monkeypatch) -> None:
    lat0, lon0 = 37.42, -122.08
    big = box(lon0 - 0.02, lat0 - 0.005, lon0 + 0.02, lat0 + 0.005)  # ~1.8 km half-width
    geoms = {"relation/1": big, "node/2": Point(lon0 + 0.001, lat0)}
    monkeypatch.setattr(osm, "resolve_osm_geometries", lambda refs, endpoint=None: {r: geoms[r] for r in refs})
    monkeypatch.setattr(osm, "derive_scope_rels", lambda refs, endpoint=None: ["396501"])

    spec = osm.resolve_site_spec(
        {
            "id": "x",
            "short_name": "X",
            "lat": lat0,
            "lon": lon0,
            "footprint": ["relation/1"],
            "points": [
                {"label": "Gate", "lat": lat0, "lon": lon0 - 0.001},
                {"label": "HQ", "osm": "node/2", "main": True},
            ],
        }
    )
    assert [p["short_label"] for p in spec["presets"]] == ["HQ", "Gate"]
    assert spec["presets"][0]["lat"] == pytest.approx(lat0)
    assert spec["scope_rels"] == ["396501"]
    assert spec["extent_m"] > 1700
    assert spec["walk_radius_m"] > 3200 + 800
    assert spec["private_area"].contains(Point(lon0, lat0))


def test_resolve_site_spec_rejects_bad_refs() -> None:
    with pytest.raises(ValueError):
        osm.parse_osm_ref("way:123")
    assert osm.parse_osm_ref({"osm": " way/123 "}) == "way/123"
