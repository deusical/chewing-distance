#!/usr/bin/env python3
"""
Production pipeline helper for Chewing Distance.
Provides:
  - JSON-safe QLever SPARQL queries (immune to embedded newlines in OSM tags)
  - Automated Academic-Core Polygon Clipper (prevents land-grant ag-farm /
    forest outlier inflation across 200+ universities)
  - Automatic landmark/gate preset extraction & lossless degree-2 walk-network
    compression (`walk_radius_m = EXPORT_WALK_RADIUS_M`).
"""

from __future__ import annotations

import csv
import io
import json
import math
import re
import sys
from pathlib import Path
from typing import Any

import requests
from shapely import wkt as shapely_wkt
from shapely.geometry import GeometryCollection, MultiPolygon, Point, Polygon, box
from shapely.ops import unary_union

csv.field_size_limit(10**8)

from chewing_distance import geo as er
from chewing_distance import graph as bwn
from chewing_distance.conflation import ascii_fold, repair_mojibake
from chewing_distance.constants import (
    CORE_CLIP_RADIUS_M,
    EXPORT_POI_RADIUS_M,
    EXPORT_WALK_RADIUS_M,
    HS_CORE_CLIP_RADIUS_M,
    RAW_BBOX_PAD_M,
    RAW_FETCH_RADIUS_M,
)

PROJECT_DIR = Path(__file__).resolve().parent.parent
PIPELINE_DIR = PROJECT_DIR / "pipeline"
MANIFEST_DIR = PIPELINE_DIR / "manifests"
CACHE_DIR = PIPELINE_DIR / "cache"
BATCH_DIR = PIPELINE_DIR / "batches_wave2"

CURATED_SITES = frozenset({"uc_berkeley", "mills_hs"})

BAD_PRESET_RE = re.compile(
    r"\b(credit union|bank|parking|garage|ramp|deck|apartments|apartment|"
    r"condo|condominium|hotel|hyatt|marriott|hilton|inn|courthouse|post office|"
    r"western union)\b",
    re.I,
)

_INST_STOPWORDS = frozenset(
    {
        "the", "of", "at", "in", "and", "for", "university", "college", "state",
        "institute", "technology", "school", "campus", "main", "park", "city",
        "county", "north", "south", "east", "west", "center", "system", "higher",
        "education", "board", "trustees", "regents", "univ",
    }
)

_INST_ALIASES: dict[str, tuple[str, ...]] = {
    "new_school": ("new school", "parsons"),
    "syracuse_esf": ("esf", "environmental science and forestry", "forestry", "moon library"),
    "umn": ("minnesota", "twin cities"),
    "rutgers_newark": ("rutgers",),
    "njit": ("new jersey institute", "njit"),
    "charleston": ("college of charleston",),
    "umbc": ("baltimore county", "umbc"),
    "unlv": ("nevada, las vegas", "nevada las vegas", "unlv"),
    "csu_long_beach": ("long beach", "csulb"),
    "csu_fullerton": ("fullerton", "csuf"),
    "san_jose_state": ("san jose state", "sjsu"),
    "fresno_state": ("fresno",),
    "asu": ("arizona state",),
    "ucf": ("central florida",),
    "usf": ("south florida",),
    "fiu": ("florida international",),
    "fau": ("florida atlantic",),
    "vcu": ("virginia commonwealth",),
    "gwu": ("george washington",),
    "lsu": ("louisiana state",),
    "byu": ("brigham young",),
    "smu": ("southern methodist",),
    "tcu": ("texas christian",),
    "iit": ("illinois institute", "illinois tech"),
    "rit": ("rochester institute",),
    "wpi": ("worcester polytechnic",),
    "rpi": ("rensselaer",),
    "uab": ("alabama at birmingham", "uab"),
    "alabama_birmingham": ("alabama at birmingham", "birmingham", "uab"),
    "utsa": ("san antonio", "utsa"),
    "ut_dallas": ("texas at dallas", "ut dallas"),
    "ui_chicago": ("illinois chicago", "illinois at chicago", "uic"),
}

QLEVER_OSM_URL = "https://qlever.cs.uni-freiburg.de/api/osm-planet"

