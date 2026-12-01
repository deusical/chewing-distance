"""Overture Maps Foundation places fetcher across all 7 Chewing Distance taxonomy domains.

Uses DuckDB (`spatial` + `httpfs`) to scan S3 GeoParquet within bounding box envelopes,
classifies candidates via `chewing_distance.taxonomy.classify_overture`, and filters
by geodesic Haversine distance (<= 5,000 m).
"""

from __future__ import annotations

import logging
import math
import os
import time
from collections.abc import Sequence
from typing import Any

import duckdb

from ..constants import (
    DEFAULT_OVERTURE_RELEASE,
    DEFAULT_OVERTURE_S3_URI,
    RAW_BBOX_PAD_M,
    RAW_FETCH_RADIUS_M,
)
from ..geo import bbox_around, haversine_m
from ..taxonomy import classify_overture

logger = logging.getLogger(__name__)

OVERTURE_S3_REGION = "us-west-2"
MIN_CONF_DEFAULT = 0.80
MIN_CONF_OPEN = 0.72
MAX_SUB_ENVELOPES = 6


def connect_duckdb(threads: int = 4) -> duckdb.DuckDBPyConnection:
    """Connect to in-memory DuckDB and load spatial and httpfs extensions."""
    con = duckdb.connect()
    for ext in ("spatial", "httpfs"):
        try:
            con.execute(f"LOAD {ext};")
        except Exception:
            con.execute(f"INSTALL {ext}; LOAD {ext};")
    con.execute(f"SET s3_region = '{OVERTURE_S3_REGION}';")
    con.execute(f"SET threads = {threads};")
    return con


def _rect_area(r: tuple[float, float, float, float]) -> float:
    return max(0.0, r[2] - r[0]) * max(0.0, r[3] - r[1])


def _merge_touching_rects(
    rects: list[tuple[float, float, float, float]],
) -> list[tuple[float, float, float, float]]:
    """Repeatedly merge any overlapping or boundary-touching (south, west, north, east) rectangles."""
    out = list(rects)
    changed = True
    while changed:
        changed = False
        n = len(out)
        for i in range(n):
            a = out[i]
            for j in range(i + 1, n):
                b = out[j]
                if not (a[2] < b[0] or b[2] < a[0] or a[3] < b[1] or b[3] < a[1]):
                    out[i] = (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))
                    out.pop(j)
                    changed = True
                    break
            if changed:
                break
    return out


def pack_disjoint_envelopes(
    school_boxes: list[tuple[float, float, float, float]],
    max_envelopes: int = MAX_SUB_ENVELOPES,
) -> list[tuple[float, float, float, float]]:
    """
    Pack school (south, west, north, east) bounding boxes into <= max_envelopes
    strictly pairwise-disjoint tight bounding envelopes so DuckDB pushes pure
    ConstantFilter predicates into GeoParquet row-group pruning with zero duplicate S3 reads.
    """
    if not school_boxes:
        return []
    base_rects = _merge_touching_rects(school_boxes)
    if len(base_rects) <= max_envelopes:
        return sorted(base_rects, key=lambda r: (r[1], r[0]))

    current = list(base_rects)
    while len(current) > max_envelopes:
        best_pair: tuple[int, int] | None = None
        best_merged: tuple[float, float, float, float] | None = None
        best_dead_space = float("inf")

        n = len(current)
        for i in range(n):
            for j in range(i + 1, n):
                cand = (
                    min(current[i][0], current[j][0]),
                    min(current[i][1], current[j][1]),
                    max(current[i][2], current[j][2]),
                    max(current[i][3], current[j][3]),
                )
                inter = [
                    k
                    for k in range(n)
                    if k not in (i, j)
                    and not (
                        cand[2] < current[k][0]
                        or cand[0] > current[k][2]
                        or cand[3] < current[k][1]
                        or cand[1] > current[k][3]
                    )
                ]
                full_cand = cand
                for k in inter:
                    full_cand = (
                        min(full_cand[0], current[k][0]),
                        min(full_cand[1], current[k][1]),
                        max(full_cand[2], current[k][2]),
                        max(full_cand[3], current[k][3]),
                    )
                absorbed = [i, j] + inter
                orig_area = sum(_rect_area(current[k]) for k in absorbed)
                dead_space = _rect_area(full_cand) - orig_area
                if dead_space < best_dead_space:
                    best_dead_space = dead_space
                    best_pair = (i, j)
                    best_merged = full_cand

        if best_pair is None or best_merged is None:
            break
        i, j = best_pair
        absorbed_indices = set(
            [i, j]
            + [
                k
                for k in range(n)
                if not (
                    best_merged[2] < current[k][0]
                    or best_merged[0] > current[k][2]
                    or best_merged[3] < current[k][1]
                    or best_merged[1] > current[k][3]
                )
            ]
        )
        current = [b for idx, b in enumerate(current) if idx not in absorbed_indices]
        current.append(best_merged)
        current = _merge_touching_rects(current)

    return sorted(current, key=lambda r: (r[1], r[0]))


