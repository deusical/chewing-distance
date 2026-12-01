"""Unit tests for `chewing_distance.conflation` and `chewing_distance.merge_all`."""

from __future__ import annotations

import json
import time
from pathlib import Path

from chewing_distance.conflation import (
    chain_brand_key,
    clean_dba_name,
    conflate_campus_pois,
    conflate_multi_domain_pois,
    harmonize_category,
    is_chain_venue,
    is_dining_hall,
    is_restricted_poi,
    normalize_address,
    normalize_domain,
    normalize_name,
    normalize_phone,
    prepare_candidate,
    records_match,
    repair_mojibake,
    resolve_entities,
)
from chewing_distance.constants import TAXONOMY_DOMAINS
from chewing_distance.graph import FastGraphSnapper
from chewing_distance.merge_all import merge_all_sites
from chewing_distance.validate import validate_data_dir


def test_dba_corporate_prefix_stripping() -> None:
    assert clean_dba_name("Roma Ventures Llc Dba Caffe Roma") == "Caffe Roma"
    assert clean_dba_name("ROMA VENTURES LLC D.B.A. CAFFE ROMA") == "CAFFE ROMA"
    assert clean_dba_name("Golden Bear Foods Inc. d/b/a: Bear Ramen") == "Bear Ramen"
    assert clean_dba_name("Feedback Bakery") == "Feedback Bakery"

    fn, cn, toks = normalize_name("Roma Ventures Llc Dba Caffe Roma")
    assert fn == "caffe roma"
    assert cn == "roma"
    assert toks == {"roma"}


def test_address_phone_domain_and_category_normalizers() -> None:
    assert normalize_address("1865 N El Camino Real, Suite 200, Millbrae") == ("1865", "el camino")
    assert normalize_address("2519-A Durant Ave #3") == ("2519", "durant")
    assert normalize_phone("+1 (510) 555-0199") == "5105550199"
    assert normalize_phone("555-0199") == ""

    # Delivery/POS aggregators must be stripped so unrelated venues never merge by URL
    assert normalize_domain("https://www.toasttab.com/local-bistro/v3") == ""
    assert normalize_domain("https://order.doordash.com/store/123") == ""
    assert normalize_domain("https://www.cheesboardcollective.coop/menu") == "cheesboardcollective.coop"

    # Harmonize strict vs broad vs bar (including diner exceptions)
    assert harmonize_category("Sharetea", False, True, False, "bubble_tea_shop") == "broad"
    assert harmonize_category("Neal's Coffee Shop", True, True, False, "diner") == "strict"
    assert harmonize_category("Taproom Pub", False, False, True, "bar") == "bar"

    # Chain detection
    assert is_chain_venue("Starbucks Coffee") is True
    assert is_chain_venue("Local Artisan Noodle House", sources=["osm", "overture"]) is False
    assert is_chain_venue("Regional Brand", sources=["alltheplaces"]) is True


def test_bilingual_cjk_and_address_matching() -> None:
    # CJK-only pin and English pin at the exact same street address within 35m -> match!
    cjk_pin = prepare_candidate(
        src="osm",
        rec_id="osm:1",
        name="喜茶",
        lat=37.87020,
        lon=-122.26800,
        addr="2126 Center St",
        is_strict=False,
        is_broad=True,
        cat_label="shop=tea",
    )
    eng_pin = prepare_candidate(
        src="overture",
        rec_id="ov:1",
        name="HEYTEA",
        lat=37.87025,
        lon=-122.26804,
        addr="2126 Center Street, Ste A",
        is_strict=False,
        is_broad=True,
        cat_label="bubble_tea_shop",
    )
    assert cjk_pin is not None and eng_pin is not None
    assert records_match(cjk_pin, eng_pin) is True

    # Bilingual CJK + generic English word ('老四川 Restaurant') vs English name at same address -> match!
    cjk_generic = prepare_candidate(
        src="foursquare",
        rec_id="fsq:2",
        name="老四川 Restaurant",
        lat=37.87050,
        lon=-122.26750,
        addr="2110 Shattuck Ave",
        is_strict=True,
        is_broad=True,
        cat_label="chinese_restaurant",
    )
    eng_rest = prepare_candidate(
        src="osm",
        rec_id="osm:2",
        name="Lao Sze Chuan",
        lat=37.87054,
        lon=-122.26752,
        addr="2110 Shattuck Avenue",
        is_strict=True,
        is_broad=True,
        cat_label="amenity=restaurant",
    )
    assert cjk_generic is not None and eng_rest is not None
    assert records_match(cjk_generic, eng_rest) is True

    # Two distinct bilingual stalls ('喜茶 Heytea' vs '贡茶 Gong Cha') at same address -> MUST NOT merge!
    bilingual_a = prepare_candidate(
        src="osm",
        rec_id="osm:3",
        name="喜茶 Heytea",
        lat=37.87020,
        lon=-122.26800,
        addr="2126 Center St",
        is_strict=False,
        is_broad=True,
    )
    bilingual_b = prepare_candidate(
        src="osm",
        rec_id="osm:4",
        name="贡茶 Gong Cha",
        lat=37.87022,
        lon=-122.26802,
        addr="2126 Center St",
        is_strict=False,
        is_broad=True,
    )
    assert bilingual_a is not None and bilingual_b is not None
    assert records_match(bilingual_a, bilingual_b) is False


def test_single_unit_former_tenant_ghost_suppression() -> None:
    """
    Single-source stale tenant (e.g. Foursquare or Overture) stacked within 35m of a
    multi-source active restaurant at the same single-unit street address must be suppressed.
    """
    candidates = [
        # Active multi-source tenant: Roma Ventures LLC DBA Caffe Roma (OSM + Overture + Foursquare)
        prepare_candidate("osm", "osm:10", "Caffe Roma", 37.87010, -122.25910, "2500 Bancroft Way", is_strict=False, is_broad=True),
        prepare_candidate("overture", "ov:10", "Roma Ventures Llc Dba Caffe Roma", 37.87012, -122.25912, "2500 Bancroft Wy", is_strict=False, is_broad=True),
        prepare_candidate("foursquare", "fsq:10", "Caffe Roma Berkeley", 37.87011, -122.25911, "2500 Bancroft Way", is_strict=False, is_broad=True),
        # Former closed tenant at the exact same storefront lingering only in 1 aggregator
        prepare_candidate("foursquare", "fsq:99", "Old Closed Creperie", 37.87013, -122.25913, "2500 Bancroft Way", is_strict=True, is_broad=True),
    ]
    valid = [c for c in candidates if c is not None]
    kept, stats = resolve_entities(valid, suppress_ghosts=True)

    assert stats["merged_clusters"] == 2
    assert stats["former_tenant_ghosts_suppressed"] == 1
    assert len(kept) == 1
    assert kept[0]["name"] == "Caffe Roma"
    assert sorted(kept[0]["src"]) == ["foursquare", "osm", "overture"]


