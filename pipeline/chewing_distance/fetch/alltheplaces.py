"""AllThePlaces PMTiles v3 + MVT Zoom-15 5,000 m batch extractor.

Pure-Python PMTiles v3 & Mapbox Vector Tile (MVT) zoom-15 tile reader with
HTTP range request coalescing, retries, and display-name normalization across all 7 domains.
"""

from __future__ import annotations

import bisect
import concurrent.futures
import gzip
import logging
import math
import re
import struct
import unicodedata
from collections.abc import Sequence
from typing import Any

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from ..conflation import repair_mojibake
from ..constants import (
    DEFAULT_ATP_PMTILES_URL,
    DEFAULT_ATP_RELEASE,
    RAW_FETCH_RADIUS_M,
)
from ..geo import haversine_m
from ..taxonomy import classify_osm_tags

logger = logging.getLogger(__name__)

# AllThePlaces amenities that are non-POI street furniture / kiosks / dropboxes
_ATP_SKIP_AMENITIES = frozenset(
    {
        "vending_machine",
        "charging_station",
        "post_box",
        "public_bookcase",
        "money_transfer",
        "parking",
        "parking_space",
        "parking_entrance",
        "bench",
        "waste_basket",
        "recycling",
        "telephone",
    }
)

_ATM_HOST_STORE_RE = re.compile(
    r"\b(cvs|walgreens|rite\s+aid|duane\s+reade|target|walmart|costco|safeway|kroger|"
    r"albertsons|vons|ralphs|publix|wawa|sheetz|7[- ]?eleven|circle\s+k|speedway|"
    r"chevron|shell|arco|ampm|whole\s+foods|trader\s+joe)\b",
    re.I,
)

_ATP_EXTRA_OSM_KEYS: tuple[str, ...] = (
    "operator",
    "network",
    "ref",
    "railway",
    "public_transport",
    "highway",
    "station",
    "leisure",
    "sport",
    "tourism",
    "healthcare",
    "craft",
    "origin",
    "place",
    "natural",
    "man_made",
)


def ascii_fold(s: str | None) -> str:
    if not s:
        return ""
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii")


