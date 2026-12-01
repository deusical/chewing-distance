"""Legal-suffix handling: registry-only filter, shell-name filter, and real-business survival."""

from __future__ import annotations

import pytest

from chewing_distance.conflation import (
    conflate_campus_pois,
    conflate_multi_domain_pois,
    is_unlisted_registry_record,
)
from chewing_distance.graph import FastGraphSnapper
from chewing_distance.taxonomy import (
    classify_foursquare,
    classify_osm_tags,
    classify_overture,
    has_legal_suffix,
    is_shell_company_name,
    strip_legal_suffix,
    trade_name,
)

# Real storefronts that PR #13's blanket suffix rule wrongly dropped: (name, overture category).
REAL_NAMES = [
    ("Palace Pharmacy Inc", "pharmacy"),
    ("Shree Pharmacy Inc", "pharmacy"),
    ("Books Inc.", "bookstore"),
    ("Regal Corporation", "movie_theater"),
    ("Ton Pho Inc", "restaurant"),
    ("Dough To Go Inc", "restaurant"),
    ("Grand Fortune Food Inc", "restaurant"),
    ("Pilates Place LLC", "pilates_studio"),
    ("Trinity Yoga & Fitness Studios Inc", "yoga_studio"),
    ("Bicycle Garage Inc", "bike_shop"),
    ("One Medical Group", "medical_center"),
    ("Weill Cornell Eye Associates", "eye_care_clinic"),
    ("Smoke Berkeley Llc", "restaurant"),
    ("Yrs Inc", "restaurant"),  # unrecognizable, but not a *shell*: only the registry rule judges it
]

# Corporate shells that must be dropped from any source in any non-transit domain.
SHELL_NAMES = [
    "Anderson Family Management Corporation",
    "Lg Manager 1 Llc",
    "Ahkl Inc",
    "Tbrb Associates Llc",
    "Mark R Sherman Inc",
    "Spk Investments, Inc",
    "Spk Investments Inc",
    "Cabrera Capital Markets Llc",
    "Machine Hospitality Group Llc",
    "Lumos Partners Llc",
    "521 Corp",
    "Dr Harris Moore Dc Llc",
    # bare category nouns: they name no venue and fuzzy-match (chain) every nearby venue of that category
    "Pharmacy Inc",
    "Food Inc.",
]


@pytest.mark.parametrize("name", [n for n, _ in REAL_NAMES])
def test_real_suffix_names_are_not_shells(name: str) -> None:
    assert not is_shell_company_name(name)


@pytest.mark.parametrize("name", SHELL_NAMES)
def test_shell_names_are_detected(name: str) -> None:
    assert has_legal_suffix(name)
    assert is_shell_company_name(name)


@pytest.mark.parametrize("name", SHELL_NAMES)
def test_shell_filter_never_applies_to_transit(name: str) -> None:
    assert not is_shell_company_name(name, "transit")


def test_limited_stop_transit_line_survives() -> None:
    assert not is_shell_company_name("MUNI 14R Limited", "transit")
    assert not is_shell_company_name("MUNI 14R Limited")
    m = classify_osm_tags({"highway": "bus_stop"}, name="MUNI 14R Limited")
    assert m is not None and m.domain == "transit"


def test_descriptor_protects_holding_words() -> None:
    # A real business descriptor outside the holding word keeps the name.
    assert not is_shell_company_name("Capital City Bakery Inc")
    assert not is_shell_company_name("Properties Pizza Llc")
    assert is_shell_company_name("Capital City Properties Inc")


def test_dba_trade_name_is_used() -> None:
    assert trade_name("M. Gross Inc. Dba Poulet") == "Poulet"
    assert not has_legal_suffix("M. Gross Inc. Dba Poulet")
    assert not is_shell_company_name("M. Gross Inc. Dba Poulet")
    assert strip_legal_suffix("Roma Ventures Llc Dba Caffe Roma") == "Caffe Roma"
    # A shell behind a trade name is judged by the trade name, not the legal entity.
    assert not is_shell_company_name("Ahkl Inc Dba Joe's Coffee")
    assert is_unlisted_registry_record("M. Gross Inc. Dba Poulet", ["BrightQuery"]) is False


def test_legal_suffix_alone_never_drops_in_classifiers() -> None:
    for name, cat in REAL_NAMES:
        if name == "Regal Corporation":
            m = classify_overture(cat, (), name)
            assert m is not None and m.domain == "third_places", name
        elif cat in {"pharmacy"}:
            m = classify_overture(cat, (), name)
            assert m is not None and m.domain == "health", name
        elif cat in {"restaurant"}:
            m = classify_overture(cat, (), name)
            assert m is not None and m.domain == "food", name
    # OSM and Foursquare no longer drop on the suffix either
    assert classify_osm_tags({"amenity": "restaurant"}, name="Ton Pho Inc") is not None
    assert classify_osm_tags({"amenity": "pharmacy"}, name="Palace Pharmacy Inc") is not None
    assert classify_foursquare(["Dining and Drinking > Restaurant"], name="Grand Fortune Food Inc") is not None
    assert classify_foursquare(["Retail > Pharmacy"], name="Shree Pharmacy Inc") is not None
    # Even a bare, descriptor-less legal name classifies; the registry/shell rules (not the taxonomy) judge it.
    assert classify_overture("grocery_store", (), "Hr & Sons Inc") is not None