EXPANDED_AMENITIES = [
    "restaurant", "fast_food", "cafe", "food_court", "ice_cream", "juice_bar",
]
EXPANDED_SHOPS = [
    "bakery", "pastry", "tea", "coffee", "bubble_tea", "deli", "bagel",
    "frozen_yogurt", "confectionery", "chocolate", "cheese", "donuts", "cupcake",
]


def load_wave2_manifest() -> dict[str, dict[str, Any]]:
    rows = json.loads((MANIFEST_DIR / "sites_manifest_wave2.json").read_text(encoding="utf-8"))
    return {r["id"]: r for r in rows}


def qlever_json(session: requests.Session, sparql: str, timeout: int = 45) -> list[dict[str, str]]:
    """SPARQL JSON query immune to literal newlines/tabs inside OSM string tags, with transient retry."""
    last_exc: Exception | None = None
    for attempt in range(3):
        try:
            resp = session.post(
                QLEVER_OSM_URL,
                data={"query": sparql},
                headers={
                    "Accept": "application/sparql-results+json",
                    "User-Agent": "ChewingDistance/2.1",
                    "Connection": "close" if attempt > 0 else "keep-alive",
                },
                timeout=timeout,
            )
            resp.raise_for_status()
            data = resp.json()
            vars_list = data.get("head", {}).get("vars", [])
            out: list[dict[str, str]] = []
            for b in data.get("results", {}).get("bindings", []):
                out.append({v: b[v]["value"] if v in b else "" for v in vars_list})
            return out
        except (requests.RequestException, ValueError) as exc:
            last_exc = exc
    assert last_exc is not None
    raise last_exc


def fetch_highway_ways_cached(
    session: requests.Session,
    site_id: str,
    center_lat: float,
    center_lon: float,
    county_rels: list[str],
    fetch_radius_m: float = RAW_BBOX_PAD_M,
) -> list[dict[str, str]]:
    cache_file = CACHE_DIR / f"highways_{site_id}.json"
    if cache_file.exists():
        return json.loads(cache_file.read_text(encoding="utf-8"))

    s, w, n, e = er.bbox_around(center_lat, center_lon, fetch_radius_m)
    rel_values = " ".join(f"osmrel:{rid}" for rid in county_rels)
    sparql = f"""
    PREFIX osmrel: <https://www.openstreetmap.org/relation/>
    PREFIX osmkey: <https://www.openstreetmap.org/wiki/Key:>
    PREFIX ogc: <http://www.opengis.net/rdf#>
    PREFIX geo: <http://www.opengis.net/ont/geosparql#>
    PREFIX geof: <http://www.opengis.net/def/function/geosparql/>
    SELECT ?w ?hw ?oneway ?foot ?bicycle ?mv ?access ?maxspeed ?junction ?wkt WHERE {{
      VALUES ?cnty {{ {rel_values} }}
      ?w ogc:sfIntersects ?cnty ;
         osmkey:highway ?hw ;
         geo:hasGeometry/geo:asWKT ?wkt .
      BIND(geof:centroid(?wkt) AS ?c)
      FILTER(
        geof:latitude(?c) >= {s:.6f} && geof:latitude(?c) <= {n:.6f} &&
        geof:longitude(?c) >= {w:.6f} && geof:longitude(?c) <= {e:.6f}
      )
      OPTIONAL {{ ?w osmkey:oneway ?oneway }}
      OPTIONAL {{ ?w osmkey:foot ?foot }}
      OPTIONAL {{ ?w osmkey:bicycle ?bicycle }}
      OPTIONAL {{ ?w osmkey:motor_vehicle ?mv }}
      OPTIONAL {{ ?w osmkey:access ?access }}
      OPTIONAL {{ ?w osmkey:maxspeed ?maxspeed }}
      OPTIONAL {{ ?w osmkey:junction ?junction }}
    }}
    """
    rows = qlever_json(session, sparql, timeout=65)
    # Filter to LINESTRING ways
    ways = [r for r in rows if r.get("wkt", "").startswith("LINESTRING")]
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_file.write_text(json.dumps(ways), encoding="utf-8", newline="\n")
    return ways


