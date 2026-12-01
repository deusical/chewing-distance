"""
Candidates near a site: OSM elements and Overture buildings, listed in the complete prompt so
the researcher picks footprint parts and points from real elements instead of recalling IDs.
"""

from __future__ import annotations

import json
import math
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import requests
from shapely import wkt as shapely_wkt

from ..constants import DEFAULT_OVERTURE_RELEASE
from ..fetch.osm import _OSM_IRI, containing_admin_rels, qlever_json
from ..fetch.overture import connect_duckdb
from ..geo import bbox_around, haversine_m

CANDIDATE_RADIUS_M = 1200
MAX_AREAS = 60
ADDRESSED_BUILDING_MIN_M2 = 1500  # unnamed buildings are listed by address from this size up (offices, not houses)
MAX_POINTS = 25
SITE_LANDUSE = frozenset(
    {"commercial", "industrial", "retail", "institutional", "education", "military", "religious", "construction"}
)
NEAREST_ADMIN_AREAS = 4

_PREFIX = """
PREFIX osmkey: <https://www.openstreetmap.org/wiki/Key:>
PREFIX geo: <http://www.opengis.net/ont/geosparql#>
PREFIX geof: <http://www.opengis.net/def/function/geosparql/>
PREFIX ogc: <http://www.opengis.net/rdf#>
PREFIX qlss: <https://qlever.cs.uni-freiburg.de/spatialSearch/>
"""
_TAGS = (
    "name", "operator", "building", "landuse", "amenity", "office", "public_transport", "railway", "entrance",
    "addr:housenumber", "addr:street",
)
_VAR = {k: "t_" + k.replace(":", "_") for k in _TAGS}


def _point(lat: float, lon: float) -> str:
    return f'"POINT({lon} {lat})"^^geo:wktLiteral'


def scope_near(lat: float, lon: float) -> list[str]:
    """
    County-sized admin relations around a point with no OSM element yet: the nearest few by
    centroid. Containment would be exact but takes ~20 s planet-wide; this takes ~1.5 s.
    """
    rows = qlever_json(
        _PREFIX
        + f"""
        SELECT ?a WHERE {{
          BIND({_point(lat, lon)} AS ?c)
          SERVICE qlss: {{
            _:cfg qlss:algorithm qlss:s2 ; qlss:left ?c ; qlss:right ?w ;
                  qlss:numNearestNeighbors {NEAREST_ADMIN_AREAS} ; qlss:payload qlss:all .
            {{ ?a osmkey:type "boundary" ; osmkey:boundary "administrative" ; osmkey:admin_level ?lvl ; geo:hasGeometry/geo:asWKT ?g .
               FILTER(STR(?lvl) = "6") BIND(geof:centroid(?g) AS ?w) }}
          }}
        }}
        """
    )
    return sorted({r["a"].rsplit("/", 1)[1] for r in rows if "/relation/" in r["a"]}, key=int)


def site_scope(site: dict[str, Any]) -> list[str]:
    if site.get("osm"):
        return containing_admin_rels([site["osm"]])[1]
    return scope_near(float(site["lat"]), float(site["lon"]))


def nearby_candidates(
    lat: float, lon: float, scope_rels: list[str], radius_m: float = CANDIDATE_RADIUS_M
) -> list[dict[str, Any]]:
    """Named or company-operated elements, and site-like landuse areas, within `radius_m`."""
    union = " UNION ".join(
        f"{{ <{_OSM_IRI}relation/{r}> ogc:sfContains ?x }}" for r in scope_rels
    )
    optionals = " ".join(f"OPTIONAL {{ ?x osmkey:{k} ?{_VAR[k]} }}" for k in _TAGS)
    rows = qlever_json(
        _PREFIX
        + f"""
        SELECT ?x ?dist ?g {" ".join("?" + _VAR[k] for k in _TAGS)} WHERE {{
          {{ SELECT DISTINCT ?x ?dist ?g WHERE {{
            BIND({_point(lat, lon)} AS ?c)
            SERVICE qlss: {{
              _:cfg qlss:algorithm qlss:s2 ; qlss:left ?c ; qlss:right ?w ; qlss:maxDistance {int(radius_m)} ;
                    qlss:bindDistance ?dist ; qlss:payload qlss:all .
              {{ {union} ?x osmkey:name|osmkey:operator|osmkey:landuse|osmkey:addr:housenumber ?v .
                 ?x geo:hasGeometry/geo:asWKT ?g . BIND(geof:centroid(?g) AS ?w) }}
            }}
          }} }}
          {optionals}
        }}
        """,
        timeout=110,
    )
    seen: dict[str, dict[str, Any]] = {}
    for r in rows:
        ref = r["x"].removeprefix(_OSM_IRI)
        if ref in seen:
            continue
        tags = {k: r[_VAR[k]] for k in _TAGS if r.get(_VAR[k])}
        try:
            geom = shapely_wkt.loads(r["g"])
        except Exception:
            continue
        cand = {"osm": ref, "dist_m": round(float(r["dist"]) * 1000), "tags": tags}
        if geom.geom_type in ("Polygon", "MultiPolygon"):
            area = _area_m2(geom)
            addressed = tags.get("building") and tags.get("addr:housenumber") and area >= ADDRESSED_BUILDING_MIN_M2
            if not (tags.get("name") or tags.get("operator") or tags.get("landuse") in SITE_LANDUSE or addressed):
                continue
            cand["area_m2"] = round(area)
        elif geom.geom_type == "Point":
            if not tags.get("name"):
                continue
        else:
            continue  # roads, paths, rail lines: never footprint parts or points
        seen[ref] = cand
    ordered = sorted(seen.values(), key=lambda c: c["dist_m"])
    areas = [c for c in ordered if "area_m2" in c][:MAX_AREAS]
    points = [c for c in ordered if "area_m2" not in c][:MAX_POINTS]
    return areas + points


