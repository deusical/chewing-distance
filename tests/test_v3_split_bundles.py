"""Comprehensive unit tests for v3.0 split bundles, `metrics_groups.json`, CLI `build-v3`, and subset validation."""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
from typing import Any

from chewing_distance.cli import main as cli_main
from chewing_distance.constants import TAXONOMY_DOMAINS
from chewing_distance.merge_all import build_v3_split_release, compute_site_index_row
from chewing_distance.taxonomy import load_taxonomy_manifest
from chewing_distance.validate import validate_data_dir, validate_index

EXPECTED_GRAPH_KEYS = (
    "id",
    "name",
    "short_name",
    "subtitle",
    "city",
    "state",
    "collection",
    "group",
    "usnews_rank",
    "ug_enrollment",
    "control",
    "center",
    "default_zoom",
    "radius_m",
    "stats",
    "point_presets",
    "border_origins",
    "context_polygons",
    "context_lines",
    "nodes",
    "edges",
)

EXPECTED_17_GROUPS = [
    "food.meals",
    "food.coffee",
    "food.boba",
    "food.sweet",
    "grocery.supermarket",
    "grocery.specialty",
    "grocery.convenience",
    "health.pharmacy",
    "health.care",
    "transit.rail",
    "transit.bus",
    "transit.micromobility",
    "third_places.study_culture",
    "third_places.outdoors",
    "third_places.entertainment",
    "fitness.gym",
    "essentials.daily",
]