@pytest.mark.parametrize(
    "name, ups, web, phone, expected",
    [
        # BrightQuery-only legal name with no contact -> dropped
        ("Yrs Inc", ["BrightQuery"], [], [], True),
        ("All In Bits Inc", ["BrightQuery"], None, None, True),
        ("Hr & Sons Inc", ["BrightQuery"], [], [], True),
        ("Spk Investments, Inc", ["BrightQuery"], [], [], True),
        ("Associates Group", ["BrightQuery"], [], [], True),
        # BrightQuery with a website or a phone -> survives
        ("Smoke Berkeley Llc", ["BrightQuery"], ["https://smokeberkeley.com"], [], False),
        ("Smoke Berkeley Llc", ["BrightQuery"], [], ["+1 510-555-0100"], False),
        ("Smoke Berkeley Llc", ["BrightQuery"], "https://smokeberkeley.com", None, False),
        # Not registry-only -> survives, with or without contact
        ("Palace Pharmacy Inc", ["meta"], [], [], False),
        ("Palace Pharmacy Inc", ["BrightQuery", "meta"], [], [], False),
        ("Palace Pharmacy Inc", [], [], [], False),
        ("Palace Pharmacy Inc", None, [], [], False),
        # Registry-only but not a legal-entity name -> survives
        ("Berkeley Bowl", ["BrightQuery"], [], [], False),
        ("LP Market", ["BrightQuery"], [], [], False),  # "LP" mid-name is not a legal suffix
        ("Montclair Pretzels, Lp", ["BrightQuery"], [], [], True),
    ],
)
def test_registry_only_no_contact_rule(name: str, ups, web, phone, expected: bool) -> None:
    assert is_unlisted_registry_record(name, ups, web, phone) is expected


def _snapper() -> tuple[float, float, FastGraphSnapper]:
    nodes = [[37.8700, -122.2620], [37.8700, -122.2580], [37.8720, -122.2580]]
    edges = [[0, 1, 351.4, 260.296, []], [1, 2, 222.4, 164.741, []]]
    return 37.8700, -122.2600, FastGraphSnapper(nodes, edges)


def _ov(rid: str, name: str, cat: str, lat: float, lon: float, ups, web=None, phones=None, **extra) -> dict:
    rec = {
        "id": rid,
        "name": name,
        "lat": lat,
        "lon": lon,
        "address": f"{rid} Telegraph Ave",
        "primary_category": cat,
        "confidence": 0.95,
        "operating_status": "open",
        "upstream_datasets": list(ups),
        "websites": list(web or []),
        "phones": list(phones or []),
    }
    rec.update(extra)
    return rec