def _clean_str(val: Any) -> str:
    if val is None:
        return ""
    s = repair_mojibake(str(val))
    s = re.sub(r"<[^>]+>", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _read_varint(buf: bytes, pos: int) -> tuple[int, int]:
    res = 0
    shift = 0
    while True:
        b = buf[pos]
        pos += 1
        res |= (b & 0x7F) << shift
        if not (b & 0x80):
            return res, pos
        shift += 7


def _zigzag(n: int) -> int:
    return (n >> 1) ^ -(n & 1)


def _zxy_to_tile_id(z: int, x: int, y: int) -> int:
    if z == 0:
        return 0
    acc = ((1 << (2 * z)) - 1) // 3
    tx, ty = x, y
    d = 0
    s = 1 << (z - 1)
    while s > 0:
        rx = 1 if (tx & s) else 0
        ry = 1 if (ty & s) else 0
        d += s * s * ((3 * rx) ^ ry)
        if ry == 0:
            if rx == 1:
                tx = (1 << z) - 1 - tx
                ty = (1 << z) - 1 - ty
            tx, ty = ty, tx
        s >>= 1
    return acc + d


def _lonlat_to_zxy(lon: float, lat: float, z: int) -> tuple[int, int]:
    n = 1 << z
    x = int((lon + 180.0) / 360.0 * n)
    lat_rad = math.radians(lat)
    y = int((1.0 - math.asinh(math.tan(lat_rad)) / math.pi) / 2.0 * n)
    x = max(0, min(n - 1, x))
    y = max(0, min(n - 1, y))
    return x, y


def _deserialize_pmtiles_dir(raw: bytes) -> list[tuple[int, int, int, int]]:
    pos = 0
    n, pos = _read_varint(raw, pos)
    tile_ids = [0] * n
    last_id = 0
    for i in range(n):
        v, pos = _read_varint(raw, pos)
        last_id += v
        tile_ids[i] = last_id
    run_lengths = [0] * n
    for i in range(n):
        run_lengths[i], pos = _read_varint(raw, pos)
    lengths = [0] * n
    for i in range(n):
        lengths[i], pos = _read_varint(raw, pos)
    offsets = [0] * n
    for i in range(n):
        v, pos = _read_varint(raw, pos)
        offsets[i] = (offsets[i - 1] + lengths[i - 1]) if (v == 0 and i > 0) else (v - 1)
    return list(zip(tile_ids, offsets, lengths, run_lengths))


def _decode_mvt_value(buf: bytes, pos: int, end: int) -> Any:
    val: Any = None
    while pos < end:
        tag, pos = _read_varint(buf, pos)
        field = tag >> 3
        wtype = tag & 7
        if field == 1 and wtype == 2:
            ln, pos = _read_varint(buf, pos)
            val = buf[pos : pos + ln].decode("utf-8", errors="replace")
            pos += ln
        elif field == 2 and wtype == 5:
            val = struct.unpack("<f", buf[pos : pos + 4])[0]
            pos += 4
        elif field == 3 and wtype == 1:
            val = struct.unpack("<d", buf[pos : pos + 8])[0]
            pos += 8
        elif field == 4 and wtype == 0:
            v, pos = _read_varint(buf, pos)
            val = v if v < (1 << 63) else v - (1 << 64)
        elif field == 5 and wtype == 0:
            val, pos = _read_varint(buf, pos)
        elif field == 6 and wtype == 0:
            v, pos = _read_varint(buf, pos)
            val = _zigzag(v)
        elif field == 7 and wtype == 0:
            v, pos = _read_varint(buf, pos)
            val = bool(v)
        else:
            if wtype == 0:
                _, pos = _read_varint(buf, pos)
            elif wtype == 1:
                pos += 8
            elif wtype == 2:
                ln, pos = _read_varint(buf, pos)
                pos += ln
            elif wtype == 5:
                pos += 4
    return val


def _decode_mvt_geom_centroid(geom_ints: list[int]) -> tuple[float, float] | None:
    pts: list[tuple[int, int]] = []
    cx, cy = 0, 0
    i = 0
    n = len(geom_ints)
    while i < n:
        cmd_int = geom_ints[i]
        i += 1
        cmd = cmd_int & 7
        cnt = cmd_int >> 3
        if cmd in (1, 2):
            for _ in range(cnt):
                dx = _zigzag(geom_ints[i])
                dy = _zigzag(geom_ints[i + 1])
                i += 2
                cx += dx
                cy += dy
                pts.append((cx, cy))
    if not pts:
        return None
    if len(pts) == 1:
        return float(pts[0][0]), float(pts[0][1])
    return sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)