def _make_campus_graph_bundle(
    site_id: str,
    *,
    name: str,
    short_name: str,
    city: str = "Berkeley",
    state: str = "CA",
    lat: float = 37.8720,
    lon: float = -122.2590,
    ug_enrollment: int | None = 33078,
    control: str = "Public",
    pois: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """
    Build a deterministic 4-node linear walk graph:
      - Node 0 `(lat, lon)`: center point preset `p0` (inside `b0` campus polygon)
      - Edge 0 `(0 -> 1)`: 263.5 m, 195.2 s (3.25 min), interior to `b0` (`bt_border[0]=0, bt_border[1]=0`)
      - Edge 1 `(1 -> 2)`: 351.0 m, 260.0 s (4.33 min) -> at Node 2: border=4.33m, point=7.59m
      - Edge 2 `(2 -> 3)`: 615.0 m, 455.6 s (7.59 min) -> at f=0.5: border=8.13m (<=10), point=11.38m (>10)
    """
    nodes = [
        [round(lat, 5), round(lon, 5)],
        [round(lat, 5), round(lon + 0.0030, 5)],
        [round(lat, 5), round(lon + 0.0070, 5)],
        [round(lat, 5), round(lon + 0.0140, 5)],
    ]
    edges = [
        [0, 1, 263.5, 195.2, []],
        [1, 2, 351.0, 260.0, []],
        [2, 3, 615.0, 455.6, []],
    ]
    ring = [
        [round(lat - 0.0015, 5), round(lon - 0.0015, 5)],
        [round(lat - 0.0015, 5), round(lon + 0.0032, 5)],
        [round(lat + 0.0015, 5), round(lon + 0.0032, 5)],
        [round(lat + 0.0015, 5), round(lon - 0.0015, 5)],
        [round(lat - 0.0015, 5), round(lon - 0.0015, 5)],
    ]
    return {
        "id": site_id,
        "name": name,
        "short_name": short_name,
        "subtitle": f"{city}, {state}",
        "city": city,
        "state": state,
        "group": "Test Group",
        "usnews_rank": 15 if ug_enrollment else None,
        "ug_enrollment": ug_enrollment,
        "control": control,
        "center": [round(lat, 5), round(lon, 5)],
        "default_zoom": 15,
        "radius_m": 3200.0,
        "stats": {"raw_nodes": 4, "compressed_nodes": 4, "compressed_edges": 3},
        "point_presets": [
            {
                "id": f"{site_id}_center",
                "label": "Campus Center",
                "lat": round(lat, 5),
                "lon": round(lon, 5),
                "snap": {
                    "edge_idx": 0,
                    "frac_from_u": 0.0,
                    "snap_lat": round(lat, 5),
                    "snap_lon": round(lon, 5),
                    "snap_dist_m": 0.0,
                    "seeds": [[0, 0.0, 0.0], [1, 263.5, 195.2]],
                },
            }
        ],
        "border_origins": [
            {
                "id": f"{site_id}_core",
                "label": "Academic Core",
                "short_label": "Core",
                "description": "Campus perimeter",
                "osm_id": "way/12345",
                "mode": "open_perimeter",
                "snap_buffer_m": 25.0,
                "rings": [ring],
                "seeds": [[0, 0.0, 0.0], [1, 0.0, 0.0]],
                "interior_edges": [0],
                "crossing_edges": [],
                "gates": [],
            }
        ],
        "context_polygons": [],
        "context_lines": [],
        "nodes": nodes,
        "edges": edges,
        "pois": list(pois or []),
    }


def _sample_berkeley_domain_pois() -> dict[str, list[dict[str, Any]]]:
    lat = 37.8720
    lon = -122.2590
    return {
        "food": [
            # Ramen (`113` -> strict, `food.meals`), near Node 1 -> border <= 1m, point ~ 3.3m (both <= 10m)
            {
                "id": "cal_f1",
                "name": "Marugame Udon",
                "lat": lat,
                "lon": round(lon + 0.0031, 5),
                "t": 113,
                "src": ["alltheplaces", "osm"],
                "e": 1,
                "f": 0.05,
                "sd": 6.0,
                "ch": 1,
            },
            # Coffee (`140` -> broad, `food.coffee`), near Node 2 -> border ~ 4.4m, point ~ 7.7m (both <= 10m)
            {
                "id": "cal_f2",
                "name": "Blue Bottle Coffee",
                "lat": lat,
                "lon": round(lon + 0.0068, 5),
                "t": 141,
                "src": ["osm", "overture"],
                "e": 1,
                "f": 0.95,
                "sd": 5.0,
                "ch": 1,
            },
            # Boba (`150` -> broad, `food.boba`), at f=0.5 on edge 2 -> border ~ 8.2m (<=10), point ~ 11.5m (>10)
            {
                "id": "cal_f3",
                "name": "Yi Fang Taiwan Fruit Tea",
                "lat": lat,
                "lon": round(lon + 0.0105, 5),
                "t": 150,
                "src": ["foursquare", "overture"],
                "e": 2,
                "f": 0.5,
                "sd": 5.0,
                "ch": 1,
            },
        ],
        "grocery": [
            # Supermarket (`201` -> `grocery.supermarket`), both <= 10m
            {
                "id": "cal_g1",
                "name": "Trader Joe's",
                "lat": lat,
                "lon": round(lon + 0.0040, 5),
                "t": 201,
                "src": ["alltheplaces", "osm"],
                "e": 1,
                "f": 0.25,
                "sd": 8.0,
                "ch": 1,
            },
            # Convenience (`220` -> `grocery.convenience`), border <= 10m, point > 10m
            {
                "id": "cal_g2",
                "name": "7-Eleven",
                "lat": lat,
                "lon": round(lon + 0.0105, 5),
                "t": 220,
                "src": ["alltheplaces", "osm"],
                "e": 2,
                "f": 0.5,
                "sd": 6.0,
                "ch": 1,
            },
        ],
        "health": [
            # Pharmacy (`301`) with secondary convenience (`t2=220`), both <= 10m!
            {
                "id": "cal_h1",
                "name": "CVS Pharmacy",
                "lat": lat,
                "lon": round(lon + 0.0035, 5),
                "t": 301,
                "t2": 220,
                "src": ["alltheplaces", "osm"],
                "e": 1,
                "f": 0.10,
                "sd": 5.0,
                "ch": 1,
            },
        ],
        "transit": [
            # Subway/Metro (`401` -> `transit.rail`), both <= 10m
            {
                "id": "cal_t1",
                "name": "Downtown Berkeley BART",
                "lat": lat,
                "lon": round(lon + 0.0032, 5),
                "t": 401,
                "src": ["osm"],
                "e": 1,
                "f": 0.05,
                "sd": 4.0,
            },
            # Bus stop (`411` -> `transit.bus`), border <= 10m, point > 10m
            {
                "id": "cal_t2",
                "name": "Bancroft & Telegraph Bus Stop",
                "lat": lat,
                "lon": round(lon + 0.0105, 5),
                "t": 411,
                "src": ["osm"],
                "e": 2,
                "f": 0.5,
                "sd": 3.0,
            },
        ],
    }


def test_build_v3_split_release_multi_domain_and_secondary_t2_accounting(tmp_path: Path) -> None:
    out_dir = tmp_path / "data_out"
    cal_bundle = _make_campus_graph_bundle(
        "uc_berkeley",
        name="UC Berkeley",
        short_name="UC Berkeley",
    )
    # Include a graduate-only site (`ucsf`) and a Bay Area HS (`burlingame_hs`) with legacy food POIs
    ucsf_bundle = _make_campus_graph_bundle(
        "ucsf",
        name="UC San Francisco",
        short_name="UCSF",
        city="San Francisco",
        lat=37.7631,
        lon=-122.4580,
        ug_enrollment=None,
        pois=[
            {
                "id": "ucsf_0",
                "name": "Parnassus Taqueria",
                "lat": 37.7631,
                "lon": -122.4548,
                "cat": "strict",
                "tag": "amenity=restaurant",
                "cuisine": "mexican",
                "src": ["osm"],
                "e": 1,
                "f": 0.1,
                "sd": 5.0,
            }
        ],
    )
    bhs_bundle = _make_campus_graph_bundle(
        "burlingame_hs",
        name="Burlingame High School",
        short_name="Burlingame HS",
        city="Burlingame",
        lat=37.58292,
        lon=-122.34745,
        ug_enrollment=1490,
        control="High School",
        pois=[],
    )

    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps([{"id": "burlingame_hs", "collection": "hs_bay_area", "region_sub": "Peninsula", "district": "SMUHSD"}]),
        encoding="utf-8",
    )
    payload = build_v3_split_release(
        data_dir=out_dir,
        manifest_path=manifest,
        site_bundles={
            "uc_berkeley": cal_bundle,
            "ucsf": ucsf_bundle,
            "burlingame_hs": bhs_bundle,
        },
        domain_pois_by_site={"uc_berkeley": _sample_berkeley_domain_pois()},
    )

    assert payload["schema_version"] == "3.0"
    assert payload["count"] == 3

    # 1. Verify canonical LF copies of collections.json, taxonomy.json, metrics_groups.json, index.json
    for top_name in ("collections.json", "taxonomy.json", "metrics_groups.json", "metrics_types.json", "index.json"):
        raw = (out_dir / top_name).read_bytes()
        assert raw.endswith(b"\n")
        assert b"\r\n" not in raw

    tax = load_taxonomy_manifest(out_dir / "taxonomy.json")
    assert [g["path"] for d in tax["domains"] for g in d["groups"]] == EXPECTED_17_GROUPS

    # 2. Verify graph.json keys and absence of `pois`
    cal_graph_bytes = (out_dir / "sites" / "uc_berkeley" / "graph.json").read_bytes()
    assert b"\r\n" not in cal_graph_bytes
    cal_graph = json.loads(cal_graph_bytes.decode("utf-8"))
    assert "pois" not in cal_graph
    assert tuple(cal_graph.keys()) == EXPECTED_GRAPH_KEYS
    assert cal_graph["collection"] == "universities"

    ucsf_graph = json.loads((out_dir / "sites" / "ucsf" / "graph.json").read_text(encoding="utf-8"))
    assert ucsf_graph["ug_enrollment"] is None

    # 3. Verify domain POI files, hashes, and non-creation of empty non-food domains
    by_id = {r["id"]: r for r in payload["sites"]}
    cal_row = by_id["uc_berkeley"]
    assert cal_row["collection"] == "universities"
    assert cal_row["collections"] == ["universities"]
    assert cal_row["conference"] == "ACC"
    assert "ACC" in cal_row["tags"]
    assert cal_row["graph_hash"] == hashlib.md5(cal_graph_bytes).hexdigest()[:8]
    assert set(cal_row["poi_hashes"].keys()) == {"food", "grocery", "health", "transit"}
    assert not (out_dir / "sites" / "uc_berkeley" / "pois.fitness.json").exists()

    for dom in ("food", "grocery", "health", "transit"):
        p_bytes = (out_dir / "sites" / "uc_berkeley" / f"pois.{dom}.json").read_bytes()
        assert b"\r\n" not in p_bytes
        assert hashlib.md5(p_bytes).hexdigest()[:8] == cal_row["poi_hashes"][dom]
        p_obj = json.loads(p_bytes.decode("utf-8"))
        assert p_obj["site_id"] == "uc_berkeley"
        assert p_obj["domain"] == dom
        assert p_obj["count"] == len(p_obj["pois"]) > 0

    # Verify Bay Area HS metadata & legacy food POI taxonomy upgrade on UCSF
    bhs_row = by_id["burlingame_hs"]
    assert bhs_row["collection"] == "hs_bay_area"
    assert bhs_row["collections"] == ["hs_bay_area"]
    assert set(bhs_row["tags"]) >= {"Peninsula", "SMUHSD"}
    assert set(bhs_row["poi_hashes"].keys()) == {"food"}

    ucsf_food = json.loads((out_dir / "sites" / "ucsf" / "pois.food.json").read_text(encoding="utf-8"))
    assert ucsf_food["pois"][0]["t"] == 109  # Mexican restaurant upgraded cleanly!
    assert ucsf_food["pois"][0]["cat"] == "strict"
    assert by_id["ucsf"]["ug_enrollment"] is None
    assert by_id["ucsf"]["border_10m_per_1k"] is None

    # 4. Verify domain_10m vs metrics_groups.json (including secondary `t2=220` on CVS!)
    # Primary domain counts for UC Berkeley:
    # - food: 3 within border 10m (ramen, coffee, boba), 2 within point 10m (ramen, coffee)
    # - grocery: 2 within border 10m (TJ's, 7-Eleven), 1 within point 10m (TJ's)
    # - health: 1 within border 10m (CVS), 1 within point 10m (CVS)
    # - transit: 2 within border 10m (BART, Bus), 1 within point 10m (BART)
    assert cal_row["domain_10m"]["food"] == [3, 2]
    assert cal_row["domain_10m"]["grocery"] == [2, 1]
    assert cal_row["domain_10m"]["health"] == [1, 1]
    assert cal_row["domain_10m"]["transit"] == [2, 1]
    assert cal_row["domain_10m"]["fitness"] == [0, 0]

    mg = json.loads((out_dir / "metrics_groups.json").read_text(encoding="utf-8"))
    assert mg["schema_version"] == "3.1"
    assert mg["counting"] == "primary_type"
    cal_mg = mg["groups"]["uc_berkeley"]
    assert list(cal_mg.keys()) == EXPECTED_17_GROUPS
    assert cal_mg["food.meals"] == [1, 1, 1, 1]
    assert cal_mg["food.coffee"] == [1, 1, 1, 1]
    assert cal_mg["food.boba"] == [1, 0, 1, 1]
    assert cal_mg["food.sweet"] == [0, 0, 0, 0]
    assert cal_mg["grocery.supermarket"] == [1, 1, 1, 1]
    # Primary-type counting: CVS (`t=301`, `t2=220`) counts ONLY as a pharmacy. It no longer also
    # inflates `grocery.convenience`, which holds just the 7-Eleven (`t=220`, [1, 0, 1, 1]).
    assert cal_mg["health.pharmacy"] == [1, 1, 1, 1]
    assert cal_mg["grocery.convenience"] == [1, 0, 1, 1]
    assert cal_mg["transit.rail"] == [1, 1, 1, 1]
    assert cal_mg["transit.bus"] == [1, 0, 1, 1]

    # Per-type metrics: sparse, primary `t` only, sorted keys, canonical LF, same horizons.
    mt_bytes = (out_dir / "metrics_types.json").read_bytes()
    mt = json.loads(mt_bytes.decode("utf-8"))
    assert mt_bytes == json.dumps(mt, separators=(",", ":"), ensure_ascii=False).encode("utf-8") + b"\n"
    assert mt["schema_version"] == "3.1"
    assert mt["counting"] == "primary_type"
    assert list(mt["types"]) == list(mg["groups"])  # same site order as metrics_groups.json
    cal_mt = mt["types"]["uc_berkeley"]
    assert cal_mt == {
        "113": [1, 1, 1, 1],
        "141": [1, 1, 1, 1],
        "150": [1, 0, 1, 1],
        "201": [1, 1, 1, 1],
        "220": [1, 0, 1, 1],  # 7-Eleven only; CVS's secondary `t2=220` is not counted
        "301": [1, 1, 1, 1],
        "401": [1, 1, 1, 1],
        "411": [1, 0, 1, 1],
    }
    assert list(cal_mt) == sorted(cal_mt)
    assert all(any(c) for site_t in mt["types"].values() for c in site_t.values())  # sparse: no zero cells

    # 5. Full v3 validator passes with 0 errors
    report = validate_data_dir(out_dir)
    assert report.ok is True, f"Unexpected validation errors: {report.errors}"
    assert report.sites_checked == 3
    assert report.total_pois == 9