def fetch_osm_food_pois_safe(
    session: requests.Session,
    site_id: str,
    center_lat: float,
    center_lon: float,
    county_rels: list[str],
    radius_m: float = RAW_FETCH_RADIUS_M,
) -> list[dict[str, Any]]:
    cache_file = CACHE_DIR / f"osm_food_{site_id}.json"
    if cache_file.exists():
        return json.loads(cache_file.read_text(encoding="utf-8"))

    s, w, n, e = er.bbox_around(center_lat, center_lon, radius_m)
    rel_values = " ".join(f"osmrel:{rid}" for rid in county_rels)
    am_values = " ".join(f'"{a}"' for a in EXPANDED_AMENITIES)
    sh_values = " ".join(f'"{sh}"' for sh in EXPANDED_SHOPS)

    sparql = f"""
    PREFIX osmrel: <https://www.openstreetmap.org/relation/>
    PREFIX osmkey: <https://www.openstreetmap.org/wiki/Key:>
    PREFIX ogc: <http://www.opengis.net/rdf#>
    PREFIX geo: <http://www.opengis.net/ont/geosparql#>
    PREFIX geof: <http://www.opengis.net/def/function/geosparql/>
    SELECT ?s ?am ?sh ?name ?cuisine ?brand ?street ?housenumber ?city ?access ?centWkt WHERE {{
      VALUES ?cnty {{ {rel_values} }}
      ?s ogc:sfIntersects ?cnty .
      {{
        VALUES ?am {{ {am_values} }}
        ?s osmkey:amenity ?am .
      }} UNION {{
        VALUES ?sh {{ {sh_values} }}
        ?s osmkey:shop ?sh .
      }}
      ?s geo:hasGeometry/geo:asWKT ?wkt .
      BIND(geof:centroid(?wkt) AS ?centWkt)
      FILTER(
        geof:latitude(?centWkt) >= {s:.6f} && geof:latitude(?centWkt) <= {n:.6f} &&
        geof:longitude(?centWkt) >= {w:.6f} && geof:longitude(?centWkt) <= {e:.6f}
      )
      OPTIONAL {{ ?s osmkey:name ?name }}
      OPTIONAL {{ ?s osmkey:cuisine ?cuisine }}
      OPTIONAL {{ ?s osmkey:brand ?brand }}
      OPTIONAL {{ ?s osmkey:addr:street ?street }}
      OPTIONAL {{ ?s osmkey:addr:housenumber ?housenumber }}
      OPTIONAL {{ ?s osmkey:addr:city ?city }}
      OPTIONAL {{ ?s osmkey:access ?access }}
    }}
    """
    rows = qlever_json(session, sparql, timeout=60)
    raw_by_id: dict[str, dict[str, Any]] = {}
    for r in rows:
        parts = r["s"].split("/")
        osm_id = f"{parts[-2]}/{parts[-1]}"
        pt = shapely_wkt.loads(r["centWkt"])
        lat, lon = round(pt.y, 6), round(pt.x, 6)
        if er.haversine_m(center_lat, center_lon, lat, lon) > radius_m:
            continue
        clean_nm = " ".join(repair_mojibake(r.get("name") or "").split())
        if osm_id not in raw_by_id:
            am = r.get("am", "")
            sh = r.get("sh", "")
            raw_by_id[osm_id] = {
                "osm_id": osm_id,
                "lat": lat,
                "lon": lon,
                "name": clean_nm,
                "amenity": am,
                "shop": sh,
                "cuisine": repair_mojibake(r.get("cuisine", "")),
                "brand": repair_mojibake(r.get("brand", "")),
                "addr": repair_mojibake(f"{r.get('housenumber', '')} {r.get('street', '')}".strip()),
                "city": repair_mojibake(r.get("city", "")),
                "access": r.get("access", ""),
                "is_strict": am in {"restaurant", "fast_food", "food_court"},
                "is_broad": True,
                "primary_tag": f"amenity={am}" if am else f"shop={sh}",
            }

    items = [x for x in raw_by_id.values() if x["name"]]
    kept: list[dict[str, Any]] = []
    for item in items:
        norm = re.sub(r"[^a-z0-9]+", "", item["name"].lower())
        if norm and any(
            re.sub(r"[^a-z0-9]+", "", k["name"].lower()) == norm
            and er.haversine_m(item["lat"], item["lon"], k["lat"], k["lon"]) <= 30.0
            for k in kept
        ):
            continue
        kept.append(item)

    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_file.write_text(json.dumps(kept, indent=2, ensure_ascii=False), encoding="utf-8", newline="\n")
    return kept