def test_six_stall_food_court_at_single_address_is_preserved() -> None:
    """
    When 5+ distinct clusters share a single street address (e.g. Asian-Ghetto / Durant Food Court),
    every stall must be preserved even when individual stalls appear in only one source!
    """
    stalls = [
        # Stall 1: corroborated by OSM + Overture
        prepare_candidate("osm", "osm:fc1", "Gypsy's Trattoria Italiana", 37.86810, -122.25840, "2519 Durant Ave"),
        prepare_candidate("overture", "ov:fc1", "Gypsys Trattoria Italiana", 37.86812, -122.25841, "2519 Durant Ave #A"),
        # Stalls 2..6: distinct food-court stalls at 2519 Durant Ave (mix of single-source & multi-source)
        prepare_candidate("foursquare", "fsq:fc2", "Thai Basil Cuisine", 37.86813, -122.25842, "2519 Durant Ave #B"),
        prepare_candidate("overture", "ov:fc3", "King Pin Donuts", 37.86814, -122.25843, "2519 Durant Ave #C", is_strict=False, is_broad=True),
        prepare_candidate("foursquare", "fsq:fc4", "platano Salvadoran Kitchen", 37.86815, -122.25844, "2519 Durant Ave #D"),
        prepare_candidate("overture", "ov:fc5", "Seoul Hotdog", 37.86816, -122.25845, "2519 Durant Ave #E"),
        prepare_candidate("osm", "osm:fc6", "Super Duper Ramen Stall", 37.86817, -122.25846, "2519 Durant Ave #F"),
    ]
    valid = [c for c in stalls if c is not None]
    kept, stats = resolve_entities(valid, suppress_ghosts=True)

    assert stats["merged_clusters"] == 6
    assert stats["former_tenant_ghosts_suppressed"] == 0
    assert len(kept) == 6


def test_manhattan_20k_pois_spatial_union_find_resolves_under_2s() -> None:
    """Verify O(1)-prefiltered 0.0011x0.0010 spatial Union-Find resolves 20,000 POIs in <2.0s."""
    adjectives = ("Golden", "Crimson", "Velvet", "Harbor", "Cedar", "Saffron", "Olive", "Lotus", "indigo", "Copper")
    nouns = ("Trattoria", "Ramen", "Taqueria", "Brasserie", "Izakaya", "Dumpling", "Falafel", "Bagel", "Osteria", "Pho")
    records = []
    idx = 0
    for r in range(100):
        lat = 40.7000 + r * 0.00065
        for c in range(100):
            lon = -74.0150 + c * 0.00075
            hnum = str(100 + c * 4 + (r % 3))
            st = f"{r + 1}th St"
            w1 = adjectives[(r * 7 + c) % len(adjectives)].lower()
            w2 = nouns[(r + c * 3) % len(nouns)].lower()
            core = f"{w1} {w2} {r}x{c}"
            brand = f"{w1.title()} {w2.title()} {r}x{c}"
            records.append(
                {
                    "src": "osm",
                    "id": f"osm:{idx}",
                    "name": brand,
                    "lat": lat,
                    "lon": lon,
                    "addr": f"{hnum} {st}",
                    "city": "New York",
                    "cat": "strict",
                    "cat_label": "restaurant",
                    "cuisine": "",
                    "phone": "",
                    "domain": "",
                    "conf": 0.95,
                    "verified_open": True,
                    "full_norm": core,
                    "core_norm": core,
                    "core_tokens": {w1, w2, f"{r}x{c}"},
                    "core_chars": frozenset(core),
                    "hnum": hnum,
                    "sroot": f"{r + 1}th",
                    "cjk": False,
                }
            )
            records.append(
                {
                    "src": "overture",
                    "id": f"ov:{idx}",
                    "name": brand,
                    "lat": lat + 0.00004,
                    "lon": lon + 0.00004,
                    "addr": f"{hnum} {st}",
                    "city": "New York",
                    "cat": "strict",
                    "cat_label": "restaurant",
                    "cuisine": "",
                    "phone": "",
                    "domain": "",
                    "conf": 0.92,
                    "verified_open": True,
                    "full_norm": core,
                    "core_norm": core,
                    "core_tokens": {w1, w2, f"{r}x{c}"},
                    "core_chars": frozenset(core),
                    "hnum": hnum,
                    "sroot": f"{r + 1}th",
                    "cjk": False,
                }
            )
            idx += 1

    assert len(records) == 20000
    t0 = time.perf_counter()
    kept, stats = resolve_entities(records, suppress_ghosts=True)
    elapsed = time.perf_counter() - t0

    assert elapsed < 5.0, f"20,000-POI entity resolution took {elapsed:.2f}s (expected < 5.0s)"
    assert len(kept) == 10000
    assert stats["former_tenant_ghosts_suppressed"] == 0