def build_sql(
    overture_parquet_uri: str,
    school_boxes: list[tuple[float, float, float, float]],
    envelopes: list[tuple[float, float, float, float]],
) -> str:
    values_sql = ",\n      ".join(
        f"({so:.6f}, {we:.6f}, {no:.6f}, {ea:.6f})" for (so, we, no, ea) in school_boxes
    )
    select_cols = """
      id,
      names.primary AS name,
      brand.names.primary AS brand_name,
      ST_Y(geometry) AS lat,
      ST_X(geometry) AS lon,
      confidence,
      operating_status,
      basic_category,
      taxonomy.primary AS primary_category,
      taxonomy.hierarchy AS hierarchy,
      addresses[1].freeform AS address,
      addresses[1].locality AS city,
      addresses[1].region AS region,
      addresses[1].postcode AS postcode,
      websites,
      phones,
      list_transform(sources, x -> x.dataset) AS source_datasets"""

    union_branches: list[str] = []
    for env_s, env_w, env_n, env_e in envelopes:
        union_branches.append(
            f"""    SELECT{select_cols}
    FROM read_parquet('{overture_parquet_uri}', hive_partitioning=true)
    WHERE bbox.xmin BETWEEN {env_w:.6f} AND {env_e:.6f}
      AND bbox.ymin BETWEEN {env_s:.6f} AND {env_n:.6f}
      AND operating_status IS DISTINCT FROM 'permanently_closed'
      AND (
        confidence >= {MIN_CONF_DEFAULT}
        OR (confidence >= {MIN_CONF_OPEN} AND operating_status = 'open')
      )"""
        )

    union_sql = "\n    UNION ALL\n".join(union_branches)
    return f"""
    WITH boxes(so, we, no, ea) AS (
      VALUES
      {values_sql}
    ),
    raw AS (
{union_sql}
    )
    SELECT raw.*
    FROM raw
    WHERE EXISTS (
      SELECT 1 FROM boxes b
      WHERE raw.lat BETWEEN b.so AND b.no
        AND raw.lon BETWEEN b.we AND b.ea
    )
    """