def extract_polygonal_geom(geom: Any) -> Polygon | MultiPolygon:
    """Extract clean `Polygon | MultiPolygon` from any Shapely geometry (including `GeometryCollection`)."""
    if geom is None or geom.is_empty:
        return Polygon()
    if isinstance(geom, (Polygon, MultiPolygon)):
        return geom if geom.is_valid else extract_polygonal_geom(geom.buffer(0))
    if isinstance(geom, GeometryCollection):
        polys = [
            sub
            for sub in geom.geoms
            if isinstance(sub, (Polygon, MultiPolygon)) and not sub.is_empty
        ]
        if not polys:
            return Polygon()
        merged = unary_union(polys)
        return extract_polygonal_geom(merged)
    return Polygon()


def score_institution_polygon(
    site_meta: dict[str, Any],
    osm_name: str,
    osm_operator: str = "",
    contains_center: bool = False,
    tag_kind: str = "university",
) -> int:
    """
    Score a candidate OSM campus polygon against `site_meta` so multi-university cities
    never hijack a neighbor's campus polygon. Returns `< 0` if `osm_name` belongs to a
    different institution.
    """
    sid = str(site_meta.get("id") or "")
    target_name = ascii_fold(str(site_meta.get("name") or "")).lower()
    short_name = ascii_fold(str(site_meta.get("short_name") or "")).lower()
    cand_text = ascii_fold(f"{osm_name} {osm_operator}").lower().strip()

    aliases = _INST_ALIASES.get(sid, ())
    if aliases:
        alias_hit = any(a in cand_text for a in aliases)
    else:
        alias_hit = False

    clean_target = re.sub(r"\([^)]*\)", " ", target_name)
    raw_toks = [
        t
        for t in re.split(r"[^a-z0-9]+", f"{clean_target} {short_name}")
        if len(t) >= 3 and t not in _INST_STOPWORDS
    ]
    # Remove shared city tokens when disambiguating specific urban schools
    if sid == "syracuse_esf":
        raw_toks = [t for t in raw_toks if t != "syracuse"]
    elif sid == "new_school":
        raw_toks = [t for t in raw_toks if t not in {"new", "york"}]
    elif sid == "charleston":
        raw_toks = [t for t in raw_toks if t != "south" and t != "carolina"]

    dist_toks = set(raw_toks)
    cand_toks = set(re.split(r"[^a-z0-9]+", cand_text))
    overlap = dist_toks & cand_toks

    # Explicit rival rejection when candidate is named for another university/college/medical center
    if cand_text:
        if sid == "charleston" and "medical university" in cand_text:
            return -100
        if sid == "syracuse_esf" and "syracuse university" in cand_text and not alias_hit:
            return -100
        if sid == "new_school" and ("new york university" in cand_text or "visual arts" in cand_text or "cooper union" in cand_text):
            return -100
        if any(k in cand_text for k in ("university", "college", "institute", "school of", "seminary", "hospital", "medical")):
            if not alias_hit and not overlap:
                return -100

    score = 0
    if alias_hit or (clean_target.strip() and clean_target.strip() in cand_text):
        score += 120
    score += 40 * len(overlap)
    if contains_center:
        score += 55
    if tag_kind in {"university", "college"}:
        score += 20
    elif tag_kind == "building_uni":
        score += 10
    elif tag_kind == "institutional":
        score += 5
    return score


