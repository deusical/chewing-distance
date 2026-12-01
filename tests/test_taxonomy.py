"""Unit and real-cache integration tests for the 3-level POI taxonomy & conflation guards."""

from __future__ import annotations

import itertools
import json
import os
import re
from pathlib import Path
from typing import Any

import pytest

from chewing_distance.conflation import NON_FOOD_CORP_RE
from chewing_distance.taxonomy import (
    DEFAULT_TAXONOMY_PATH,
    _SBA_LOAN_NAME_RE,
    all_taxonomy_types,
    are_transit_stops_mergeable,
    are_types_merge_compatible,
    classify_foursquare,
    classify_osm_tags,
    classify_overture,
    code_to_legacy_cat,
    get_type_by_code,
    get_type_by_path,
    ghost_suppression_scope_key,
    load_taxonomy_manifest,
    parse_lens_query,
    poi_matches_lens,
    resolve_cluster_taxonomy,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


def _artifact_roots() -> list[Path]:
    """Use checked-out artifacts, plus an explicitly configured shared cache."""
    roots = [REPO_ROOT / "pipeline"]
    if shared := os.environ.get("CD_SHARED_PIPELINE_DIR"):
        roots.append(Path(shared).expanduser())
    return roots


def _find_optional_artifact(rel_under_pipeline: str) -> Path | None:
    """Locate an optional, gitignored cache or batch artifact."""
    for root in _artifact_roots():
        p = root / rel_under_pipeline
        if p.exists():
            return p
    return None


def _find_optional_osm_cache_files() -> list[Path]:
    """Locate cached `osm_food_*.json` files if available locally."""
    for root in _artifact_roots():
        base = root / "cache"
        if base.is_dir():
            files = sorted(base.glob("osm_food_*.json"))
            if files:
                return files
    return []


# ---------------------------------------------------------------------------
# 1. Schema & Hierarchy Invariants (`taxonomy.json`)
# ---------------------------------------------------------------------------


def test_taxonomy_manifest_schema_and_hierarchy_invariants() -> None:
    manifest = load_taxonomy_manifest()
    assert DEFAULT_TAXONOMY_PATH.is_file()
    assert manifest["schema_version"] == "1.0"
    assert manifest["legacy_aliases"] == {"broad": "food", "strict": "food.meals"}

    expected_domains = [
        ("food", 1, "food"),
        ("grocery", 2, "grocery"),
        ("health", 3, None),
        ("transit", 4, None),
        ("third_places", 5, "third_places"),
        ("fitness", 6, "fitness"),
        ("essentials", 7, "essentials"),
    ]
    domains = manifest["domains"]
    assert [(d["domain"], d["domain_code"], d["ghost_suppression_scope"]) for d in domains] == expected_domains

    seen_codes: set[int] = set()
    seen_paths: set[str] = set()
    seen_groups: set[str] = set()

    for dom in domains:
        d_slug = dom["domain"]
        d_code = dom["domain_code"]
        lo, hi = dom["code_range"]
        assert (lo, hi) == (d_code * 100, d_code * 100 + 99)
        assert dom["groups"], f"Domain {d_slug} must have at least one group"

        for grp in dom["groups"]:
            g_slug = grp["group"]
            g_path = grp["path"]
            assert g_path == f"{d_slug}.{g_slug}"
            assert g_path not in seen_groups
            seen_groups.add(g_path)
            assert grp["types"], f"Group {g_path} must have at least one leaf type"

            for t in grp["types"]:
                code = t["code"]
                assert isinstance(code, int)
                assert lo <= code <= hi, f"Code {code} outside {d_slug} range [{lo}, {hi}]"
                assert code not in seen_codes, f"Duplicate taxonomy code {code}"
                seen_codes.add(code)

                expected_path = f"{d_slug}.{g_slug}.{t['type']}"
                assert t["path"] == expected_path
                assert t["domain"] == d_slug
                assert t["group"] == g_slug
                assert t["label"].strip()
                assert expected_path not in seen_paths, f"Duplicate path {expected_path}"
                seen_paths.add(expected_path)

                if d_slug == "food":
                    if g_slug == "meals":
                        assert t["legacy_cat"] == "strict"
                    else:
                        assert t["legacy_cat"] == "broad"
                else:
                    assert t["legacy_cat"] is None

    # Verify required groups & fine-type granularity
    expected_groups = {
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
    }
    assert seen_groups == expected_groups

    meal_codes = parse_lens_query("food.meals")
    assert 25 <= len(meal_codes) <= 30

    types_tuple = all_taxonomy_types()
    assert len(types_tuple) == len(seen_codes)
    for tt in types_tuple:
        assert get_type_by_code(tt.code) == tt
        assert get_type_by_path(tt.path) == tt
        assert code_to_legacy_cat(tt.code) == tt.legacy_cat


# ---------------------------------------------------------------------------
# 2. Exact 3-Level Leaf Classification & Edge-Case Guards
# ---------------------------------------------------------------------------


def test_canonical_leaf_classifications_across_sources() -> None:
    # Paris Baguette -> `food.sweet.bakery` across OSM, FSQ, and even mis-tagged Overture `restaurant`/`cafe`
    pb_osm = classify_osm_tags({"shop": "bakery"}, name="Paris Baguette")
    pb_ov_mis = classify_overture("restaurant", ("food_and_drink", "restaurant"), name="Paris Baguette")
    pb_fsq = classify_foursquare(
        ["Dining and Drinking > Bakery", "Dining and Drinking > Cafe, Coffee, and Tea House > Café"],
        name="Paris Baguette",
    )
    assert pb_osm is not None and pb_osm.path == "food.sweet.bakery"
    assert pb_ov_mis is not None and pb_ov_mis.path == "food.sweet.bakery"
    assert pb_fsq is not None and pb_fsq.path == "food.sweet.bakery"

    # Boba -> `food.boba.bubble_tea` (including CJK-only & cafe-tagged boba shops)
    boba_osm = classify_osm_tags({"amenity": "cafe", "cuisine": "bubble_tea"}, name="Gong Cha")
    boba_cjk = classify_osm_tags({"shop": "tea"}, name="喜茶")
    boba_ov = classify_overture("bubble_tea_shop", name="Tiger Sugar")
    boba_fsq = classify_foursquare(
        ["Dining and Drinking > Cafe, Coffee, and Tea House > Bubble Tea Shop"],
        name="Sharetea",
    )
    for m in (boba_osm, boba_cjk, boba_ov, boba_fsq):
        assert m is not None and m.path == "food.boba.bubble_tea" and m.code == 150

    # Ramen -> `food.meals.ramen_noodles`
    ramen_osm = classify_osm_tags({"amenity": "restaurant", "cuisine": "ramen"}, name="Ippudo")
    ramen_ov = classify_overture("ramen_restaurant", name="Marugame Udon & Ramen")
    ramen_fsq = classify_foursquare(
        ["Dining and Drinking > Restaurant > Asian Restaurant > Japanese Restaurant > Ramen Restaurant"],
        name="Menya Ultra",
    )
    for m in (ramen_osm, ramen_ov, ramen_fsq):
        assert m is not None and m.path == "food.meals.ramen_noodles" and m.code == 113

    # Trader Joe's -> `grocery.supermarket.supermarket` (full-line supermarket)
    tj_osm = classify_osm_tags({"shop": "supermarket"}, name="Trader Joe's")
    tj_ov = classify_overture("grocery_store", name="Trader Joe's")
    tj_fsq = classify_foursquare(["Retail > Food and Beverage Retail > Supermarket"], name="Trader Joe's")
    for m in (tj_osm, tj_ov, tj_fsq):
        assert m is not None and m.path == "grocery.supermarket.supermarket" and m.code == 201

    # H Mart & CJK supermarkets -> `grocery.specialty.asian_supermarket`
    hm_osm = classify_osm_tags({"shop": "supermarket"}, name="H Mart")
    hm_cjk = classify_osm_tags({"shop": "supermarket"}, name="大華超級市場")
    hm_ov = classify_overture("supermarket", name="H Mart")
    hm_fsq = classify_foursquare(["Retail > Food and Beverage Retail > Supermarket"], name="99 Ranch Market")
    for m in (hm_osm, hm_cjk, hm_ov, hm_fsq):
        assert m is not None and m.path == "grocery.specialty.asian_supermarket" and m.code == 210

    # BART Station -> `transit.rail.subway_metro_station`
    bart_osm = classify_osm_tags(
        {"railway": "station", "network": "BART"},
        name="Downtown Berkeley BART Station",
    )
    bart_ov = classify_overture("train_station", name="Downtown Berkeley BART Station")
    bart_fsq = classify_foursquare(
        ["Travel and Transportation > Transport Hub > Metro Station"],
        name="12th St/Oakland City Center BART Station",
    )
    for m in (bart_osm, bart_ov, bart_fsq):
        assert m is not None and m.path == "transit.rail.subway_metro_station" and m.code == 401

    # Planet Fitness -> `fitness.gym.fitness_center_gym`
    pf_osm = classify_osm_tags({"leisure": "fitness_centre"}, name="Planet Fitness")
    pf_ov = classify_overture("gym", name="Planet Fitness")
    pf_fsq = classify_foursquare(["Sports and Recreation > Gym and Studio > Gym"], name="Planet Fitness")
    for m in (pf_osm, pf_ov, pf_fsq):
        assert m is not None and m.path == "fitness.gym.fitness_center_gym" and m.code == 601

    # Bouldering Gym -> `fitness.gym.climbing_gym` (even when Overture/FSQ only tags generic `gym`)
    bg_osm = classify_osm_tags({"leisure": "sports_centre", "sport": "climbing"}, name="Pacific Pipe Bouldering Gym")
    bg_ov = classify_overture("gym", name="Brooklyn Boulders")
    bg_fsq = classify_foursquare(["Sports and Recreation > Gym and Studio > Gym"], name="Austin Bouldering Project")
    for m in (bg_osm, bg_ov, bg_fsq):
        assert m is not None and m.path == "fitness.gym.climbing_gym" and m.code == 602

    # Bars & Nightlife -> `third_places.entertainment.bar_pub_nightlife` (`523`, legacy_cat=None)
    bar_osm = classify_osm_tags({"amenity": "bar"}, name="Jupiter Taproom")
    bar_ov = classify_overture("cocktail_bar", name="Death & Co")
    bar_fsq = classify_foursquare(["Dining and Drinking > Bar > Dive Bar"], name="Kip's Bar")
    for m in (bar_osm, bar_ov, bar_fsq):
        assert m is not None and m.path == "third_places.entertainment.bar_pub_nightlife" and m.legacy_cat is None

    # Additional coverage across coffee, sweets, specialty grocers, third places & essentials
    roaster = classify_osm_tags({"amenity": "cafe"}, name="Blue Bottle Coffee Roasters")
    assert roaster is not None and roaster.path == "food.coffee.espresso_roaster"

    patisserie = classify_overture("patisserie_cake_shop", name="Lady M Cake Boutique")
    assert patisserie is not None and patisserie.path == "food.sweet.patisserie"

    froyo = classify_osm_tags({"amenity": "ice_cream", "cuisine": "frozen_yogurt"}, name="Yogurtland")
    assert froyo is not None and froyo.path == "food.sweet.frozen_yogurt"

    indian_mkt = classify_osm_tags({"shop": "supermarket"}, name="Patel Brothers")
    latino_mkt = classify_overture("supermarket", name="Vallarta Supermarket")
    bodega = classify_osm_tags({"shop": "convenience"}, name="Sunny Corner Bodega")
    assert indian_mkt is not None and indian_mkt.path == "grocery.specialty.indian_grocer"
    assert latino_mkt is not None and latino_mkt.path == "grocery.specialty.latino_market"
    assert bodega is not None and bodega.path == "grocery.convenience.bodega_corner_store"

    campus_lib = classify_osm_tags({"amenity": "library"}, name="Moffitt Undergraduate Library")
    pub_lib = classify_osm_tags({"amenity": "library"}, name="Berkeley Public Library")
    shuttle = classify_osm_tags({"highway": "bus_stop"}, name="Bear Transit Campus Shuttle")
    bikeshare = classify_osm_tags({"amenity": "bicycle_rental"}, name="Bay Wheels")
    laundromat = classify_overture("laundromat", name=" Suds Coin Laundry")
    assert campus_lib is not None and campus_lib.path == "third_places.study_culture.campus_library"
    assert pub_lib is not None and pub_lib.path == "third_places.study_culture.public_library"
    assert shuttle is not None and shuttle.path == "transit.bus.campus_shuttle_stop"
    assert bikeshare is not None and bikeshare.path == "transit.micromobility.bikeshare_dock"
    assert laundromat is not None and laundromat.path == "essentials.daily.laundromat_dry_cleaner"


def test_target_starbucks_cvs_and_grocery_fuel_traps() -> None:
    # 1. Target (7xx) + in-store Starbucks (1xx) + in-store CVS Pharmacy (3xx) + Target Optical (3xx)
    target = classify_osm_tags({"shop": "department_store"}, name="Target")
    target_as_supermarket = classify_osm_tags({"shop": "supermarket"}, name="Target Store #1420")
    sbux_in_target = classify_osm_tags({"amenity": "cafe", "cuisine": "coffee_shop"}, name="Starbucks at Target")
    cvs_in_target = classify_osm_tags({"amenity": "pharmacy"}, name="CVS Pharmacy")
    optical_in_target = classify_osm_tags({"shop": "optician"}, name="Target Optical")

    assert target is not None and target.path == "essentials.daily.general_merchandise_target" and target.code == 706
    assert target_as_supermarket is not None and target_as_supermarket.code == 706
    assert sbux_in_target is not None and sbux_in_target.path == "food.coffee.coffee_shop" and sbux_in_target.code == 140
    assert cvs_in_target is not None and cvs_in_target.path == "health.pharmacy.pharmacy_drugstore" and cvs_in_target.code == 301
    assert optical_in_target is not None and optical_in_target.path == "health.care.optician" and optical_in_target.code == 312

    co_located_codes = [target.code, sbux_in_target.code, cvs_in_target.code, optical_in_target.code]
    for ca, cb in itertools.permutations(co_located_codes, 2):
        assert are_types_merge_compatible(ca, cb) is False, f"Expected {ca} and {cb} to be merge-incompatible"

    # 2. Compound `amenity=fuel` + `shop=convenience` -> `grocery.convenience.gas_station_mart` (NOT supermarket)
    fuel_mart = classify_osm_tags({"amenity": "fuel", "shop": "convenience"}, name="Shell Food Mart")
    wawa_urban = classify_osm_tags({"shop": "convenience"}, name="Wawa")
    wawa_fuel = classify_osm_tags({"amenity": "fuel", "shop": "convenience"}, name="Wawa")
    seven_eleven = classify_overture("grocery_store", name="7-Eleven")
    safeway = classify_osm_tags({"shop": "supermarket"}, name="Safeway")
    safeway_fuel = classify_osm_tags({"amenity": "fuel"}, name="Safeway Fuel Station")

    assert fuel_mart is not None and fuel_mart.path == "grocery.convenience.gas_station_mart" and fuel_mart.code == 222
    assert wawa_urban is not None and wawa_urban.path == "grocery.convenience.convenience_store" and wawa_urban.code == 220
    assert wawa_fuel is not None and wawa_fuel.path == "grocery.convenience.gas_station_mart" and wawa_fuel.code == 222
    assert seven_eleven is not None and seven_eleven.path == "grocery.convenience.convenience_store"
    assert safeway is not None and safeway.code == 201
    assert safeway_fuel is not None and safeway_fuel.code == 222

    # Gas station mart must NEVER merge with supermarket or specialty grocer
    assert are_types_merge_compatible(safeway_fuel.code, safeway.code) is False
    assert are_types_merge_compatible(222, 210) is False
    # Convenience store <-> gas station mart and supermarket <-> specialty grocer remain compatible
    assert are_types_merge_compatible(220, 222) is True
    assert are_types_merge_compatible(201, 210) is True

    # 3. Walgreens / CVS -> `health.pharmacy.pharmacy_drugstore` (with t2 convenience=220, NEVER supermarket)
    walgreens_conv = classify_osm_tags({"shop": "convenience"}, name="Walgreens")
    cvs_fsq_grocery = classify_foursquare(
        ["Retail > Food and Beverage Retail > Grocery Store", "Health and Medicine > Pharmacy"],
        name="CVS/pharmacy",
    )
    walgreens_ov = classify_overture("convenience_store", name="Walgreens")
    for m in (walgreens_conv, cvs_fsq_grocery, walgreens_ov):
        assert m is not None
        assert m.path == "health.pharmacy.pharmacy_drugstore"
        assert m.code == 301
        assert m.secondary_code == 220
        assert m.secondary_path == "grocery.convenience.convenience_store"


def test_b2b_and_practitioner_noise_rejection() -> None:
    # Individual doctors, dentists, lawyers, real estate, wholesalers must return None
    assert classify_overture("dentist", ("health_and_medical",), name="Bright Smile Dental Care") is None
    assert classify_overture("doctor", ("health_and_medical",), name="John Smith, MD") is None
    assert classify_overture("real_estate_agent", name="Campus Realty Group LLC") is None
    assert classify_overture("lawyer", name="Law Offices of Jane Doe") is None
    assert classify_overture("food_wholesaler", name="Metro Restaurant Supply") is None
    assert classify_overture("chinese_restaurant", name="Acupuncture and Chinese Medicine") is None
    assert classify_osm_tags({"amenity": "dentist"}, name="University Orthodontics") is None
    assert classify_osm_tags({"amenity": "doctors"}, name="Dr. Robert Chen, MD") is None
    assert classify_foursquare(["Health and Medicine > Physician > Doctor's Office"], name="Family Practice Associates") is None

    # Legitimate student health clinics & urgent care centers ARE retained
    tang = classify_osm_tags({"amenity": "clinic"}, name="University Health Services Tang Center")
    citymd = classify_overture("medical_center", name="CityMD Urgent Care")
    assert tang is not None and tang.path == "health.care.campus_health_clinic"
    assert citymd is not None and citymd.path == "health.care.urgent_care"


def test_transit_compatibility_and_ghost_suppression_scopes() -> None:
    # Transit (`4xx`) must ALWAYS return False in `are_types_merge_compatible`
    for code in (401, 402, 403, 410, 411, 412, 420, 421):
        assert are_types_merge_compatible(code, code) is False
        assert ghost_suppression_scope_key(code) is None

    # Dedicated transit platform / stop-ID guard
    assert are_transit_stops_mergeable(411, 411, dist_m=8.5) is True
    assert are_transit_stops_mergeable(411, 411, dist_m=45.0) is False
    assert are_transit_stops_mergeable(411, 411, dist_m=45.0, stop_id_a="51220", stop_id_b="51220") is True
    assert are_transit_stops_mergeable(411, 411, dist_m=45.0, stop_id_a="51220", stop_id_b="51221") is False
    assert are_transit_stops_mergeable(401, 411, dist_m=5.0) is False

    # Ghost suppression scopes keep medical/retail plazas from suppressing active tenants
    assert ghost_suppression_scope_key(140) == "food"
    assert ghost_suppression_scope_key(201) == "grocery"
    assert ghost_suppression_scope_key(301) is None
    assert ghost_suppression_scope_key(310) is None
    assert ghost_suppression_scope_key(503) == "third_places"
    assert ghost_suppression_scope_key(601) == "fitness"
    assert ghost_suppression_scope_key(706) == "essentials"
    assert ghost_suppression_scope_key(999) is None


def test_resolve_cluster_taxonomy_precedence_and_refinement() -> None:
    # 1. Source precedence: `alltheplaces / osm > foursquare > overture`
    members_prec = [
        {"src": "overture", "primary_category": "bakery", "name": "Blue Danube"},
        {"src": "foursquare", "fsq_category_labels": ["Dining and Drinking > Dessert Shop"], "name": "Blue Danube"},
        {"src": "osm", "amenity": "cafe", "cuisine": "coffee_shop", "name": "Blue Danube"},
    ]
    primary, secondary = resolve_cluster_taxonomy(members_prec)
    assert primary == 140  # OSM `coffee_shop` wins over FSQ & Overture
    assert secondary == 167  # FSQ `dessert_creperie` outranks Overture `bakery` for t2

    # 2. AllThePlaces + OSM top precedence with clean redundant-t2 suppression
    members_pizza = [
        {"src": "overture", "primary_category": "restaurant", "name": "Slice House"},
        {"src": "alltheplaces", "amenity": "fast_food", "cuisine": "pizza", "name": "Slice House"},
    ]
    assert resolve_cluster_taxonomy(members_pizza) == (106, None)

    # 3. Untyped OSM `amenity=restaurant` (`101`, `is_generic=True`) refined within `food.meals` by FSQ/Overture
    members_refine = [
        {"src": "osm", "amenity": "restaurant", "cuisine": "", "name": "Menya"},
        {"src": "overture", "primary_category": "ramen_restaurant", "name": "Menya"},
    ]
    assert resolve_cluster_taxonomy(members_refine) == (113, None)


def test_parse_lens_query_and_legacy_aliases() -> None:
    food_set = parse_lens_query("food")
    meals_set = parse_lens_query("food.meals")
    boba_group = parse_lens_query("food.boba")
    boba_leaf = parse_lens_query("food.boba.bubble_tea")
    supermarket_group = parse_lens_query("grocery.supermarket")

    assert parse_lens_query("broad") == food_set
    assert parse_lens_query("strict") == meals_set
    assert meals_set < food_set
    assert boba_leaf == frozenset({150})
    assert boba_group == frozenset({150, 151})
    assert boba_group < food_set
    assert supermarket_group == frozenset({201})
    assert food_set.isdisjoint(supermarket_group)

    union_set = parse_lens_query("food.coffee, food.boba")
    assert union_set == (parse_lens_query("food.coffee") | boba_group)

    # Secondary type (`t2`) matching (e.g. CVS `301` with `t2=220` convenience)
    conv_lens = parse_lens_query("grocery.convenience")
    assert poi_matches_lens(301, conv_lens, secondary_code=220) is True
    assert poi_matches_lens(301, supermarket_group, secondary_code=220) is False

    with pytest.raises(ValueError, match="Unknown taxonomy lens"):
        parse_lens_query("food.nonexistent_group")
    with pytest.raises(ValueError, match="non-empty"):
        parse_lens_query("   ")


# ---------------------------------------------------------------------------
# 3. Real Cached Data Coverage (>98% on Active Food Records; Skips in CI)
# ---------------------------------------------------------------------------


_SITE_ARRAY_HEADER_RE = re.compile(r'"([a-z0-9_]+)"\s*:\s*\[')


def _decode_complete_site_arrays_from_chunk(chunk: str, max_sites: int = 25) -> list[list[dict[str, Any]]]:
    """
    Fast bounded-memory helper that decodes up to `max_sites` complete `[...]` site arrays
    from a prefix/suffix text slice without loading multi-hundred-MB batch files into RAM.
    """
    decoder = json.JSONDecoder()
    arrays: list[list[dict[str, Any]]] = []
    pos = 0
    while len(arrays) < max_sites:
        m = _SITE_ARRAY_HEADER_RE.search(chunk, pos)
        if m is None:
            break
        arr_start = m.end() - 1
        try:
            arr, end_pos = decoder.raw_decode(chunk, arr_start)
        except json.JSONDecodeError:
            break
        if isinstance(arr, list):
            arrays.append(arr)
        pos = end_pos
    return arrays


def test_real_overture_wave2_cache_coverage() -> None:
    ov_path = _find_optional_artifact("batches_wave2/overture_wave2.json")
    if ov_path is None:
        pytest.skip("Gitignored overture_wave2.json cache not present in this environment")

    with ov_path.open("rb") as fh:
        prefix = fh.read(8 * 1024 * 1024).decode("utf-8", errors="ignore")

    site_arrays = _decode_complete_site_arrays_from_chunk(prefix, max_sites=25)
    food_codes = parse_lens_query("food")
    total = 0
    classified = 0
    in_food_domain = 0

    for recs in site_arrays:
        for r in recs:
            if r.get("is_bar_only") or r.get("is_non_restaurant_food"):
                continue
            nm = (r.get("name") or "").strip()
            if not nm or NON_FOOD_CORP_RE.search(nm) or _SBA_LOAN_NAME_RE.search(nm):
                continue
            total += 1
            hier = (r["basic_category"],) if r.get("basic_category") else ()
            m = classify_overture(r.get("primary_category", ""), hier, nm)
            if m is not None:
                classified += 1
                if m.code in food_codes:
                    in_food_domain += 1

    assert total >= 1500
    assert classified / total > 0.98, f"Overture classification rate {classified}/{total} <= 98%"
    assert in_food_domain / total > 0.98


def test_real_foursquare_and_alltheplaces_wave2_cache_coverage() -> None:
    fa_path = _find_optional_artifact("batches_wave2/fsq_atp_wave2.json")
    if fa_path is None:
        pytest.skip("Gitignored fsq_atp_wave2.json cache not present in this environment")

    food_codes = parse_lens_query("food")
    file_size = fa_path.stat().st_size
    with fa_path.open("rb") as fh:
        fsq_prefix = fh.read(10 * 1024 * 1024).decode("utf-8", errors="ignore")
        tail_bytes = min(file_size, 12 * 1024 * 1024)
        fh.seek(max(0, file_size - tail_bytes))
        atp_tail = fh.read(tail_bytes).decode("utf-8", errors="ignore")

    fsq_arrays = _decode_complete_site_arrays_from_chunk(fsq_prefix, max_sites=25)
    fsq_total = fsq_classified = fsq_food = 0
    for recs in fsq_arrays:
        for r in recs:
            if r.get("is_bar_only") or not r.get("is_broad"):
                continue
            nm = (r.get("name") or "").strip()
            if not nm or NON_FOOD_CORP_RE.search(nm):
                continue
            fsq_total += 1
            m = classify_foursquare(r.get("fsq_category_labels") or (), r.get("fsq_category_ids") or (), nm)
            if m is not None:
                fsq_classified += 1
                if m.code in food_codes:
                    fsq_food += 1

    assert fsq_total >= 1200
    assert fsq_classified / fsq_total > 0.98, f"FSQ classification rate {fsq_classified}/{fsq_total} <= 98%"
    assert fsq_food / fsq_total > 0.98

    atp_marker = atp_tail.find('"alltheplaces"')
    assert atp_marker != -1
    atp_arrays = _decode_complete_site_arrays_from_chunk(atp_tail[atp_marker:], max_sites=60)
    atp_total = atp_classified = 0
    for recs in atp_arrays:
        for r in recs:
            if r.get("is_bar_only") or not r.get("is_broad"):
                continue
            atp_total += 1
            if classify_osm_tags(r, r.get("name") or r.get("brand") or "") is not None:
                atp_classified += 1

    assert atp_total >= 500
    assert atp_classified / atp_total > 0.98, f"ATP classification rate {atp_classified}/{atp_total} <= 98%"


def test_real_osm_food_cache_coverage() -> None:
    osm_files = _find_optional_osm_cache_files()
    if not osm_files:
        pytest.skip("Gitignored osm_food_*.json caches not present in this environment")

    food_codes = parse_lens_query("food")
    total = classified = in_food = 0
    for path in osm_files[:35]:
        for r in json.loads(path.read_text(encoding="utf-8")):
            total += 1
            m = classify_osm_tags(r, r.get("name") or "")
            if m is not None:
                classified += 1
                if m.code in food_codes:
                    in_food += 1

    assert total >= 2000
    assert classified / total > 0.98, f"OSM classification rate {classified}/{total} <= 98%"
    assert in_food / total > 0.98


def test_taxonomy_accuracy_fixes_pr_audit() -> None:
    from chewing_distance.conflation import chain_brand_key, is_chain_venue

    # A. Boba vs Coffee fixes
    # 1. FSQ Coffee Shop -> 140, Cafe -> 142, Tea Room -> 151
    fsq_starbucks = classify_foursquare(
        ["Dining and Drinking > Cafe, Coffee, and Tea House > Coffee Shop"], name="Starbucks"
    )
    assert fsq_starbucks is not None and fsq_starbucks.code == 140

    fsq_cafe = classify_foursquare(
        ["Dining and Drinking > Cafe, Coffee, and Tea House > Cafe"], name="Blue Door Cafe"
    )
    assert fsq_cafe is not None and fsq_cafe.code == 142

    fsq_tea_room = classify_foursquare(
        ["Dining and Drinking > Cafe, Coffee, and Tea House > Tea Room"], name="English Tea Room"
    )
    assert fsq_tea_room is not None and fsq_tea_room.code == 151

    # 2. FSQ Bubble Tea Shop -> 150 with NO spurious 140 secondary
    fsq_boba = classify_foursquare(
        ["Dining and Drinking > Cafe, Coffee, and Tea House > Bubble Tea Shop"], name="Tapioca Spot"
    )
    assert fsq_boba is not None and fsq_boba.code == 150
    assert fsq_boba.secondary_code is None

    # Coffee explicitly in name -> secondary 140
    fsq_boba_coffee = classify_foursquare(
        ["Dining and Drinking > Cafe, Coffee, and Tea House > Bubble Tea Shop"], name="Boba & Coffee Express"
    )
    assert fsq_boba_coffee is not None and fsq_boba_coffee.code == 150
    assert fsq_boba_coffee.secondary_code == 140

    # 3. Anchored the alley
    the_alley_boba = classify_foursquare(
        ["Dining and Drinking > Cafe, Coffee, and Tea House > Bubble Tea Shop"], name="The Alley"
    )
    assert the_alley_boba is not None and the_alley_boba.code == 150

    grill_alley = classify_foursquare(
        ["Dining and Drinking > Restaurant > American Restaurant"], name="The Grill On The Alley"
    )
    assert grill_alley is not None and grill_alley.code == 101

    # 4. Herbalife / nutrition clubs are not boba
    apex_nutr = classify_foursquare(
        ["Dining and Drinking > Cafe, Coffee, and Tea House > Tea Room"], name="Apex Nutrition"
    )
    assert apex_nutr is None or apex_nutr.code != 151

    impact_nutr = classify_overture("tea_room", (), "Impact Nutrition Club")
    assert impact_nutr is None or impact_nutr.code != 151

    # B. Grocery / Supermarket fixes
    # 1. Specialty matching with underscores in hints
    for prim, exp_code in [
        ("butcher_shop", 215),
        ("cheese_shop", 215),
        ("specialty_foods_store", 215),
        ("herb_and_spice_store", 215),
        ("produce_store", 214),
    ]:
        m = classify_overture(prim, (), "Artisan Market")
        assert m is not None and m.code == exp_code, f"{prim} expected {exp_code}, got {m}"

    # Flea & flower markets rejected
    for prim in ("flea_market", "flower_market"):
        assert classify_overture(prim, (), "City Market") is None

    # Smoke / vape / CBD junk dropped from grocery
    assert classify_overture("grocery_store", (), "Vape & Smoke Shop") is None
    assert classify_foursquare(["Retail > Grocery Store"], name="CBD Kratom Smoke Mart") is None

    # Parking garages & tire centers dropped from gas station mart
    assert classify_overture("fueling_station", (), "Joe's Tires") is None
    assert classify_foursquare(["Gas Station"], name="Allston Way Parking Garage") is None

    # Liquor stores -> 220 convenience
    liq = classify_overture("convenience_store", (), "Downtown Liquor & Wine")
    assert liq is not None and liq.code == 220

    # Bodega regex expansion
    for b_name in ("Speedy Food Mart", "University Deli Grocery", "Campus Express Snacks", "Corner Kwik Mart"):
        bm = classify_overture("convenience_store", (), b_name)
        assert bm is not None and bm.code == 221, f"{b_name} expected 221 bodega, got {bm}"

    # Supermarket requirement: unmatched grocery falls to 220
    fsq_gro_generic = classify_foursquare(["Retail > Grocery Store"], name="Main Street Groceries")
    assert fsq_gro_generic is not None and fsq_gro_generic.code == 220

    # Supermarket signals -> 201
    fsq_supermarket = classify_foursquare(["Retail > Supermarket"], name="Neighborhood Supermarket")
    assert fsq_supermarket is not None and fsq_supermarket.code == 201
    assert fsq_supermarket.is_generic is True

    ov_supermarket = classify_overture("supermarket", (), "Independent Supermarket")
    assert ov_supermarket is not None and ov_supermarket.code == 201
    assert ov_supermarket.is_generic is True

    coop = classify_overture("grocery_store", (), "Central Supermarket")
    assert coop is not None and coop.code == 201

    # Generic 201 loses to specific grocery type in cluster resolution
    cluster = [
        {"src": "foursquare", "category_labels": ["Retail > Supermarket"], "name": "Golden Bear Food Center And Spirits"},
        {"src": "overture", "primary_category": "convenience_store", "name": "Golden Bear Food Center And Spirits"},
    ]
    p_code, s_code = resolve_cluster_taxonomy(cluster)
    assert p_code == 220, f"Expected 220, got {p_code}"

    # C. Chain detection for target brands without ATP
    target_chains = [
        "Kroger", "Food Lion", "Harris Teeter", "Stop & Shop",
        "Costco", "Costco Wholesale", "Walgreens", "CVS",
        "CVS Pharmacy", "7-Eleven", "Circle K"
    ]
    for brand_name in target_chains:
        assert is_chain_venue(brand_name, sources=["osm"]) is True, f"{brand_name} should be recognized as a chain"
        key = chain_brand_key(brand_name)
        assert bool(key) and len(key) >= 3, f"{brand_name} should have canonical brand key, got {key}"


def test_regional_supermarket_chains_stay_supermarkets():
    from chewing_distance.taxonomy import classify_overture

    for name in ["Save-A-Lot", "Grocery Outlet Bargain Market", "Food 4 Less", "The Fresh Market", "Weis Markets"]:
        m = classify_overture("grocery_store", None, name)
        assert m is not None and m.code == 201, name
    m = classify_overture("grocery_store", None, "Speedy Mart")
    assert m is not None and m.code != 201


def test_classification_cleanup_pr_fixes():
    from chewing_distance.conflation import prepare_candidate, records_match, resolve_entities
    from chewing_distance.taxonomy import (
        are_transit_stops_mergeable,
        classify_foursquare,
        classify_osm_tags,
        classify_overture,
        resolve_cluster_taxonomy,
    )

    # 1. SBA loan records & government financing program scrapings rejected
    for bad_name in [
        "Djk Associates Llc-sba Small 7a Term",
        "Shahs Halal Food & Products Inc.-sba Small 7a Term",
        "Cromwell Ventures Llc-sba Small 7a Term",
        "Ag Enterprises Inc-sba Small 7a Term",
        "Center For Survivor Agency And Justice-sba Small 7a Term",
    ]:
        assert classify_overture("restaurant", (), bad_name) is None, bad_name
        assert classify_overture("grocery_store", (), bad_name) is None, bad_name
        assert classify_foursquare(["Retail > Grocery Store"], name=bad_name) is None, bad_name

    # 2. Industrial wholesale/manufacturing and corporate B2B shells rejected
    for b2b_name in [
        "China Sourcing Inc",
        "Tootsie Roll Industries",
        "Premier Snack Distributors",
        "Union Wholesale Food Company",
    ]:
        assert classify_overture("grocery_store", (), b2b_name) is None, b2b_name
        assert classify_osm_tags({"shop": "supermarket"}, name=b2b_name) is None, b2b_name

    # 3. False-positive protection for legitimate venues
    # K.C.'s Pastries, Inc. stays a bakery (160)
    kc = classify_overture("bakery", (), "K.C.'s Pastries, Inc.")
    assert kc is not None and kc.code == 160

    # Wholesale clubs stay valid
    costco = classify_overture("supermarket", (), "Costco Wholesale")
    assert costco is not None and costco.code == 706
    sams = classify_osm_tags({"shop": "wholesale"}, name="Sam's Club")
    assert sams is not None and sams.code == 706

    # Barberitos (Mexican / restaurant) - stays valid, not dropped as barber
    barberitos = classify_overture("restaurant", (), "Barberitos Southwestern Grille & Cantina")
    assert barberitos is not None and barberitos.domain == "food"

    # PizzaStudio (stays valid in food, not dropped as studio)
    pizzastudio = classify_overture("restaurant", (), "PizzaStudio")
    assert pizzastudio is not None and pizzastudio.domain == "food"

    # Church Street Cafe (142 or 101) & The Church Brew Works (523 or 101)
    church_cafe = classify_overture("cafe", (), "Church Street Cafe")
    assert church_cafe is not None and church_cafe.domain == "food"

    church_brew = classify_overture("brewery", (), "The Church Brew Works")
    assert church_brew is not None and (church_brew.code == 523 or church_brew.domain == "food")

    # Kung Fu Tea (Boba 150)
    kungfu = classify_overture("tea_house", (), "Kung Fu Tea")
    assert kungfu is not None and kungfu.code == 150

    # Ramen Dojo (113)
    dojo = classify_overture("restaurant", (), "Ramen Dojo")
    assert dojo is not None and dojo.code == 113

    # Academy Tavern (523) & Academy Pizza (106)
    acad_tav = classify_overture("bar", (), "Academy Tavern")
    assert acad_tav is not None and acad_tav.code == 523
    acad_piz = classify_overture("restaurant", (), "Academy Pizza")
    assert acad_piz is not None and acad_piz.code == 106

    # 4. Auto/tire/collision repair rejected from grocery
    for auto_name in [
        "Mavis Discount Tire",
        "Reliable Auto Collision & Repair",
        "Black's Tire & Auto Service",
        "Allston Way Parking Garage",
    ]:
        # FSQ with automotive label + fuel station fallback ID
        assert classify_foursquare(
            ["Business and Professional Services > Automotive Service > Automotive Repair Shop"],
            category_ids=["4bf58dd8d48988d113951735"],
            name=auto_name,
        ) is None, auto_name
        assert classify_overture("fueling_station", (), auto_name) is None, auto_name

    # Real fuel marts stay 222
    for gas_name in ["Valero", "Shell", "Chevron", "BP", "Berkeley Gas & Smog"]:
        gm = classify_overture("fueling_station", (), gas_name)
        assert gm is not None and gm.code == 222, gas_name

    # 5. Non-retail educational & institutional places rejected from food/grocery
    # McKinley Technology High School (FSQ secondary cafeteria leak)
    mckinley = classify_foursquare(
        [
            "Community and Government > Education > Primary and Secondary School > High School",
            "Community and Government > Education > College and University > College Cafeteria",
        ],
        name="McKinley Technology High School",
    )
    assert mckinley is None

    # Vocational / martial arts / design firms
    assert classify_overture("grocery_store", (), "Barmasters Bartending School") is None
    assert classify_foursquare(["Retail > Convenience Store"], name="Prime Taekwondo") is None
    assert classify_foursquare(["Retail > Convenience Store"], name="JACE.design") is None

    # Toddler dance school not classified as gym (601)
    tutu = classify_foursquare(
        ["Sports and Recreation > Gym and Studio > Dance Studio"],
        name="Tutu School",
    )
    assert tutu is None or tutu.code != 601

    # Real campus dining hall stays 129
    crossroads = classify_foursquare(
        ["Community and Government > Education > College and University > College Cafeteria"],
        name="Crossroads Dining Hall",
    )
    assert crossroads is not None and crossroads.code == 129

    # 6. Ethnic grocers routing to 210 Asian, 211 Latino, 212 Indian, 216 International/Halal
    assert classify_overture("grocery_store", (), "New Foods of India").code == 212
    assert classify_overture("grocery_store", (), "Queen of Sheeba Market").code == 216
    assert classify_overture("convenience_store", (), "El Puchi Grocery").code == 211
    assert classify_overture("convenience_store", (), "Tienda Latina El Puerto").code == 211
    assert classify_overture("grocery_store", (), "Seoul Market").code == 210
    assert classify_overture("grocery_store", (), "Middle East Food Market").code == 216
    assert classify_overture("grocery_store", (), "Habesha International Market").code == 216
    assert classify_overture("grocery_store", (), "DC International Market").code == 216

    # 7. Regional supermarkets staying 201 and not demoted by generic 220 fallback
    for sup_name in [
        "Western Beef", "King Kullen", "Bravo Supermarket", "Fine Fare Supermarket",
        "Price Rite", "Big Y", "Westside Market",
    ]:
        sm = classify_overture("grocery_store", (), sup_name)
        assert sm is not None and sm.code == 201, sup_name

    # Cluster resolution: generic 201 does NOT demote to fallback 220
    supermarket_cluster = [
        {"src": "osm", "primary_tag": "shop=supermarket", "name": "Local Family Supermarket", "is_generic": True, "t": 201},
        {"src": "foursquare", "category_labels": ["Retail > Grocery Store"], "name": "Local Family Supermarket"},
    ]
    p_code, _ = resolve_cluster_taxonomy(supermarket_cluster)
    assert p_code == 201, f"Expected 201 to be preserved, got {p_code}"

    # 8. Transit subway entrance & bus platform deduplication
    # Subway entrances without stop_id 35m apart merge
    assert are_transit_stops_mergeable(
        401, 401, dist_m=35.0, stop_id_a="", stop_id_b="",
        name_a="Subway Station", name_b="Astor Place Subway Station"
    ) is True

    # Bus platform + stop_position 18m apart merge
    assert are_transit_stops_mergeable(
        411, 411, dist_m=18.0, stop_id_a="", stop_id_b="",
        name_a="Bancroft Way & Telegraph Ave", name_b="Bancroft Way & Telegraph Ave",
        raw_tags_a={"public_transport": "platform"},
        raw_tags_b={"public_transport": "stop_position"},
    ) is True

    # Transit cluster naming prefers real station name over "Subway Station"
    c_subway = [
        {"src": "osm", "name": "Subway Station", "lat": 40.730, "lon": -73.990, "t": 401, "conf": 0.95},
        {"src": "osm", "name": "Astor Place", "lat": 40.7301, "lon": -73.9901, "t": 401, "conf": 0.95},
    ]
    c_kept, _ = resolve_entities(c_subway, suppress_ghosts=False)
    assert len(c_kept) == 1
    assert c_kept[0]["name"] == "Astor Place"

    # 9. Health: Tang Center in FSQ with "Doctor's Office" maps to 311
    tang = classify_foursquare(
        ["Health and Medicine > Physician > Doctor's Office", "Retail > Pharmacy"],
        name="Tang Center",
    )
    assert tang is not None and tang.code == 311

    # Inpatient hospital ward rejected
    inpatient = classify_foursquare(
        ["Health and Medicine > Hospital"],
        name="4 West TCV",
    )
    assert inpatient is None

    # Individual nurse/PA title rejected
    marta = classify_foursquare(
        ["Health and Medicine > Medical Center"],
        name="Marta Moore, RN, MSN, AC-PNP",
    )
    assert marta is None

    # 10. Fitness: pilatibodi maps to 603 yoga/pilates
    pilati = classify_osm_tags({"leisure": "fitness_centre"}, name="pilatibodi")
    assert pilati is not None and pilati.code == 603

    # 11. Essentials: Vinyl Siding Repair contractor rejected from 705 retail hardware
    siding = classify_foursquare(
        ["Business and Professional Services > Home Improvement Service > Home Service"],
        name="Vinyl Siding Repair And Installation",
    )
    assert siding is None