def test_validate_v3_catches_hash_corruption_bad_taxonomy_codes_and_missing_groups(tmp_path: Path) -> None:
    base_dir = tmp_path / "valid_v3"
    cal_bundle = _make_campus_graph_bundle(
        "uc_berkeley",
        name="UC Berkeley",
        short_name="UC Berkeley",
    )
    build_v3_split_release(
        data_dir=base_dir,
        site_bundles={"uc_berkeley": cal_bundle},
        domain_pois_by_site={"uc_berkeley": _sample_berkeley_domain_pois()},
    )
    assert validate_data_dir(base_dir).ok is True

    # 1. Corrupted `graph_hash` + `pois` key leaked into `graph.json`
    g_file = base_dir / "sites" / "uc_berkeley" / "graph.json"
    orig_graph_bytes = g_file.read_bytes()
    leaked = json.loads(orig_graph_bytes.decode("utf-8"))
    leaked["pois"] = []
    g_file.write_bytes(json.dumps(leaked, separators=(",", ":")).encode("utf-8"))
    rep_graph = validate_data_dir(base_dir)
    assert rep_graph.ok is False
    assert any("graph_hash" in e for e in rep_graph.errors)
    assert any("must not contain 'pois'" in e for e in rep_graph.errors)
    g_file.write_bytes(orig_graph_bytes)

    # 2. Invalid taxonomy code `t=999` and corrupted `poi_hashes["food"]`
    f_file = base_dir / "sites" / "uc_berkeley" / "pois.food.json"
    orig_food_bytes = f_file.read_bytes()
    bad_food = json.loads(orig_food_bytes.decode("utf-8"))
    bad_food["pois"][0]["t"] = 999
    f_file.write_bytes(json.dumps(bad_food, separators=(",", ":")).encode("utf-8"))
    rep_poi = validate_data_dir(base_dir)
    assert rep_poi.ok is False
    assert any("poi_hashes['food']" in e for e in rep_poi.errors)
    assert any("invalid taxonomy code t=999" in e for e in rep_poi.errors)

    # Also test wrong-domain valid code (`t=201` grocery inside `pois.food.json`) with updated hash
    bad_food["pois"][0]["t"] = 201
    wrong_dom_bytes = json.dumps(bad_food, separators=(",", ":")).encode("utf-8")
    f_file.write_bytes(wrong_dom_bytes)
    idx_path = base_dir / "index.json"
    orig_idx_bytes = idx_path.read_bytes()
    idx_mut = json.loads(orig_idx_bytes.decode("utf-8"))
    idx_mut["sites"][0]["poi_hashes"]["food"] = hashlib.md5(wrong_dom_bytes).hexdigest()[:8]
    idx_path.write_bytes((json.dumps(idx_mut, indent=2) + "\n").encode("utf-8"))
    rep_dom = validate_data_dir(base_dir)
    assert rep_dom.ok is False
    assert any("not valid for domain 'food'" in e for e in rep_dom.errors)
    f_file.write_bytes(orig_food_bytes)
    idx_path.write_bytes(orig_idx_bytes)

    # 3. Missing `metrics_groups.json`
    mg_file = base_dir / "metrics_groups.json"
    orig_mg_bytes = mg_file.read_bytes()
    mg_file.unlink()
    rep_no_mg = validate_data_dir(base_dir)
    assert rep_no_mg.ok is False
    assert any("Missing metrics_groups.json" in e for e in rep_no_mg.errors)

    # Missing group inside `metrics_groups.json`
    mg_broken = json.loads(orig_mg_bytes.decode("utf-8"))
    del mg_broken["groups"]["uc_berkeley"]["food.boba"]
    mg_file.write_bytes((json.dumps(mg_broken) + "\n").encode("utf-8"))
    rep_bad_mg = validate_data_dir(base_dir)
    assert rep_bad_mg.ok is False
    assert any("missing group 'food.boba'" in e for e in rep_bad_mg.errors)
    mg_file.write_bytes(orig_mg_bytes)
    assert validate_data_dir(base_dir).ok is True