def test_end_to_end_registry_and_shell_filtering() -> None:
    clat, clon, snapper = _snapper()
    # Spread records ~110 m apart so no entity resolution merges them.
    ov = [
        # registry-only, no contact -> dropped
        _ov("1", "Yrs Inc", "restaurant", 37.8701, -122.2601, ["BrightQuery"]),
        _ov("2", "All In Bits Inc", "restaurant", 37.8711, -122.2601, ["BrightQuery"]),
        # registry-only WITH website / phone -> kept
        _ov("3", "Smoke Berkeley Llc", "restaurant", 37.8701, -122.2611, ["BrightQuery"], web=["https://smokeberkeley.com"]),
        _ov("4", "Dough To Go Inc", "restaurant", 37.8711, -122.2611, ["BrightQuery"], phones=["+15105550123"]),
        # not registry-only: real storefronts with legal suffixes -> kept, in every domain
        _ov("5", "Palace Pharmacy Inc", "pharmacy", 37.8701, -122.2591, ["meta"]),
        _ov("6", "Books Inc.", "bookstore", 37.8711, -122.2591, ["meta"]),
        _ov("7", "Pilates Place LLC", "pilates_studio", 37.8691, -122.2601, ["meta"]),
        _ov("8", "Bicycle Garage Inc", "bike_shop", 37.8691, -122.2611, ["Foursquare"]),
        _ov("9", "Ton Pho Inc", "restaurant", 37.8691, -122.2591, ["Foursquare"]),
        # shells, even with a website, from a non-registry source -> dropped
        _ov("10", "Anderson Family Management Corporation", "restaurant", 37.8681, -122.2601, ["meta"], web=["https://x.example"]),
        _ov("11", "Ahkl Inc", "restaurant", 37.8681, -122.2611, ["meta"], web=["https://y.example"]),
        _ov("12", "Mark R Sherman Inc", "restaurant", 37.8681, -122.2591, ["meta"], web=["https://z.example"]),
        # registry shell WITH a website is still a shell -> dropped
        _ov("13", "Spk Investments, Inc", "restaurant", 37.8671, -122.2601, ["BrightQuery"], web=["https://w.example"]),
        # DBA trade name from a registry with no contact -> trade name has no suffix -> kept
        _ov("14", "M. Gross Inc. Dba Poulet", "restaurant", 37.8671, -122.2611, ["BrightQuery"]),
    ]
    osm = [
        {"osm_id": "node/1", "name": "Weill Cornell Eye Associates", "lat": 37.8731, "lon": -122.2601, "healthcare": "clinic"},
        {"osm_id": "node/2", "name": "Tbrb Associates Llc", "lat": 37.8731, "lon": -122.2611, "healthcare": "clinic"},
        {"osm_id": "node/3", "name": "MUNI 14R Limited", "lat": 37.8721, "lon": -122.2601, "highway": "bus_stop", "ref": "14R"},
    ]
    out = conflate_multi_domain_pois(
        site_id="testsite",
        center_lat=clat,
        center_lon=clon,
        radius_m=3200.0,
        osm_list=osm,
        ov_list=ov,
        fsq_list=[],
        atp_list=[],
        snapper=snapper,
    )
    names = {dom: {p["name"] for p in plist} for dom, plist in out.items()}
    all_names = set().union(*names.values())

    for kept in [
        "Smoke Berkeley Llc",
        "Dough To Go Inc",
        "Palace Pharmacy Inc",
        "Books Inc.",
        "Pilates Place LLC",
        "Bicycle Garage Inc",
        "Ton Pho Inc",
        "Weill Cornell Eye Associates",
    ]:
        assert kept in all_names, kept
    assert any("Poulet" in n for n in all_names)
    assert "MUNI 14R Limited" in names["transit"]

    for dropped in [
        "Yrs Inc",
        "All In Bits Inc",
        "Anderson Family Management Corporation",
        "Ahkl Inc",
        "Mark R Sherman Inc",
        "Spk Investments, Inc",
        "Tbrb Associates Llc",
    ]:
        assert dropped not in all_names, dropped

    assert "Palace Pharmacy Inc" in names["health"]
    assert "Smoke Berkeley Llc" in names["food"]


def test_legacy_food_only_registry_rule_honours_contact() -> None:
    clat, clon, snapper = _snapper()
    ov = [
        _ov("1", "Yrs Inc", "restaurant", 37.8701, -122.2601, ["BrightQuery"], is_strict=True, is_broad=True),
        _ov(
            "3",
            "Smoke Berkeley Llc",
            "restaurant",
            37.8711,
            -122.2611,
            ["BrightQuery"],
            web=["https://smokeberkeley.com"],
            is_strict=True,
            is_broad=True,
        ),
    ]
    out = conflate_campus_pois(
        site_id="legacy",
        center_lat=clat,
        center_lon=clon,
        radius_m=3200.0,
        osm_list=[],
        ov_list=ov,
        fsq_list=[],
        atp_list=[],
        snapper=snapper,
    )
    names = {p["name"] for p in out}
    assert "Smoke Berkeley Llc" in names
    assert "Yrs Inc" not in names


def test_bare_category_legal_name_does_not_chain_neighbouring_pharmacies() -> None:
    """Regression: an OSM pharmacy literally named "Pharmacy Inc" once merged six real pharmacies into one."""
    clat, clon, snapper = _snapper()
    osm = [
        {"osm_id": "node/1", "name": "Golden Star Pharmacy", "lat": 37.8701, "lon": -122.2601, "amenity": "pharmacy"},
        {"osm_id": "node/2", "name": "Fuzhou Pharmacy", "lat": 37.8702, "lon": -122.2602, "amenity": "pharmacy"},
        {"osm_id": "node/3", "name": "East Broadway Pharmacy", "lat": 37.8703, "lon": -122.2603, "amenity": "pharmacy"},
        {"osm_id": "node/4", "name": "Pharmacy Inc", "lat": 37.8702, "lon": -122.2601, "amenity": "pharmacy"},
    ]
    out = conflate_multi_domain_pois(
        site_id="chain",
        center_lat=clat,
        center_lon=clon,
        radius_m=3200.0,
        osm_list=osm,
        ov_list=[],
        fsq_list=[],
        atp_list=[],
        snapper=snapper,
    )
    names = sorted(p["name"] for p in out["health"])
    assert names == ["East Broadway Pharmacy", "Fuzhou Pharmacy", "Golden Star Pharmacy"]
