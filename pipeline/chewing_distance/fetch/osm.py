"""QLever OpenStreetMap 5,000 m Highways, 7-Domain POIs, and Manifest-Driven Campus Geometry.

Extracts:
  - Walkable highway ways within 5,150 m
  - All-7-domain OSM POIs within 5,100 m
  - Collection-specific campus geometry:
      * High schools: fence-backed walkable gates vs open perimeter, 450m core clip,
        and student entrance presets
      * Liberal arts colleges: 850m academic core clipping, institution scoring, and presets
      * National universities: reuses curated v2.1 borders/presets when available, or
        clips academic core at 850m
"""

from __future__ import annotations

import concurrent.futures
import json
import logging
import math
import os
import re
import sys
import threading
import time
import unicodedata
from collections import defaultdict
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import requests
from shapely import STRtree
from shapely import wkt as shapely_wkt
from shapely.geometry import (
    GeometryCollection,
    LineString,
    MultiLineString,
    MultiPolygon,
    Point,
    Polygon,
    box,
)
from shapely import transform
from shapely.ops import unary_union

from ..conflation import normalize_name, repair_mojibake
from ..constants import (
    CORE_CLIP_RADIUS_M,
    DEFAULT_QLEVER_FALLBACK_URL,
    DEFAULT_QLEVER_URL,
    EXPORT_WALK_RADIUS_M,
    HS_CORE_CLIP_RADIUS_M,
    RAW_BBOX_PAD_M,
)
from ..geo import bbox_around, haversine_m, parse_linestring_coords, polygon_edge_distance_m
from ..graph import (
    CompressedWalkNetwork,
    build_compressed_walk_network,
    compute_border_origin,
)
from ..sites import KIND_HIGH_SCHOOL, KIND_LIBERAL_ARTS, KIND_SITE, KIND_UNIVERSITY
from ..taxonomy import classify_osm_tags

logger = logging.getLogger(__name__)

WAY_FETCH_RADIUS_M = 5150.0
WAY_SPARQL_PAD_M = 5250.0
POI_FETCH_RADIUS_M = 5100.0
FALLBACK_BLOCK_RADIUS_M = 140.0
FENCE_BUFFER_M = 35.0
FENCE_MIN_PCT = 35.0
RAIL_PRESET_MAX_M = 1200.0

BACKOFF_SECONDS = (2.0, 5.0, 12.0)
HTTP_TIMEOUT_S = 60

_THREAD_LOCAL = threading.local()

POI_AMENITY_VALUES = (
    "restaurant", "fast_food", "cafe", "food_court", "ice_cream", "juice_bar", "canteen",
    "bar", "pub", "biergarten", "nightclub", "library", "arts_centre", "community_centre",
    "cinema", "theatre", "concert_hall", "music_venue", "marketplace", "fuel",
    "pharmacy", "doctors", "dentist", "veterinary", "clinic", "hospital",
    "post_office", "parcel_locker", "bank", "atm",
    "ferry_terminal", "bicycle_rental", "bus_station",
)

POI_LEISURE_VALUES = (
    "fitness_centre", "sports_centre", "swimming_pool", "fitness_station",
    "park", "garden", "dog_park", "nature_reserve",
    "bowling_alley", "amusement_arcade", "escape_game", "miniature_golf", "hackerspace",
)

# Adjacent US county relations intersected between 3.3km and 5.25km
_EXTRA_5KM_COUNTY_RELS: dict[str, tuple[str, ...]] = {
    "ucr": ("396509",),
    "duke": ("2528730",),
    "johns_hopkins": ("936321",),
    "upenn": ("417844", "962883"),
    "brown": ("1840537",),
    "georgetown": ("945043",),
    "unc": ("2528685",),
    "gatech": ("964801",),
    "uga": ("1020708",),
    "umass": ("1839610",),
    "gwu": ("936970",),
    "msu": ("1582241",),
    "brandeis": ("1840539",),
    "rpi": ("1428790",),
    "buffalo": ("36267",),
    "stevens": ("369518", "958930"),
    "rutgers_newark": ("957236", "958930"),
    "drexel": ("417844", "417846", "962883"),
    "njit": ("957236", "958930"),
    "fordham": ("1838027", "958930"),
    "temple": ("417844",),
}

_POINT_WKT_RE = re.compile(
    r"^POINT\s*\(\s*([+-]?\d+(?:\.\d+)?)\s+([+-]?\d+(?:\.\d+)?)\s*\)$",
    re.I,
)

# High school filtering constants
BAD_PRESET_RE = re.compile(
    r"\b("
    r"credit\s+union|bank\b|atm\b|wells\s+fargo|chase\b|citibank|bank\s+of\s+america|"
    r"parking|garage|lot\b|ramp|deck|valet|car\s+wash|gas\s+station|shell\b|chevron\b|valero\b|arco\b|"
    r"apartments?|condo|condominium|townhomes?|residences?|housing|senior\s+living|assisted\s+living|"
    r"hotel|motel|inn\b|hyatt|marriott|hilton|rodeway|oasis\s+inn|"
    r"courthouse|city\s+hall|town\s+hall|community\s+center|cabana\s+club|post\s+office|ups\s+store|fedex|western\s+union|check\s+cashing|"
    r"elementary|middle\s+school|junior\s+high|preschool|pre-school|kindergarten|nursery|montessori|day\s+care|child\s+care|"
    r"police|fire\s+station|fire\s+department|jail|mortuary|funeral|cemetery|"
    r"safeway|whole\s+foods|trader\s+joe|walgreens|cvs|rite\s+aid|target\b|walmart|costco|"
    r"starbucks|mcdonald|burger\s+king|taco\s+bell|subway\b|7-eleven"
    r")\b",
    re.I,
)

BAD_SCHOOL_POLY_RE = re.compile(
    r"\b("
    r"elementary|middle\s+school|junior\s+high|intermediate\s+school|"
    r"preschool|pre-school|kindergarten|nursery|montessori|child\s*care|"
    r"day\s+school|adult\s+school|continuation|special\s+education|"
    r"community\s+school|language\s+school|driving\s+school|music\s+school|art\s+school|"
    r"school\s+of\s+(?:education|fashion|law|medicine|nursing|business|management)"
    r")\b",
    re.I,
)

HS_STOPWORDS = frozenset(
    {
        "the", "of", "at", "in", "and", "for", "high", "school", "senior",
        "preparatory", "prep", "college", "academy", "traditional", "upper",
        "campus", "public", "unified", "district", "union", "county", "city",
        "san", "francisco", "jose", "mateo", "santa", "clara", "palo", "alto",
        "mountain", "view", "los", "east", "west", "north", "south", "valley",
        "hills", "bay", "area", "ca", "california", "hs",
    }
)

HS_ALIASES: dict[str, tuple[str, ...]] = {
    "paly": ("palo alto high",),
    "gunn": ("gunn", "henry m gunn"),
    "menlo_atherton_hs": ("menlo atherton",),
    "menlo_school": ("menlo school",),
    "sacred_heart_prep": ("sacred heart prep", "sacred heart schools"),
    "crystal_springs_uplands": ("crystal springs uplands",),
    "galileo_hs": ("galileo",),
    "lincoln_sf_hs": ("abraham lincoln",),
    "washington_sf_hs": ("george washington",),
    "sota_sf_hs": ("ruth asawa", "school of the arts"),
    "st_ignatius_sf": ("ignatius",),
    "sacred_heart_cathedral": ("sacred heart cathedral",),
    "lick_wilmerding": ("lick wilmerding",),
    "sf_university_hs": ("san francisco university high", "university high school"),
    "monta_vista_hs": ("monta vista",),
    "monte_vista_danville_hs": ("monte vista",),
    "fremont_sunnyvale_hs": ("fremont high",),
    "american_fremont_hs": ("american high",),
    "mountain_view_hs": ("mountain view high",),
    "los_altos_hs": ("los altos high",),
    "los_gatos_hs": ("los gatos high",),
    "san_mateo_hs": ("san mateo high",),
    "san_ramon_valley_hs": ("san ramon valley",),
    "mission_san_jose_hs": ("mission san jose",),
    "mission_hs": ("mission high",),
    "piedmont_hills_hs": ("piedmont hills",),
    "piedmont_hs": ("piedmont high",),
    "skyline_oakland_hs": ("skyline high", "skyline senior high"),
    "foothill_pleasanton_hs": ("foothill high",),
    "harker_upper": ("harker",),
    "bellarmine_prep": ("bellarmine",),
    "archbishop_mitty": ("mitty", "archbishop mitty"),
}