def test_cli_build_v3_and_validate_round_trip(tmp_path: Path, capsys) -> None:
    src_sites_dir = tmp_path / "src_sites"
    src_sites_dir.mkdir(parents=True)
    manifest_file = tmp_path / "subset_manifest.json"
    out_dir = tmp_path / "v3_cli_out"

    manifest_rows = [
        {
            "id": "williams",
            "name": "Williams College",
            "short_name": "Williams",
            "city": "Williamstown",
            "state": "MA",
            "lat": 42.71285,
            "lon": -73.20305,
            "collection": "liberal_arts",
            "group": "Top 50 LAC",
            "usnews_rank": 1,
            "ug_enrollment": 2121,
            "control": "Private",
            "conference": "NESCAC",
            "tags": ["NESCAC", "Little Ivies", "Northeast"],
        }
    ]
    manifest_file.write_text(json.dumps(manifest_rows, indent=2), encoding="utf-8")

    williams_bundle = _make_campus_graph_bundle(
        "williams",
        name="Williams College",
        short_name="Williams",
        city="Williamstown",
        state="MA",
        lat=42.71285,
        lon=-73.20305,
        ug_enrollment=2121,
        control="Private",
        pois=[
            # Mixed-domain POIs in monolithic bundle (`t=140` coffee + `t=201` grocery)
            {
                "id": "wil_1",
                "name": "Tunnel City Coffee",
                "lat": 42.71285,
                "lon": -73.2000,
                "t": 140,
                "src": ["osm", "overture"],
                "e": 1,
                "f": 0.1,
                "sd": 4.0,
            },
            {
                "id": "wil_2",
                "name": "Wild Oats Market",
                "lat": 42.71285,
                "lon": -73.1995,
                "t": 213,
                "src": ["osm"],
                "e": 1,
                "f": 0.2,
                "sd": 7.0,
            },
        ],
    )
    (src_sites_dir / "williams.json").write_text(
        json.dumps(williams_bundle, separators=(",", ":")), encoding="utf-8"
    )

    rc_build = cli_main(
        [
            "build-v3",
            "--data-dir",
            str(out_dir),
            "--source-sites-dir",
            str(src_sites_dir),
            "--manifest",
            str(manifest_file),
        ]
    )
    assert rc_build == 0
    build_out = capsys.readouterr().out
    assert "Built v3.0 split release for 1 campuses" in build_out
    assert "Williams" in build_out

    rc_val = cli_main(["validate", "--data-dir", str(out_dir), "--json"])
    assert rc_val == 0
    val_report = json.loads(capsys.readouterr().out)
    assert val_report["ok"] is True
    assert val_report["sites_checked"] == 1
    assert val_report["total_pois"] == 2