def _area_m2(geom: Any) -> float:
    """Planar area in m^2 using a local equirectangular scale (fine at site size)."""
    c = geom.centroid
    kx = 111_320.0 * math.cos(math.radians(c.y))
    return geom.area * kx * 110_540.0


def format_candidates(cands: list[dict[str, Any]]) -> str:
    lines = []
    for c in cands:
        t = c["tags"]
        addr = " ".join(x for x in (t.get("addr:housenumber"), t.get("addr:street")) if x)
        label = t.get("name") or (f"({addr})" if addr else "(unnamed)")
        if t.get("name") and addr:
            label += f" ({addr})"
        extra = ", ".join(f"{k}={v}" for k, v in t.items() if k not in ("name", "addr:housenumber", "addr:street"))
        size = f", {c['area_m2']:,} m²" if "area_m2" in c else ""
        lines.append(f"- {c['osm']} {label} [{extra}]{size}, {c['dist_m']} m")
    return "\n".join(lines) if lines else "(none found)"


# --- Overture buildings -------------------------------------------------------------------------
# OSM misses many office buildings or has them unnamed. Overture's building layer merges OSM
# with machine-detected outlines, so nearly every building has one. Its STAC catalog gives each
# data file's bounding box, so a site reads only the file or two that cover it (~1 s).

OVERTURE_STAC = "https://stac.overturemaps.org/{release}/buildings/building"
OVERTURE_MIN_M2 = 1000  # smaller unnamed buildings are houses and sheds, not site parts
MAX_OVERTURE = 30
_CACHE_DIR = Path(__file__).resolve().parents[2] / "cache"
_OSM_RECORD = re.compile(r"^([nwr])(\d+)")
_OSM_KIND = {"n": "node", "w": "way", "r": "relation"}


def _overture_files(release: str) -> list[tuple[list[float], str]]:
    """`[(bbox [w, s, e, n], s3 uri)]` for every building file of a release, cached on disk."""
    path = _CACHE_DIR / f"overture_building_files_{release}.json"
    if path.is_file():
        return json.loads(path.read_text(encoding="utf-8"))
    base = OVERTURE_STAC.format(release=release)
    items = [link["href"] for link in requests.get(f"{base}/collection.json", timeout=30).json()["links"]
             if link["rel"] == "item"]

    def item(url: str) -> tuple[list[float], str]:
        d = requests.get(url, timeout=30).json()
        href = d["assets"]["aws"]["href"]
        return d["bbox"], "s3://overturemaps-us-west-2/" + href.split(".amazonaws.com/", 1)[1]

    with ThreadPoolExecutor(max_workers=32) as pool:
        files = list(pool.map(item, items))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(files), encoding="utf-8")
    return files


def overture_buildings(
    lat: float, lon: float, radius_m: float = CANDIDATE_RADIUS_M, release: str = DEFAULT_OVERTURE_RELEASE
) -> list[dict[str, Any]]:
    """
    Buildings within `radius_m`: 1,000 m² or more, or named. One that came from OSM is listed
    under its OSM ref; the rest as `overture:<id>` with their geometry (`wkt`) for the checks.
    """
    s, w, n, e = bbox_around(lat, lon, radius_m)
    files = [uri for (bw, bs, be, bn), uri in _overture_files(release) if bw <= e and be >= w and bs <= n and bn >= s]
    if not files:
        return []
    con = connect_duckdb(threads=4)
    con.execute("PRAGMA disable_progress_bar;")
    try:
        rows = con.execute(
            f"""
            SELECT id, names.primary, class, sources[1].dataset, sources[1].record_id,
                   ST_AsText(geometry), ST_Area_Spheroid(ST_FlipCoordinates(geometry))
            FROM read_parquet({files!r})
            WHERE bbox.xmin <= {e} AND bbox.xmax >= {w} AND bbox.ymin <= {n} AND bbox.ymax >= {s}
            """
        ).fetchall()
    finally:
        con.close()
    out = []
    for gid, name, cls, dataset, record, wkt, area in rows:
        if not (name or (area or 0) >= OVERTURE_MIN_M2):
            continue
        geom = shapely_wkt.loads(wkt)
        c = geom.centroid
        dist = haversine_m(lat, lon, c.y, c.x)
        if dist > radius_m:
            continue
        tags = {k: v for k, v in (("name", name), ("building", cls or "yes")) if v}
        m = _OSM_RECORD.match(record or "") if dataset == "OpenStreetMap" else None
        if m:
            out.append({"osm": f"{_OSM_KIND[m.group(1)]}/{m.group(2)}", "dist_m": round(dist), "tags": tags,
                        "area_m2": round(area or 0)})
        else:
            out.append({"osm": f"overture:{gid}", "dist_m": round(dist), "tags": {**tags, "source": dataset},
                        "area_m2": round(area or 0), "wkt": geom.wkt})
    return sorted(out, key=lambda c: c["dist_m"])[:MAX_OVERTURE]


def merge_candidates(osm: list[dict[str, Any]], overture: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """OSM candidates plus the Overture buildings OSM didn't already list; areas first, by distance."""
    seen = {c["osm"] for c in osm}
    extra = [c for c in overture if c["osm"] not in seen]
    merged = osm + extra
    areas = sorted((c for c in merged if "area_m2" in c), key=lambda c: c["dist_m"])
    points = [c for c in merged if "area_m2" not in c]
    return areas + points