# Liberal arts college filtering constants
NON_LAC_INST_RE = re.compile(
    r"\b(high school|middle school|elementary school|primary school|kindergarten|"
    r"preparatory school|prep school|day school|country day|academy|"
    r"seminary|school of theology|theological|school of medicine|medical center|"
    r"medical university|hospital|health system|trinity health|"
    r"military institute|war college|coast guard|community college)\b",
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

_LAC_ALIASES: dict[str, tuple[str, ...]] = {
    "williams": ("williams college",),
    "amherst": ("amherst college",),
    "swarthmore": ("swarthmore college",),
    "pomona": ("pomona college",),
    "wellesley": ("wellesley college",),
    "bowdoin": ("bowdoin college",),
    "carleton": ("carleton college",),
    "claremont_mckenna": ("claremont mckenna", "cmc"),
    "harvey_mudd": ("harvey mudd",),
    "scripps": ("scripps college",),
    "pitzer": ("pitzer college",),
    "middlebury": ("middlebury college",),
    "grinnell": ("grinnell college",),
    "hamilton": ("hamilton college",),
    "washington_and_lee": ("washington and lee", "washington & lee"),
    "smith": ("smith college",),
    "vassar": ("vassar college",),
    "davidson": ("davidson college",),
    "colby": ("colby college",),
    "colgate": ("colgate university", "colgate"),
    "bates": ("bates college",),
    "wesleyan": ("wesleyan university", "wesleyan"),
    "haverford": ("haverford college",),
    "barnard": ("barnard college",),
    "bryn_mawr": ("bryn mawr college",),
    "macalester": ("macalester college",),
    "richmond": ("university of richmond",),
    "bucknell": ("bucknell university", "bucknell"),
    "lafayette": ("lafayette college",),
    "holy_cross": ("holy cross", "college of the holy cross"),
    "colorado_college": ("colorado college",),
    "berea": ("berea college",),
    "oberlin": ("oberlin college",),
    "skidmore": ("skidmore college",),
    "kenyon": ("kenyon college",),
    "conn_college": ("connecticut college",),
    "union_ny": ("union college",),
    "dickinson": ("dickinson college",),
    "whitman": ("whitman college",),
    "franklin_marshall": ("franklin & marshall", "franklin and marshall"),
    "occidental": ("occidental college",),
    "trinity_ct": ("trinity college",),
    "reed": ("reed college",),
    "furman": ("furman university", "furman"),
    "mount_holyoke": ("mount holyoke",),
    "sewanee": ("sewanee", "university of the south"),
    "denison": ("denison university", "denison"),
    "rhodes": ("rhodes college",),
    "st_olaf": ("st. olaf", "st olaf", "saint olaf"),
    "gettysburg": ("gettysburg college",),
    "spelman": ("spelman college",),
    "morehouse": ("morehouse college",),
}

_LAC_RIVAL_SUBSTRINGS: dict[str, tuple[str, ...]] = {
    "pomona": (
        "claremont mckenna", "cmc", "harvey mudd", "scripps college", "pitzer",
        "claremont graduate", "keck graduate", "claremont colleges", "claremont university consortium",
        "botanic garden", "rancho santa ana", "cal poly",
    ),
    "claremont_mckenna": (
        "pomona college", "harvey mudd", "scripps", "pitzer",
        "claremont graduate", "keck graduate", "claremont colleges", "claremont university consortium",
        "botanic garden", "rancho santa ana",
    ),
    "harvey_mudd": (
        "pomona college", "claremont mckenna", "cmc", "scripps", "pitzer",
        "claremont graduate", "keck graduate", "claremont colleges", "claremont university consortium",
        "botanic garden", "rancho santa ana", "honnold",
    ),
    "scripps": (
        "pomona college", "claremont mckenna", "cmc", "harvey mudd", "pitzer",
        "claremont graduate", "keck graduate", "claremont colleges", "claremont university consortium",
        "botanic garden", "rancho santa ana",
    ),
    "pitzer": (
        "pomona college", "claremont mckenna", "cmc", "harvey mudd", "scripps",
        "claremont graduate", "keck graduate", "claremont colleges", "claremont university consortium",
        "botanic garden", "rancho santa ana",
    ),
    "barnard": (
        "columbia university", "columbia", "teachers college", "union theological",
        "jewish theological", "manhattan school of music", "bank street",
    ),
    "haverford": (
        "haverford school", "bryn mawr", "swarthmore", "villanova", "rosemont", "harcum",
    ),
    "bryn_mawr": (
        "haverford", "swarthmore", "villanova", "rosemont", "harcum", "baldwin school", "shipley",
    ),
    "swarthmore": (
        "haverford", "bryn mawr", "widener", "neumann",
    ),
    "amherst": (
        "massachusetts", "umass", "hampshire college", "smith college", "mount holyoke",
    ),
    "smith": (
        "amherst college", "massachusetts", "umass", "hampshire college", "mount holyoke", "clarke school",
    ),
    "mount_holyoke": (
        "amherst college", "massachusetts", "umass", "hampshire college", "smith college",
    ),
    "spelman": (
        "morehouse", "clark atlanta", "morris brown", "atlanta university center", "interdenominational",
    ),
    "morehouse": (
        "school of medicine", "spelman", "clark atlanta", "morris brown", "atlanta university center", "interdenominational",
    ),
    "carleton": (
        "st. olaf", "st olaf", "saint olaf",
    ),
    "st_olaf": (
        "carleton",
    ),
    "washington_and_lee": (
        "virginia military", "vmi",
    ),
    "conn_college": (
        "coast guard", "mitchell college", "university of connecticut", "uconn",
    ),
    "colorado_college": (
        "university of colorado", "uccs", "pikes peak", "air force",
    ),
    "richmond": (
        "virginia commonwealth", "vcu", "reynolds",
    ),
    "trinity_ct": (
        "trinity health", "hartford hospital", "university of hartford", "uconn",
    ),
    "dickinson": (
        "penn state", "dickinson law", "war college", "carlisle barracks",
    ),
    "wellesley": (
        "babson", "olin college", "massachusetts bay", "massbay",
    ),
    "holy_cross": (
        "worcester polytechnic", "wpi", "clark university", "worcester state", "assumption",
    ),
    "macalester": (
        "st. thomas", "st thomas", "saint thomas", "st. catherine", "saint catherine", "hamline", "concordia",
    ),
    "gettysburg": (
        "seminary", "lutheran", "military park",
    ),
}

_DROP_OVERLAP_TOKENS: dict[str, frozenset[str]] = {
    "claremont_mckenna": frozenset({"claremont"}),
    "harvey_mudd": frozenset({"mudd"}),
    "colorado_college": frozenset({"colorado"}),
    "conn_college": frozenset({"connecticut", "conn"}),
    "union_ny": frozenset({"union"}),
    "richmond": frozenset({"richmond"}),
    "washington_and_lee": frozenset({"washington", "lee"}),
    "holy_cross": frozenset({"holy", "cross"}),
}


def ascii_fold(s: str | None) -> str:
    if not s:
        return ""
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii")


def get_qlever_session() -> requests.Session:
    sess = getattr(_THREAD_LOCAL, "session", None)
    if sess is None:
        sess = requests.Session()
        _THREAD_LOCAL.session = sess
    return sess


def qlever_json(
    sparql: str,
    timeout: int = HTTP_TIMEOUT_S,
    endpoint: str = DEFAULT_QLEVER_URL,
) -> list[dict[str, str]]:
    """Polite SPARQL JSON query with retry/backoff on QLever osm-planet."""
    endpoints = [endpoint]
    if DEFAULT_QLEVER_FALLBACK_URL not in endpoints:
        endpoints.append(DEFAULT_QLEVER_FALLBACK_URL)

    last_exc: Exception | None = None
    for ep in endpoints:
        for attempt in range(len(BACKOFF_SECONDS) + 1):
            if attempt > 0:
                wait_s = BACKOFF_SECONDS[attempt - 1]
                logger.info("QLever retry %d sleeping %.1fs: %s", attempt, wait_s, last_exc)
                time.sleep(wait_s)
            try:
                sess = get_qlever_session()
                resp = sess.post(
                    ep,
                    data={"query": sparql},
                    headers={
                        "Accept": "application/sparql-results+json",
                        "User-Agent": "ChewingDistance/3.0",
                        "Connection": "close" if attempt > 0 else "keep-alive",
                    },
                    timeout=timeout,
                )
                resp.raise_for_status()
                data = resp.json()
                vars_list = data.get("head", {}).get("vars", [])
                bindings = data.get("results", {}).get("bindings", [])
                return [{v: b[v]["value"] if v in b else "" for v in vars_list} for b in bindings]
            except Exception as exc:
                last_exc = exc
                _THREAD_LOCAL.session = requests.Session()

    assert last_exc is not None
    raise last_exc


def effective_county_rels(site: dict[str, Any]) -> list[str]:
    base = [str(r) for r in site.get("county_rels", [])]
    extra = _EXTRA_5KM_COUNTY_RELS.get(str(site["id"]), ())
    return sorted(set(base) | set(extra))


def extract_polygonal_geom(geom: Any) -> Polygon | MultiPolygon:
    """Extract clean valid Polygon | MultiPolygon from any Shapely geometry."""
    if geom is None or geom.is_empty:
        return Polygon()
    if isinstance(geom, (Polygon, MultiPolygon)):
        return geom if geom.is_valid else extract_polygonal_geom(geom.buffer(0))
    if isinstance(geom, GeometryCollection) or hasattr(geom, "geoms"):
        polys = [
            sub
            for sub in geom.geoms
            if isinstance(sub, (Polygon, MultiPolygon)) and not sub.is_empty
        ]
        if not polys:
            return Polygon()
        return extract_polygonal_geom(unary_union(polys))
    return Polygon()


def rings_to_shapely_poly(rings: Sequence[Sequence[Sequence[float]]]) -> Polygon | MultiPolygon:
    """Reconstruct valid Shapely Polygon | MultiPolygon from [lat, lon] rings."""
    polys: list[Polygon | MultiPolygon] = []
    for ring in rings:
        if len(ring) < 4:
            continue
        p = Polygon([(float(pt[1]), float(pt[0])) for pt in ring])
        if not p.is_valid:
            p = extract_polygonal_geom(p.buffer(0))
        if not p.is_empty:
            polys.append(p)
    if not polys:
        raise ValueError("Empty polygon reconstructed from rings")
    if len(polys) == 1:
        return polys[0]
    return extract_polygonal_geom(unary_union(polys))


def _synthesize_transit_label(tags: dict[str, str]) -> str:
    rw = tags.get("railway", "").lower()
    pt = tags.get("public_transport", "").lower()
    am = tags.get("amenity", "").lower()
    st = tags.get("station", "").lower()
    net = " ".join(repair_mojibake(tags.get("network", "")).split())
    op = " ".join(repair_mojibake(tags.get("operator", "")).split())
    ref = " ".join(repair_mojibake(tags.get("ref", "")).split())
    street = " ".join(repair_mojibake(tags.get("street", "")).split())

    if rw == "tram_stop" or st in {"light_rail", "tram"} or tags.get("tram", "").lower() == "yes" or tags.get("light_rail", "").lower() == "yes":
        kind = "Tram Stop"
    elif rw == "subway_entrance" or st == "subway" or tags.get("subway", "").lower() == "yes":
        kind = "Subway Station"
    elif am == "bus_station" or (pt == "station" and tags.get("bus", "").lower() == "yes" and tags.get("train", "").lower() != "yes"):
        kind = "Bus Station"
    elif am == "ferry_terminal":
        kind = "Ferry Terminal"
    elif rw in {"station", "halt"}:
        kind = "Rail Station"
    else:
        kind = "Transit Station"

    prefix = ""
    for cand in (net, op):
        if cand and len(cand) <= 28 and ";" not in cand:
            prefix = cand
            break

    base = f"{prefix} {kind}".strip() if prefix and kind.lower() not in prefix.lower() else kind
    if street:
        return f"{base} ({street})"
    if ref and len(ref) <= 12:
        return f"{base} #{ref}"
    return base


def _pick_primary_tag(tags: dict[str, str]) -> str:
    for key in (
        "amenity", "shop", "railway", "public_transport", "healthcare", "leisure",
        "tourism", "craft", "highway", "sport", "place", "natural", "man_made",
    ):
        val = tags.get(key, "")
        if val:
            return f"{key}={val}"
    return ""


# ---------------------------------------------------------------------------
# Ways & POIs extraction
# ---------------------------------------------------------------------------


def fetch_site_ways(
    site_meta: dict[str, Any],
    *,
    endpoint: str = DEFAULT_QLEVER_URL,
    radius_m: float = WAY_FETCH_RADIUS_M,
    pad_m: float = WAY_SPARQL_PAD_M,
) -> list[dict[str, str]]:
    """Fetch highway ways within `radius_m` of site center from QLever."""
    clat, clon = float(site_meta["lat"]), float(site_meta["lon"])
    rels = effective_county_rels(site_meta)
    rel_filter = " ".join(f"osmrel:{rid}" for rid in rels) if rels else ""
    s, w, n, e = bbox_around(clat, clon, pad_m)

    where_cnty = f"VALUES ?cnty {{ {rel_filter} }}\n          ?w ogc:sfIntersects ?cnty .\n" if rels else ""
    sparql = f"""
    PREFIX osmrel: <https://www.openstreetmap.org/relation/>
    PREFIX osmkey: <https://www.openstreetmap.org/wiki/Key:>
    PREFIX ogc: <http://www.opengis.net/rdf#>
    PREFIX geo: <http://www.opengis.net/ont/geosparql#>
    PREFIX geof: <http://www.opengis.net/def/function/geosparql/>
    SELECT ?w ?hw ?oneway ?foot ?bicycle ?mv ?access ?maxspeed ?lanes ?crossing ?wkt WHERE {{
      {{
        SELECT DISTINCT ?w ?hw ?wkt WHERE {{
          {where_cnty}
          ?w osmkey:highway ?hw ;
             geo:hasGeometry/geo:asWKT ?wkt .
          BIND(geof:centroid(?wkt) AS ?c)
          FILTER(
            geof:latitude(?c) >= {s:.6f} && geof:latitude(?c) <= {n:.6f} &&
            geof:longitude(?c) >= {w:.6f} && geof:longitude(?c) <= {e:.6f}
          )
        }}
      }}
      OPTIONAL {{ ?w osmkey:oneway ?oneway }}
      OPTIONAL {{ ?w osmkey:foot ?foot }}
      OPTIONAL {{ ?w osmkey:bicycle ?bicycle }}
      OPTIONAL {{ ?w osmkey:motor_vehicle ?mv }}
      OPTIONAL {{ ?w osmkey:access ?access }}
      OPTIONAL {{ ?w osmkey:maxspeed ?maxspeed }}
      OPTIONAL {{ ?w osmkey:lanes ?lanes }}
      OPTIONAL {{ ?w osmkey:crossing ?crossing }}
    }}
    """
    rows = qlever_json(sparql, endpoint=endpoint)
    way_keys = ("w", "hw", "oneway", "foot", "bicycle", "mv", "access", "maxspeed", "lanes", "crossing", "wkt")
    by_w: dict[str, dict[str, str]] = {}
    for r in rows:
        wkt = r.get("wkt", "")
        if not wkt.startswith("LINESTRING"):
            continue
        wid = r.get("w", "")
        if not wid:
            continue
        existing = by_w.get(wid)
        if existing is None:
            by_w[wid] = {k: r.get(k, "") for k in way_keys}
        else:
            for k in way_keys:
                if not existing[k] and r.get(k):
                    existing[k] = r[k]

    sb, wb, nb, eb = bbox_around(clat, clon, radius_m)
    site_ways: list[dict[str, str]] = []
    for w_obj in by_w.values():
        coords = parse_linestring_coords(w_obj["wkt"])
        if len(coords) < 2:
            continue
        lats = [pt[0] for pt in coords]
        lons = [pt[1] for pt in coords]
        min_la, max_la = min(lats), max(lats)
        min_lo, max_lo = min(lons), max(lons)
        if max_la < sb or min_la > nb or max_lo < wb or min_lo > eb:
            continue
        mlat = sum(lats) / len(lats)
        mlon = sum(lons) / len(lons)
        if sb <= mlat <= nb and wb <= mlon <= eb:
            if haversine_m(clat, clon, mlat, mlon) <= radius_m or any(
                haversine_m(clat, clon, pt[0], pt[1]) <= radius_m for pt in coords
            ):
                site_ways.append(w_obj)
        elif any(
            sb <= pt[0] <= nb and wb <= pt[1] <= eb and haversine_m(clat, clon, pt[0], pt[1]) <= radius_m
            for pt in coords
        ):
            site_ways.append(w_obj)

    return site_ways


def fetch_site_osm_pois(
    site_meta: dict[str, Any],
    *,
    endpoint: str = DEFAULT_QLEVER_URL,
    radius_m: float = POI_FETCH_RADIUS_M,
) -> list[dict[str, Any]]:
    """Fetch 7-domain classified OSM POIs within `radius_m` from QLever."""
    clat, clon = float(site_meta["lat"]), float(site_meta["lon"])
    rels = effective_county_rels(site_meta)
    rel_filter = " ".join(f"osmrel:{rid}" for rid in rels) if rels else ""
    s, w, n, e = bbox_around(clat, clon, radius_m + 50.0)

    am_vals = " ".join(f'"{v}"' for v in POI_AMENITY_VALUES)
    le_vals = " ".join(f'"{v}"' for v in POI_LEISURE_VALUES)
    where_cnty = f"VALUES ?cnty {{ {rel_filter} }}\n          ?s ogc:sfIntersects ?cnty .\n" if rels else ""

    sparql = f"""
    PREFIX osmrel: <https://www.openstreetmap.org/relation/>
    PREFIX osmkey: <https://www.openstreetmap.org/wiki/Key:>
    PREFIX ogc: <http://www.opengis.net/rdf#>
    PREFIX geo: <http://www.opengis.net/ont/geosparql#>
    PREFIX geof: <http://www.opengis.net/def/function/geosparql/>
    SELECT ?s ?am ?sh ?le ?hc ?pt ?rw ?to ?cr ?phw ?sp ?pl ?nat ?mm
           ?name ?brand ?operator ?optype ?cuisine ?origin ?organic
           ?station ?subway ?light_rail ?tram ?train ?bus ?ferry ?network ?ref ?urgent_care
           ?street ?housenumber ?city ?phone ?website ?access ?centWkt WHERE {{
      {{
        SELECT ?s ?am ?sh ?le ?hc ?pt ?rw ?to ?cr ?phw ?sp ?pl ?nat ?mm ?centWkt WHERE {{
          {where_cnty}
          ?s geo:hasGeometry/geo:asWKT ?wkt .
          {{
            VALUES ?am {{ {am_vals} }}
            ?s osmkey:amenity ?am .
          }} UNION {{
            ?s osmkey:shop ?sh .
          }} UNION {{
            VALUES ?le {{ {le_vals} }}
            ?s osmkey:leisure ?le .
          }} UNION {{
            ?s osmkey:healthcare ?hc .
          }} UNION {{
            VALUES ?pt {{ "station" "platform" "stop_position" }}
            ?s osmkey:public_transport ?pt .
          }} UNION {{
            VALUES ?rw {{ "station" "halt" "tram_stop" "subway_entrance" }}
            ?s osmkey:railway ?rw .
          }} UNION {{
            VALUES ?to {{ "museum" "gallery" "viewpoint" }}
            ?s osmkey:tourism ?to .
          }} UNION {{
            VALUES ?cr {{ "brewery" "winery" "distillery" "cider" }}
            ?s osmkey:craft ?cr .
          }} UNION {{
            VALUES ?phw {{ "bus_stop" "trailhead" }}
            ?s osmkey:highway ?phw .
          }} UNION {{
            VALUES ?sp {{ "climbing" "yoga" "pilates" "fitness" "swimming" "billiards" }}
            ?s osmkey:sport ?sp .
          }} UNION {{
            ?s osmkey:place "square" . BIND("square" AS ?pl)
          }} UNION {{
            ?s osmkey:natural "beach" . BIND("beach" AS ?nat)
          }} UNION {{
            ?s osmkey:man_made "pier" . BIND("pier" AS ?mm)
          }}
          BIND(geof:centroid(?wkt) AS ?centWkt)
          FILTER(
            geof:latitude(?centWkt) >= {s:.6f} && geof:latitude(?centWkt) <= {n:.6f} &&
            geof:longitude(?centWkt) >= {w:.6f} && geof:longitude(?centWkt) <= {e:.6f}
          )
        }}
      }}
      OPTIONAL {{ ?s osmkey:name ?name }}
      OPTIONAL {{ ?s osmkey:brand ?brand }}
      OPTIONAL {{ ?s osmkey:operator ?operator }}
      OPTIONAL {{ ?s <https://www.openstreetmap.org/wiki/Key:operator:type> ?optype }}
      OPTIONAL {{ ?s osmkey:cuisine ?cuisine }}
      OPTIONAL {{ ?s osmkey:origin ?origin }}
      OPTIONAL {{ ?s osmkey:organic ?organic }}
      OPTIONAL {{ ?s osmkey:station ?station }}
      OPTIONAL {{ ?s osmkey:subway ?subway }}
      OPTIONAL {{ ?s osmkey:light_rail ?light_rail }}
      OPTIONAL {{ ?s osmkey:tram ?tram }}
      OPTIONAL {{ ?s osmkey:train ?train }}
      OPTIONAL {{ ?s osmkey:bus ?bus }}
      OPTIONAL {{ ?s osmkey:ferry ?ferry }}
      OPTIONAL {{ ?s osmkey:network ?network }}
      OPTIONAL {{ ?s osmkey:ref ?ref }}
      OPTIONAL {{ ?s osmkey:urgent_care ?urgent_care }}
      OPTIONAL {{ ?s osmkey:addr:street ?street }}
      OPTIONAL {{ ?s osmkey:addr:housenumber ?housenumber }}
      OPTIONAL {{ ?s osmkey:addr:city ?city }}
      OPTIONAL {{ ?s osmkey:phone ?phone }}
      OPTIONAL {{ ?s osmkey:website ?website }}
      OPTIONAL {{ ?s osmkey:access ?access }}
    }}
    """
    rows = qlever_json(sparql, endpoint=endpoint)

    col_to_osm_key = {
        "am": "amenity", "sh": "shop", "le": "leisure", "hc": "healthcare",
        "pt": "public_transport", "rw": "railway", "to": "tourism", "cr": "craft",
        "phw": "highway", "sp": "sport", "pl": "place", "nat": "natural", "mm": "man_made",
        "name": "name", "brand": "brand", "operator": "operator", "optype": "operator:type",
        "cuisine": "cuisine", "origin": "origin", "organic": "organic", "station": "station",
        "subway": "subway", "light_rail": "light_rail", "tram": "tram", "train": "train",
        "bus": "bus", "ferry": "ferry", "network": "network", "ref": "ref", "urgent_care": "urgent_care",
        "street": "addr:street", "housenumber": "addr:housenumber", "city": "addr:city",
        "phone": "phone", "website": "website", "access": "access",
    }

    by_id: dict[str, dict[str, Any]] = {}
    for r in rows:
        uri = r.get("s", "")
        if not uri:
            continue
        cent = r.get("centWkt", "")
        m = _POINT_WKT_RE.match(cent)
        if not m:
            continue
        lon_f = float(m.group(1))
        lat_f = float(m.group(2))

        m_type = re.search(r"/(node|way|relation)/(\d+)$", uri)
        if m_type:
            osm_type = m_type.group(1)
            osm_num = m_type.group(2)
            osm_id = f"{osm_type[0]}{osm_num}"
        else:
            osm_id = uri.split("/")[-1]
            osm_type = "node" if osm_id.startswith("n") else "way"

        existing = by_id.get(osm_id)
        if existing is None:
            tags = {col_to_osm_key[col]: r[col] for col in col_to_osm_key if r.get(col)}
            by_id[osm_id] = {
                "osm_id": osm_id,
                "osm_type": osm_type,
                "lat": round(lat_f, 7),
                "lon": round(lon_f, 7),
                "tags": tags,
            }
        else:
            for col in col_to_osm_key:
                val = r.get(col)
                if val and col_to_osm_key[col] not in existing["tags"]:
                    existing["tags"][col_to_osm_key[col]] = val

    classified_pool: list[dict[str, Any]] = []
    for osm_id, entry in by_id.items():
        tags = entry["tags"]
        am = tags.get("amenity", "")
        pt_tag = tags.get("public_transport", "")
        rw = tags.get("railway", "")
        clean_name = " ".join(repair_mojibake(tags.get("name", "")).split())
        clean_brand = " ".join(repair_mojibake(tags.get("brand", "")).split())
        clean_op = " ".join(repair_mojibake(tags.get("operator", "")).split())
        clean_net = " ".join(repair_mojibake(tags.get("network", "")).split())

        eff_name = clean_name
        is_transit = bool(
            rw in {"station", "halt", "tram_stop", "subway_entrance"}
            or pt_tag in {"station", "platform", "stop_position"}
            or am in {"bus_station", "ferry_terminal"}
        )
        if not eff_name and is_transit:
            eff_name = _synthesize_transit_label(tags)

        if not eff_name and not clean_brand and not clean_op:
            continue

        tag_dict = dict(tags)
        tag_dict["name"] = eff_name
        if clean_brand:
            tag_dict["brand"] = clean_brand
        if clean_op:
            tag_dict["operator"] = clean_op

        match = classify_osm_tags(tag_dict, name=eff_name)
        if match is None:
            continue

        addr_str = " ".join(
            repair_mojibake(f"{tags.get('addr:housenumber', '')} {tags.get('addr:street', '')}").split()
        )
        city_str = " ".join(repair_mojibake(tags.get('addr:city', '')).split())
        cuisine_str = " ".join(repair_mojibake(tags.get('cuisine', '')).split())
        phone_str = " ".join(repair_mojibake(tags.get('phone', '')).split())
        web_str = tags.get("website", "").strip()
        primary_tag = _pick_primary_tag(tags)

        fn, cn, _ = normalize_name(eff_name)
        norm_key = cn or fn or re.sub(r"[^a-z0-9]+", "", ascii_fold(eff_name).lower())

        poi_rec: dict[str, Any] = {
            "osm_id": osm_id,
            "osm_type": entry["osm_type"],
            "lat": entry["lat"],
            "lon": entry["lon"],
            "name": eff_name,
            "amenity": am,
            "shop": tags.get("shop", ""),
            "leisure": tags.get("leisure", ""),
            "healthcare": tags.get("healthcare", ""),
            "public_transport": pt_tag,
            "railway": rw,
            "tourism": tags.get("tourism", ""),
            "craft": tags.get("craft", ""),
            "highway": tags.get("highway", ""),
            "sport": tags.get("sport", ""),
            "cuisine": cuisine_str,
            "brand": clean_brand,
            "operator": clean_op,
            "network": clean_net,
            "ref": " ".join(repair_mojibake(tags.get("ref", "")).split()),
            "addr": addr_str,
            "city": city_str,
            "phone": phone_str,
            "website": web_str,
            "access": tags.get("access", ""),
            "primary_tag": primary_tag,
            "type_code": match.code,
            "t": match.code,
            "type_path": match.path,
            "domain": match.domain,
            "domain_code": match.domain_code,
            "group": match.group,
            "secondary_type_code": match.secondary_code,
            "t2": match.secondary_code,
            "is_generic": match.is_generic,
            "legacy_cat": match.legacy_cat,
            "is_strict": match.legacy_cat == "strict",
            "is_broad": match.domain == "food",
            "is_bar_only": match.code == 523,
            "_norm_key": norm_key,
        }
        classified_pool.append(poi_rec)

    in_rad = [
        dict(p)
        for p in classified_pool
        if haversine_m(clat, clon, p["lat"], p["lon"]) <= radius_m
    ]
    in_rad.sort(
        key=lambda p: (
            0 if not p["is_generic"] else 1,
            0 if p["addr"] else 1,
            0 if p["phone"] or p["website"] else 1,
            0 if p["osm_type"] == "node" else 1,
            p["osm_id"],
        )
    )

    kept: list[dict[str, Any]] = []
    by_dom_norm: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for item in in_rad:
        nk = item.pop("_norm_key", "")
        dom = item["domain"]
        merged_into_existing = False
        if nk:
            for prev in by_dom_norm.get((dom, nk), ()):
                d_m = haversine_m(item["lat"], item["lon"], prev["lat"], prev["lon"])
                if d_m <= 25.0:
                    if dom == "transit":
                        is_node_way_pair = (item["osm_type"] == "node") != (prev["osm_type"] == "node")
                        same_ref = bool(item.get("ref") and item["ref"] == prev.get("ref"))
                        if not (is_node_way_pair or same_ref or (item["group"] == prev["group"] and d_m < 12.0)):
                            continue
                    for fld in ("addr", "city", "phone", "website", "cuisine", "brand", "operator", "ref"):
                        if not prev.get(fld) and item.get(fld):
                            prev[fld] = item[fld]
                    merged_into_existing = True
                    break
        if not merged_into_existing:
            kept.append(item)
            if nk:
                by_dom_norm[(dom, nk)].append(item)

    kept.sort(key=lambda p: (round(haversine_m(clat, clon, p["lat"], p["lon"]), 2), p["osm_id"]))
    return kept


# ---------------------------------------------------------------------------
# High school fence & entrance presets extraction
# ---------------------------------------------------------------------------


def match_high_school_polygon(
    site_meta: dict[str, Any],
    school_features: list[tuple[str, str, str, str, Polygon | MultiPolygon]],
) -> tuple[Polygon | MultiPolygon, str, str, str, bool]:
    """Match high school's amenity=school polygon in OSM (450m clip), with 140m block fallback."""
    sid = str(site_meta["id"])
    clat, clon = float(site_meta["lat"]), float(site_meta["lon"])
    cos_lat = math.cos(math.radians(clat))
    dlat = HS_CORE_CLIP_RADIUS_M / 111320.0
    dlon = HS_CORE_CLIP_RADIUS_M / (111320.0 * max(0.2, cos_lat))
    core_box = box(clon - dlon, clat - dlat, clon + dlon, clat + dlat)
    cpt = Point(clon, clat)

    tname = ascii_fold(site_meta.get("name") or "").lower()
    sname = ascii_fold(site_meta.get("short_name") or "").lower()
    clean_t = re.sub(r"\([^)]*\)", " ", tname).strip()

    toks = {
        t
        for t in re.split(r"[^a-z0-9]+", f"{clean_t} {sname}")
        if len(t) >= 3 and t not in HS_STOPWORDS
    }
    aliases = HS_ALIASES.get(sid, ())

    scored: list[tuple[int, float, str, str, str, Polygon | MultiPolygon]] = []
    for oid, nm, op, tag, g in school_features:
        if not g.intersects(core_box):
            continue
        clipped = extract_polygonal_geom(g.intersection(core_box))
        if clipped.is_empty:
            continue
        area_m2 = clipped.area * (111320.0**2) * cos_lat
        if area_m2 < 450.0:
            continue

        cnm = ascii_fold(nm).lower()
        cop = ascii_fold(op).lower()
        if cnm and BAD_SCHOOL_POLY_RE.search(cnm):
            continue
        if "university" in cnm and "university high" not in cnm:
            continue

        alias_hit = any(a in cnm for a in aliases)
        ctoks = set(re.split(r"[^a-z0-9]+", cnm))
        overlap = toks & ctoks
        contains_c = g.contains(cpt) or g.touches(cpt)
        d_edge, _, _ = polygon_edge_distance_m(g, clat, clon)

        if not alias_hit and not overlap:
            if not (contains_c and not cnm and tag == "school"):
                continue

        sc = 0
        if alias_hit or (clean_t and clean_t in cnm):
            sc += 130
        sc += 55 * len(overlap)
        if contains_c:
            sc += 85
        elif d_edge <= 30.0:
            sc += 45
        if tag == "school":
            sc += 40
        elif tag == "education":
            sc += 20
        else:
            sc += 10
        if site_meta.get("district") and site_meta["district"].lower() in cop:
            sc += 15

        scored.append((sc, area_m2, oid, nm or site_meta.get("name") or sid, tag, clipped))

    scored.sort(key=lambda x: (-x[0], -x[1]))
    if scored:
        top_sc, top_area, top_oid, top_nm, top_tag, _ = scored[0]
        parcel_pool = [
            c for c in scored
            if (c[4] == "school" or (c[4] == "building_school" and c[0] >= 160))
            and c[0] >= max(110, top_sc - 60)
        ]
        if parcel_pool:
            chosen = [c[5] for c in parcel_pool if c[1] >= max(600.0, top_area * 0.08)]
            merged = extract_polygonal_geom(unary_union(chosen))
            return merged, parcel_pool[0][2], parcel_pool[0][3], "school", False
        chosen = [c[5] for c in scored if c[0] >= max(110, top_sc - 50)]
        merged = extract_polygonal_geom(unary_union(chosen[:6]))
        return merged, top_oid, top_nm, top_tag, False

    # 140m fallback
    r_lat = FALLBACK_BLOCK_RADIUS_M / 111320.0
    r_lon = FALLBACK_BLOCK_RADIUS_M / (111320.0 * cos_lat)
    ring = [
        (
            clon + r_lon * math.cos(2.0 * math.pi * k / 32),
            clat + r_lat * math.sin(2.0 * math.pi * k / 32),
        )
        for k in range(33)
    ]
    return Polygon(ring), "school_block_140m", str(site_meta.get("name") or sid), "school_block_140m", True


def extract_fences_near_boundary(
    poly: Polygon | MultiPolygon,
    clat: float,
    clon: float,
    fence_lines: list[LineString | MultiLineString],
) -> tuple[float, float, float, float, list[list[list[float]]]]:
    """Compute (area_m2, perimeter_m, fence_backed_m, fence_backed_pct, context_fences)."""
    cos_lat = math.cos(math.radians(clat))
    def to_m(coords):
        result = coords.copy()
        result[:, 0] = (coords[:, 0] - clon) * 111320.0 * cos_lat
        result[:, 1] = (coords[:, 1] - clat) * 111320.0
        return result

    def to_ll(coords):
        return coords / (111320.0 * cos_lat, 111320.0) + (clon, clat)

    poly_m = transform(poly, to_m)
    area_m2 = float(poly_m.area)
    bdy_m = poly_m.boundary
    perim_m = float(bdy_m.length)
    if perim_m <= 0.0:
        return area_m2, 0.0, 0.0, 0.0, []

    bdy_buf = bdy_m.buffer(FENCE_BUFFER_M)
    clipped_m_lines: list[LineString] = []

    for geom in fence_lines:
        geom_m = transform(geom, to_m)
        if not geom_m.intersects(bdy_buf):
            continue
        inter = geom_m.intersection(bdy_buf)
        if inter.is_empty:
            continue
        if isinstance(inter, LineString) and inter.length >= 8.0:
            clipped_m_lines.append(inter)
        elif isinstance(inter, MultiLineString):
            for sub in inter.geoms:
                if sub.length >= 8.0:
                    clipped_m_lines.append(sub)

    if not clipped_m_lines:
        return area_m2, perim_m, 0.0, 0.0, []

    fences_union = unary_union(clipped_m_lines)
    fence_buf_for_bdy = fences_union.buffer(FENCE_BUFFER_M)
    overlap_bdy = bdy_m.intersection(fence_buf_for_bdy)
    fence_backed_m = float(overlap_bdy.length) if not overlap_bdy.is_empty else 0.0
    fence_backed_pct = round(min(100.0, (fence_backed_m / perim_m) * 100.0), 1)

    context_fences: list[list[list[float]]] = []
    for line_m in clipped_m_lines:
        line_ll = transform(line_m, to_ll)
        coords = [[round(pt[1], 6), round(pt[0], 6)] for pt in line_ll.coords]
        if len(coords) >= 2:
            context_fences.append(coords)

    return area_m2, perim_m, fence_backed_m, fence_backed_pct, context_fences


# ---------------------------------------------------------------------------
# Liberal Arts College geometry extraction
# ---------------------------------------------------------------------------


def score_lac_polygon(
    site_meta: dict[str, Any],
    osm_name: str,
    osm_operator: str = "",
    contains_center: bool = False,
    tag_kind: str = "university",
) -> int:
    """Score institution-matched campus polygon with explicit rival rejection."""
    sid = str(site_meta["id"])
    target_name = ascii_fold(str(site_meta.get("name") or "")).lower()
    short_name = ascii_fold(str(site_meta.get("short_name") or "")).lower()
    cand_text = ascii_fold(f"{osm_name} {osm_operator}").lower().strip()

    if cand_text:
        for rival in _LAC_RIVAL_SUBSTRINGS.get(sid, ()):
            if rival in cand_text:
                return -100
        if NON_LAC_INST_RE.search(cand_text):
            return -100

    aliases = _LAC_ALIASES.get(sid, ())
    alias_hit = any(a in cand_text for a in aliases) if (aliases and cand_text) else False

    clean_target = re.sub(r"\([^)]*\)", " ", target_name)
    drop_toks = _DROP_OVERLAP_TOKENS.get(sid, frozenset())
    dist_toks = {
        t
        for t in re.split(r"[^a-z0-9]+", f"{clean_target} {short_name}")
        if len(t) >= 3 and t not in _INST_STOPWORDS and t not in drop_toks
    }
    cand_toks = set(re.split(r"[^a-z0-9]+", cand_text)) if cand_text else set()
    overlap = dist_toks & cand_toks

    if cand_text and any(
        k in cand_text for k in ("university", "college", "institute", "school", "conservatory")
    ):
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


def _is_rival_landmark(sid: str, lm_name: str, lm_op: str) -> bool:
    cand = ascii_fold(f"{lm_name} {lm_op}").lower().strip()
    if not cand:
        return False
    for rival in _LAC_RIVAL_SUBSTRINGS.get(sid, ()):
        if rival in cand:
            return True
    if NON_LAC_INST_RE.search(cand):
        return True
    return False


def fetch_lac_presets(
    site_meta: dict[str, Any],
    merged_poly: Polygon | MultiPolygon,
    rivals: Sequence[Polygon | MultiPolygon] = (),
    endpoint: str = DEFAULT_QLEVER_URL,
) -> list[dict[str, Any]]:
    """Extract clean campus presets for a liberal arts college matching _extract_lac50."""
    sid = str(site_meta["id"])
    short_name = str(site_meta.get("short_name") or site_meta.get("name") or sid)
    name = str(site_meta.get("name") or sid)
    clat, clon = float(site_meta["lat"]), float(site_meta["lon"])

    presets: list[dict[str, Any]] = [
        {
            "id": f"{sid}_center",
            "label": f"{short_name} Main Quad / Center",
            "short_label": "Campus Center",
            "description": f"Central academic quad at {name}",
            "lat": round(clat, 5),
            "lon": round(clon, 5),
        }
    ]

    rels = effective_county_rels(site_meta)
    rel_filter = " ".join(f"osmrel:{rid}" for rid in rels) if rels else ""
    where_cnty = f"VALUES ?cnty {{ {rel_filter} }}\n          ?s ogc:sfIntersects ?cnty .\n" if rels else ""
    s, w, n, e = bbox_around(clat, clon, 900.0)

    q_lm = f"""
    PREFIX osmrel: <https://www.openstreetmap.org/relation/>
    PREFIX osmkey: <https://www.openstreetmap.org/wiki/Key:>
    PREFIX ogc: <http://www.opengis.net/rdf#>
    PREFIX geo: <http://www.opengis.net/ont/geosparql#>
    PREFIX geof: <http://www.opengis.net/def/function/geosparql/>
    SELECT ?name ?op ?bldg ?am ?centWkt WHERE {{
      {{
        SELECT ?s ?name ?bldg ?am ?centWkt WHERE {{
          {where_cnty}
          ?s osmkey:name ?name ;
             geo:hasGeometry/geo:asWKT ?wkt .
          {{
            ?s osmkey:building ?bldg .
          }} UNION {{
            VALUES ?am {{ "library" "community_centre" "place_of_worship" "arts_centre" "theatre" }}
            ?s osmkey:amenity ?am .
          }} UNION {{
            ?s osmkey:leisure "park" . BIND("park" AS ?am)
          }} UNION {{
            ?s osmkey:place "square" . BIND("square" AS ?am)
          }} UNION {{
            ?s osmkey:barrier "gate" . BIND("gate" AS ?am)
          }}
          BIND(geof:centroid(?wkt) AS ?centWkt)
          FILTER(
            geof:latitude(?centWkt) >= {s:.6f} && geof:latitude(?centWkt) <= {n:.6f} &&
            geof:longitude(?centWkt) >= {w:.6f} && geof:longitude(?centWkt) <= {e:.6f}
          )
        }}
      }}
      OPTIONAL {{ ?s osmkey:operator ?op }}
    }}
    """
    lm_rows = qlever_json(q_lm, endpoint=endpoint)

    parsed_lms: list[tuple[str, str, str, float, float]] = []
    for r in lm_rows:
        nm = " ".join(repair_mojibake(r.get("name") or "").split())
        if not nm or len(nm) > 52:
            continue
        if BAD_PRESET_RE.search(nm):
            continue
        if re.match(r"^\d+\s+[A-Za-z]", nm):
            continue
        m_pt = _POINT_WKT_RE.match(r.get("centWkt") or "")
        if not m_pt:
            continue
        llon, llat = float(m_pt.group(1)), float(m_pt.group(2))
        op = " ".join(repair_mojibake(r.get("op") or "").split())
        am = r.get("am") or ""
        parsed_lms.append((nm, op, am, llat, llon))

    scored_inside: list[tuple[int, float, str, float, float]] = []
    scored_near: list[tuple[int, float, str, float, float]] = []
    seen_names: set[str] = set()

    for nm, op, am, llat, llon in parsed_lms:
        low = nm.lower()
        if low in seen_names:
            continue
        if _is_rival_landmark(sid, nm, op):
            continue
        d_center = haversine_m(clat, clon, llat, llon)
        if d_center < 50.0 or d_center > 850.0:
            continue

        d_border, _, _ = polygon_edge_distance_m(merged_poly, llat, llon)
        if d_border > 60.0:
            continue
        pt_obj = Point(llon, llat)
        if d_border > 0.0 and any(rp.contains(pt_obj) or rp.touches(pt_obj) for rp in rivals):
            continue

        seen_names.add(low)
        prio = 1
        if any(w in low for w in ("campus center", "student center", "student union", "college center", "commons", "union")) and "credit union" not in low:
            prio = 5
        elif "library" in low or am == "library":
            prio = 4
        elif any(w in low for w in ("chapel", "quad", "gate", "gates", "memorial", "museum", "observatory", "hall", "plaza", "arch")):
            prio = 3

        rec = (-prio, d_center, nm, round(llat, 5), round(llon, 5))
        if d_border == 0.0:
            scored_inside.append(rec)
        else:
            scored_near.append(rec)

    scored_inside.sort()
    scored_near.sort()
    ordered_cands = scored_inside + scored_near

    used_slugs = {p["id"] for p in presets}
    cos_lat = math.cos(math.radians(clat))
    min_sep_m = 95.0 if merged_poly.area * (111320.0**2) * cos_lat < 120000.0 else 110.0

    for _, _, nm, llat, llon in ordered_cands:
        if len(presets) >= 4:
            break
        if all(haversine_m(llat, llon, p["lat"], p["lon"]) >= min_sep_m for p in presets):
            base_slug = re.sub(r"[^a-z0-9]+", "_", ascii_fold(nm).lower()).strip("_")[:22] or f"lm_{len(presets)}"
            slug = base_slug
            suffix = 2
            while slug in used_slugs:
                slug = f"{base_slug[:19]}_{suffix}"
                suffix += 1
            used_slugs.add(slug)
            presets.append(
                {
                    "id": slug,
                    "label": nm,
                    "short_label": nm[:18],
                    "description": f"{nm} ({short_name})",
                    "lat": llat,
                    "lon": llon,
                }
            )

    return presets


def fetch_academic_core_polygon(
    site_meta: dict[str, Any],
    *,
    endpoint: str = DEFAULT_QLEVER_URL,
    clip_radius_m: float = CORE_CLIP_RADIUS_M,
) -> tuple[Polygon | MultiPolygon, str, str]:
    """Extract institution-matched academic core polygon clipped at `clip_radius_m`."""
    clat, clon = float(site_meta["lat"]), float(site_meta["lon"])
    short_name = str(site_meta.get("short_name") or site_meta.get("name") or site_meta["id"])
    rels = effective_county_rels(site_meta)
    rel_filter = " ".join(f"osmrel:{rid}" for rid in rels) if rels else ""
    where_cnty = f"VALUES ?cnty {{ {rel_filter} }}\n      ?s ogc:sfIntersects ?cnty .\n" if rels else ""
    s, w, n, e = bbox_around(clat, clon, clip_radius_m + 50.0)

    sparql = f"""
    PREFIX osmrel: <https://www.openstreetmap.org/relation/>
    PREFIX osmkey: <https://www.openstreetmap.org/wiki/Key:>
    PREFIX ogc: <http://www.opengis.net/rdf#>
    PREFIX geo: <http://www.opengis.net/ont/geosparql#>
    PREFIX geof: <http://www.opengis.net/def/function/geosparql/>
    SELECT ?s ?name ?op ?tag ?wkt WHERE {{
      {where_cnty}
      ?s geo:hasGeometry/geo:asWKT ?wkt .
      {{
        VALUES ?am {{ "university" "college" }}
        ?s osmkey:amenity ?am .
        BIND(?am AS ?tag)
      }} UNION {{
        ?s osmkey:landuse "institutional" .
        BIND("institutional" AS ?tag)
      }} UNION {{
        VALUES ?bu {{ "university" "college" "academic" "chapel" "dormitory" }}
        ?s osmkey:building ?bu .
        BIND("building_uni" AS ?tag)
      }}
      BIND(geof:centroid(?wkt) AS ?cent)
      FILTER(
        geof:latitude(?cent) >= {s:.6f} && geof:latitude(?cent) <= {n:.6f} &&
        geof:longitude(?cent) >= {w:.6f} && geof:longitude(?cent) <= {e:.6f}
      )
      OPTIONAL {{ ?s osmkey:name ?name }}
      OPTIONAL {{ ?s osmkey:operator ?op }}
    }}
    """
    rows = qlever_json(sparql, endpoint=endpoint)
    cos_lat = math.cos(math.radians(clat))
    deg_lat = clip_radius_m / 111320.0
    deg_lon = clip_radius_m / (111320.0 * max(0.2, cos_lat))
    cbox = box(clon - deg_lon, clat - deg_lat, clon + deg_lon, clat + deg_lat)
    cpt = Point(clon, clat)

    scored: list[tuple[int, float, str, str, Polygon | MultiPolygon]] = []
    for r in rows:
        wkt_str = r.get("wkt", "")
        if not (wkt_str.startswith("POLYGON") or wkt_str.startswith("MULTIPOLYGON")):
            continue
        try:
            geom = extract_polygonal_geom(shapely_wkt.loads(wkt_str))
        except Exception:
            continue
        if geom.is_empty:
            continue
        clipped = extract_polygonal_geom(geom.intersection(cbox))
        if clipped.is_empty:
            continue
        area_m2 = clipped.area * (111320.0**2) * cos_lat
        if area_m2 < 300.0:
            continue

        osm_name = r.get("name", "")
        osm_op = r.get("op", "")
        tag_kind = r.get("tag", "university")
        contains_c = geom.contains(cpt) or geom.touches(cpt)

        sc = score_lac_polygon(site_meta, osm_name, osm_op, contains_center=contains_c, tag_kind=tag_kind)
        if sc > 0:
            uri = r.get("s", "")
            parts = uri.rstrip("/").split("/")
            oid = f"{parts[-2]}/{parts[-1]}" if len(parts) >= 2 else (uri or "campus_core")
            scored.append((sc, area_m2, oid, osm_name, clipped))

    scored.sort(key=lambda x: (-x[0], -x[1]))
    if scored:
        top_sc = scored[0][0]
        top_oid = scored[0][2]
        chosen = [c[4] for c in scored if c[0] >= max(60, top_sc - 60)]
        merged = extract_polygonal_geom(unary_union(chosen))
        desc = f"Academic campus perimeter around {short_name} (clipped within {int(clip_radius_m)}m of core quad)"
        return merged, top_oid, desc

    # Fallback to circular polygon at 220m
    r_lat = 220.0 / 111320.0
    r_lon = 220.0 / (111320.0 * max(0.2, cos_lat))
    ring = [
        (
            clon + r_lon * math.cos(2.0 * math.pi * k / 32),
            clat + r_lat * math.sin(2.0 * math.pi * k / 32),
        )
        for k in range(33)
    ]
    desc = f"Urban campus block perimeter around {short_name}"
    return Polygon(ring), "urban_core_block", desc


# ---------------------------------------------------------------------------
# Explicit sites (kind == "site"): footprint parts, named points, derived scope
# ---------------------------------------------------------------------------

_OSM_REF_RE = re.compile(r"^(node|way|relation)/(\d+)$")
_OSM_IRI = "https://www.openstreetmap.org/"
# Admin level that scopes QLever queries, in order of preference (US counties are level 6).
SCOPE_ADMIN_LEVELS = ("6", "5", "7", "4", "8")
SITE_POINT_PART_RADIUS_M = 25.0
SITE_PRIVATE_AREA_BUFFER_M = 30.0
SITE_MAX_EXTRA_WALK_RADIUS_M = 1700.0  # ways and POIs are fetched ~1.8 km beyond the walk radius


def parse_osm_ref(ref: Any) -> str:
    """Normalize `way/123` (or `{"osm": "way/123"}`) and reject anything else."""
    raw = ref.get("osm") if isinstance(ref, dict) else ref
    m = _OSM_REF_RE.match(str(raw or "").strip())
    if not m:
        raise ValueError(f"Invalid OSM reference {raw!r} (expected node/<id>, way/<id> or relation/<id>)")
    return f"{m.group(1)}/{m.group(2)}"


def buffer_m(geom: Any, meters: float, lat0: float, lon0: float) -> Any:
    """Buffer a lon/lat geometry by `meters` using a local equirectangular projection."""
    kx = 111320.0 * math.cos(math.radians(lat0))
    ky = 110540.0
    local = transform(geom, lambda coords: (coords - (lon0, lat0)) * (kx, ky))
    return transform(local.buffer(meters), lambda coords: coords / (kx, ky) + (lon0, lat0))


def resolve_osm_geometries(
    refs: Sequence[str], *, endpoint: str = DEFAULT_QLEVER_URL, missing_ok: bool = False
) -> dict[str, Any]:
    """`ref -> shapely geometry` (lon/lat) for OSM elements; raises if any ref is unknown."""
    refs = sorted(set(refs))
    if not refs:
        return {}
    values = " ".join(f"<{_OSM_IRI}{r}>" for r in refs)
    sparql = f"""
    PREFIX geo: <http://www.opengis.net/ont/geosparql#>
    SELECT ?s ?wkt WHERE {{ VALUES ?s {{ {values} }} ?s geo:hasGeometry/geo:asWKT ?wkt . }}
    """
    out: dict[str, Any] = {}
    for row in qlever_json(sparql, endpoint=endpoint):
        try:
            out[row["s"].removeprefix(_OSM_IRI)] = shapely_wkt.loads(row["wkt"])
        except Exception:
            continue
    missing = [r for r in refs if r not in out]
    if missing and not missing_ok:
        raise ValueError(f"OSM elements not found: {missing}")
    return out


def derive_scope_rels(refs: Sequence[str], *, endpoint: str = DEFAULT_QLEVER_URL) -> list[str]:
    """
    Admin relations that scope a site's QLever queries: the county-sized areas containing any
    of `refs`, plus every same-level area touching them (so the walk radius is covered near
    borders). Works anywhere OSM has administrative boundaries.
    """
    level, base = containing_admin_rels(refs, endpoint=endpoint)
    base_values = " ".join(f"<{_OSM_IRI}relation/{a}>" for a in base)
    rows = qlever_json(
        f"""
        PREFIX osmkey: <https://www.openstreetmap.org/wiki/Key:>
        PREFIX ogc: <http://www.opengis.net/rdf#>
        SELECT DISTINCT ?n WHERE {{
          VALUES ?a {{ {base_values} }}
          ?a ogc:sfTouches ?n . ?n osmkey:boundary "administrative" ; osmkey:admin_level ?lvl .
          FILTER(STR(?lvl) = "{level}")
        }}
        """,
        endpoint=endpoint,
    )
    rels = set(base) | {r["n"].rsplit("/", 1)[1] for r in rows if "/relation/" in r["n"]}
    return sorted(rels, key=int)


def containing_admin_rels(
    refs: Sequence[str], *, endpoint: str = DEFAULT_QLEVER_URL
) -> tuple[str, list[str]]:
    """`(admin_level, relation ids)` of the county-sized areas containing any of `refs`."""
    values = " ".join(f"<{_OSM_IRI}{r}>" for r in sorted(set(refs)))
    rows = qlever_json(
        f"""
        PREFIX osmkey: <https://www.openstreetmap.org/wiki/Key:>
        PREFIX ogc: <http://www.opengis.net/rdf#>
        SELECT DISTINCT ?a ?lvl WHERE {{
          VALUES ?s {{ {values} }}
          ?a ogc:sfContains ?s ; osmkey:boundary "administrative" ; osmkey:admin_level ?lvl .
        }}
        """,
        endpoint=endpoint,
    )
    by_level: dict[str, set[str]] = defaultdict(set)
    for r in rows:
        if "/relation/" in r["a"]:
            by_level[str(r["lvl"])].add(r["a"])
    level = next((lv for lv in SCOPE_ADMIN_LEVELS if by_level.get(lv)), None)
    if level is None:
        raise ValueError(f"No administrative area contains any of {sorted(set(refs))}; set county_rels")
    return level, sorted((iri.rsplit("/", 1)[1] for iri in by_level[level]), key=int)


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", ascii_fold(text).lower()).strip("_") or "point"


def resolve_site_spec(site_meta: dict[str, Any], *, endpoint: str = DEFAULT_QLEVER_URL) -> dict[str, Any]:
    """
    Resolve an explicit site's manifest data into geometry: the footprint (union of its parts),
    point presets (main first), query scope, extent from the center, walk radius, and the area
    whose private paths are walkable.

    Manifest fields: `footprint` (list of `"way/1"`, `{"osm": ...}` or `{"geojson": {...}}`),
    `points` (list of `{label, osm | lat+lon, short_label?, id?, description?, main?}`),
    optional `anchor` (OSM ref) and `county_rels` (explicit query scope).
    """
    from shapely.geometry import shape

    sid = str(site_meta["id"])
    clat, clon = float(site_meta["lat"]), float(site_meta["lon"])
    short_name = str(site_meta.get("short_name") or site_meta.get("name") or sid)

    parts = list(site_meta.get("footprint") or [])
    points = list(site_meta.get("points") or [])
    part_refs = [parse_osm_ref(p) for p in parts if not (isinstance(p, dict) and "geojson" in p)]
    point_refs = [parse_osm_ref(p) for p in points if p.get("osm")]
    anchor_refs = [parse_osm_ref(site_meta["anchor"])] if site_meta.get("anchor") else []
    geoms = resolve_osm_geometries(anchor_refs + part_refs + point_refs, endpoint=endpoint)

    polys: list[Any] = []
    for p in parts:
        g = shape(p["geojson"]) if isinstance(p, dict) and "geojson" in p else geoms[parse_osm_ref(p)]
        poly = extract_polygonal_geom(g)
        if poly.is_empty:  # a node or an open way still marks part of the site
            poly = extract_polygonal_geom(buffer_m(g, SITE_POINT_PART_RADIUS_M, clat, clon))
        polys.append(poly)
    if not polys:
        raise ValueError(f"[{sid}] an explicit site needs at least one footprint part")
    footprint = extract_polygonal_geom(unary_union(polys))

    presets: list[dict[str, Any]] = []
    for p in points:
        label = str(p.get("label") or "").strip()
        if not label:
            raise ValueError(f"[{sid}] every point needs a label: {p!r}")
        if p.get("osm"):
            g = geoms[parse_osm_ref(p)]
            pt = g if isinstance(g, Point) else g.representative_point()
            plat, plon = pt.y, pt.x
        else:
            plat, plon = float(p["lat"]), float(p["lon"])
        presets.append(
            {
                "id": str(p.get("id") or f"{sid}_{_slug(label)}"),
                "label": label if short_name.lower() in label.lower() else f"{short_name} {label}",
                "short_label": str(p.get("short_label") or label),
                "description": str(p.get("description") or label),
                "lat": round(plat, 6),
                "lon": round(plon, 6),
                "_main": bool(p.get("main")),
            }
        )
    if not presets:
        presets.append(
            {
                "id": f"{sid}_center",
                "label": f"{short_name} Center",
                "short_label": "Center",
                "description": f"Center of {short_name}",
                "lat": round(clat, 6),
                "lon": round(clon, 6),
                "_main": True,
            }
        )
    presets.sort(key=lambda pr: not pr["_main"])  # stable: the main point drives point metrics
    for pr in presets:
        del pr["_main"]

    if site_meta.get("county_rels"):
        scope = [str(r) for r in site_meta["county_rels"]]
    elif anchor_refs or part_refs or point_refs:
        scope = derive_scope_rels(anchor_refs + part_refs + point_refs, endpoint=endpoint)
    else:
        raise ValueError(f"[{sid}] needs an OSM anchor or part, or explicit county_rels, to scope queries")

    extent_m = max(
        haversine_m(clat, clon, lat, lon)
        for poly in getattr(footprint, "geoms", [footprint])
        for lon, lat in poly.exterior.coords
    )
    # A 25-minute walk from any footprint edge must stay inside the walk graph.
    extra = min(max(0.0, extent_m - CORE_CLIP_RADIUS_M), SITE_MAX_EXTRA_WALK_RADIUS_M)

    return {
        "footprint": footprint,
        "part_refs": part_refs,
        "presets": presets,
        "scope_rels": scope,
        "extent_m": round(extent_m, 1),
        "walk_radius_m": EXPORT_WALK_RADIUS_M + round(extra, 1),
        "private_area": buffer_m(footprint, SITE_PRIVATE_AREA_BUFFER_M, clat, clon),
    }


# ---------------------------------------------------------------------------
# High-level OSM fetcher for a site
# ---------------------------------------------------------------------------


def fetch_osm_for_site(
    site_meta: dict[str, Any],
    *,
    endpoint: str = DEFAULT_QLEVER_URL,
    v2_bundle: dict[str, Any] | None = None,
    walk_radius_m: float = EXPORT_WALK_RADIUS_M,
    kind: str = KIND_UNIVERSITY,
) -> dict[str, Any]:
    """
    Fetch ways and POIs, and derive the site's border origins and point presets by its kind:
    explicit footprint and points for `site`, or the school heuristics for the others.
    """
    sid = str(site_meta["id"])
    is_hs = kind == KIND_HIGH_SCHOOL
    is_lac = kind == KIND_LIBERAL_ARTS

    clat, clon = float(site_meta["lat"]), float(site_meta["lon"])

    site_spec: dict[str, Any] | None = None
    private_area = None
    if kind == KIND_SITE:
        site_spec = resolve_site_spec(site_meta, endpoint=endpoint)
        site_meta = {**site_meta, "county_rels": site_spec["scope_rels"]}
        walk_radius_m = site_spec["walk_radius_m"]
        private_area = site_spec["private_area"]

    ways = fetch_site_ways(site_meta, endpoint=endpoint)
    osm_pois = fetch_site_osm_pois(site_meta, endpoint=endpoint)

    net = build_compressed_walk_network(ways, clat, clon, radius_m=walk_radius_m, private_area=private_area)

    border_origins: list[dict[str, Any]] = []
    presets_spec: list[dict[str, Any]] = []
    point_presets: list[dict[str, Any]] = []
    context_lines: list[list[list[float]]] = []
    border_mode = "open_perimeter"
    border_desc = ""
    border_osm_id = ""
    border_wkt = ""

    if site_spec is not None:
        poly = site_spec["footprint"]
        border_wkt = shapely_wkt.dumps(poly, rounding_precision=6)
        border_osm_id = ",".join(site_spec["part_refs"]) or "footprint"
        short_name = str(site_meta.get("short_name") or site_meta.get("name") or sid)
        n_parts = len(getattr(poly, "geoms", [poly]))
        border_desc = f"Footprint of {short_name}" + (f" ({n_parts} parts)" if n_parts > 1 else "")
        for snap_buf in (25.0, 60.0):
            bo = compute_border_origin(
                net=net,
                border_id=f"{sid}_footprint",
                label=f"{short_name} Border",
                short_label="Border",
                description=border_desc,
                osm_id=border_osm_id,
                poly=poly,
                mode=border_mode,
                snap_buffer_m=snap_buf,
            )
            if bo["seeds"]:
                break
        border_origins = [bo]
        presets_spec = site_spec["presets"]
        point_presets = [{**pr, "snap": net.snap_point_continuous(pr["lat"], pr["lon"])} for pr in presets_spec]

    elif is_hs:
        # 1. School polygon & fences
        rels = effective_county_rels(site_meta)
        rel_filter = " ".join(f"osmrel:{rid}" for rid in rels) if rels else ""
        s, w, n, e = bbox_around(clat, clon, HS_CORE_CLIP_RADIUS_M + 50.0)
        where_cnty = f"VALUES ?cnty {{ {rel_filter} }}\n          ?s ogc:sfIntersects ?cnty .\n" if rels else ""

        q_sch = f"""
        PREFIX osmrel: <https://www.openstreetmap.org/relation/>
        PREFIX osmkey: <https://www.openstreetmap.org/wiki/Key:>
        PREFIX ogc: <http://www.opengis.net/rdf#>
        PREFIX geo: <http://www.opengis.net/ont/geosparql#>
        PREFIX geof: <http://www.opengis.net/def/function/geosparql/>
        SELECT ?s ?name ?op ?tag ?wkt WHERE {{
          {where_cnty}
          ?s geo:hasGeometry/geo:asWKT ?wkt .
          {{
            ?s osmkey:amenity "school" . BIND("school" AS ?tag)
          }} UNION {{
            ?s osmkey:building "school" . BIND("building_school" AS ?tag)
          }} UNION {{
            ?s osmkey:landuse "education" . BIND("education" AS ?tag)
          }}
          BIND(geof:centroid(?wkt) AS ?c)
          FILTER(
            geof:latitude(?c) >= {s:.6f} && geof:latitude(?c) <= {n:.6f} &&
            geof:longitude(?c) >= {w:.6f} && geof:longitude(?c) <= {e:.6f}
          )
          OPTIONAL {{ ?s osmkey:name ?name }}
          OPTIONAL {{ ?s osmkey:operator ?op }}
        }}
        """
        sch_rows = qlever_json(q_sch, endpoint=endpoint)
        school_feats: list[tuple[str, str, str, str, Polygon | MultiPolygon]] = []
        for r in sch_rows:
            try:
                g = extract_polygonal_geom(shapely_wkt.loads(r["wkt"]))
                if not g.is_empty:
                    school_feats.append((r.get("s", ""), r.get("name", ""), r.get("op", ""), r.get("tag", "school"), g))
            except Exception:
                continue

        poly, top_oid, top_nm, top_tag, is_fallback = match_high_school_polygon(site_meta, school_feats)
        border_wkt = shapely_wkt.dumps(poly, rounding_precision=6)
        border_osm_id = top_oid

        # Fences
        where_cnty_w = f"VALUES ?cnty {{ {rel_filter} }}\n          ?w ogc:sfIntersects ?cnty .\n" if rels else ""
        q_fen = f"""
        PREFIX osmrel: <https://www.openstreetmap.org/relation/>
        PREFIX osmkey: <https://www.openstreetmap.org/wiki/Key:>
        PREFIX ogc: <http://www.opengis.net/rdf#>
        PREFIX geo: <http://www.opengis.net/ont/geosparql#>
        PREFIX geof: <http://www.opengis.net/def/function/geosparql/>
        SELECT ?w ?wkt WHERE {{
          {where_cnty_w}
          ?w osmkey:barrier ?b ;
             geo:hasGeometry/geo:asWKT ?wkt .
          VALUES ?b {{ "fence" "wall" }}
          BIND(geof:centroid(?wkt) AS ?c)
          FILTER(
            geof:latitude(?c) >= {s:.6f} && geof:latitude(?c) <= {n:.6f} &&
            geof:longitude(?c) >= {w:.6f} && geof:longitude(?c) <= {e:.6f}
          )
        }}
        """
        fen_rows = qlever_json(q_fen, endpoint=endpoint)
        fence_lines: list[LineString | MultiLineString] = []
        for r in fen_rows:
            try:
                g = shapely_wkt.loads(r["wkt"])
                if isinstance(g, (LineString, MultiLineString)):
                    fence_lines.append(g)
            except Exception:
                continue

        _, _, _, fence_pct, context_fences = extract_fences_near_boundary(poly, clat, clon, fence_lines)
        short_name = str(site_meta.get("short_name") or site_meta.get("name") or sid)

        bo_gates = compute_border_origin(
            net=net,
            border_id=f"{sid}_walkable_gates",
            label=f"{short_name} Border (Real Walkable Gates)",
            short_label="Real Walkable Gates",
            description=(
                f"Exits ONLY where mapped streets/footways cross {border_osm_id} — "
                f"respects fenced school perimeter ({fence_pct:.0f}% fence-backed)"
            ),
            osm_id=border_osm_id,
            poly=poly,
            mode="walkable_gates",
            snap_buffer_m=0.0,
        )
        bo_open = compute_border_origin(
            net=net,
            border_id=f"{sid}_campus",
            label=f"{short_name} Campus Border",
            short_label="Campus Border",
            description=(
                f"School campus perimeter around {short_name} "
                f"({'140m urban school block' if is_fallback else f'{border_osm_id}, clipped within 450m'})"
            ),
            osm_id=border_osm_id,
            poly=poly,
            mode="open_perimeter",
            snap_buffer_m=25.0,
        )

        has_valid_gates = len(bo_gates.get("crossing_edges", [])) >= 1 and len(bo_gates.get("seeds", [])) >= 1
        if (not is_fallback) and fence_pct >= FENCE_MIN_PCT and has_valid_gates:
            border_mode = "walkable_gates"
            border_desc = bo_gates["description"]
            unfenced_alt = dict(bo_open)
            unfenced_alt["id"] = f"{sid}_unfenced_perimeter"
            unfenced_alt["label"] = f"{short_name} Hypothetical Unfenced Perimeter"
            unfenced_alt["short_label"] = "Hypothetical Unfenced"
            border_origins = [bo_gates, unfenced_alt]
            context_lines = [
                {
                    "id": f"{sid}_perimeter_fences",
                    "label": f"Fenced {short_name} Campus Perimeter (No Gate Access)",
                    "color": "#dc2626",
                    "lines": context_fences,
                }
            ]
        else:
            border_mode = "open_perimeter"
            border_desc = bo_open["description"]
            border_origins = [bo_open]
            context_lines = []

        main_lat, main_lon = round(clat, 5), round(clon, 5)
        main_snap = net.snap_point_continuous(main_lat, main_lon)
        presets_spec = [
            {
                "id": f"{sid}_main_entrance",
                "label": f"{short_name} Main Entrance / Quad",
                "short_label": "Main Entrance",
                "description": f"Primary student entrance & central quad at {site_meta.get('name') or sid}",
                "lat": main_lat,
                "lon": main_lon,
            }
        ]
        point_presets = [{**presets_spec[0], "snap": main_snap}]

    elif is_lac:
        poly, top_oid, border_desc = fetch_academic_core_polygon(site_meta, endpoint=endpoint)
        border_wkt = shapely_wkt.dumps(poly, rounding_precision=6)
        border_osm_id = top_oid
        border_mode = "open_perimeter"

        short_name = str(site_meta.get("short_name") or site_meta.get("name") or sid)
        bo = compute_border_origin(
            net=net,
            border_id=f"{sid}_campus",
            label=f"{short_name} Campus Border",
            short_label="Campus Border",
            description=border_desc,
            osm_id=border_osm_id,
            poly=poly,
            mode=border_mode,
            snap_buffer_m=25.0,
        )
        if not bo["seeds"]:
            bo = compute_border_origin(
                net=net,
                border_id=f"{sid}_campus",
                label=f"{short_name} Campus Border",
                short_label="Campus Border",
                description=border_desc,
                osm_id=border_osm_id,
                poly=poly,
                mode="open_perimeter",
                snap_buffer_m=60.0,
            )
        border_origins = [bo]

        presets_spec = fetch_lac_presets(site_meta, poly, rivals=[], endpoint=endpoint)
        point_presets = []
        for pr in presets_spec:
            snap = net.snap_point_continuous(pr["lat"], pr["lon"])
            point_presets.append({**pr, "snap": snap})

    else:
        # University
        if v2_bundle and "border_origins" in v2_bundle:
            for bo_raw in v2_bundle["border_origins"]:
                poly = rings_to_shapely_poly(bo_raw["rings"])
                mode = str(bo_raw.get("mode") or "open_perimeter")
                snap_buf = float(bo_raw.get("snap_buffer_m", 25.0 if mode == "open_perimeter" else 0.0))
                bo = compute_border_origin(
                    net=net,
                    border_id=str(bo_raw["id"]),
                    label=str(bo_raw["label"]),
                    short_label=str(bo_raw["short_label"]),
                    description=str(bo_raw["description"]),
                    osm_id=str(bo_raw["osm_id"]),
                    poly=poly,
                    mode=mode,
                    snap_buffer_m=snap_buf,
                )
                bo["rings"] = bo_raw["rings"]
                if not bo["seeds"]:
                    bo = compute_border_origin(
                        net=net,
                        border_id=str(bo_raw["id"]),
                        label=str(bo_raw["label"]),
                        short_label=str(bo_raw["short_label"]),
                        description=str(bo_raw["description"]),
                        osm_id=str(bo_raw["osm_id"]),
                        poly=poly,
                        mode="open_perimeter",
                        snap_buffer_m=60.0,
                    )
                    bo["rings"] = bo_raw["rings"]
                border_origins.append(bo)

            border_wkt = shapely_wkt.dumps(rings_to_shapely_poly(v2_bundle["border_origins"][0]["rings"]))
            border_mode = v2_bundle["border_origins"][0].get("mode", "open_perimeter")
            border_desc = v2_bundle["border_origins"][0].get("description", "")
            border_osm_id = v2_bundle["border_origins"][0].get("osm_id", "")

            for pr in v2_bundle.get("point_presets", []):
                plat, plon = float(pr["lat"]), float(pr["lon"])
                snap = net.snap_point_continuous(plat, plon)
                spec = {
                    "id": str(pr["id"]),
                    "label": str(pr["label"]),
                    "short_label": str(pr["short_label"]),
                    "description": str(pr["description"]),
                    "lat": plat,
                    "lon": plon,
                }
                presets_spec.append(spec)
                point_presets.append({**spec, "snap": snap})
        else:
            # Fallback academic core polygon
            poly, top_oid, top_nm = fetch_academic_core_polygon(site_meta, endpoint=endpoint)
            border_wkt = shapely_wkt.dumps(poly, rounding_precision=6)
            border_osm_id = top_oid
            border_mode = "open_perimeter"

            short_name = str(site_meta.get("short_name") or site_meta.get("name") or sid)
            bo = compute_border_origin(
                net=net,
                border_id=f"{sid}_campus",
                label=f"{short_name} Campus Border",
                short_label="Campus Border",
                description=f"Campus perimeter around {short_name}",
                osm_id=border_osm_id,
                poly=poly,
                mode=border_mode,
                snap_buffer_m=25.0,
            )
            border_origins = [bo]
            plat, plon = round(clat, 5), round(clon, 5)
            snap = net.snap_point_continuous(plat, plon)
            presets_spec = [
                {
                    "id": f"{sid}_central_quad",
                    "label": f"{short_name} Central Quad",
                    "short_label": "Central Quad",
                    "description": f"Central campus green at {short_name}",
                    "lat": plat,
                    "lon": plon,
                }
            ]
            point_presets = [{**presets_spec[0], "snap": snap}]

    return {
        "id": sid,
        "ways": ways,
        "osm_pois": osm_pois,
        "border_wkt": border_wkt,
        "border_origins": border_origins,
        "border_mode": border_mode,
        "border_desc": border_desc,
        "border_osm_id": border_osm_id,
        "presets_spec": presets_spec,
        "point_presets": point_presets,
        "presets": point_presets,
        "polygon": {"wkt": border_wkt},
        "context_lines": context_lines,
        "context_polygons": [],
        "nodes": net.nodes,
        "edges": net.edges,
        **(
            {
                "kind": KIND_SITE,
                "scope_rels": site_spec["scope_rels"],
                "extent_m": site_spec["extent_m"],
                "walk_radius_m": walk_radius_m,
                "private_area_wkt": shapely_wkt.dumps(private_area, rounding_precision=6),
            }
            if site_spec is not None
            else {}
        ),
    }


def fetch_osm_for_sites(
    sites: Sequence[dict[str, Any]],
    *,
    endpoint: str = DEFAULT_QLEVER_URL,
    v2_bundles_dir: Path | str | None = None,
    max_workers: int = 2,
    kinds: dict[str, str] | None = None,
) -> dict[str, dict[str, Any]]:
    """Fetch ways, POIs, and geometry for multiple sites with polite rate-limiting (max 2 concurrent)."""
    if not sites:
        return {}

    from ..ingest_v3 import resolve_v2_bundles_dir

    v2_dir = resolve_v2_bundles_dir(
        v2_bundles_dir,
        required=any((kinds or {}).get(str(s["id"]), KIND_UNIVERSITY) == KIND_UNIVERSITY for s in sites),
    )
    results: dict[str, dict[str, Any]] = {}

    def _worker(s: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        sid = str(s["id"])
        v2_bundle = None
        if v2_dir:
            v2_f = v2_dir / f"{sid}.json"
            if v2_f.is_file():
                try:
                    v2_bundle = json.loads(v2_f.read_text(encoding="utf-8"))
                except Exception:
                    pass
        kind = (kinds or {}).get(sid, KIND_UNIVERSITY)
        res = fetch_osm_for_site(s, endpoint=endpoint, v2_bundle=v2_bundle, kind=kind)
        return sid, res

    if len(sites) == 1 or max_workers <= 1:
        for s in sites:
            sid, res = _worker(s)
            results[sid] = res
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(max_workers, 2)) as ex:
            futs = [ex.submit(_worker, s) for s in sites]
            for fut in concurrent.futures.as_completed(futs):
                sid, res = fut.result()
                results[sid] = res

    return results