def test_v2_subset_validation_and_cli_flags(tmp_path: Path, capsys) -> None:
    subset_dir = tmp_path / "v2_slim"
    sites_dir = subset_dir / "sites"
    sites_dir.mkdir(parents=True)

    index_rows: list[dict[str, Any]] = []
    # Write the 3 canonical git fixtures (`uc_berkeley`, `uop`, `mills_hs`) on disk
    for rank_i, fid in enumerate(("uc_berkeley", "uop", "mills_hs")):
        bundle = _make_campus_graph_bundle(
            fid,
            name=fid.upper(),
            short_name=fid,
            ug_enrollment=1500 + rank_i * 1000,
            control="High School" if fid == "mills_hs" else "Public",
            pois=[
                {
                    "id": f"{fid}_p{j}",
                    "name": f"Cafe {j}",
                    "lat": 37.8720,
                    "lon": -122.2559,
                    "cat": "strict",
                    "tag": "amenity=restaurant",
                    "src": ["osm"],
                    "e": 1,
                    "f": 0.05,
                    "sd": 3.0,
                }
                for j in range(5 - rank_i)
            ],
        )
        raw_bytes = json.dumps(bundle, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        (sites_dir / f"{fid}.json").write_bytes(raw_bytes)
        index_rows.append(compute_site_index_row(bundle, site_bytes=raw_bytes))

    # Add an unstored 4th row to index.json to simulate a non-fixture campus omitted from git
    ghost_bundle = _make_campus_graph_bundle(
        "stanford",
        name="Stanford University",
        short_name="Stanford",
        ug_enrollment=7800,
        pois=[],
    )
    index_rows.append(compute_site_index_row(ghost_bundle))
    index_rows.sort(key=lambda r: (-r["border_10m_broad"], -r["point_10m_broad"]))

    idx_payload = {
        "schema_version": "2.1",
        "count": len(index_rows),
        "walk_speed_mps": 1.35,
        "sites": index_rows,
    }
    assert validate_index(idx_payload) == []
    (subset_dir / "index.json").write_bytes(
        (json.dumps(idx_payload, indent=2) + "\n").encode("utf-8")
    )

    # Default strict mode (`allow_subset=False`) MUST fail on missing `stanford.json`
    rep_strict = validate_data_dir(subset_dir, allow_subset=False)
    assert rep_strict.ok is False
    assert any("[stanford] missing site bundle file" in e for e in rep_strict.errors)

    # Subset mode (`allow_subset=True` & CLI flags) MUST pass when all 3 fixtures are valid
    rep_subset = validate_data_dir(subset_dir, allow_subset=True)
    assert rep_subset.ok is True, f"Subset validation errors: {rep_subset.errors}"
    assert rep_subset.sites_checked == 3

    assert cli_main(["validate", "--data-dir", str(subset_dir), "--allow-subset"]) == 0
    assert cli_main(["validate", "--data-dir", str(subset_dir), "--allow-missing-non-fixture"]) == 0
    capsys.readouterr()


def test_idempotent_rebuild_from_existing_split_dir(tmp_path: Path) -> None:
    out_dir = tmp_path / "split_idem"
    empty_src = tmp_path / "empty_src"
    empty_src.mkdir()

    cal_bundle = _make_campus_graph_bundle(
        "uc_berkeley",
        name="UC Berkeley",
        short_name="UC Berkeley",
    )
    first = build_v3_split_release(
        data_dir=out_dir,
        site_bundles={"uc_berkeley": cal_bundle},
        domain_pois_by_site={"uc_berkeley": _sample_berkeley_domain_pois()},
    )
    first_index_bytes = (out_dir / "index.json").read_bytes()
    first_mg_bytes = (out_dir / "metrics_groups.json").read_bytes()
    first_mt_bytes = (out_dir / "metrics_types.json").read_bytes()

    # Rebuild from already-written `out_dir/sites/uc_berkeley/{graph,pois.*}.json`
    second = build_v3_split_release(data_dir=out_dir, source_sites_dir=empty_src)
    assert second == first
    assert (out_dir / "index.json").read_bytes() == first_index_bytes
    assert (out_dir / "metrics_groups.json").read_bytes() == first_mg_bytes
    assert (out_dir / "metrics_types.json").read_bytes() == first_mt_bytes
    assert validate_data_dir(out_dir).ok is True


def test_unified_v3_radius_constants_and_package_exports() -> None:
    import inspect

    import chewing_distance as cd
    import core_helper
    from chewing_distance import constants, graph

    assert constants.RAW_FETCH_RADIUS_M == 5000.0
    assert constants.RAW_BBOX_PAD_M == 5150.0
    assert constants.EXPORT_WALK_RADIUS_M == 3200.0
    assert constants.EXPORT_POI_RADIUS_M == 3300.0
    assert constants.CORE_CLIP_RADIUS_M == 850.0
    assert constants.HS_CORE_CLIP_RADIUS_M == 450.0
    assert constants.MAX_POI_SNAP_M == 350.0
    assert constants.TAXONOMY_DOMAINS == (
        "food",
        "grocery",
        "health",
        "transit",
        "third_places",
        "fitness",
        "essentials",
    )

    assert graph.DEFAULT_NETWORK_RADIUS_M == constants.EXPORT_WALK_RADIUS_M
    assert inspect.signature(core_helper.fetch_highway_ways_cached).parameters["fetch_radius_m"].default == 5150.0
    assert inspect.signature(core_helper.fetch_osm_food_pois_safe).parameters["radius_m"].default == 5000.0
    assert inspect.signature(core_helper.build_wave2_site).parameters["walk_radius_m"].default == 3200.0

    assert cd.EXPORT_WALK_RADIUS_M == 3200.0
    assert cd.MAX_POI_SNAP_M == 350.0
    assert callable(cd.conflate_multi_domain_pois)
    assert callable(cd.build_v3_split_release)


def test_end_to_end_multi_domain_conflate_to_v3_split_to_r2_sync(tmp_path: Path) -> None:
    from chewing_distance.conflation import conflate_multi_domain_pois
    from chewing_distance.graph import FastGraphSnapper
    from chewing_distance.r2_sync import IMMUTABLE_SITE_CACHE_CONTROL, INDEX_CACHE_CONTROL, SITE_CACHE_CONTROL, sync_data_to_r2
    from test_r2_sync import _FakeS3Client

    cal_bundle = _make_campus_graph_bundle(
        "uc_berkeley",
        name="UC Berkeley",
        short_name="UC Berkeley",
    )
    snapper = FastGraphSnapper(cal_bundle["nodes"], cal_bundle["edges"])

    conflated = conflate_multi_domain_pois(
        site_id="uc_berkeley",
        center_lat=37.8720,
        center_lon=-122.2590,
        radius_m=3200.0,
        osm_list=[
            {
                "osm_id": "node/101",
                "name": "Target",
                "shop": "department_store",
                "lat": 37.8720,
                "lon": -122.2555,
                "addr": "2001 Shattuck Ave",
            },
            {
                "osm_id": "node/102",
                "name": "Starbucks",
                "amenity": "cafe",
                "cuisine": "coffee_shop",
                "lat": 37.8720,
                "lon": -122.2555,
                "addr": "2001 Shattuck Ave",
            },
            {
                "osm_id": "node/103",
                "name": "Trader Joe's",
                "shop": "supermarket",
                "lat": 37.8720,
                "lon": -122.2545,
                "addr": "1885 University Ave",
            },
        ],
        ov_list=[],
        fsq_list=[],
        atp_list=[],
        snapper=snapper,
    )

    out_dir = tmp_path / "e2e_v3"
    payload = build_v3_split_release(
        data_dir=out_dir,
        site_bundles={"uc_berkeley": cal_bundle},
        domain_pois_by_site={"uc_berkeley": conflated},
    )
    assert validate_data_dir(out_dir).ok is True

    row = payload["sites"][0]
    gh = row["graph_hash"]
    ph_food = row["poi_hashes"]["food"]
    ph_groc = row["poi_hashes"]["grocery"]
    ph_ess = row["poi_hashes"]["essentials"]

    client = _FakeS3Client()
    summary = sync_data_to_r2(out_dir, bucket="bkt", client=client, workers=4)
    # 4 top-level meta + catalog + 1 curves + (1 graph + 1 v_graph) + 3*(1 pois + 1 v_pois) + 1 index = 15 keys
    assert summary.total_local == 15
    assert summary.uploaded == 15
    assert client.put_order[-1][0] == "index.json"

    cc_by_key = {k: cc for k, _, cc in client.put_order}
    assert cc_by_key["collections.json"] == SITE_CACHE_CONTROL
    assert cc_by_key["taxonomy.json"] == SITE_CACHE_CONTROL
    assert cc_by_key["metrics_groups.json"] == SITE_CACHE_CONTROL
    assert cc_by_key["metrics_types.json"] == SITE_CACHE_CONTROL
    assert cc_by_key["sites/uc_berkeley/graph.json"] == SITE_CACHE_CONTROL
    assert cc_by_key[f"sites/uc_berkeley/graph.{gh}.json"] == IMMUTABLE_SITE_CACHE_CONTROL
    assert cc_by_key["sites/uc_berkeley/pois.food.json"] == SITE_CACHE_CONTROL
    assert cc_by_key[f"sites/uc_berkeley/pois.food.{ph_food}.json"] == IMMUTABLE_SITE_CACHE_CONTROL
    assert cc_by_key["sites/uc_berkeley/pois.grocery.json"] == SITE_CACHE_CONTROL
    assert cc_by_key[f"sites/uc_berkeley/pois.grocery.{ph_groc}.json"] == IMMUTABLE_SITE_CACHE_CONTROL
    assert cc_by_key["sites/uc_berkeley/pois.essentials.json"] == SITE_CACHE_CONTROL
    assert cc_by_key[f"sites/uc_berkeley/pois.essentials.{ph_ess}.json"] == IMMUTABLE_SITE_CACHE_CONTROL
    assert cc_by_key["index.json"] == INDEX_CACHE_CONTROL