def fetch_overture_for_sites(
    sites: Sequence[dict[str, Any]],
    *,
    release: str = DEFAULT_OVERTURE_RELEASE,
    s3_uri: str | None = None,
    con: duckdb.DuckDBPyConnection | None = None,
    radius_m: float = RAW_FETCH_RADIUS_M,
    bbox_pad_m: float = RAW_BBOX_PAD_M,
    threads: int = 4,
) -> dict[str, list[dict[str, Any]]]:
    """
    Fetch and classify active Overture places within `radius_m` for the given sites.
    Returns `dict[site_id -> list[POI dict]]`.
    """
    if not sites:
        return {}

    parquet_uri = s3_uri or f"s3://overturemaps-us-west-2/release/{release}/theme=places/type=place/*"
    close_con = False
    if con is None:
        con = connect_duckdb(threads=threads)
        close_con = True

    try:
        # Precompute bounding boxes
        school_boxes: list[tuple[dict[str, Any], float, float, float, float]] = []
        raw_box_tuples: list[tuple[float, float, float, float]] = []
        for s in sites:
            south, west, north, east = bbox_around(float(s["lat"]), float(s["lon"]), bbox_pad_m)
            school_boxes.append((dict(s), south, west, north, east))
            raw_box_tuples.append((south, west, north, east))

        envelopes = pack_disjoint_envelopes(raw_box_tuples, max_envelopes=MAX_SUB_ENVELOPES)
        sql = build_sql(parquet_uri, raw_box_tuples, envelopes)

        rows: list[tuple[Any, ...]] | None = None
        last_exc: Exception | None = None
        for attempt in range(1, 4):
            try:
                rows = con.execute(sql).fetchall()
                break
            except Exception as exc:
                last_exc = exc
                logger.warning("Overture query attempt %d/3 failed: %s", attempt, exc)
                if attempt < 3:
                    time.sleep(2.0 * attempt)
                    con = connect_duckdb(threads=threads)

        if rows is None:
            raise RuntimeError(f"Overture DuckDB query failed after 3 attempts: {last_exc}") from last_exc

        results: dict[str, list[dict[str, Any]]] = {str(s["id"]): [] for s in sites}
        seen_ids: dict[str, set[str]] = {str(s["id"]): set() for s in sites}

        for row in rows:
            (
                oid,
                name,
                brand_name,
                lat,
                lon,
                confidence,
                operating_status,
                basic_category,
                primary_category,
                hierarchy,
                address,
                city,
                region,
                postcode,
                websites,
                phones,
                source_datasets,
            ) = row

            if operating_status == "permanently_closed":
                continue
            conf_val = float(confidence or 0.0)
            if not (conf_val >= MIN_CONF_DEFAULT or (conf_val >= MIN_CONF_OPEN and operating_status == "open")):
                continue

            brand_str = (brand_name or "").strip()
            name_str = (name or brand_str or "").strip()
            if not name_str:
                continue

            prim_str = (primary_category or "").strip()
            basic_str = (basic_category or "").strip()
            hier_list = [str(h) for h in (hierarchy or ()) if h]

            match = classify_overture(
                prim_str,
                hier_list,
                name_str,
                basic_category=basic_str,
            )
            if match is None:
                continue

            lat_f = float(lat)
            lon_f = float(lon)
            ds_list = [str(d) for d in (source_datasets or ()) if d]
            has_signals = "Overture-signals" in ds_list
            upstream = list(dict.fromkeys(d for d in ds_list if d not in ("Overture", "Overture-signals")))

            base_rec: dict[str, Any] = {
                "id": str(oid),
                "name": name_str,
                "brand": brand_str,
                "lat": round(lat_f, 7),
                "lon": round(lon_f, 7),
                "confidence": round(conf_val, 6),
                "operating_status": operating_status,
                "basic_category": basic_str,
                "primary_category": prim_str,
                "hierarchy": hier_list,
                "domain": match.domain,
                "group": match.group,
                "type_code": match.code,
                "type_path": match.path,
                "secondary_type_code": match.secondary_code,
                "is_generic": match.is_generic,
                "legacy_cat": match.legacy_cat,
                "is_strict": match.legacy_cat == "strict",
                "is_broad": match.domain == "food",
                "is_bar_only": match.code == 523,
                "is_non_restaurant_food": (match.domain != "food" and match.code != 523),
                "address": (address or "").strip(),
                "city": (city or "").strip(),
                "region": (region or "").strip(),
                "postcode": (postcode or "").strip(),
                "websites": [str(w) for w in (websites or ()) if w],
                "phones": [str(p) for p in (phones or ()) if p],
                "upstream_datasets": upstream,
                "has_overture_signals": has_signals,
            }

            oid_str = str(oid)
            for s, south, west, north, east in school_boxes:
                if south <= lat_f <= north and west <= lon_f <= east:
                    sid = str(s["id"])
                    if oid_str in seen_ids[sid]:
                        continue
                    d_m = haversine_m(float(s["lat"]), float(s["lon"]), lat_f, lon_f)
                    if d_m <= radius_m:
                        seen_ids[sid].add(oid_str)
                        rec = dict(base_rec)
                        rec["distance_m"] = round(d_m, 1)
                        results[sid].append(rec)

        for sid, recs in results.items():
            recs.sort(key=lambda r: (r["distance_m"], r["type_code"], r["name"], r["id"]))

        return results
    finally:
        if close_con and con is not None:
            con.close()