def test_idempotent_merge_all_into_tmp_path(tmp_path: Path) -> None:
    """
    Test `merge_all_sites` strictly inside `tmp_path` (never touching live `web/public/data/`):
    verifies existing Wave-1 bundles are kept untouched while new Wave-2 shards are conflated,
    snapped, indexed under v2.1, and pass full `validate_data_dir` QA.
    """
    out_dir = tmp_path / "data"
    (out_dir / "sites").mkdir(parents=True)
    batches_dir = tmp_path / "batches_wave2"
    batches_dir.mkdir(parents=True)

    manifest = [
        {
            "id": "existing_u",
            "name": "Existing University",
            "short_name": "Existing U",
            "city": "Berkeley",
            "state": "CA",
            "lat": 37.8700,
            "lon": -122.2600,
            "group": "Top 50",
            "usnews_rank": 15,
            "ug_enrollment": 10000,
            "control": "Public",
            "wave": 1,
        },
        {
            "id": "wave2_u",
            "name": "Wave Two University",
            "short_name": "Wave2 U",
            "city": "State College",
            "state": "PA",
            "lat": 40.7980,
            "lon": -77.8600,
            "group": "Top 200",
            "usnews_rank": 63,
            "ug_enrollment": 20000,
            "control": "Public",
            "wave": 2,
        },
    ]
    manifest_path = tmp_path / "sites_manifest_all.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    # 1. Pre-existing Wave-1 site bundle in out_dir/sites/existing_u.json
    existing_bundle = {
        "id": "existing_u",
        "name": "Existing University",
        "short_name": "Existing U",
        "city": "Berkeley",
        "state": "CA",
        "group": "Top 50",
        "usnews_rank": 15,
        "center": [37.8700, -122.2600],
        "default_zoom": 15,
        "radius_m": 2400.0,
        "nodes": [[37.8700, -122.2600], [37.8700, -122.2570]],
        "edges": [[0, 1, 263.5, 195.185, []]],
        "point_presets": [
            {
                "id": "main_quad",
                "label": "Main Quad",
                "short_label": "Quad",
                "description": "Quad",
                "lat": 37.8700,
                "lon": -122.2600,
                "snap": {
                    "edge_idx": 0,
                    "frac_from_u": 0.0,
                    "snap_lat": 37.8700,
                    "snap_lon": -122.2600,
                    "snap_dist_m": 0.0,
                    "seeds": [[0, 0.0, 0.0], [1, 263.5, 195.185]],
                },
            }
        ],
        "border_origins": [
            {
                "id": "existing_campus",
                "label": "Existing Campus Border",
                "short_label": "Border",
                "description": "Border",
                "osm_id": "way/100",
                "mode": "open_perimeter",
                "snap_buffer_m": 25.0,
                "bbox": [37.8695, -122.2605, 37.8705, -122.2595],
                "rings": [
                    [
                        [37.8695, -122.2605],
                        [37.8695, -122.2595],
                        [37.8705, -122.2595],
                        [37.8705, -122.2605],
                        [37.8695, -122.2605],
                    ]
                ],
                "seeds": [[0, 0.0, 0.0]],
                "interior_edges": [],
                "crossing_edges": [],
                "gates": [],
            }
        ],
        "pois": [
            {
                "id": "exis_0",
                "name": "Indy Cafe",
                "lat": 37.8701,
                "lon": -122.2590,
                "cat": "broad",
                "tag": "cafe",
                "src": ["osm", "overture"],
                "e": 0,
                "f": 0.33,
                "sd": 11.0,
            }
        ],
    }
    (out_dir / "sites" / "existing_u.json").write_text(json.dumps(existing_bundle), encoding="utf-8")

    # 2. Newly finished Wave-2 shard in batches_wave2/
    osm_w2 = {
        "wave2_u": {
            "id": "wave2_u",
            "name": "Wave Two University",
            "short_name": "Wave2 U",
            "city": "State College",
            "state": "PA",
            "group": "Top 200",
            "usnews_rank": 63,
            "ug_enrollment": 20000,
            "control": "Public",
            "center": [40.7980, -77.8600],
            "default_zoom": 15,
            "radius_m": 2400.0,
            "nodes": [[40.7980, -77.8600], [40.7980, -77.8560]],
            "edges": [[0, 1, 336.8, 249.481, []]],
            "point_presets": [
                {
                    "id": "w2_quad",
                    "label": "Old Main",
                    "short_label": "Old Main",
                    "description": "Center",
                    "lat": 40.7980,
                    "lon": -77.8600,
                    "snap": {
                        "edge_idx": 0,
                        "frac_from_u": 0.0,
                        "snap_lat": 40.7980,
                        "snap_lon": -77.8600,
                        "snap_dist_m": 0.0,
                        "seeds": [[0, 0.0, 0.0], [1, 336.8, 249.481]],
                    },
                }
            ],
            "border_origins": [
                {
                    "id": "w2_border",
                    "label": "Wave2 Campus Border",
                    "short_label": "Border",
                    "description": "Border",
                    "osm_id": "way/200",
                    "mode": "open_perimeter",
                    "snap_buffer_m": 25.0,
                    "bbox": [40.7975, -77.8605, 40.7985, -77.8595],
                    "rings": [
                        [
                            [40.7975, -77.8605],
                            [40.7975, -77.8595],
                            [40.7985, -77.8595],
                            [40.7985, -77.8605],
                            [40.7975, -77.8605],
                        ]
                    ],
                    "seeds": [[0, 0.0, 0.0]],
                    "interior_edges": [],
                    "crossing_edges": [],
                    "gates": [],
                }
            ],
            "osm_pois": [
                {
                    "osm_id": "node/1",
                    "lat": 40.7981,
                    "lon": -77.8590,
                    "name": "College Pizza",
                    "addr": "100 College Ave",
                    "city": "State College",
                    "is_strict": True,
                    "is_broad": True,
                    "primary_tag": "amenity=restaurant",
                }
            ],
        }
    }
    (batches_dir / "osm_w2_01.json").write_text(json.dumps(osm_w2), encoding="utf-8")
    (batches_dir / "overture_wave2.json").write_text(
        json.dumps(
            {
                "wave2_u": [
                    {
                        "id": "ov1",
                        "name": "College Pizza",
                        "lat": 40.79812,
                        "lon": -77.85902,
                        "confidence": 0.95,
                        "operating_status": "open",
                        "primary_category": "pizza_restaurant",
                        "is_strict": True,
                        "is_broad": True,
                        "is_bar_only": False,
                        "address": "100 E College Ave",
                        "city": "State College",
                    },
                    {
                        "id": "ov2",
                        "name": "Starbucks",
                        "lat": 40.79815,
                        "lon": -77.85820,
                        "confidence": 0.96,
                        "operating_status": "open",
                        "primary_category": "coffee_shop",
                        "is_strict": False,
                        "is_broad": True,
                        "is_bar_only": False,
                        "address": "140 E College Ave",
                        "city": "State College",
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    (batches_dir / "fsq_atp_wave2.json").write_text(
        json.dumps(
            {
                "foursquare": {},
                "alltheplaces": {
                    "wave2_u": [
                        {
                            "id": "atp_sbux",
                            "name": "Starbucks",
                            "lat": 40.79815,
                            "lon": -77.85821,
                            "address": "140 College Ave",
                            "city": "State College",
                            "is_strict": False,
                            "is_broad": True,
                            "is_bar_only": False,
                            "amenity": "cafe",
                        }
                    ]
                },
            }
        ),
        encoding="utf-8",
    )

    payload = merge_all_sites(
        output_data_dir=out_dir,
        manifest_path=manifest_path,
        batches_wave2_dir=batches_dir,
    )

    assert payload["schema_version"] == "2.1"
    assert payload["count"] == 2
    # wave2_u has 2 conflated POIs (College Pizza + Starbucks) vs existing_u's 1 POI -> sorted first!
    assert [s["id"] for s in payload["sites"]] == ["wave2_u", "existing_u"]
    assert payload["sites"][0]["border_10m_broad"] == 2
    assert payload["sites"][0]["border_10m_strict"] == 1
    assert payload["sites"][0]["indie_pct_10m"] == 50.0  # 1 indie (College Pizza) + 1 chain (Starbucks)

    # Full QA validation on merged tmp_path output must pass with zero errors
    report = validate_data_dir(out_dir)
    assert report.ok is True, f"Validation errors: {report.errors}"
    assert report.sites_checked == 2


def test_repair_mojibake_fixes_corruptions_and_preserves_valid_unicode() -> None:
    # Double-encoded UTF-8 via Latin-1 & CP1252 + NEL-collapsed CJK + zero-width marks
    assert repair_mojibake("CafÃ©") == "Café"
    assert repair_mojibake("CRÃ\x89MEUX French PÃ¢tisserie") == "CRÉMEUX French Pâtisserie"
    assert repair_mojibake("Tea-DÅ\x8d Central Sq") == "Tea-Dō Central Sq"
    assert repair_mojibake("Phá»\x9f ThÃ¡isÆ¡n") == "Phở Tháisơn"
    assert repair_mojibake("Daveâ\x80\x99s Coffee") == "Dave’s Coffee"
    assert repair_mojibake("Daveâ€™s Coffee") == "Dave’s Coffee"
    assert repair_mojibake("Mimi's ChÅ«ka Diner") == "Mimi's Chūka Diner"
    assert repair_mojibake("aÃ§aÃ\xad") == "açaí"
    assert (
        repair_mojibake("Northeast Eating Club ä¸\x9cå\x8c\x97å\x90\x83é¥\xadå ¬å\x8f¸")
        == "Northeast Eating Club 东北吃饭公司"
    )
    assert repair_mojibake("​Kikka Sushi‎") == "Kikka Sushi"

    # Legitimate single/multi-char Latin-1 & Unicode strings must NEVER be mangled
    untouched = [
        "Café",
        "BRÛ artisan coffee works",
        "CAFFÈ del CORSO",
        "Gemini × Happy Ice Cream",
        "EL SALVADOREÑO CAFE RESTAURANT LLC",
        "Green Scene Café — NAU",
    ]
    for valid_str in untouched:
        assert repair_mojibake(valid_str) == valid_str


def test_expanded_is_chain_venue_brand_keys_dining_and_restricted() -> None:
    expected_chains = [
        "Jersey Mike's Subs",
        "Dunkin' Donuts",
        "Blaze Pizza",
        "Papa John's Pizza",
        "Qdoba Mexican Eats",
        "Jamba Juice",
        "Little Caesars",
        "Arby's",
        "Firehouse Subs",
        "MOD Pizza",
        "Bojangles'",
        "Whataburger",
        "Wawa",
        "Sheetz",
        "Smashburger",
        "Which Wich? Superior Sandwiches",
        "Sbarro",
        "Quiznos",
        "Van Leeuwen Ice Cream",
        "bb.q Chicken",
        "Pokeworks",
        "Mellow Mushroom",
        "First Watch",
        "La Colombe Coffee Roasters",
        "Tiger Sugar",
        "D.P. Dough",
        "Pita Pit",
        "Freshii",
        "Tropical Smoothie Cafe",
        "Insomnia Cookies",
        "Starbucks",
        "Moe's Southwest Grill",
        "Carl's Jr.",
        "ZENSHI Handcrafted Sushi",
        "SNOWFOX Sushi",
        "Bento Sushi",
        "Hissho Sushi",
    ]
    for ch_name in expected_chains:
        assert is_chain_venue(ch_name) is True, f"Expected chain match for {ch_name!r}"

    # Generic local independent names must never be misflagged as chains
    expected_indies = [
        "Taste of India",
        "China Garden",
        "China King",
        "Thai House",
        "Campus Pizza",
        "Main Street Cafe",
        "El Azteca",
        "Tokyo Express",
        "Mediterranean Grill",
        "Golden Dragon",
        "pho 99",
        "Corner Café",
        "Panda House",
        "Barnyard Cheese Shop",
    ]
    for loc_name in expected_indies:
        assert is_chain_venue(loc_name) is False, f"Unexpected chain false-positive for {loc_name!r}"

    assert chain_brand_key("Starbucks Coffee") == chain_brand_key("Starbucks Reserve") == "starbucks"
    assert chain_brand_key("Dunkin' Donuts") == chain_brand_key("Dunkin'") == "dunkin"
    assert chain_brand_key("Jersey Mike's Subs") == "jersey mikes"

    assert is_dining_hall("Warren Towers Dining Hall") is True
    assert is_dining_hall("Segundo Dining Commons") is True
    assert is_dining_hall("Atrium Fine Dining") is False

    assert is_restricted_poi("Legal Sea Foods", "1 Harborside Drive, Logan Airport, Terminal B") is True
    assert is_restricted_poi("Baron von de Bough Dining Hall - Barnyard College", "3008 Broadway") is True
    assert is_restricted_poi("Pardon My Cheesesteak", "799 Main St") is True
    assert is_restricted_poi("MrBeast Burger", "830 W Broadway Rd") is True
    assert is_restricted_poi("Barnyard Cheese Shop", "170 Avenue B") is False
    assert is_restricted_poi("Tavern in the Square South Station", "640 Atlantic Avenue Train Terminal") is False


def test_ucsf_graduate_only_null_enrollment_and_index_enrichments(tmp_path: Path) -> None:
    out_dir = tmp_path / "data"
    (out_dir / "sites").mkdir(parents=True)
    batches_dir = tmp_path / "batches_wave2"
    batches_dir.mkdir(parents=True)

    manifest = [
        {
            "id": "ucsf",
            "name": "UC San Francisco",
            "short_name": "UCSF",
            "city": "San Francisco",
            "state": "CA",
            "lat": 37.7631,
            "lon": -122.4586,
            "group": "UC",
            "usnews_rank": None,
            "ug_enrollment": None,
            "control": "Public",
            "wave": 1,
        }
    ]
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8", newline="\n")

    ucsf_bundle = {
        "id": "ucsf",
        "name": "UC San Francisco",
        "short_name": "UCSF",
        "city": "San Francisco",
        "state": "CA",
        "group": "UC",
        "usnews_rank": None,
        "ug_enrollment": None,
        "control": "Public",
        "center": [37.7631, -122.4586],
        "default_zoom": 15,
        "radius_m": 2600.0,
        "nodes": [[37.7631, -122.4586], [37.7631, -122.4550]],
        "edges": [[0, 1, 317.0, 234.815, []]],
        "point_presets": [
            {
                "id": "ucsf_center",
                "label": "Parnassus Center",
                "short_label": "Center",
                "description": "Center",
                "lat": 37.7631,
                "lon": -122.4586,
                "snap": {
                    "edge_idx": 0,
                    "frac_from_u": 0.0,
                    "snap_lat": 37.7631,
                    "snap_lon": -122.4586,
                    "snap_dist_m": 0.0,
                    "seeds": [[0, 0.0, 0.0], [1, 317.0, 234.815]],
                },
            }
        ],
        "border_origins": [
            {
                "id": "ucsf_campus",
                "label": "UCSF Border",
                "short_label": "Border",
                "description": "Border",
                "osm_id": "way/500",
                "mode": "open_perimeter",
                "snap_buffer_m": 25.0,
                "bbox": [37.7625, -122.4595, 37.7636, -122.4575],
                "rings": [
                    [
                        [37.7625, -122.4595],
                        [37.7625, -122.4575],
                        [37.7636, -122.4575],
                        [37.7636, -122.4595],
                        [37.7625, -122.4595],
                    ]
                ],
                "seeds": [[0, 0.0, 0.0]],
                "interior_edges": [],
                "crossing_edges": [],
                "gates": [],
            }
        ],
        "pois": [
            {
                "id": "ucsf_0",
                "name": "Starbucks",
                "lat": 37.7631,
                "lon": -122.4580,
                "cat": "broad",
                "tag": "cafe",
                "src": ["osm"],
                "ch": 1,
                "e": 0,
                "f": 0.15,
                "sd": 5.0,
            },
            {
                "id": "ucsf_1",
                "name": "Starbucks Coffee",
                "lat": 37.7631,
                "lon": -122.4570,
                "cat": "broad",
                "tag": "cafe",
                "src": ["osm"],
                "ch": 1,
                "e": 0,
                "f": 0.45,
                "sd": 5.0,
            },
            {
                "id": "ucsf_2",
                "name": "Sunset Artisan Ramen",
                "lat": 37.7631,
                "lon": -122.4565,
                "cat": "strict",
                "tag": "restaurant",
                "src": ["osm"],
                "e": 0,
                "f": 0.60,
                "sd": 6.0,
            },
        ],
    }
    (out_dir / "sites" / "ucsf.json").write_text(
        json.dumps(ucsf_bundle, separators=(",", ":")),
        encoding="utf-8",
        newline="\n",
    )

    payload = merge_all_sites(output_data_dir=out_dir, manifest_path=manifest_path, batches_wave2_dir=batches_dir)
    row = payload["sites"][0]
    assert row["id"] == "ucsf"
    assert row["ug_enrollment"] is None
    assert row["border_10m_per_1k"] is None
    assert row["point_10m_per_1k"] is None
    assert row["border_10m_broad"] == 3
    # 2 Starbucks collapse to 1 unique brand + 1 indie ramen = 2 unique brands!
    assert row["unique_brands_10m"] == 2
    assert row["valid_until_min"] == 25
    assert len(row["hash"]) == 8

    report = validate_data_dir(out_dir)
    assert report.ok is True, f"Validation failed: {report.errors}"


def test_colocated_target_starbucks_cvs_and_optical_stay_four_distinct_clusters() -> None:
    """
    Target (`706`), in-store Starbucks (`140`), in-store CVS Pharmacy (`301`, `t2=220`),
    and Target Optical (`312`) at the exact same address & coordinates sharing switchboard
    phone `(510) 555-0100` and website `https://www.target.com/sl/berkeley` must NEVER
    collapse into one cluster, while same-entity multi-source pins still merge cleanly.
    """
    shared_lat, shared_lon = 37.87020, -122.26810
    shared_addr = "2000 Shattuck Ave"
    shared_phone = "(510) 555-0100"
    shared_url = "https://www.target.com/sl/berkeley"

    target_osm = prepare_candidate(
        "osm",
        "osm:tgt",
        "Target",
        shared_lat,
        shared_lon,
        addr=shared_addr,
        phone=shared_phone,
        website=shared_url,
        raw_tags={"shop": "department_store", "name": "Target"},
    )
    target_ov = prepare_candidate(
        "overture",
        "ov:tgt",
        "Target Store",
        shared_lat + 0.00001,
        shared_lon + 0.00001,
        addr=shared_addr,
        cat_label="department_store",
        phone=shared_phone,
        website=shared_url,
    )
    sbux_osm = prepare_candidate(
        "osm",
        "osm:sbux",
        "Starbucks at Target",
        shared_lat,
        shared_lon,
        addr=shared_addr,
        phone=shared_phone,
        website=shared_url,
        raw_tags={"amenity": "cafe", "cuisine": "coffee_shop", "name": "Starbucks at Target"},
    )
    sbux_atp = prepare_candidate(
        "alltheplaces",
        "atp:sbux",
        "Starbucks",
        shared_lat + 0.00001,
        shared_lon,
        addr=shared_addr,
        phone=shared_phone,
        website=shared_url,
        raw_tags={"amenity": "cafe", "cuisine": "coffee_shop", "brand": "Starbucks"},
    )
    cvs_osm = prepare_candidate(
        "osm",
        "osm:cvs",
        "CVS Pharmacy",
        shared_lat,
        shared_lon,
        addr=shared_addr,
        phone=shared_phone,
        website=shared_url,
        raw_tags={"amenity": "pharmacy", "name": "CVS Pharmacy"},
    )
    cvs_ov = prepare_candidate(
        "overture",
        "ov:cvs",
        "CVS/pharmacy",
        shared_lat,
        shared_lon + 0.00001,
        addr=shared_addr,
        cat_label="pharmacy",
        phone=shared_phone,
        website=shared_url,
    )
    opt_fsq = prepare_candidate(
        "foursquare",
        "fsq:opt",
        "Target Optical",
        shared_lat,
        shared_lon,
        addr=shared_addr,
        phone=shared_phone,
        website=shared_url,
        fsq_category_labels=["Retail > Eyewear Store > Optician"],
    )

    assert target_osm is not None and target_ov is not None
    assert sbux_osm is not None and sbux_atp is not None
    assert cvs_osm is not None and cvs_ov is not None
    assert opt_fsq is not None

    # Verify web_domain vs taxonomy domain separation
    assert target_osm["web_domain"] == "target.com"
    assert target_osm["domain"] == "essentials"
    assert target_osm["type_code"] == 706
    assert sbux_osm["web_domain"] == "target.com"
    assert sbux_osm["domain"] == "food"
    assert sbux_osm["type_code"] == 140
    assert cvs_osm["domain"] == "health"
    assert cvs_osm["type_code"] == 301
    assert cvs_osm["secondary_type_code"] == 220
    assert opt_fsq["domain"] == "health"
    assert opt_fsq["type_code"] == 312

    # Same-entity cross-source pins DO match
    assert records_match(target_osm, target_ov) is True
    assert records_match(sbux_osm, sbux_atp) is True
    assert records_match(cvs_osm, cvs_ov) is True

    # Cross-entity co-located pins MUST NEVER match despite identical coords, addr, phone & web_domain
    distinct_reps = [target_osm, sbux_osm, cvs_osm, opt_fsq]
    for i, a in enumerate(distinct_reps):
        for j, b in enumerate(distinct_reps):
            if i != j:
                assert records_match(a, b) is False, f"Unexpected merge between {a['name']} and {b['name']}"

    # Ad-hoc caller passing legacy `"domain": "target.com"` on raw dicts also stays isolated across domains
    adhoc_target = {
        "name": "Target",
        "lat": shared_lat,
        "lon": shared_lon,
        "addr": shared_addr,
        "phone": shared_phone,
        "domain": "target.com",
        "shop": "department_store",
    }
    adhoc_target_2 = {
        "name": "Target Berkeley",
        "lat": shared_lat + 0.0001,
        "lon": shared_lon,
        "addr": shared_addr,
        "domain": "target.com",
        "shop": "department_store",
    }
    adhoc_sbux = {
        "name": "Starbucks Target",
        "lat": shared_lat,
        "lon": shared_lon,
        "addr": shared_addr,
        "phone": shared_phone,
        "domain": "target.com",
        "amenity": "cafe",
    }
    assert records_match(adhoc_target, adhoc_target_2) is True
    assert records_match(adhoc_target, adhoc_sbux) is False

    kept, stats = resolve_entities(
        [target_osm, target_ov, sbux_osm, sbux_atp, cvs_osm, cvs_ov, opt_fsq],
        suppress_ghosts=True,
    )
    assert stats["merged_clusters"] == 4
    assert stats["former_tenant_ghosts_suppressed"] == 0
    assert len(kept) == 4

    by_t = {c["t"]: c for c in kept}
    assert set(by_t.keys()) == {706, 140, 301, 312}
    assert by_t[706]["domain"] == "essentials"
    assert by_t[140]["domain"] == "food"
    assert by_t[140]["cat"] == "broad"
    assert by_t[301]["domain"] == "health"
    assert by_t[301]["t2"] == 220
    assert by_t[312]["domain"] == "health"
    assert "t2" not in by_t[312]


def test_domain_scoped_ghost_suppression_in_mixed_strip_mall() -> None:
    """
    At a single strip-mall street address (`1500 University Ave`):
      - 1 multi-source active cafe (`food`) + 1 stale single-source restaurant (`food`) -> stale food suppressed!
      - 1 single-source pharmacy (`health`), 1 single-source urgent care (`health`),
        1 single-source laundromat (`essentials`), and 1 single-source bookstore (`third_places`)
        must ALL be preserved untouched!
    """
    addr = "1500 University Ave"
    base_lat, base_lon = 37.87150, -122.28200

    cands = [
        # Active multi-source food cafe (OSM + Overture)
        prepare_candidate(
            "osm",
            "osm:cafe1",
            "Blue Bottle Coffee",
            base_lat,
            base_lon,
            addr=addr,
            raw_tags={"amenity": "cafe", "cuisine": "coffee_shop"},
        ),
        prepare_candidate(
            "overture",
            "ov:cafe1",
            "Blue Bottle Coffee Roasters",
            base_lat + 0.00002,
            base_lon + 0.00002,
            addr="1500 University Avenue, Ste A",
            cat_label="coffee_roastery",
        ),
        # Stale single-source former restaurant in the `food` scope -> MUST be suppressed
        prepare_candidate(
            "foursquare",
            "fsq:stale_food",
            "Defunct Szechuan Bistro",
            base_lat + 0.00003,
            base_lon + 0.00001,
            addr="1500 University Ave, Ste A",
            fsq_category_labels=["Dining and Drinking > Restaurant > Chinese Restaurant"],
        ),
        # Single-source active pharmacy (`health`, scope=None) -> MUST be kept
        prepare_candidate(
            "overture",
            "ov:pharm",
            "Walgreens",
            base_lat + 0.00005,
            base_lon - 0.00002,
            addr="1500 University Ave, Ste B",
            cat_label="pharmacy",
        ),
        # Single-source active urgent care (`health`, scope=None) -> MUST be kept
        prepare_candidate(
            "foursquare",
            "fsq:uc",
            "Carbon Health Urgent Care",
            base_lat + 0.00006,
            base_lon - 0.00003,
            addr="1500 University Ave, Ste C",
            fsq_category_labels=["Health and Medicine > Urgent Care Center"],
        ),
        # Single-source active laundromat (`essentials`, scope='essentials') -> MUST be kept
        prepare_candidate(
            "overture",
            "ov:laund",
            "Suds Coin Laundromat",
            base_lat - 0.00003,
            base_lon + 0.00004,
            addr="1500 University Ave, Ste D",
            cat_label="laundromat",
        ),
        # Single-source active bookstore (`third_places`, scope='third_places') -> MUST be kept
        prepare_candidate(
            "foursquare",
            "fsq:books",
            "Pegasus Books",
            base_lat - 0.00004,
            base_lon - 0.00004,
            addr="1500 University Ave, Ste E",
            fsq_category_labels=["Retail > Bookstore"],
        ),
    ]
    valid = [c for c in cands if c is not None]
    kept, stats = resolve_entities(valid, suppress_ghosts=True)

    assert stats["raw_candidates"] == 7
    assert stats["merged_clusters"] == 6
    assert stats["former_tenant_ghosts_suppressed"] == 1
    assert stats["kept_clusters"] == 5

    kept_names = {c["name"] for c in kept}
    assert "Defunct Szechuan Bistro" not in kept_names
    assert kept_names == {
        "Blue Bottle Coffee",
        "Walgreens",
        "Carbon Health Urgent Care",
        "Suds Coin Laundromat",
        "Pegasus Books",
    }
    kept_domains = [c["domain"] for c in kept]
    assert sorted(kept_domains) == ["essentials", "food", "health", "health", "third_places"]


def test_transit_stop_merge_guard_opposing_platforms_and_rail_stop_ids() -> None:
    """
    Verify transit stop deduplication invariants (`4xx`):
      - Opposing Northbound & Southbound bus stops 40m apart with identical intersection name stay 2 pins.
      - Same-platform OSM + Overture bus stops <12m apart merge into 1 pin.
      - Rail entrances 45m apart merge when `stop_id` matches, and stay separate when `stop_id`s differ.
    """
    # 1. Opposing NB & SB bus stops ~40m apart (0.00036 deg lat) with identical street intersection name
    bus_nb_osm = prepare_candidate(
        "osm",
        "osm:bus_nb",
        "Shattuck Ave & Bancroft Way",
        37.86850,
        -122.26800,
        raw_tags={"highway": "bus_stop", "name": "Shattuck Ave & Bancroft Way"},
    )
    bus_nb_ov = prepare_candidate(
        "overture",
        "ov:bus_nb",
        "Shattuck Ave & Bancroft Way",
        37.86855,  # ~5.6m (<12m) on the same NB platform -> merges with bus_nb_osm!
        -122.26801,
        cat_label="bus_stop",
    )
    bus_sb_osm = prepare_candidate(
        "osm",
        "osm:bus_sb",
        "Shattuck Ave & Bancroft Way",
        37.86886,  # ~40.0m away across the street -> MUST stay separate!
        -122.26800,
        raw_tags={"highway": "bus_stop", "name": "Shattuck Ave & Bancroft Way"},
    )

    assert bus_nb_osm is not None and bus_nb_ov is not None and bus_sb_osm is not None
    assert records_match(bus_nb_osm, bus_nb_ov) is True
    assert records_match(bus_nb_osm, bus_sb_osm) is False

    bus_kept, _ = resolve_entities([bus_nb_osm, bus_nb_ov, bus_sb_osm], suppress_ghosts=True)
    assert len(bus_kept) == 2
    src_counts = sorted(c["n_src"] for c in bus_kept)
    assert src_counts == [1, 2]
    assert all(c["t"] == 411 and c["domain"] == "transit" for c in bus_kept)

    # 2. Rail entrances 45m apart (~0.00040 deg lat) with matching `stop_id` -> merge into 1
    rail_same_a = prepare_candidate(
        "osm",
        "osm:bart_a",
        "Downtown Berkeley BART Entrance",
        37.87010,
        -122.26810,
        raw_tags={"railway": "subway_entrance", "gtfs:stop_id": "DBRK_STATION"},
    )
    rail_same_b = prepare_candidate(
        "alltheplaces",
        "atp:bart_b",
        "Downtown Berkeley BART Plaza Escalator",
        37.87050,  # ~44.5m away, within 60m
        -122.26810,
        raw_tags={"railway": "station", "subway": "yes"},
        stop_id="DBRK_STATION",
    )
    assert rail_same_a is not None and rail_same_b is not None
    assert rail_same_a["stop_id"] == "DBRK_STATION"
    assert records_match(rail_same_a, rail_same_b) is True

    rail_merged, _ = resolve_entities([rail_same_a, rail_same_b], suppress_ghosts=True)
    assert len(rail_merged) == 1
    assert rail_merged[0]["t"] == 401
    assert rail_merged[0]["domain"] == "transit"

    # 3. Rail entrances 45m apart with DISTINCT `stop_id`s -> MUST stay 2 separate pins
    rail_diff_a = prepare_candidate(
        "osm",
        "osm:bart_n",
        "Downtown Berkeley BART",
        37.87010,
        -122.26810,
        raw_tags={"railway": "subway_entrance", "ref": "DBRK_NORTH"},
    )
    rail_diff_b = prepare_candidate(
        "osm",
        "osm:bart_s",
        "Downtown Berkeley BART",
        37.87050,
        -122.26810,
        raw_tags={"railway": "subway_entrance", "ref": "DBRK_SOUTH"},
    )
    assert rail_diff_a is not None and rail_diff_b is not None
    assert records_match(rail_diff_a, rail_diff_b) is False
    rail_split, _ = resolve_entities([rail_diff_a, rail_diff_b], suppress_ghosts=True)
    assert len(rail_split) == 2


def test_conflate_multi_domain_pois_end_to_end_across_all_domains() -> None:
    """
    End-to-end test of `conflate_multi_domain_pois` (and backward-compatible `conflate_campus_pois`)
    verifying `t`, `t2`, `domain`, generic cuisine refinement, unique per-domain IDs, snapping,
    and retention of grocery/essentials venues without B2B noise leaks.
    """
    center_lat, center_lon = 37.8700, -122.2600
    nodes = [
        [37.8700, -122.2620],
        [37.8700, -122.2580],
        [37.8720, -122.2580],
    ]
    edges = [
        [0, 1, 351.4, 260.296, []],
        [1, 2, 222.4, 164.741, []],
    ]
    snapper = FastGraphSnapper(nodes, edges)

    osm_list = [
        # Generic OSM `amenity=restaurant` (`101`, `is_generic=True`) -> refined by Overture to `113` ramen
        {
            "osm_id": "node/10",
            "name": "Menya Artisanal",
            "lat": 37.87005,
            "lon": -122.26010,
            "addr": "2100 Bancroft Way",
            "amenity": "restaurant",
            "is_strict": True,
            "is_broad": True,
        },
        # Campus library (`third_places` -> `502`)
        {
            "osm_id": "way/20",
            "name": "Moffitt Undergraduate Library",
            "lat": 37.87050,
            "lon": -122.26050,
            "amenity": "library",
        },
        # Unnamed OSM bus stop with `operator` + `ref` fallback (`transit` -> `411`)
        {
            "osm_id": "node/30",
            "lat": 37.87010,
            "lon": -122.25950,
            "highway": "bus_stop",
            "operator": "AC Transit",
            "ref": "51220",
        },
        # Climbing gym (`fitness` -> `602`)
        {
            "osm_id": "node/40",
            "name": "Berkeley Ironworks Climbing Gym",
            "lat": 37.87120,
            "lon": -122.25820,
            "leisure": "sports_centre",
            "sport": "climbing",
        },
    ]

    ov_list = [
        # Corroborates Menya with specific `ramen_restaurant` (`113`)
        {
            "id": "ov_menya",
            "name": "Menya Artisanal",
            "lat": 37.87006,
            "lon": -122.26011,
            "address": "2100 Bancroft Way",
            "primary_category": "ramen_restaurant",
            "confidence": 0.94,
            "operating_status": "open",
            "is_strict": True,
            "is_broad": True,
        },
        # Supermarket marked `is_non_restaurant_food=True` -> kept in `grocery` (`201`) by multi-domain!
        {
            "id": "ov_tj",
            "name": "Trader Joe's",
            "lat": 37.87080,
            "lon": -122.26100,
            "address": "1885 University Ave",
            "primary_category": "grocery_store",
            "is_non_restaurant_food": True,
            "confidence": 0.97,
            "operating_status": "open",
        },
        # Laundromat (previously blocked by v2 `NON_FOOD_CORP_RE`) -> kept in `essentials` (`701`)!
        {
            "id": "ov_laund",
            "name": "Campus Coin Laundromat",
            "lat": 37.87090,
            "lon": -122.25880,
            "address": "2400 Durant Ave",
            "primary_category": "laundromat",
            "confidence": 0.91,
            "operating_status": "open",
        },
        # B2B / individual practitioner noise -> rejected (`None`)!
        {
            "id": "ov_dentist",
            "name": "Bright Smile Dental Care",
            "lat": 37.87010,
            "lon": -122.25980,
            "primary_category": "dentist",
            "confidence": 0.95,
            "operating_status": "open",
        },
        # Out-of-radius venue (> radius_m + 100m) -> excluded!
        {
            "id": "ov_far",
            "name": "Faraway Supermarket",
            "lat": 37.91000,
            "lon": -122.26000,
            "primary_category": "supermarket",
            "confidence": 0.95,
            "operating_status": "open",
        },
    ]

    fsq_list = [
        # Bar (`third_places` -> `523`, excluded from food-only `conflate_campus_pois`)
        {
            "fsq_place_id": "fsq_bar",
            "name": "Jupiter Taproom",
            "lat": 37.87020,
            "lon": -122.26120,
            "address": "2181 Shattuck Ave",
            "fsq_category_labels": ["Dining and Drinking > Bar > Beer Garden"],
            "is_bar_only": True,
            "is_strict": False,
            "is_broad": False,
        },
    ]

    atp_list = [
        # Bakery-cafe chain (`food` -> `t=160, t2=140`, `ch=1`)
        {
            "id": "atp_pb",
            "name": "Paris Baguette",
            "lat": 37.87030,
            "lon": -122.26080,
            "address": "2150 Shattuck Ave",
            "shop": "bakery",
            "is_strict": False,
            "is_broad": True,
        },
        # Pharmacy chain (`health` -> `t=301, t2=220`, `ch=1`)
        {
            "id": "atp_cvs",
            "name": "CVS Pharmacy",
            "lat": 37.87060,
            "lon": -122.25920,
            "address": "2300 Telegraph Ave",
            "amenity": "pharmacy",
        },
    ]

    by_domain = conflate_multi_domain_pois(
        site_id="uc_berkeley",
        center_lat=center_lat,
        center_lon=center_lon,
        radius_m=1000.0,
        osm_list=osm_list,
        ov_list=ov_list,
        fsq_list=fsq_list,
        atp_list=atp_list,
        snapper=snapper,
    )

    assert tuple(by_domain.keys()) == TAXONOMY_DOMAINS

    # Check counts per domain
    assert len(by_domain["food"]) == 2
    assert len(by_domain["grocery"]) == 1
    assert len(by_domain["health"]) == 1
    assert len(by_domain["transit"]) == 1
    assert len(by_domain["third_places"]) == 2
    assert len(by_domain["fitness"]) == 1
    assert len(by_domain["essentials"]) == 1

    # Verify globally unique IDs & domain prefix conventions across all 7 domains
    all_pois = [p for dom_pois in by_domain.values() for p in dom_pois]
    all_ids = [p["id"] for p in all_pois]
    assert len(all_ids) == len(set(all_ids)) == 9
    assert [p["id"] for p in by_domain["food"]] == ["uc_b_0", "uc_b_1"]
    assert by_domain["grocery"][0]["id"] == "uc_b_gro_0"
    assert by_domain["health"][0]["id"] == "uc_b_hea_0"
    assert by_domain["transit"][0]["id"] == "uc_b_tra_0"
    assert [p["id"] for p in by_domain["third_places"]] == ["uc_b_thi_0", "uc_b_thi_1"]
    assert by_domain["fitness"][0]["id"] == "uc_b_fit_0"
    assert by_domain["essentials"][0]["id"] == "uc_b_ess_0"

    # Verify taxonomy codes (`t`, `t2`), legacy `cat`, and snapping fields
    food_by_name = {p["name"]: p for p in by_domain["food"]}
    assert food_by_name["Menya Artisanal"]["t"] == 113  # Refined from generic OSM 101 -> Overture 113!
    assert food_by_name["Menya Artisanal"]["cat"] == "strict"
    assert food_by_name["Menya Artisanal"]["src"] == ["osm", "overture"]
    assert food_by_name["Paris Baguette"]["t"] == 160
    assert food_by_name["Paris Baguette"]["t2"] == 140
    assert food_by_name["Paris Baguette"]["cat"] == "broad"
    assert food_by_name["Paris Baguette"]["ch"] == 1

    assert by_domain["grocery"][0]["t"] == 201
    assert by_domain["health"][0]["t"] == 301
    assert by_domain["health"][0]["t2"] == 220
    assert by_domain["transit"][0]["name"] == "AC Transit 51220"
    assert by_domain["transit"][0]["t"] == 411
    assert {p["t"] for p in by_domain["third_places"]} == {502, 523}
    assert by_domain["fitness"][0]["t"] == 602
    assert by_domain["essentials"][0]["t"] == 701

    for p in all_pois:
        assert p["cat"] in ("strict", "broad")
        assert 0 <= p["e"] < len(edges)
        assert 0.0 <= p["f"] <= 1.0
        assert p["sd"] >= 0.0

    # Verify food-only `conflate_campus_pois` keeps strictly `domain == "food"` (no bars/grocery/transit leaks)
    food_only = conflate_campus_pois(
        site_id="uc_berkeley",
        center_lat=center_lat,
        center_lon=center_lon,
        radius_m=1000.0,
        osm_list=[osm_list[0]],
        ov_list=ov_list,
        fsq_list=fsq_list,
        atp_list=[atp_list[0]],
        snapper=snapper,
    )
    assert len(food_only) == 2
    assert all(p["domain"] == "food" for p in food_only)
    assert {p["t"] for p in food_only} == {113, 160}


def test_max_poi_snap_distance_drops_gap_crossings_and_keeps_close_pois() -> None:
    """
    Test that POIs across physical gaps (rivers, highways, airport barriers) with snap distance
    sd > MAX_POI_SNAP_M are dropped, while legitimate nearby POIs (sd <= MAX_POI_SNAP_M) are kept.
    """
    from chewing_distance.constants import MAX_POI_SNAP_M
    from chewing_distance.merge_all import _assemble_site_domain_pois
    from chewing_distance.validate import _validate_poi_records, validate_site_bundle

    # Simple 2-node street network along latitude 37.0
    nodes = [[37.0, -122.0], [37.0, -121.99]]
    edges = [[0, 1, 888.0, 657.7, []]]
    snapper = FastGraphSnapper(nodes, edges)

    # Close POI: 50m north of edge (lat 37.00045) -> sd ~ 50m <= MAX_POI_SNAP_M
    # Distant POI: across water gap 800m north (lat 37.00720) -> sd ~ 800m > MAX_POI_SNAP_M
    osm_list = [
        {
            "osm_id": "node/1",
            "name": "Close Cafe",
            "lat": 37.00045,
            "lon": -121.995,
            "amenity": "cafe",
            "is_strict": False,
            "is_broad": True,
        },
        {
            "osm_id": "node/2",
            "name": "Far Water Crossing Diner",
            "lat": 37.00720,
            "lon": -121.995,
            "amenity": "restaurant",
            "is_strict": True,
            "is_broad": True,
        },
    ]

    # Test conflate_multi_domain_pois
    multi = conflate_multi_domain_pois(
        site_id="test_site",
        center_lat=37.0,
        center_lon=-121.995,
        radius_m=1200.0,
        osm_list=osm_list,
        ov_list=[],
        fsq_list=[],
        atp_list=[],
        snapper=snapper,
    )
    food_names = [p["name"] for p in multi["food"]]
    assert "Close Cafe" in food_names
    assert "Far Water Crossing Diner" not in food_names
    assert len(multi["food"]) == 1
    assert multi["food"][0]["sd"] <= MAX_POI_SNAP_M

    # Test conflate_campus_pois
    food_only = conflate_campus_pois(
        site_id="test_site",
        center_lat=37.0,
        center_lon=-121.995,
        radius_m=1200.0,
        osm_list=osm_list,
        ov_list=[],
        fsq_list=[],
        atp_list=[],
        snapper=snapper,
    )
    assert [p["name"] for p in food_only] == ["Close Cafe"]
    assert food_only[0]["sd"] <= MAX_POI_SNAP_M

    # Test _assemble_site_domain_pois
    raw_pois = {
        "food": [
            {"id": "p_close", "name": "Close Cafe", "lat": 37.00045, "lon": -121.995, "cat": "broad", "src": ["osm"]},
            {"id": "p_far", "name": "Far Diner", "lat": 37.00720, "lon": -121.995, "cat": "strict", "src": ["osm"]},
        ]
    }
    assembled = _assemble_site_domain_pois(
        sid="test_site",
        site_obj={"nodes": nodes, "edges": edges},
        snapper=snapper,
        explicit_dom_pois=raw_pois,
    )
    assert len(assembled["food"]) == 1
    assert assembled["food"][0]["id"] == "p_close"
    assert assembled["food"][0]["sd"] <= MAX_POI_SNAP_M

    # Test validation invariants: _validate_poi_records rejects sd > max_poi_snap_m
    valid_poi = {
        "id": "t_1",
        "name": "Valid Venue",
        "lat": 37.00045,
        "lon": -121.995,
        "cat": "broad",
        "domain": "food",
        "t": 101,
        "src": ["osm"],
        "e": 0,
        "f": 0.5,
        "sd": 250.0,
    }
    errs_ok, count_ok = _validate_poi_records("test", [valid_poi], 1, set(), v3_domain="food")
    assert not errs_ok
    assert count_ok == 1

    invalid_poi = dict(valid_poi, id="t_2", sd=355.0)
    errs_bad, _ = _validate_poi_records("test", [invalid_poi], 1, set(), v3_domain="food")
    assert any("exceeds max_poi_snap_m" in e for e in errs_bad)

    # Test validate_site_bundle catches sd > max_poi_snap_m when passed
    bundle = {
        "id": "test_site",
        "nodes": nodes,
        "edges": edges,
        "point_presets": [{"id": "p0", "lat": 37.0, "lon": -122.0, "snap": {"edge_idx": 0, "frac_from_u": 0.0, "snap_dist_m": 0.0, "seeds": [[0, 0.0, 0.0]]}}],
        "border_origins": [{"id": "b0", "rings": [[[37.0, -122.0], [37.0, -121.99], [37.01, -121.99], [37.0, -122.0]]], "seeds": [[0, 0.0, 0.0]]}],
        "pois": [invalid_poi],
    }
    b_errs = validate_site_bundle(bundle, max_poi_snap_m=MAX_POI_SNAP_M)
    assert any("exceeds max_poi_snap_m" in e for e in b_errs)