def decode_mvt_tile(buf: bytes, z: int, tx: int, ty: int) -> list[tuple[Any, float, float, dict[str, Any]]]:
    pos = 0
    end = len(buf)
    out: list[tuple[Any, float, float, dict[str, Any]]] = []
    n_tiles = 1 << z
    while pos < end:
        tag, pos = _read_varint(buf, pos)
        field = tag >> 3
        wtype = tag & 7
        if field == 3 and wtype == 2:
            llen, pos = _read_varint(buf, pos)
            lend = pos + llen
            lpos = pos
            extent = 4096
            keys: list[str] = []
            vals: list[Any] = []
            raw_feats: list[tuple[int, int]] = []
            while lpos < lend:
                ltag, lpos = _read_varint(buf, lpos)
                lf = ltag >> 3
                lw = ltag & 7
                if lf == 1 and lw == 2:
                    sln, lpos = _read_varint(buf, lpos)
                    lpos += sln
                elif lf == 2 and lw == 2:
                    fln, lpos = _read_varint(buf, lpos)
                    raw_feats.append((lpos, lpos + fln))
                    lpos += fln
                elif lf == 3 and lw == 2:
                    kln, lpos = _read_varint(buf, lpos)
                    keys.append(buf[lpos : lpos + kln].decode("utf-8", errors="replace"))
                    lpos += kln
                elif lf == 4 and lw == 2:
                    vln, lpos = _read_varint(buf, lpos)
                    vals.append(_decode_mvt_value(buf, lpos, lpos + vln))
                    lpos += vln
                elif lf == 5 and lw == 0:
                    extent, lpos = _read_varint(buf, lpos)
                else:
                    if lw == 0:
                        _, lpos = _read_varint(buf, lpos)
                    elif lw == 1:
                        lpos += 8
                    elif lw == 2:
                        sln, lpos = _read_varint(buf, lpos)
                        lpos += sln
                    elif lw == 5:
                        lpos += 4
            for fstart, fend in raw_feats:
                fp = fstart
                fid = None
                ftags: list[int] = []
                geom: list[int] = []
                while fp < fend:
                    ftag, fp = _read_varint(buf, fp)
                    ff = ftag >> 3
                    fw = ftag & 7
                    if ff == 1 and fw == 0:
                        fid, fp = _read_varint(buf, fp)
                    elif ff == 2 and fw == 2:
                        pln, fp = _read_varint(buf, fp)
                        pend = fp + pln
                        while fp < pend:
                            v, fp = _read_varint(buf, fp)
                            ftags.append(v)
                    elif ff == 3 and fw == 0:
                        _, fp = _read_varint(buf, fp)
                    elif ff == 4 and fw == 2:
                        pln, fp = _read_varint(buf, fp)
                        pend = fp + pln
                        while fp < pend:
                            v, fp = _read_varint(buf, fp)
                            geom.append(v)
                    else:
                        if fw == 0:
                            _, fp = _read_varint(buf, fp)
                        elif fw == 1:
                            fp += 8
                        elif fw == 2:
                            sln, fp = _read_varint(buf, fp)
                            fp += sln
                        elif fw == 5:
                            fp += 4
                props = {keys[ftags[j]]: vals[ftags[j + 1]] for j in range(0, len(ftags) - 1, 2)}
                pt = _decode_mvt_geom_centroid(geom)
                if pt is not None:
                    px, py = pt
                    lon = (tx + px / extent) / n_tiles * 360.0 - 180.0
                    lat_rad = math.atan(math.sinh(math.pi * (1.0 - 2.0 * (ty + py / extent) / n_tiles)))
                    lat = math.degrees(lat_rad)
                    out.append((fid, lat, lon, props))
            pos = lend
        else:
            if wtype == 0:
                _, pos = _read_varint(buf, pos)
            elif wtype == 1:
                pos += 8
            elif wtype == 2:
                ln, pos = _read_varint(buf, pos)
                pos += ln
            elif wtype == 5:
                pos += 4
    return out