def extract_academic_core_and_presets(
    session: requests.Session,
    site_meta: dict[str, Any],
    core_clip_radius_m: float | None = None,
) -> tuple[Polygon | MultiPolygon, str, str, list[dict[str, Any]]]:
    """
    Automatically extracts & clips the true student academic core polygon
    (preventing 5,000-acre agricultural/forest outliers and neighbor-campus hijacks)
    and picks up to 4 authentic campus presets inside or within 80m of the campus border.
    """
    if core_clip_radius_m is None:
        is_hs = (
            site_meta.get("control") == "High School"
            or site_meta.get("collection") == "hs_bay_area"
        )
        core_clip_radius_m = HS_CORE_CLIP_RADIUS_M if is_hs else CORE_CLIP_RADIUS_M
    clat, clon = float(site_meta["lat"]), float(site_meta["lon"])
    crels = site_meta["county_rels"]
    rel_values = " ".join(f"osmrel:{rid}" for rid in crels)

    cos_lat = math.cos(math.radians(clat))
    deg_lat = core_clip_radius_m / 111320.0
    deg_lon = core_clip_radius_m / (111320.0 * max(0.2, cos_lat))
    core_box = box(clon - deg_lon, clat - deg_lat, clon + deg_lon, clat + deg_lat)
    core_box_wkt = core_box.wkt
    center_pt = Point(clon, clat)

    q_uni = f"""
    PREFIX osmrel: <https://www.openstreetmap.org/relation/>
    PREFIX osmkey: <https://www.openstreetmap.org/wiki/Key:>
    PREFIX ogc: <http://www.opengis.net/rdf#>
    PREFIX geo: <http://www.opengis.net/ont/geosparql#>
    PREFIX geof: <http://www.opengis.net/def/function/geosparql/>
    SELECT ?s ?name ?op ?tag ?wkt WHERE {{
      VALUES ?cnty {{ {rel_values} }}
      ?s ogc:sfIntersects ?cnty ;
         geo:hasGeometry/geo:asWKT ?wkt .
      {{
        VALUES ?am {{ "university" "college" }}
        ?s osmkey:amenity ?am .
        BIND(?am AS ?tag)
      }} UNION {{
        ?s osmkey:landuse "institutional" .
        BIND("institutional" AS ?tag)
      }} UNION {{
        VALUES ?bu {{ "university" "college" }}
        ?s osmkey:building ?bu .
        BIND("building_uni" AS ?tag)
      }} UNION {{
        ?s osmkey:name "SUNY ESF Quad" .
        BIND("institutional" AS ?tag)
      }}
      FILTER(geof:sfIntersects(?wkt, "{core_box_wkt}"^^geo:wktLiteral))
      OPTIONAL {{ ?s osmkey:name ?name }}
      OPTIONAL {{ ?s osmkey:operator ?op }}
    }}
    """
    uni_rows = qlever_json(session, q_uni, timeout=45)

    # Deduplicate by OSM ID and score each polygonal feature
    by_oid: dict[str, tuple[int, float, str, str, Polygon | MultiPolygon]] = {}
    for r in uni_rows:
        wkt_str = r.get("wkt", "")
        if "POLYGON" not in wkt_str:
            continue
        try:
            raw_g = shapely_wkt.loads(wkt_str)
            g = extract_polygonal_geom(raw_g)
            if g.is_empty:
                continue
            clipped = extract_polygonal_geom(g.intersection(core_box))
            if clipped.is_empty:
                continue
            area_m2 = clipped.area * (111320.0 ** 2) * cos_lat
            tag_kind = r.get("tag", "university")
            min_area = 500.0 if tag_kind == "building_uni" else 2000.0
            if area_m2 < min_area:
                continue
            nm = repair_mojibake(r.get("name", ""))
            op = repair_mojibake(r.get("operator", "") or r.get("op", ""))
            contains_c = g.contains(center_pt) or g.touches(center_pt)
            sc = score_institution_polygon(site_meta, nm, op, contains_center=contains_c, tag_kind=tag_kind)
            if sc < 0:
                continue
            parts = r["s"].split("/")
            oid = f"{parts[-2]}/{parts[-1]}"
            prev = by_oid.get(oid)
            if prev is None or (sc, area_m2) > (prev[0], prev[1]):
                by_oid[oid] = (sc, area_m2, oid, tag_kind, clipped)
        except Exception:
            continue

    cand_polys = sorted(by_oid.values(), key=lambda x: (-x[0], -x[1]))

    # Prefer full campus/college parcels over individual building footprints when a matched parcel exists
    parcel_cands = [c for c in cand_polys if c[3] != "building_uni" and c[0] >= 40]
    chosen_pool = parcel_cands if parcel_cands else [c for c in cand_polys if c[0] >= 40]
    if not chosen_pool and cand_polys:
        chosen_pool = [c for c in cand_polys if c[3] != "building_uni"] or cand_polys

    if chosen_pool:
        top_score, top_area, osm_id, top_tag, _ = chosen_pool[0]
        if str(site_meta.get("id")) == "syracuse_esf":
            # SUNY ESF is mapped as SUNY ESF Quad + surrounding ESF academic halls along Forestry Dr
            esf_parts = [g for sc, _, _, _, g in chosen_pool] + [
                g
                for sc, _, _, tk, g in cand_polys
                if tk == "building_uni" and sc >= 0 and er.polygon_edge_distance_m(g, clat, clon)[0] <= 230.0
            ]
            merged = extract_polygonal_geom(unary_union(esf_parts).buffer(0.00012).intersection(core_box))
        elif top_tag == "building_uni":
            top_geoms = [g for sc, a, _, _, g in chosen_pool if sc >= max(40, top_score - 80)][:20]
            merged = extract_polygonal_geom(unary_union(top_geoms))
        else:
            top_geoms = [
                g
                for sc, a, _, tk, g in chosen_pool
                if tk != "building_uni"
                and sc >= max(40, top_score - 60)
                and a >= max(1500.0, top_area * 0.08)
            ][:12]
            merged = extract_polygonal_geom(unary_union(top_geoms))
        desc = f"Academic campus perimeter around {site_meta['short_name']} (clipped within {int(core_clip_radius_m)}m of core quad)"
    else:
        # Urban vertical campus fallback (e.g., Pace NYC, Suffolk Boston): ~220m core block around campus center
        r_lat = 220.0 / 111320.0
        r_lon = 220.0 / (111320.0 * max(0.2, cos_lat))
        ring = [
            (clon + r_lon * math.cos(2 * math.pi * k / 32), clat + r_lat * math.sin(2 * math.pi * k / 32))
            for k in range(33)
        ]
        merged = Polygon(ring)
        osm_id = "urban_core_block"
        desc = f"Urban campus block perimeter around {site_meta['short_name']}"

    # Query named campus landmarks within 950m
    s2, w2, n2, e2 = er.bbox_around(clat, clon, 950.0)
    q_lm = f"""
    PREFIX osmrel: <https://www.openstreetmap.org/relation/>
    PREFIX osmkey: <https://www.openstreetmap.org/wiki/Key:>
    PREFIX ogc: <http://www.opengis.net/rdf#>
    PREFIX geo: <http://www.opengis.net/ont/geosparql#>
    PREFIX geof: <http://www.opengis.net/def/function/geosparql/>
    SELECT ?name ?bldg ?am ?centWkt WHERE {{
      VALUES ?cnty {{ {rel_values} }}
      ?s ogc:sfIntersects ?cnty ;
         osmkey:name ?name ;
         geo:hasGeometry/geo:asWKT ?wkt .
      {{ ?s osmkey:building ?bldg }}
      UNION {{ ?s osmkey:amenity "library" BIND("library" AS ?am) }}
      UNION {{ ?s osmkey:leisure "park" BIND("park" AS ?am) }}
      BIND(geof:centroid(?wkt) AS ?centWkt)
      FILTER(
        geof:latitude(?centWkt) >= {s2:.6f} && geof:latitude(?centWkt) <= {n2:.6f} &&
        geof:longitude(?centWkt) >= {w2:.6f} && geof:longitude(?centWkt) <= {e2:.6f}
      )
    }} LIMIT 300
    """
    lm_rows = qlever_json(session, q_lm, timeout=45)

    presets: list[dict[str, Any]] = [
        {
            "id": f"{site_meta['id']}_center",
            "label": f"{site_meta['short_name']} Main Quad / Center",
            "short_label": "Campus Center",
            "description": f"Central academic quad at {site_meta['name']}",
            "lat": round(clat, 5),
            "lon": round(clon, 5),
        }
    ]

    # Pick up to 3 distinct authentic campus landmarks inside or within 80m of the campus border
    scored_lms: list[tuple[int, float, str, float, float]] = []
    seen_names: set[str] = set()
    for r in lm_rows:
        nm = " ".join(repair_mojibake(r.get("name") or "").split())
        if not nm or len(nm) > 48 or nm.lower() in seen_names:
            continue
        if BAD_PRESET_RE.search(nm):
            continue
        seen_names.add(nm.lower())
        pt = shapely_wkt.loads(r["centWkt"])
        d_border, _, _ = er.polygon_edge_distance_m(merged, pt.y, pt.x)
        if d_border > 80.0:
            continue
        d = er.haversine_m(clat, clon, pt.y, pt.x)
        if d < 55.0:
            continue
        prio = 1
        low = nm.lower()
        if any(w in low for w in ("union", "student center", "university center", "commons")):
            prio = 5
        elif "library" in low:
            prio = 4
        elif any(w in low for w in ("hall", "quad", "plaza", "chapel", "tower", "gate")):
            prio = 3
        scored_lms.append((-prio, d, nm, round(pt.y, 5), round(pt.x, 5)))

    scored_lms.sort()
    used_slugs = {p["id"] for p in presets}
    for _, _, nm, llat, llon in scored_lms:
        if len(presets) >= 4:
            break
        if all(er.haversine_m(llat, llon, p["lat"], p["lon"]) >= 110.0 for p in presets):
            base_slug = re.sub(r"[^a-z0-9]+", "_", nm.lower()).strip("_")[:22] or f"lm_{len(presets)}"
            slug = base_slug
            suffix = 2
            while slug in used_slugs:
                slug = f"{base_slug[:19]}_{suffix}"
                suffix += 1
            used_slugs.add(slug)
            presets.append({
                "id": slug,
                "label": nm,
                "short_label": nm[:18],
                "description": f"{nm} ({site_meta['short_name']})",
                "lat": llat,
                "lon": llon,
            })

    return merged, osm_id, desc, presets


