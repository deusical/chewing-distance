"""Build split releases from registered sites and cached geographic data.

School adapters retain curated origins; explicit sites use manifest footprints
and point presets. Output defaults to pipeline/data_out/.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import logging
import math
import os
import time
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from shapely import wkt as shapely_wkt
from shapely.geometry import MultiPolygon, Polygon
from shapely.ops import unary_union

from .conflation import conflate_multi_domain_pois
from .constants import (
    CORE_CLIP_RADIUS_M,
    EXPORT_POI_RADIUS_M,
    EXPORT_WALK_RADIUS_M,
    HS_CORE_CLIP_RADIUS_M,
    TAXONOMY_DOMAINS,
)
from .geo import dist_to_rings_m, haversine_m
from .sites import SHARD_BY_KIND, load_site_registry
from .graph import (
    CompressedWalkNetwork,
    FastGraphSnapper,
    build_compressed_walk_network,
    compute_border_origin,
)
from .merge_all import (
    DEFAULT_DATA_OUT_DIR,
    DEFAULT_MANIFESTS_DIR,
    _load_split_site_dir,
    build_v3_split_release,
)

logger = logging.getLogger(__name__)

PACKAGE_DIR = Path(__file__).resolve().parent
PIPELINE_DIR = PACKAGE_DIR.parent
PROJECT_ROOT = PIPELINE_DIR.parent

DEFAULT_V3_CACHE_DIR = PIPELINE_DIR / "cache" / "v3"
DEFAULT_V2_BUNDLES_DIR = PIPELINE_DIR / "cache" / "v2_bundles"
DEFAULT_V2_INDEX_PATH = PIPELINE_DIR / "cache" / "v2_index.json"
GRAPH_CODE_VERSION = "v3.0.0_graph_1"


def _shared_cache_dir(name: str) -> Path | None:
    """Opt-in shared cache for worktrees or other local checkouts."""
    root = os.environ.get("CD_SHARED_PIPELINE_DIR")
    return Path(root).expanduser() / "cache" / name if root else None

try:
    import orjson

    def _dump_json_bytes(obj: Any) -> bytes:
        return orjson.dumps(obj, option=orjson.OPT_NON_STR_KEYS)

    def _load_json(data: bytes | str) -> Any:
        return orjson.loads(data)

except ImportError:

    def _dump_json_bytes(obj: Any) -> bytes:
        return json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode("utf-8")

    def _load_json(data: bytes | str) -> Any:
        if isinstance(data, bytes):
            return json.loads(data.decode("utf-8"))
        return json.loads(data)


def compute_graph_cache_key(
    sid: str,
    shard_type: str,
    site_meta: dict[str, Any],
    v2_path_str: str | None,
    osm_path_str: str,
    graph_code_version: str = GRAPH_CODE_VERSION,
) -> str:
    """
    Compute a deterministic cache key for a site's compressed walk network & border/preset snaps.
    Incorporates OSM ways cache, v2 bundle (if univ), site manifest entry, and graph-code version.
    """
    h = hashlib.sha256()
    h.update(f"{sid}:{shard_type}:{graph_code_version}".encode("utf-8"))

    meta_bytes = json.dumps(site_meta, sort_keys=True).encode("utf-8")
    h.update(meta_bytes)

    osm_p = Path(osm_path_str)
    if osm_p.is_file():
        st = osm_p.stat()
        h.update(f":osm:{st.st_size}:{st.st_mtime_ns}".encode("utf-8"))
        with open(osm_p, "rb") as f:
            h.update(f.read(65536))

    if v2_path_str:
        v2_p = Path(v2_path_str)
        if v2_p.is_file():
            st2 = v2_p.stat()
            h.update(f":v2:{st2.st_size}:{st2.st_mtime_ns}".encode("utf-8"))
            with open(v2_p, "rb") as f:
                h.update(f.read(65536))

    return h.hexdigest()[:24]


def extract_polygonal_geom(geom: Any) -> Polygon | MultiPolygon:
    """Extract clean valid Polygon | MultiPolygon from any Shapely geometry."""
    if geom is None or geom.is_empty:
        return Polygon()
    if isinstance(geom, (Polygon, MultiPolygon)):
        return geom if geom.is_valid else extract_polygonal_geom(geom.buffer(0))
    if hasattr(geom, "geoms"):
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
    """Reconstruct valid Shapely Polygon | MultiPolygon from `[[[lat, lon], ...], ...]` rings."""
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


def _enforce_topological_containment(
    border_origins: list[dict[str, Any]],
    point_presets: list[dict[str, Any]],
) -> None:
    """
    Topological containment invariant: if `point_presets[0]` lies inside `border_origins[0]`,
    the campus border origin seeds must dominate the point preset seeds so that any node
    reachable from p0 is at least as quickly reachable from the campus border.
    """
    if not border_origins or not point_presets:
        return
    b0 = border_origins[0]
    p0 = point_presets[0]
    rings = b0.get("rings") or []
    if not rings:
        return
    if dist_to_rings_m(float(p0["lat"]), float(p0["lon"]), rings) == 0.0:
        seed_best = {int(s[0]): (float(s[1]), float(s[2])) for s in b0.get("seeds", [])}
        for s in p0.get("snap", {}).get("seeds", []):
            nid, dm, ts = int(s[0]), float(s[1]), float(s[2])
            if nid not in seed_best or ts < seed_best[nid][1] - 1e-9:
                seed_best[nid] = (dm, ts)
        b0["seeds"] = [[nid, round(dm, 2), round(ts, 3)] for nid, (dm, ts) in sorted(seed_best.items())]


def resolve_v2_bundles_dir(candidate: Path | str | None = None, *, required: bool = False) -> Path:
    """
    Directory of the curated v2 bundles, whose borders and presets university builds reuse.
    An explicit `candidate` is used as given (it may be empty); the default must exist when `required`.
    """
    if candidate is not None:
        return Path(candidate)
    if any(DEFAULT_V2_BUNDLES_DIR.glob("*.json")):
        return DEFAULT_V2_BUNDLES_DIR
    shared = _shared_cache_dir("v2_bundles")
    if shared is not None and any(shared.glob("*.json")):
        return shared
    if required:
        raise FileNotFoundError(
            f"No curated v2 bundles in {DEFAULT_V2_BUNDLES_DIR}. Run `chewing-distance data pull`, "
            "set CD_SHARED_PIPELINE_DIR, or pass an explicit v2 bundles directory."
        )
    return DEFAULT_V2_BUNDLES_DIR


def resolve_v3_cache_dir(candidate: Path | str | None = None) -> Path:
    """Resolve directory containing raw v3 caches."""
    if candidate is not None:
        p = Path(candidate)
        if not p.is_dir():
            raise FileNotFoundError(f"Explicit raw cache directory not found: {p}")
        return p
    if DEFAULT_V3_CACHE_DIR.is_dir():
        return DEFAULT_V3_CACHE_DIR
    shared_v3 = _shared_cache_dir("v3")
    if shared_v3 is not None and shared_v3.is_dir():
        return shared_v3
    raise FileNotFoundError(
        f"Raw v3 cache directory not found at {DEFAULT_V3_CACHE_DIR}. "
        "Fetch source data first, pass --cache-dir, or set CD_SHARED_PIPELINE_DIR."
    )


def load_all_site_manifests(
    manifests_dir: Path | str = DEFAULT_MANIFESTS_DIR,
    manifest_path: Path | str | None = None,
) -> dict[str, tuple[str, dict[str, Any]]]:
    """
    `sid -> (shard_type, site_meta)` for every site of every collection in `collections.json`
    (or only the rows of `manifest_path`), where the shard type follows the site's kind.
    """
    return {
        sid: (SHARD_BY_KIND[kind], row)
        for sid, (kind, row) in load_site_registry(manifests_dir, manifest_path).items()
    }


def adapt_univ_site(
    sid: str,
    site_meta: dict[str, Any],
    v2_bundle: dict[str, Any] | None,
    osm_cache: dict[str, Any],
    walk_radius_m: float = EXPORT_WALK_RADIUS_M,
) -> tuple[dict[str, Any], CompressedWalkNetwork]:
    """
    Adapt a university site: preserve hand-curated v2.1 borders/presets/context,
    re-snap onto the 3,200m compressed walk network.
    """
    v2_b = v2_bundle or {}
    clat, clon = v2_b.get("center") or [float(site_meta["lat"]), float(site_meta["lon"])]
    ways = osm_cache["ways"]
    net = build_compressed_walk_network(ways, float(clat), float(clon), radius_m=walk_radius_m)

    resnapped_borders: list[dict[str, Any]] = []
    raw_borders = v2_b.get("border_origins") or osm_cache.get("border_origins") or []
    if not raw_borders and "border_wkt" in osm_cache:
        poly = extract_polygonal_geom(shapely_wkt.loads(osm_cache["border_wkt"]))
        short_name = str(site_meta.get("short_name") or site_meta.get("name") or sid)
        mode = str(osm_cache.get("border_mode") or "open_perimeter")
        bo = compute_border_origin(
            net=net,
            border_id=f"{sid}_campus",
            label=f"{short_name} Campus Border",
            short_label="Campus Border",
            description=str(osm_cache.get("border_desc") or f"Campus border around {short_name}"),
            osm_id=str(osm_cache.get("border_osm_id") or "campus_core"),
            poly=poly,
            mode=mode,
            snap_buffer_m=25.0 if mode == "open_perimeter" else 0.0,
        )
        resnapped_borders.append(bo)
    else:
        for bo in raw_borders:
            poly = rings_to_shapely_poly(bo["rings"]) if "rings" in bo else extract_polygonal_geom(shapely_wkt.loads(bo.get("wkt", osm_cache.get("border_wkt", ""))))
            mode = str(bo.get("mode") or "open_perimeter")
            snap_buf = float(bo.get("snap_buffer_m", 25.0 if mode == "open_perimeter" else 0.0))
            re_bo = compute_border_origin(
                net=net,
                border_id=str(bo["id"]),
                label=str(bo["label"]),
                short_label=str(bo["short_label"]),
                description=str(bo["description"]),
                osm_id=str(bo["osm_id"]),
                poly=poly,
                mode=mode,
                snap_buffer_m=snap_buf,
            )
            if "rings" in bo:
                re_bo["rings"] = bo["rings"]
            if "bbox" in bo:
                re_bo["bbox"] = bo["bbox"]
            if not re_bo["seeds"]:
                re_bo = compute_border_origin(
                    net=net,
                    border_id=str(bo["id"]),
                    label=str(bo["label"]),
                    short_label=str(bo["short_label"]),
                    description=str(bo["description"]),
                    osm_id=str(bo["osm_id"]),
                    poly=poly,
                    mode="open_perimeter",
                    snap_buffer_m=max(snap_buf, 60.0),
                )
                if "rings" in bo:
                    re_bo["rings"] = bo["rings"]
                if "bbox" in bo:
                    re_bo["bbox"] = bo["bbox"]
            resnapped_borders.append(re_bo)

    raw_presets = v2_b.get("point_presets") or osm_cache.get("presets_spec") or osm_cache.get("point_presets") or osm_cache.get("presets") or []
    resnapped_presets: list[dict[str, Any]] = []
    for pr in raw_presets:
        plat, plon = float(pr["lat"]), float(pr["lon"])
        snap = net.snap_point_continuous(plat, plon)
        resnapped_presets.append(
            {
                "id": str(pr["id"]),
                "label": str(pr["label"]),
                "short_label": str(pr["short_label"]),
                "description": str(pr["description"]),
                "lat": plat,
                "lon": plon,
                "snap": snap,
            }
        )

    _enforce_topological_containment(resnapped_borders, resnapped_presets)

    city = str(v2_b.get("city") or site_meta.get("city") or "")
    state = str(v2_b.get("state") or site_meta.get("state") or "")
    subtitle = str(
        v2_b.get("subtitle")
        or site_meta.get("subtitle")
        or (f"{city}, {state}" if city and state else (city or state))
    )

    site_obj = {
        "id": sid,
        "name": str(v2_b.get("name") or site_meta.get("name") or sid),
        "short_name": str(v2_b.get("short_name") or site_meta.get("short_name") or sid),
        "subtitle": subtitle,
        "city": city,
        "state": state,
        "group": str(v2_b.get("group") or site_meta.get("group") or ""),
        "usnews_rank": site_meta.get("usnews_rank") if "usnews_rank" in site_meta else v2_b.get("usnews_rank"),
        "ug_enrollment": site_meta.get("ug_enrollment") if "ug_enrollment" in site_meta else v2_b.get("ug_enrollment"),
        "control": str(site_meta.get("control") or v2_b.get("control") or ""),
        "center": [round(float(clat), 5), round(float(clon), 5)],
        "default_zoom": int(v2_b.get("default_zoom", 15)),
        "radius_m": walk_radius_m,
        "stats": {
            "ways_count": len(ways),
            "raw_nodes": len(net.raw_coords),
            "compressed_nodes": len(net.nodes),
            "compressed_edges": len(net.edges),
        },
        "point_presets": resnapped_presets,
        "border_origins": resnapped_borders,
        "context_polygons": v2_b.get("context_polygons") or osm_cache.get("context_polygons") or [],
        "context_lines": v2_b.get("context_lines") or osm_cache.get("context_lines") or [],
        "nodes": net.nodes,
        "edges": net.edges,
    }
    return site_obj, net


def adapt_lac50_site(
    sid: str,
    site_meta: dict[str, Any],
    osm_cache: dict[str, Any],
    walk_radius_m: float = EXPORT_WALK_RADIUS_M,
) -> tuple[dict[str, Any], CompressedWalkNetwork]:
    """
    Adapt a Liberal Arts College site: build compressed walk network at 3,200m,
    compute border origin from clipped academic-core WKT, and snap presets.
    """
    clat, clon = float(site_meta["lat"]), float(site_meta["lon"])
    ways = osm_cache["ways"]
    net = build_compressed_walk_network(ways, clat, clon, radius_m=walk_radius_m)

    poly = extract_polygonal_geom(shapely_wkt.loads(osm_cache["border_wkt"]))
    mode = str(osm_cache.get("border_mode") or "open_perimeter")
    snap_buf = 25.0 if mode == "open_perimeter" else 0.0

    short_name = str(site_meta.get("short_name") or site_meta.get("name") or sid)
    bo = compute_border_origin(
        net=net,
        border_id=f"{sid}_campus",
        label=f"{short_name} Campus Border",
        short_label="Campus Border",
        description=str(osm_cache.get("border_desc") or f"Academic campus perimeter around {short_name}"),
        osm_id=str(osm_cache.get("border_osm_id") or "campus_core"),
        poly=poly,
        mode=mode,
        snap_buffer_m=snap_buf,
    )
    if not bo["seeds"]:
        bo = compute_border_origin(
            net=net,
            border_id=f"{sid}_campus",
            label=f"{short_name} Campus Border",
            short_label="Campus Border",
            description=str(osm_cache.get("border_desc") or ""),
            osm_id=str(osm_cache.get("border_osm_id") or ""),
            poly=poly,
            mode="open_perimeter",
            snap_buffer_m=60.0,
        )

    resnapped_presets: list[dict[str, Any]] = []
    for pr in osm_cache.get("presets_spec", []):
        plat, plon = float(pr["lat"]), float(pr["lon"])
        snap = net.snap_point_continuous(plat, plon)
        resnapped_presets.append(
            {
                "id": str(pr["id"]),
                "label": str(pr["label"]),
                "short_label": str(pr["short_label"]),
                "description": str(pr["description"]),
                "lat": plat,
                "lon": plon,
                "snap": snap,
            }
        )

    border_origins = [bo]
    _enforce_topological_containment(border_origins, resnapped_presets)

    city = str(site_meta.get("city") or "")
    state = str(site_meta.get("state") or "")
    subtitle = str(site_meta.get("subtitle") or (f"{city}, {state}" if city and state else (city or state)))

    site_obj = {
        "id": sid,
        "name": str(site_meta.get("name") or sid),
        "short_name": short_name,
        "subtitle": subtitle,
        "city": city,
        "state": state,
        "group": str(site_meta.get("group") or "Top 50"),
        "usnews_rank": site_meta.get("usnews_rank"),
        "ug_enrollment": site_meta.get("ug_enrollment"),
        "control": str(site_meta.get("control") or "Private"),
        "center": [round(clat, 5), round(clon, 5)],
        "default_zoom": 15,
        "radius_m": walk_radius_m,
        "stats": {
            "ways_count": len(ways),
            "raw_nodes": len(net.raw_coords),
            "compressed_nodes": len(net.nodes),
            "compressed_edges": len(net.edges),
        },
        "point_presets": resnapped_presets,
        "border_origins": border_origins,
        "context_polygons": [],
        "context_lines": [],
        "nodes": net.nodes,
        "edges": net.edges,
    }
    return site_obj, net


def adapt_hs_bay_site(
    sid: str,
    site_meta: dict[str, Any],
    osm_cache: dict[str, Any],
    walk_radius_m: float = EXPORT_WALK_RADIUS_M,
) -> tuple[dict[str, Any], CompressedWalkNetwork]:
    """
    Adapt a Bay Area High School site: build compressed walk network at 3,200m,
    re-snap fence-backed walkable gates or open-perimeter borders, and snap presets.
    """
    clat, clon = float(site_meta["lat"]), float(site_meta["lon"])
    ways = osm_cache["ways"]
    net = build_compressed_walk_network(ways, clat, clon, radius_m=walk_radius_m)

    poly = extract_polygonal_geom(shapely_wkt.loads(osm_cache["polygon"]["wkt"]))
    resnapped_borders: list[dict[str, Any]] = []

    for bo in osm_cache.get("border_origins", []):
        mode = str(bo.get("mode") or "open_perimeter")
        snap_buf = float(bo.get("snap_buffer_m", 25.0 if mode == "open_perimeter" else 0.0))
        re_bo = compute_border_origin(
            net=net,
            border_id=str(bo["id"]),
            label=str(bo["label"]),
            short_label=str(bo["short_label"]),
            description=str(bo["description"]),
            osm_id=str(bo["osm_id"]),
            poly=poly,
            mode=mode,
            snap_buffer_m=snap_buf,
        )
        re_bo["rings"] = bo["rings"]
        if "bbox" in bo:
            re_bo["bbox"] = bo["bbox"]
        if not re_bo["seeds"]:
            re_bo = compute_border_origin(
                net=net,
                border_id=str(bo["id"]),
                label=str(bo["label"]),
                short_label=str(bo["short_label"]),
                description=str(bo["description"]),
                osm_id=str(bo["osm_id"]),
                poly=poly,
                mode="open_perimeter",
                snap_buffer_m=max(snap_buf, 60.0),
            )
            re_bo["rings"] = bo["rings"]
            if "bbox" in bo:
                re_bo["bbox"] = bo["bbox"]
        resnapped_borders.append(re_bo)

    raw_presets = osm_cache.get("presets") or osm_cache.get("point_presets") or []
    resnapped_presets: list[dict[str, Any]] = []
    for pr in raw_presets:
        plat, plon = float(pr["lat"]), float(pr["lon"])
        snap = net.snap_point_continuous(plat, plon)
        resnapped_presets.append(
            {
                "id": str(pr["id"]),
                "label": str(pr["label"]),
                "short_label": str(pr["short_label"]),
                "description": str(pr["description"]),
                "lat": plat,
                "lon": plon,
                "snap": snap,
            }
        )

    _enforce_topological_containment(resnapped_borders, resnapped_presets)

    city = str(site_meta.get("city") or "")
    state = str(site_meta.get("state") or "")
    subtitle = str(site_meta.get("subtitle") or (f"{city}, {state}" if city and state else (city or state)))
    enrollment = site_meta.get("enrollment") or site_meta.get("ug_enrollment")

    site_obj = {
        "id": sid,
        "name": str(site_meta.get("name") or sid),
        "short_name": str(site_meta.get("short_name") or sid),
        "subtitle": subtitle,
        "city": city,
        "state": state,
        "group": str(site_meta.get("group") or "San Francisco Bay Area"),
        "usnews_rank": site_meta.get("usnews_rank"),
        "ug_enrollment": enrollment,
        "control": str(site_meta.get("control") or "Public"),
        "center": [round(clat, 5), round(clon, 5)],
        "default_zoom": 15,
        "radius_m": walk_radius_m,
        "stats": {
            "ways_count": len(ways),
            "raw_nodes": len(net.raw_coords),
            "compressed_nodes": len(net.nodes),
            "compressed_edges": len(net.edges),
        },
        "point_presets": resnapped_presets,
        "border_origins": resnapped_borders,
        "context_polygons": [],
        "context_lines": osm_cache.get("context_lines") or [],
        "nodes": net.nodes,
        "edges": net.edges,
    }
    return site_obj, net


def adapt_explicit_site(
    sid: str,
    site_meta: dict[str, Any],
    osm_cache: dict[str, Any],
) -> tuple[dict[str, Any], CompressedWalkNetwork]:
    """
    Adapt an explicit site (kind `site`): rebuild its walk network (with its own private
    interior paths) and re-snap the footprint border and named points resolved at fetch time.
    """
    clat, clon = float(site_meta["lat"]), float(site_meta["lon"])
    walk_radius_m = float(osm_cache.get("walk_radius_m") or EXPORT_WALK_RADIUS_M)
    private_wkt = osm_cache.get("private_area_wkt")
    private_area = extract_polygonal_geom(shapely_wkt.loads(private_wkt)) if private_wkt else None
    ways = osm_cache["ways"]
    net = build_compressed_walk_network(ways, clat, clon, radius_m=walk_radius_m, private_area=private_area)

    border_origins: list[dict[str, Any]] = []
    for bo in osm_cache.get("border_origins") or []:
        poly = rings_to_shapely_poly(bo["rings"])
        for snap_buf in (25.0, 60.0):
            re_bo = compute_border_origin(
                net=net,
                border_id=str(bo["id"]),
                label=str(bo["label"]),
                short_label=str(bo["short_label"]),
                description=str(bo["description"]),
                osm_id=str(bo["osm_id"]),
                poly=poly,
                mode="open_perimeter",
                snap_buffer_m=snap_buf,
            )
            if re_bo["seeds"]:
                break
        border_origins.append(re_bo)

    presets = [
        {
            **{k: pr[k] for k in ("id", "label", "short_label", "description")},
            "lat": float(pr["lat"]),
            "lon": float(pr["lon"]),
            "snap": net.snap_point_continuous(float(pr["lat"]), float(pr["lon"])),
        }
        for pr in osm_cache.get("presets_spec") or []
    ]
    _enforce_topological_containment(border_origins, presets)

    city = str(site_meta.get("city") or "")
    state = str(site_meta.get("state") or "")
    site_obj = {
        "id": sid,
        "name": str(site_meta.get("name") or sid),
        "short_name": str(site_meta.get("short_name") or site_meta.get("name") or sid),
        "subtitle": str(site_meta.get("subtitle") or ", ".join(x for x in (city, state) if x)),
        "city": city,
        "state": state,
        "group": str(site_meta.get("group") or ""),
        "usnews_rank": site_meta.get("usnews_rank"),
        "ug_enrollment": site_meta.get("ug_enrollment"),
        "control": str(site_meta.get("control") or ""),
        "center": [round(clat, 5), round(clon, 5)],
        "default_zoom": int(site_meta.get("default_zoom") or 15),
        "radius_m": walk_radius_m,
        "stats": {
            "ways_count": len(ways),
            "raw_nodes": len(net.raw_coords),
            "compressed_nodes": len(net.nodes),
            "compressed_edges": len(net.edges),
        },
        "point_presets": presets,
        "border_origins": border_origins,
        "context_polygons": [],
        "context_lines": [],
        "nodes": net.nodes,
        "edges": net.edges,
    }
    return site_obj, net


def is_site_finished(out_sites_dir: Path, sid: str) -> bool:
    """Return True if `<out_sites_dir>/<sid>/graph.json` and `pois.food.json` already exist."""
    site_dir = out_sites_dir / sid
    if not (site_dir / "graph.json").is_file():
        return False
    if not (site_dir / "pois.food.json").is_file():
        return False
    return True


def process_single_site_task(task_args: tuple[Any, ...]) -> dict[str, Any]:
    """
    Top-level pickleable worker task for process-parallel execution:
    builds site bundle & conflates multi-domain POIs, writing atomic split files to disk.
    """
    (
        sid,
        shard_type,
        site_meta,
        v2_bundle_path_str,
        osm_cache_path_str,
        ov_cache_path_str,
        fsq_atp_cache_path_str,
        out_sites_dir_str,
        force,
        *opt_args,
    ) = task_args

    graph_cache_dir_str = opt_args[0] if len(opt_args) > 0 else None
    reuse_graphs = opt_args[1] if len(opt_args) > 1 else True
    rebuild_graphs = opt_args[2] if len(opt_args) > 2 else False

    out_sites_dir = Path(out_sites_dir_str)
    site_dir = out_sites_dir / sid
    t0 = time.time()

    # Resumable skip check
    if not force and is_site_finished(out_sites_dir, sid):
        g_obj, split_pois = _load_split_site_dir(site_dir)
        if g_obj is not None and "food" in split_pois and len(split_pois["food"]) > 0:
            total_pois = sum(len(plist) for plist in split_pois.values())
            return {
                "id": sid,
                "status": "cached",
                "shard_type": shard_type,
                "nodes": len(g_obj.get("nodes") or []),
                "edges": len(g_obj.get("edges") or []),
                "total_pois": total_pois,
                "food_pois": len(split_pois.get("food") or []),
                "elapsed_s": 0.0,
            }

    # Incremental graph cache check
    graph_cache_dir = Path(graph_cache_dir_str) if graph_cache_dir_str else None
    cache_file = graph_cache_dir / f"{sid}.json" if graph_cache_dir else None
    cache_key = compute_graph_cache_key(sid, shard_type, site_meta, v2_bundle_path_str, osm_cache_path_str)
    site_obj: dict[str, Any] | None = None

    if reuse_graphs and not rebuild_graphs and cache_file and cache_file.is_file():
        try:
            cached_data = _load_json(cache_file.read_bytes())
            if cached_data.get("cache_key") == cache_key and "site_obj" in cached_data:
                site_obj = cached_data["site_obj"]
        except Exception:
            site_obj = None

    osm_cache = None
    if site_obj is None:
        osm_cache = _load_json(Path(osm_cache_path_str).read_bytes())
        if shard_type == "univ":
            v2_bundle = None
            if v2_bundle_path_str and Path(v2_bundle_path_str).is_file():
                v2_bundle = _load_json(Path(v2_bundle_path_str).read_bytes())
            site_obj, net = adapt_univ_site(sid, site_meta, v2_bundle, osm_cache)
        elif shard_type == "lac50":
            site_obj, net = adapt_lac50_site(sid, site_meta, osm_cache)
        elif shard_type == "hs_bay":
            site_obj, net = adapt_hs_bay_site(sid, site_meta, osm_cache)
        elif shard_type == "site":
            site_obj, net = adapt_explicit_site(sid, site_meta, osm_cache)
        else:
            raise ValueError(f"Unknown shard_type: {shard_type!r}")

        if graph_cache_dir:
            try:
                graph_cache_dir.mkdir(parents=True, exist_ok=True)
                payload = {"cache_key": cache_key, "site_obj": site_obj}
                (graph_cache_dir / f"{sid}.json").write_bytes(_dump_json_bytes(payload))
            except Exception as exc:
                logger.warning("Failed writing graph cache for %s: %s", sid, exc)

    ov_cache = _load_json(Path(ov_cache_path_str).read_bytes())
    fsq_raw_data = _load_json(Path(fsq_atp_cache_path_str).read_bytes())
    if isinstance(fsq_raw_data, dict):
        fsq_list = fsq_raw_data.get("foursquare") or []
        atp_list = fsq_raw_data.get("alltheplaces") or []
    else:
        fsq_list = fsq_raw_data
        atp_path = Path(fsq_atp_cache_path_str).with_name("atp.json")
        atp_list = _load_json(atp_path.read_bytes()) if atp_path.is_file() else []

    if osm_cache is None:
        osm_cache = _load_json(Path(osm_cache_path_str).read_bytes())

    clat, clon = float(site_obj["center"][0]), float(site_obj["center"][1])
    snapper = FastGraphSnapper(site_obj["nodes"], site_obj["edges"])

    domain_pois = conflate_multi_domain_pois(
        site_id=sid,
        center_lat=clat,
        center_lon=clon,
        radius_m=float(site_obj.get("radius_m") or EXPORT_WALK_RADIUS_M),
        osm_list=osm_cache.get("osm_pois") or [],
        ov_list=ov_cache,
        fsq_list=fsq_list,
        atp_list=atp_list,
        snapper=snapper,
    )

    # Persist directly into `<out_sites_dir>/<sid>/`
    site_dir.mkdir(parents=True, exist_ok=True)
    graph_bytes = json.dumps(site_obj, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    (site_dir / "graph.json").write_bytes(graph_bytes)

    total_pois = 0
    for dom in TAXONOMY_DOMAINS:
        dom_list = domain_pois.get(dom) or []
        should_write = dom == "food" or len(dom_list) > 0
        p_path = site_dir / f"pois.{dom}.json"
        if should_write:
            payload = {
                "site_id": sid,
                "domain": dom,
                "count": len(dom_list),
                "pois": dom_list,
            }
            p_bytes = _dump_json_bytes(payload)
            p_path.write_bytes(p_bytes)
            total_pois += len(dom_list)
        elif p_path.is_file():
            p_path.unlink()

    elapsed = time.time() - t0
    return {
        "id": sid,
        "status": "processed",
        "shard_type": shard_type,
        "nodes": len(site_obj["nodes"]),
        "edges": len(site_obj["edges"]),
        "total_pois": total_pois,
        "food_pois": len(domain_pois.get("food") or []),
        "elapsed_s": round(elapsed, 2),
    }


def generate_qa_report(
    data_dir: Path | str = DEFAULT_DATA_OUT_DIR,
    v2_index_path: Path | str | None = None,
) -> dict[str, Any]:
    """
    Generate comprehensive QA comparison metrics:
      - per-collection site counts
      - per-domain POI totals
      - v2.1-vs-v3 food strict/broad 10-min deltas for the 212 universities (flagging |Δ| > 35%)
      - sites with zero POIs in any domain
      - sites with tiny graphs (<500 nodes or edges)
      - largest bundle file sizes (< 25 MiB R2 threshold)
    """
    root = Path(data_dir)
    index_path = root / "index.json"
    if not index_path.is_file():
        raise FileNotFoundError(f"Missing index.json at {index_path}")

    index_obj = json.loads(index_path.read_text(encoding="utf-8"))
    sites = index_obj.get("sites") or []

    # 1. Per-collection site counts
    col_counts: Counter[str] = Counter()
    for s in sites:
        col_counts[str(s.get("collection") or "unknown")] += 1

    # 2. Per-domain POI totals & zero-POI tracking
    sites_dir = root / "sites"
    dom_totals: Counter[str] = Counter()
    zero_poi_sites: dict[str, list[str]] = defaultdict(list)
    tiny_graph_sites: list[dict[str, Any]] = []
    bundle_sizes: list[tuple[float, str]] = []

    for s in sites:
        sid = str(s["id"])
        s_dir = sites_dir / sid
        g_file = s_dir / "graph.json"
        if g_file.is_file():
            sz_mib = g_file.stat().st_size / (1024.0 * 1024.0)
            bundle_sizes.append((sz_mib, f"{sid}/graph.json"))
            try:
                g_data = json.loads(g_file.read_text(encoding="utf-8"))
                nn = len(g_data.get("nodes") or [])
                ne = len(g_data.get("edges") or [])
                if nn < 500 or ne < 500:
                    tiny_graph_sites.append({"id": sid, "nodes": nn, "edges": ne})
            except Exception:
                pass

        for dom in TAXONOMY_DOMAINS:
            p_file = s_dir / f"pois.{dom}.json"
            if p_file.is_file():
                sz_mib = p_file.stat().st_size / (1024.0 * 1024.0)
                bundle_sizes.append((sz_mib, f"{sid}/pois.{dom}.json"))
                try:
                    p_data = json.loads(p_file.read_text(encoding="utf-8"))
                    cnt = int(p_data.get("count") or len(p_data.get("pois") or []))
                    dom_totals[dom] += cnt
                    if cnt == 0:
                        zero_poi_sites[dom].append(sid)
                except Exception:
                    pass
            else:
                zero_poi_sites[dom].append(sid)

    # 3. v2.1 vs v3 food strict/broad 10m comparison for universities
    v2_sites_by_id: dict[str, dict[str, Any]] = {}
    v2_index = Path(v2_index_path) if v2_index_path is not None else DEFAULT_V2_INDEX_PATH
    if v2_index.is_file():
        v2_raw = json.loads(v2_index.read_text(encoding="utf-8"))
        for vs in v2_raw.get("sites") or []:
            v2_sites_by_id[str(vs["id"])] = vs
    else:
        logger.warning("No v2 index at %s; skipping the v2.1 comparison.", v2_index)

    food_deltas: list[dict[str, Any]] = []
    flagged_deltas: list[dict[str, Any]] = []

    for s in sites:
        sid = str(s["id"])
        if sid not in v2_sites_by_id:
            continue
        v2_s = v2_sites_by_id[sid]
        v2_broad = int(v2_s.get("border_10m_broad") or 0)
        v2_strict = int(v2_s.get("border_10m_strict") or 0)
        v3_broad = int(s.get("border_10m_broad") or 0)
        v3_strict = int(s.get("border_10m_strict") or 0)

        delta_broad_pct = (
            round((v3_broad - v2_broad) * 100.0 / v2_broad, 1)
            if v2_broad > 0
            else (0.0 if v3_broad == 0 else 100.0)
        )
        delta_strict_pct = (
            round((v3_strict - v2_strict) * 100.0 / v2_strict, 1)
            if v2_strict > 0
            else (0.0 if v3_strict == 0 else 100.0)
        )

        rec = {
            "id": sid,
            "v2_broad": v2_broad,
            "v3_broad": v3_broad,
            "delta_broad_pct": delta_broad_pct,
            "v2_strict": v2_strict,
            "v3_strict": v3_strict,
            "delta_strict_pct": delta_strict_pct,
        }
        food_deltas.append(rec)
        if abs(delta_broad_pct) > 35.0 or abs(delta_strict_pct) > 35.0:
            flagged_deltas.append(rec)

    # 4. Top largest bundles
    bundle_sizes.sort(key=lambda x: -x[0])
    top_bundles = [
        {"file": f, "size_mib": round(sz, 3)}
        for sz, f in bundle_sizes[:10]
    ]

    report = {
        "site_count": len(sites),
        "collections": dict(col_counts),
        "domain_poi_totals": dict(dom_totals),
        "total_pois_all_domains": sum(dom_totals.values()),
        "v2_universities_compared": len(food_deltas),
        "flagged_large_deltas_count": len(flagged_deltas),
        "flagged_large_deltas": flagged_deltas,
        "zero_poi_sites_by_domain": {d: zero_poi_sites[d] for d in TAXONOMY_DOMAINS if zero_poi_sites[d]},
        "tiny_graph_sites": tiny_graph_sites,
        "largest_bundles": top_bundles,
        "max_bundle_size_mib": top_bundles[0]["size_mib"] if top_bundles else 0.0,
    }
    return report


def format_qa_report_markdown(report: dict[str, Any]) -> str:
    """Format structured QA report dict as a clean GitHub-flavored markdown summary."""
    lines: list[str] = [
        "## v3.0 Ingest QA Report",
        "",
        f"- **Total Sites Ingested**: {report['site_count']}",
        f"- **Total POIs Across All 7 Domains**: {report['total_pois_all_domains']:,}",
        f"- **Max Split Bundle Size**: {report['max_bundle_size_mib']:.2f} MiB (limit: 25.0 MiB)",
        "",
        "### Per-Collection Site Counts",
        "| Collection | Sites |",
        "|---|---|",
    ]
    for col, count in sorted(report["collections"].items()):
        lines.append(f"| `{col}` | {count} |")

    lines.extend([
        "",
        "### Per-Domain POI Totals",
        "| Domain | Total POIs |",
        "|---|---|",
    ])
    for dom in TAXONOMY_DOMAINS:
        cnt = report["domain_poi_totals"].get(dom, 0)
        lines.append(f"| `{dom}` | {cnt:,} |")

    lines.extend([
        "",
        f"### v2.1 vs v3 Food 10-Min Reachability Comparison ({report['v2_universities_compared']} universities)",
        f"- Sites with |Δ| > 35%: **{report['flagged_large_deltas_count']}**",
    ])
    if report["flagged_large_deltas"]:
        lines.extend([
            "| Site ID | v2.1 Broad | v3.0 Broad | Δ Broad % | v2.1 Strict | v3.0 Strict | Δ Strict % |",
            "|---|---|---|---|---|---|---|",
        ])
        for r in report["flagged_large_deltas"]:
            lines.append(
                f"| `{r['id']}` | {r['v2_broad']} | {r['v3_broad']} | {r['delta_broad_pct']:+.1f}% | "
                f"{r['v2_strict']} | {r['v3_strict']} | {r['delta_strict_pct']:+.1f}% |"
            )
    else:
        lines.append("All university food counts remain within ±35% of v2.1 baselines.")

    zero_sites = report.get("zero_poi_sites_by_domain") or {}
    lines.extend([
        "",
        "### Sites with Zero POIs in Domain",
    ])
    if zero_sites:
        for dom, sids in sorted(zero_sites.items()):
            lines.append(f"- **`{dom}`** ({len(sids)} sites): {', '.join(f'`{s}`' for s in sids[:10])}{' ...' if len(sids) > 10 else ''}")
    else:
        lines.append("None (all sites have >= 1 POI in every domain).")

    tiny = report.get("tiny_graph_sites") or []
    lines.extend([
        "",
        f"### Sites with Tiny Graphs (< 500 nodes/edges): **{len(tiny)}**",
    ])
    if tiny:
        for t in tiny:
            lines.append(f"- `{t['id']}`: {t['nodes']} nodes, {t['edges']} edges")

    lines.extend([
        "",
        "### Largest Bundle Files (Top 5)",
        "| File | Size (MiB) |",
        "|---|---|",
    ])
    for b in report.get("largest_bundles", [])[:5]:
        lines.append(f"| `{b['file']}` | {b['size_mib']:.2f} MiB |")

    return "\n".join(lines)


def ingest_v3(
    out_dir: Path | str = DEFAULT_DATA_OUT_DIR,
    *,
    site_ids: Sequence[str] | None = None,
    workers: int | None = None,
    force: bool = False,
    cache_dir: Path | str | None = None,
    v2_bundles_dir: Path | str | None = None,
    manifests_dir: Path | str = DEFAULT_MANIFESTS_DIR,
    manifest_path: Path | str | None = None,
    reuse_graphs: bool = True,
    rebuild_graphs: bool = False,
) -> dict[str, Any]:
    """
    Execute full v3 ingestion across requested sites (or all 330 sites):
      1. Prepare directories and ensure v2 bundles are extracted.
      2. Parallelize per-site network build, border/preset re-snapping, and multi-domain conflation.
      3. Call `build_v3_split_release` to assemble canonical LF split bundles, metrics_groups, and index.json.
      4. Produce QA comparison report.
    """
    out_path = Path(out_dir)
    out_sites_dir = out_path / "sites"
    out_sites_dir.mkdir(parents=True, exist_ok=True)

    v3_cache = resolve_v3_cache_dir(cache_dir)

    manifest_registry = load_all_site_manifests(manifests_dir, manifest_path=manifest_path)
    all_known_ids = list(manifest_registry.keys())

    if site_ids is not None:
        target_ids = [s for s in site_ids if s in manifest_registry]
        unknown = [s for s in site_ids if s not in manifest_registry]
        if unknown:
            logger.warning("Ignoring %d unknown site IDs: %s", len(unknown), unknown)
    else:
        target_ids = all_known_ids

    v2_dir = resolve_v2_bundles_dir(
        v2_bundles_dir, required=any(manifest_registry[s][0] == "univ" for s in target_ids)
    )

    total_sites = len(target_ids)
    max_workers = workers if workers is not None else (os.cpu_count() or 4)
    logger.info("Ingesting %d sites into %s with %d workers", total_sites, out_path, max_workers)

    graph_cache_dir_str = str(v3_cache / "graph_cache")
    tasks: list[tuple[Any, ...]] = []
    for sid in target_ids:
        shard_type, site_meta = manifest_registry[sid]
        v2_path = str(v2_dir / f"{sid}.json") if shard_type == "univ" else None

        # Check unified raw layout first: <v3_cache>/raw/<sid>/ or <v3_cache>/<sid>/
        raw_site_dir = v3_cache / "raw" / sid
        if not raw_site_dir.is_dir() and (v3_cache / sid).is_dir():
            raw_site_dir = v3_cache / sid

        if raw_site_dir.is_dir() and (raw_site_dir / "osm.json").is_file():
            osm_path = str(raw_site_dir / "osm.json")
            ov_path = str(raw_site_dir / "overture.json")
            fsq_path = str(raw_site_dir / "fsq.json")
        else:
            if shard_type == "univ":
                osm_path = str(v3_cache / "osm_univ" / f"{sid}.json")
            elif shard_type == "lac50":
                osm_path = str(v3_cache / "osm_lac50" / f"{sid}.json")
            elif shard_type == "hs_bay":
                osm_path = str(v3_cache / "osm_hs_bay" / f"{sid}.json")
            else:
                logger.warning("No raw data for %s; run `fetch` first", sid)
                continue

            ov_path = str(v3_cache / "overture" / f"{sid}.json")
            fsq_path = str(v3_cache / "fsq_atp" / f"{sid}.json")

        task_arg = (
            sid,
            shard_type,
            site_meta,
            v2_path,
            osm_path,
            ov_path,
            fsq_path,
            str(out_sites_dir),
            force,
            graph_cache_dir_str,
            reuse_graphs,
            rebuild_graphs,
        )
        tasks.append(task_arg)

    # Schedule tasks largest-first (by sum of cache file sizes) so long tail runs in parallel
    tasks.sort(
        key=lambda t: -(
            (os.path.getsize(t[4]) if os.path.isfile(t[4]) else 0)
            + (os.path.getsize(t[5]) if os.path.isfile(t[5]) else 0)
            + (os.path.getsize(t[6]) if os.path.isfile(t[6]) else 0)
        )
    )

    t_start = time.time()
    results: list[dict[str, Any]] = []

    if max_workers <= 1:
        for idx, task in enumerate(tasks, start=1):
            res = process_single_site_task(task)
            results.append(res)
            print(
                f"[{idx:03d}/{total_sites:03d}] {res['id']} ({res['shard_type']}): "
                f"{res['status']} {res['nodes']} nodes, {res['edges']} edges, "
                f"{res['total_pois']} pois (food: {res['food_pois']}) in {res['elapsed_s']:.1f}s"
            )
    else:
        with concurrent.futures.ProcessPoolExecutor(max_workers=max_workers) as executor:
            future_to_sid = {executor.submit(process_single_site_task, t): t[0] for t in tasks}
            completed_count = 0
            for future in concurrent.futures.as_completed(future_to_sid):
                completed_count += 1
                sid = future_to_sid[future]
                try:
                    res = future.result()
                    results.append(res)
                    print(
                        f"[{completed_count:03d}/{total_sites:03d}] {res['id']} ({res['shard_type']}): "
                        f"{res['status']} {res['nodes']} nodes, {res['edges']} edges, "
                        f"{res['total_pois']} pois (food: {res['food_pois']}) in {res['elapsed_s']:.1f}s"
                    )
                except Exception as exc:
                    logger.error("Failed processing site %s: %s", sid, exc)
                    raise

    total_ingest_time = time.time() - t_start
    print(f"Per-site ingest finished in {total_ingest_time:.1f}s.")

    # The release covers every registered site built in out_dir, not just this run's subset,
    # so a partial update never publishes a partial index.
    release_ids = target_ids
    if site_ids is not None or manifest_path is not None:
        release_ids = list(dict.fromkeys([*load_all_site_manifests(manifests_dir), *target_ids]))
    site_bundles: dict[str, dict[str, Any]] = {}
    domain_pois_by_site: dict[str, dict[str, list[dict[str, Any]]]] = {}
    for sid in release_ids:
        g_obj, split_pois = _load_split_site_dir(out_sites_dir / sid)
        if g_obj is not None:
            _enforce_topological_containment(g_obj.get("border_origins", []), g_obj.get("point_presets", []))
            site_bundles[sid] = g_obj
            domain_pois_by_site[sid] = split_pois

    # Assemble canonical split release (index.json, metrics_groups, hashes)
    print(f"Building canonical v3.0 split release & index.json for {len(site_bundles)} sites...")
    index_payload = build_v3_split_release(
        data_dir=out_path,
        manifests_dir=manifests_dir,
        site_bundles=site_bundles,
        domain_pois_by_site=domain_pois_by_site,
    )

    # QA report
    qa_report = generate_qa_report(out_path)
    qa_markdown = format_qa_report_markdown(qa_report)

    return {
        "index": index_payload,
        "qa_report": qa_report,
        "qa_markdown": qa_markdown,
        "elapsed_s": round(total_ingest_time, 2),
    }