class RetryingPMTilesBatchReader:
    """PMTiles v3 HTTP Range batch reader with connection pooling and retries."""

    def __init__(self, url: str) -> None:
        self.url = url
        self.session = requests.Session()
        retry = Retry(
            total=5,
            backoff_factor=0.6,
            status_forcelist=(429, 500, 502, 503, 504),
            allowed_methods=("GET",),
        )
        adapter = HTTPAdapter(max_retries=retry, pool_connections=16, pool_maxsize=16)
        self.session.mount("https://", adapter)
        self.session.mount("http://", adapter)

        hdr = self._fetch_range(0, 16384)
        (
            self.root_off,
            self.root_len,
            self.meta_off,
            self.meta_len,
            self.leaf_off,
            self.leaf_len,
            self.data_off,
            self.data_len,
        ) = struct.unpack("<8Q", hdr[8:72])
        self.root_entries = _deserialize_pmtiles_dir(
            gzip.decompress(hdr[self.root_off : self.root_off + self.root_len])
        )
        self.root_ids = [e[0] for e in self.root_entries]
        self.leaf_cache: dict[tuple[int, int], tuple[list[int], list[tuple[int, int, int, int]]]] = {}

    def _fetch_range(self, start: int, length: int) -> bytes:
        end = start + length - 1
        resp = self.session.get(self.url, headers={"Range": f"bytes={start}-{end}"}, timeout=20)
        resp.raise_for_status()
        return resp.content

    def _get_leaf(self, off: int, length: int) -> tuple[list[int], list[tuple[int, int, int, int]]]:
        key = (off, length)
        if key not in self.leaf_cache:
            raw = gzip.decompress(self._fetch_range(self.leaf_off + off, length))
            entries = _deserialize_pmtiles_dir(raw)
            self.leaf_cache[key] = ([e[0] for e in entries], entries)
        return self.leaf_cache[key]

    def _find_tile_entry(self, tile_id: int) -> tuple[int, int] | None:
        idx = bisect.bisect_right(self.root_ids, tile_id) - 1
        if idx < 0:
            return None
        tid, off, length, rlen = self.root_entries[idx]
        if rlen > 0:
            if tid <= tile_id < tid + rlen:
                return off, length
            return None
        leaf_ids, leaf_entries = self._get_leaf(off, length)
        lidx = bisect.bisect_right(leaf_ids, tile_id) - 1
        if lidx < 0:
            return None
        ltid, loff, llength, lrlen = leaf_entries[lidx]
        if ltid <= tile_id < ltid + lrlen:
            return loff, llength
        return None

    def fetch_tiles_mvt(
        self, zxy_list: list[tuple[int, int, int]]
    ) -> dict[tuple[int, int, int], bytes]:
        resolved: dict[tuple[int, int, int], tuple[int, int]] = {}
        for zxy in zxy_list:
            tid = _zxy_to_tile_id(zxy[0], zxy[1], zxy[2])
            entry = self._find_tile_entry(tid)
            if entry and entry[1] > 0:
                resolved[zxy] = entry

        if not resolved:
            return {}

        unique_spans = sorted(set(resolved.values()))
        batches: list[tuple[int, int, list[tuple[int, int]]]] = []
        for off, ln in unique_spans:
            if batches:
                b_start, b_end, b_items = batches[-1]
                gap = off - b_end
                if 0 <= gap <= 32768 and (off + ln - b_start) <= 2_000_000:
                    batches[-1] = (b_start, off + ln, b_items + [(off, ln)])
                    continue
            batches.append((off, off + ln, [(off, ln)]))

        span_bytes: dict[tuple[int, int], bytes] = {}

        def _fetch_batch(batch: tuple[int, int, list[tuple[int, int]]]) -> list[tuple[tuple[int, int], bytes]]:
            b_start, b_end, items = batch
            buf = self._fetch_range(self.data_off + b_start, b_end - b_start)
            out_items: list[tuple[tuple[int, int], bytes]] = []
            for o, l in items:
                rel = o - b_start
                out_items.append(((o, l), gzip.decompress(buf[rel : rel + l])))
            return out_items

        with concurrent.futures.ThreadPoolExecutor(max_workers=min(12, len(batches) or 1)) as ex:
            for res_list in ex.map(_fetch_batch, batches):
                for k, decomp in res_list:
                    span_bytes[k] = decomp

        return {zxy: span_bytes[ol] for zxy, ol in resolved.items() if ol in span_bytes}


def _build_atp_address(props: dict[str, Any]) -> str | None:
    sa = _clean_str(props.get("addr:street_address"))
    if sa:
        return sa
    hn = _clean_str(props.get("addr:housenumber"))
    st = _clean_str(props.get("addr:street"))
    if hn or st:
        return f"{hn} {st}".strip()
    af = _clean_str(props.get("addr:full"))
    return af or None


def _resolve_brand_vs_raw_name(raw_name: str, brand: str, amenity: str) -> str:
    if not brand:
        return raw_name
    if not raw_name:
        return brand
    norm_n = re.sub(r"[^a-z0-9]+", " ", ascii_fold(raw_name).lower()).split()
    norm_b = [
        t
        for t in re.sub(r"[^a-z0-9]+", " ", ascii_fold(brand).lower()).split()
        if len(t) >= 3
        and t not in {"the", "and", "inc", "llc", "usa", "cafe", "coffee", "grill", "bar", "pizza", "ice", "cream", "fish", "taco"}
    ]
    if not norm_b:
        norm_b = [t for t in re.sub(r"[^a-z0-9]+", " ", ascii_fold(brand).lower()).split() if len(t) >= 2]
    n_joined = "".join(norm_n)
    if any(bt in norm_n or bt in n_joined for bt in norm_b):
        return raw_name
    if brand.lower() == "capital one" and amenity == "cafe":
        return "Capital One Café"
    return brand