def build_wave2_site(
    session: requests.Session,
    site_meta: dict[str, Any],
    walk_radius_m: float = EXPORT_WALK_RADIUS_M,
) -> dict[str, Any]:
    sid = site_meta["id"]
    clat, clon = site_meta["lat"], site_meta["lon"]
    crels = site_meta["county_rels"]
    is_hs = (
        site_meta.get("control") == "High School"
        or site_meta.get("collection") == "hs_bay_area"
    )
    clip_radius_m = HS_CORE_CLIP_RADIUS_M if is_hs else CORE_CLIP_RADIUS_M
    poi_fetch_radius_m = max(RAW_FETCH_RADIUS_M, EXPORT_POI_RADIUS_M, walk_radius_m + 100.0)
    hw_fetch_radius_m = max(RAW_BBOX_PAD_M, walk_radius_m + 250.0)

    ways = fetch_highway_ways_cached(session, sid, clat, clon, crels, fetch_radius_m=hw_fetch_radius_m)
    net = bwn.build_compressed_walk_network(ways, clat, clon, radius_m=walk_radius_m)
    osm_pois = fetch_osm_food_pois_safe(session, sid, clat, clon, crels, radius_m=poi_fetch_radius_m)
    poly, poly_osm_id, border_desc, presets_spec = extract_academic_core_and_presets(
        session,
        site_meta,
        core_clip_radius_m=clip_radius_m,
    )

    point_presets = []
    for p in presets_spec:
        snap = net.snap_point_continuous(p["lat"], p["lon"])
        point_presets.append({
            "id": p["id"],
            "label": p["label"],
            "short_label": p["short_label"],
            "description": p["description"],
            "lat": p["lat"],
            "lon": p["lon"],
            "snap": snap,
        })

    main_border = bwn.compute_border_origin(
        net=net,
        border_id=f"{sid}_campus",
        label=f"{site_meta['short_name']} Campus Border",
        short_label="Campus Border",
        description=border_desc,
        osm_id=poly_osm_id,
        poly=poly,
        mode="open_perimeter",
        snap_buffer_m=25.0,
    )

    return {
        "id": sid,
        "name": site_meta["name"],
        "short_name": site_meta["short_name"],
        "subtitle": f"{site_meta['city']}, {site_meta['state']} · US News #{site_meta['usnews_rank']}",
        "city": site_meta["city"],
        "state": site_meta["state"],
        "group": site_meta["group"],
        "usnews_rank": site_meta["usnews_rank"],
        "ug_enrollment": site_meta["ug_enrollment"],
        "control": site_meta["control"],
        "center": [round(clat, 5), round(clon, 5)],
        "default_zoom": 15,
        "radius_m": walk_radius_m,
        "stats": {
            "raw_nodes": len(net.raw_coords),
            "compressed_nodes": len(net.nodes),
            "compressed_edges": len(net.edges),
        },
        "point_presets": point_presets,
        "border_origins": [main_border],
        "context_polygons": [],
        "context_lines": [],
        "osm_pois": osm_pois,
        "nodes": net.nodes,
        "edges": net.edges,
    }