def resolve_atp_7domain_name_and_props(props: dict[str, Any]) -> tuple[str, dict[str, Any]] | None:
    """Normalize AllThePlaces spider properties & display name across all 7 domains."""
    if (
        props.get("end_date")
        or props.get("disused:amenity")
        or props.get("disused:shop")
        or props.get("abandoned:amenity")
        or props.get("abandoned:shop")
    ):
        return None

    amenity = _clean_str(props.get("amenity")).lower()
    if amenity in _ATP_SKIP_AMENITIES:
        return None

    spider = _clean_str(props.get("@spider")).lower()
    if spider == "worldcat":
        wc_type = _clean_str(props.get("worldcat:type")).upper()
        if wc_type and wc_type not in {"PUBLIC", "ACADEMIC"} and _clean_str(props.get("access")).lower() == "private":
            return None

    raw_name = _clean_str(props.get("name"))
    brand = _clean_str(props.get("brand"))
    operator = _clean_str(props.get("operator"))
    operator_short = _clean_str(props.get("operator:short"))
    network = _clean_str(props.get("network"))
    branch = _clean_str(props.get("branch"))
    located_in = _clean_str(props.get("located_in"))

    railway = _clean_str(props.get("railway")).lower()
    pub_trans = _clean_str(props.get("public_transport")).lower()
    highway = _clean_str(props.get("highway")).lower()

    cls_props = props

    if amenity == "atm":
        atm_brand = brand or operator_short or operator or network
        if atm_brand:
            if (
                not raw_name
                or (located_in and raw_name.lower() == located_in.lower())
                or _ATM_HOST_STORE_RE.search(raw_name)
            ):
                name = atm_brand if "atm" in atm_brand.lower() else f"{atm_brand} ATM"
            else:
                name = _resolve_brand_vs_raw_name(raw_name, atm_brand, amenity)
        else:
            name = raw_name or branch or "ATM"
        if not name:
            return None
        return name, cls_props

    is_transit_tag = bool(
        railway in {"subway_entrance", "tram_stop", "station", "halt"}
        or pub_trans in {"station", "platform", "stop_position"}
        or highway == "bus_stop"
        or amenity in {"bus_station", "ferry_terminal", "bicycle_rental"}
    )
    if is_transit_tag:
        station_name = raw_name or branch or _clean_str(props.get("station")) or _clean_str(props.get("ref"))
        agency = network or operator or operator_short or brand
        if station_name and agency and agency.lower() not in station_name.lower():
            name = f"{agency} - {station_name}"
        else:
            name = station_name or agency or "Transit Station"
        return name, cls_props

    if brand:
        name = _resolve_brand_vs_raw_name(raw_name, brand, amenity)
    else:
        name = raw_name or operator or network or branch

    if not name:
        return None
    return name, cls_props


def fetch_alltheplaces_for_sites(
    sites: Sequence[dict[str, Any]],
    *,
    release: str = DEFAULT_ATP_RELEASE,
    pmtiles_url: str | None = None,
    radius_m: float = RAW_FETCH_RADIUS_M,
) -> dict[str, list[dict[str, Any]]]:
    """Fetch and classify AllThePlaces features within `radius_m` for the given sites."""
    if not sites:
        return {}

    p_url = pmtiles_url or f"https://alltheplaces-data.openaddresses.io/runs/{release}/output.pmtiles"
    z = 15

    all_needed_tiles: set[tuple[int, int, int]] = set()
    site_tiles: dict[str, list[tuple[int, int, int]]] = {}

    for s in sites:
        sid = str(s["id"])
        clat, clon = float(s["lat"]), float(s["lon"])
        cos_lat = max(1e-6, abs(math.cos(math.radians(clat))))
        dlat = (radius_m + 150.0) / 111320.0
        dlon = (radius_m + 150.0) / (111320.0 * cos_lat)

        x0, y1 = _lonlat_to_zxy(clon - dlon, clat - dlat, z)
        x1, y0 = _lonlat_to_zxy(clon + dlon, clat + dlat, z)
        tiles = [
            (z, tx, ty)
            for tx in range(min(x0, x1), max(x0, x1) + 1)
            for ty in range(min(y0, y1), max(y0, y1) + 1)
        ]
        site_tiles[sid] = tiles
        all_needed_tiles.update(tiles)

    reader = RetryingPMTilesBatchReader(p_url)
    tile_mvts = reader.fetch_tiles_mvt(sorted(all_needed_tiles))

    decoded_tile_pois: dict[tuple[int, int, int], list[tuple[float, float, tuple[Any, ...], dict[str, Any]]]] = {}
    for zxy, raw_mvt in tile_mvts.items():
        tile_items: list[tuple[float, float, tuple[Any, ...], dict[str, Any]]] = []
        for fid, lat, lon, props in decode_mvt_tile(raw_mvt, zxy[0], zxy[1], zxy[2]):
            resolved = resolve_atp_7domain_name_and_props(props)
            if resolved is None:
                continue
            name, cls_props = resolved
            match = classify_osm_tags(cls_props, name)
            if match is None:
                continue

            spider = _clean_str(props.get("@spider"))
            ref_val = _clean_str(props.get("ref"))
            at_id = _clean_str(props.get("@id"))
            raw_id = ref_val or at_id or (str(fid) if fid is not None else f"{round(lat, 5)}_{round(lon, 5)}")
            dedup_key: tuple[Any, ...] = (
                (spider, ref_val)
                if ref_val
                else (spider, at_id or name, round(lat, 4), round(lon, 4))
            )

            brand = _clean_str(props.get("brand")) or None
            amenity = _clean_str(props.get("amenity")) or None
            shop = _clean_str(props.get("shop")) or None

            base_rec: dict[str, Any] = {
                "id": raw_id,
                "source": "alltheplaces",
                "release": release,
                "spider": spider,
                "name": name,
                "brand": brand,
                "brand_wikidata": _clean_str(props.get("brand:wikidata")) or None,
                "lat": round(lat, 7),
                "lon": round(lon, 7),
                "amenity": amenity,
                "shop": shop,
                "cuisine": _clean_str(props.get("cuisine")) or None,
                "address": _build_atp_address(props),
                "city": _clean_str(props.get("addr:city")) or None,
                "region": _clean_str(props.get("addr:state")) or None,
                "postcode": _clean_str(props.get("addr:postcode")) or None,
                "phone": _clean_str(props.get("phone") or props.get("contact:phone")) or None,
                "website": _clean_str(props.get("website") or props.get("@source_uri")) or None,
                "opening_hours": _clean_str(props.get("opening_hours")) or None,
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
            }
            for osm_k in _ATP_EXTRA_OSM_KEYS:
                v_str = _clean_str(cls_props.get(osm_k))
                if v_str:
                    base_rec[osm_k] = v_str

            tile_items.append((lat, lon, dedup_key, base_rec))

        if tile_items:
            decoded_tile_pois[zxy] = tile_items

    results: dict[str, list[dict[str, Any]]] = {}
    for s in sites:
        sid = str(s["id"])
        clat, clon = float(s["lat"]), float(s["lon"])
        seen_keys: set[tuple[Any, ...]] = set()
        site_recs: list[dict[str, Any]] = []
        for zxy in site_tiles[sid]:
            for lat, lon, dedup_key, base_rec in decoded_tile_pois.get(zxy, ()):
                dist_m = haversine_m(clat, clon, lat, lon)
                if dist_m > radius_m:
                    continue
                if dedup_key in seen_keys:
                    continue
                seen_keys.add(dedup_key)
                rec = dict(base_rec)
                rec["distance_m"] = round(dist_m, 2)
                site_recs.append(rec)

        site_recs.sort(key=lambda r: (r["distance_m"], r["spider"], r["id"]))
        results[sid] = site_recs

    return results
