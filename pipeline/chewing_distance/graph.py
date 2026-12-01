"""Lossless degree-2 walk-network compression, border routing, and continuous segment snapping."""

from __future__ import annotations

import heapq
import math
from collections import defaultdict
from collections.abc import Sequence
from typing import Any

from shapely.geometry import LineString, MultiPolygon, Point, Polygon
from shapely.ops import nearest_points
from shapely.prepared import prep

from .constants import EXPORT_WALK_RADIUS_M
from .geo import (
    METERS_PER_DEG_LAT,
    haversine_m,
    parse_linestring_coords,
    polygon_edge_distance_m,
    polygon_to_rings,
)

WALK_SPEED_MPS = 1.35
STEPS_SPEED_MPS = 0.85
DEFAULT_NETWORK_RADIUS_M = EXPORT_WALK_RADIUS_M

WALK_EXCLUDED_HW = frozenset(
    {
        "motorway",
        "motorway_link",
        "trunk",
        "trunk_link",
        "proposed",
        "construction",
        "raceway",
    }
)


class CompressedWalkNetwork:
    """
    Lossless degree-2 compressed walkable street graph retaining both the raw OSM
    topology (for accuracy verification) and the contracted polyline super-edges.
    """

    def __init__(
        self,
        raw_coords: list[tuple[float, float]],
        raw_adj: list[list[tuple[int, float, float, float]]],
        raw_undir_edges: int,
        comp_raw_ids: list[int],
        raw_to_comp: dict[int, int],
        nodes: list[list[float]],
        edges: list[list[Any]],
        edge_raw_chains: list[list[int]],
        edge_cum_dists: list[list[float]],
        edge_speeds: list[float],
    ) -> None:
        self.raw_coords = raw_coords
        self.raw_adj = raw_adj
        self.raw_undir_edges = raw_undir_edges
        self.comp_raw_ids = comp_raw_ids
        self.raw_to_comp = raw_to_comp
        self.nodes = nodes
        self.edges = edges
        self.edge_raw_chains = edge_raw_chains
        self.edge_cum_dists = edge_cum_dists
        self.edge_speeds = edge_speeds

        self.comp_adj: list[list[tuple[int, float, float, int]]] = [[] for _ in range(len(nodes))]
        for eidx, e in enumerate(edges):
            u, v, dm, ts = int(e[0]), int(e[1]), float(e[2]), float(e[3])
            self.comp_adj[u].append((v, dm, ts, eidx))
            self.comp_adj[v].append((u, dm, ts, eidx))

        self.raw_node_locator: list[tuple[int, float, float, float, float, float]] = [
            (-1, 0.0, 0.0, 0.0, 0.0, 0.0)
        ] * len(raw_coords)
        for eidx, ch in enumerate(edge_raw_chains):
            cums = edge_cum_dists[eidx]
            tot_d = cums[-1]
            spd = edge_speeds[eidx]
            for k, r_nid in enumerate(ch):
                if self.raw_node_locator[r_nid][0] == -1 or k == 0 or k == len(ch) - 1:
                    d_u = cums[k]
                    d_v = max(0.0, tot_d - d_u)
                    frac = (d_u / tot_d) if tot_d > 0 else 0.0
                    self.raw_node_locator[r_nid] = (
                        eidx,
                        frac,
                        d_u,
                        d_u / spd,
                        d_v,
                        d_v / spd,
                    )

        self.raw_grid: dict[tuple[int, int], list[int]] = defaultdict(list)
        for rnid, (lat, lon) in enumerate(raw_coords):
            self.raw_grid[(int(math.floor(lon / 0.002)), int(math.floor(lat / 0.002)))].append(rnid)

        self.seg_grid: dict[tuple[int, int], list[tuple[int, int]]] = defaultdict(list)
        self.edge_full_polys: list[list[tuple[float, float]]] = []
        for eidx, ch in enumerate(edge_raw_chains):
            pts = [raw_coords[rnid] for rnid in ch]
            self.edge_full_polys.append(pts)
            for k in range(len(pts) - 1):
                lat1, lon1 = pts[k]
                lat2, lon2 = pts[k + 1]
                gx1 = int(math.floor(min(lon1, lon2) / 0.002))
                gx2 = int(math.floor(max(lon1, lon2) / 0.002))
                gy1 = int(math.floor(min(lat1, lat2) / 0.002))
                gy2 = int(math.floor(max(lat1, lat2) / 0.002))
                for gx in range(gx1, gx2 + 1):
                    for gy in range(gy1, gy2 + 1):
                        self.seg_grid[(gx, gy)].append((eidx, k))

    def dijkstra_raw(
        self,
        sources: Sequence[tuple[int, float, float] | Sequence[float]],
    ) -> tuple[list[float], list[float]]:
        """Exact binary-heap Dijkstra on the unsimplified raw walkable graph."""
        n = len(self.raw_coords)
        inf = float("inf")
        bt = [inf] * n
        bd = [inf] * n
        pq: list[tuple[float, float, int]] = []
        for src in sources:
            rnid, d0, t0 = int(src[0]), float(src[1]), float(src[2])
            if t0 < bt[rnid]:
                bt[rnid] = t0
                bd[rnid] = d0
                heapq.heappush(pq, (t0, d0, rnid))
        adj = self.raw_adj
        while pq:
            tu, du, u = heapq.heappop(pq)
            if tu > bt[u] + 1e-11:
                continue
            for v, seg_d, seg_t, _ in adj[u]:
                nt = tu + seg_t
                if nt < bt[v] - 1e-11:
                    bt[v] = nt
                    bd[v] = du + seg_d
                    heapq.heappush(pq, (nt, du + seg_d, v))
        return bt, bd

    def dijkstra_compressed(
        self,
        sources: Sequence[tuple[int, float, float] | Sequence[float]],
    ) -> tuple[list[float], list[float]]:
        """Exact binary-heap Dijkstra on the degree-2 compressed super-edge graph."""
        n = len(self.nodes)
        inf = float("inf")
        bt = [inf] * n
        bd = [inf] * n
        pq: list[tuple[float, float, int]] = []
        for src in sources:
            cnid, d0, t0 = int(src[0]), float(src[1]), float(src[2])
            if t0 < bt[cnid]:
                bt[cnid] = t0
                bd[cnid] = d0
                heapq.heappush(pq, (t0, d0, cnid))
        adj = self.comp_adj
        while pq:
            tu, du, u = heapq.heappop(pq)
            if tu > bt[u] + 1e-11:
                continue
            for v, seg_d, seg_t, _ in adj[u]:
                nt = tu + seg_t
                if nt < bt[v] - 1e-11:
                    bt[v] = nt
                    bd[v] = du + seg_d
                    heapq.heappush(pq, (nt, du + seg_d, v))
        return bt, bd

    def snap_point_continuous(self, lat: float, lon: float) -> dict[str, Any]:
        """
        Snap `(lat, lon)` onto the nearest walkable polyline segment using local
        equirectangular orthogonal projection + exact Haversine connector distance.
        """
        if not self.edges:
            raise ValueError("Cannot snap point onto an empty CompressedWalkNetwork")

        cos_lat = math.cos(math.radians(lat))
        gx = int(math.floor(lon / 0.002))
        gy = int(math.floor(lat / 0.002))

        best_d = float("inf")
        best_eidx = 0
        best_k = 0
        best_seg_t = 0.0
        best_slat = lat
        best_slon = lon

        def check_candidate(eidx: int, k: int) -> None:
            nonlocal best_d, best_eidx, best_k, best_seg_t, best_slat, best_slon
            pts = self.edge_full_polys[eidx]
            lat1, lon1 = pts[k]
            lat2, lon2 = pts[k + 1]
            dx = (lon2 - lon1) * cos_lat
            dy = lat2 - lat1
            len2 = dx * dx + dy * dy
            if len2 <= 1e-18:
                t_proj = 0.0
                slat, slon = lat1, lon1
            else:
                t_proj = (((lon - lon1) * cos_lat) * dx + (lat - lat1) * dy) / len2
                if t_proj <= 0.0:
                    t_proj = 0.0
                    slat, slon = lat1, lon1
                elif t_proj >= 1.0:
                    t_proj = 1.0
                    slat, slon = lat2, lon2
                else:
                    slat = lat1 + t_proj * (lat2 - lat1)
                    slon = lon1 + t_proj * (lon2 - lon1)
            d = haversine_m(lat, lon, slat, slon)
            if d < best_d:
                best_d = d
                best_eidx = eidx
                best_k = k
                best_seg_t = t_proj
                best_slat = slat
                best_slon = slon

        seen: set[tuple[int, int]] = set()
        for rad in (1, 3, 8, 20):
            for dx_i in range(-rad, rad + 1):
                for dy_i in range(-rad, rad + 1):
                    for cand in self.seg_grid.get((gx + dx_i, gy + dy_i), ()):
                        if cand not in seen:
                            seen.add(cand)
                            check_candidate(cand[0], cand[1])
            if seen and best_d <= rad * 150.0:
                break

        if not seen:
            for eidx, pts in enumerate(self.edge_full_polys):
                for k in range(len(pts) - 1):
                    check_candidate(eidx, k)

        e = self.edges[best_eidx]
        u, v, tot_d, tot_t = int(e[0]), int(e[1]), float(e[2]), float(e[3])
        cums = self.edge_cum_dists[best_eidx]
        chain_tot = cums[-1]
        seg_len = cums[best_k + 1] - cums[best_k]
        d_from_u = cums[best_k] + best_seg_t * seg_len
        frac = min(1.0, max(0.0, d_from_u / chain_tot)) if chain_tot > 0 else 0.0

        d_u = frac * tot_d
        d_v = (1.0 - frac) * tot_d
        t_u = frac * tot_t
        t_v = (1.0 - frac) * tot_t
        snap_t = best_d / WALK_SPEED_MPS

        seeds_map: dict[int, tuple[float, float]] = {
            u: (round(best_d + d_u, 2), round(snap_t + t_u, 3))
        }
        if v not in seeds_map or (snap_t + t_v) < seeds_map[v][1]:
            seeds_map[v] = (round(best_d + d_v, 2), round(snap_t + t_v, 3))

        seeds = [[nid, dm_val, ts_val] for nid, (dm_val, ts_val) in sorted(seeds_map.items())]
        return {
            "edge_idx": best_eidx,
            "frac_from_u": round(frac, 5),
            "snap_lat": round(best_slat, 5),
            "snap_lon": round(best_slon, 5),
            "snap_dist_m": round(best_d, 2),
            "seeds": seeds,
        }


def build_compressed_walk_network(
    ways: Sequence[dict[str, str]],
    center_lat: float,
    center_lon: float,
    radius_m: float = DEFAULT_NETWORK_RADIUS_M,
    private_area: Polygon | MultiPolygon | None = None,
) -> CompressedWalkNetwork:
    """
    Extract walkable OSM `highway=*` segments within `radius_m` of `(center_lat, center_lon)`,
    retain the giant connected component, and contract all uniform-speed degree-2 chains
    losslessly into polyline super-edges.

    `private_area` (lon/lat geometry): segments of `access=private` / `foot=private` ways are
    walkable where their midpoint lies inside it (a site's own gated interior paths).
    """
    private_ok = prep(private_area) if private_area is not None and not private_area.is_empty else None
    raw_nodes: list[tuple[float, float]] = []
    node_map: dict[tuple[float, float], int] = {}

    def get_nid(lat: float, lon: float) -> int:
        k = (lat, lon)
        nid = node_map.get(k)
        if nid is None:
            nid = len(raw_nodes)
            node_map[k] = nid
            raw_nodes.append(k)
        return nid

    seg_best: dict[tuple[int, int], tuple[float, float]] = {}
    for w in ways:
        hw = w.get("hw", "")
        access = w.get("access", "")
        foot = w.get("foot", "")
        private_blocked = access in {"private", "no"}
        allow_walk = (
            (hw not in WALK_EXCLUDED_HW or foot in {"yes", "designated", "permissive"})
            and foot not in {"no", "private"}
            and not (private_blocked and foot not in {"yes", "permissive", "designated"})
        )
        interior_only = False
        if not allow_walk:
            interior_only = (
                private_ok is not None
                and (access == "private" or foot == "private")
                and access != "no"
                and foot != "no"
                and (hw not in WALK_EXCLUDED_HW or foot in {"yes", "designated", "permissive", "private"})
            )
            if not interior_only:
                continue
        coords = parse_linestring_coords(w.get("wkt", ""))
        if len(coords) < 2:
            continue
        spd = STEPS_SPEED_MPS if hw == "steps" else WALK_SPEED_MPS
        for i in range(len(coords) - 1):
            c1, c2 = coords[i], coords[i + 1]
            if c1 == c2:
                continue
            if interior_only and not private_ok.contains(
                Point((c1[1] + c2[1]) / 2.0, (c1[0] + c2[0]) / 2.0)
            ):
                continue
            if (
                haversine_m(center_lat, center_lon, c1[0], c1[1]) > radius_m
                and haversine_m(center_lat, center_lon, c2[0], c2[1]) > radius_m
            ):
                continue
            d = haversine_m(c1[0], c1[1], c2[0], c2[1])
            if d <= 0.01:
                continue
            u = get_nid(c1[0], c1[1])
            v = get_nid(c2[0], c2[1])
            if u == v:
                continue
            key = (u, v) if u < v else (v, u)
            prev = seg_best.get(key)
            if prev is None or spd > prev[1]:
                seg_best[key] = (d, spd)

    adj0: list[list[tuple[int, float, float]]] = [[] for _ in range(len(raw_nodes))]
    for (u, v), (d, spd) in seg_best.items():
        adj0[u].append((v, d, spd))
        adj0[v].append((u, d, spd))

    # Retain giant connected component
    visited = [False] * len(raw_nodes)
    best_comp: list[int] = []
    for s in range(len(raw_nodes)):
        if visited[s] or not adj0[s]:
            continue
        comp = [s]
        visited[s] = True
        stack = [s]
        while stack:
            curr = stack.pop()
            for nb, _, _ in adj0[curr]:
                if not visited[nb]:
                    visited[nb] = True
                    comp.append(nb)
                    stack.append(nb)
        if len(comp) > len(best_comp):
            best_comp = comp

    keep_set = set(best_comp)
    remap = {old_id: new_id for new_id, old_id in enumerate(best_comp)}
    r_coords = [raw_nodes[old_id] for old_id in best_comp]
    r_adj: list[list[tuple[int, float, float, float]]] = [[] for _ in range(len(r_coords))]
    r_undir_edges = 0
    for (u, v), (d, spd) in seg_best.items():
        if u in keep_set and v in keep_set:
            nu, nv = remap[u], remap[v]
            t = d / spd
            r_adj[nu].append((nv, d, t, spd))
            r_adj[nv].append((nu, d, t, spd))
            r_undir_edges += 1

    # Degree-2 compressibility: exact degree 2, distinct neighbors, identical walk speed
    compressible = [False] * len(r_coords)
    for i in range(len(r_coords)):
        if len(r_adj[i]) == 2:
            n1, _, _, s1 = r_adj[i][0]
            n2, _, _, s2 = r_adj[i][1]
            if n1 != n2 and s1 == s2:
                compressible[i] = True

    visited_seg: set[tuple[int, int]] = set()
    raw_super_edges: list[tuple[list[int], list[float], float]] = []

    def emit_chain(chain: list[int], cums: list[float], spd: float) -> None:
        if chain[0] == chain[-1] and len(chain) >= 3:
            mid = len(chain) // 2
            cums1 = cums[: mid + 1]
            offset = cums[mid]
            cums2 = [c - offset for c in cums[mid:]]
            raw_super_edges.append((chain[: mid + 1], cums1, spd))
            raw_super_edges.append((chain[mid:], cums2, spd))
        else:
            raw_super_edges.append((chain, cums, spd))

    for u in range(len(r_coords)):
        if compressible[u]:
            continue
        for nb, d0, _, spd in r_adj[u]:
            ek = (u, nb) if u < nb else (nb, u)
            if ek in visited_seg:
                continue
            visited_seg.add(ek)
            chain = [u, nb]
            cums = [0.0, d0]
            prev, curr = u, nb
            while compressible[curr]:
                e0, e1 = r_adj[curr][0], r_adj[curr][1]
                nxt, dd, _, _ = e1 if e0[0] == prev else e0
                ek2 = (curr, nxt) if curr < nxt else (nxt, curr)
                if ek2 in visited_seg:
                    break
                visited_seg.add(ek2)
                chain.append(nxt)
                cums.append(cums[-1] + dd)
                prev, curr = curr, nxt
            emit_chain(chain, cums, spd)

    # Pure isolated degree-2 cycle safety pass
    for u in range(len(r_coords)):
        if not compressible[u]:
            continue
        for nb, d0, _, spd in r_adj[u]:
            ek = (u, nb) if u < nb else (nb, u)
            if ek not in visited_seg:
                visited_seg.add(ek)
                chain = [u, nb]
                cums = [0.0, d0]
                prev, curr = u, nb
                while curr != u:
                    e0, e1 = r_adj[curr][0], r_adj[curr][1]
                    nxt, dd, _, _ = e1 if e0[0] == prev else e0
                    ek2 = (curr, nxt) if curr < nxt else (nxt, curr)
                    if ek2 in visited_seg:
                        break
                    visited_seg.add(ek2)
                    chain.append(nxt)
                    cums.append(cums[-1] + dd)
                    prev, curr = curr, nxt
                emit_chain(chain, cums, spd)

    comp_raw_ids = sorted({x for ch, _, _ in raw_super_edges for x in (ch[0], ch[-1])})
    raw_to_comp = {rid: idx for idx, rid in enumerate(comp_raw_ids)}
    nodes = [[round(r_coords[rid][0], 5), round(r_coords[rid][1], 5)] for rid in comp_raw_ids]

    edges: list[list[Any]] = []
    edge_raw_chains: list[list[int]] = []
    edge_cum_dists: list[list[float]] = []
    edge_speeds: list[float] = []

    subgrid_tol_deg = 0.18 / METERS_PER_DEG_LAT

    for ch, cums, spd in raw_super_edges:
        cu = raw_to_comp[ch[0]]
        cv = raw_to_comp[ch[-1]]
        tot_d = cums[-1]
        tot_t = tot_d / spd
        is_steps = 1 if spd < 1.0 else 0

        if len(ch) > 2:
            ls = LineString([(r_coords[idx][1], r_coords[idx][0]) for idx in ch])
            ls_simp = ls.simplify(subgrid_tol_deg, preserve_topology=False)
            simp_pts = [[round(lat, 5), round(lon, 5)] for lon, lat in ls_simp.coords]
            end_u = nodes[cu]
            end_v = nodes[cv]
            via: list[list[float]] = []
            prev_pt = end_u
            for pt in simp_pts[1:-1]:
                if pt != prev_pt and pt != end_v:
                    via.append(pt)
                    prev_pt = pt
        else:
            via = []

        rec: list[Any] = [cu, cv, round(tot_d, 2), round(tot_t, 3), via]
        if is_steps:
            rec.append(1)
        edges.append(rec)
        edge_raw_chains.append(ch)
        edge_cum_dists.append(cums)
        edge_speeds.append(spd)

    return CompressedWalkNetwork(
        raw_coords=r_coords,
        raw_adj=r_adj,
        raw_undir_edges=r_undir_edges,
        comp_raw_ids=comp_raw_ids,
        raw_to_comp=raw_to_comp,
        nodes=nodes,
        edges=edges,
        edge_raw_chains=edge_raw_chains,
        edge_cum_dists=edge_cum_dists,
        edge_speeds=edge_speeds,
    )


def _compute_border_origin_core(
    node_coords: Sequence[tuple[float, float] | Sequence[float]],
    edges: Sequence[Sequence[Any]],
    edge_polys: Sequence[Sequence[tuple[float, float] | Sequence[float]]],
    edge_cums: Sequence[Sequence[float]],
    edge_speeds: Sequence[float],
    border_id: str,
    label: str,
    short_label: str,
    description: str,
    osm_id: str,
    poly: Polygon | MultiPolygon,
    mode: str = "open_perimeter",
    snap_buffer_m: float = 25.0,
) -> dict[str, Any]:
    if mode not in {"walkable_gates", "open_perimeter"}:
        raise ValueError(f"Unsupported border mode: {mode!r}")

    minx, miny, maxx, maxy = poly.bounds
    pad_deg = max(snap_buffer_m, 30.0) / METERS_PER_DEG_LAT + 0.0004
    bdy = poly.boundary

    seed_best: dict[int, tuple[float, float]] = {}

    def update_seed(cnid: int, dm: float, ts: float) -> None:
        prev = seed_best.get(cnid)
        if prev is None or ts < prev[1] - 1e-9:
            seed_best[cnid] = (dm, ts)

    for cnid, npt in enumerate(node_coords):
        lat, lon = float(npt[0]), float(npt[1])
        if minx - pad_deg <= lon <= maxx + pad_deg and miny - pad_deg <= lat <= maxy + pad_deg:
            pt = Point(lon, lat)
            if poly.contains(pt) or poly.touches(pt):
                update_seed(cnid, 0.0, 0.0)

    interior_edges: list[int] = []
    crossing_edges: list[list[Any]] = []
    gate_points: list[list[float]] = []

    for eidx, e in enumerate(edges):
        u, v, tot_d = int(e[0]), int(e[1]), float(e[2])
        pts = edge_polys[eidx]
        lats = [float(p[0]) for p in pts]
        lons = [float(p[1]) for p in pts]
        if (
            max(lons) < minx - pad_deg
            or min(lons) > maxx + pad_deg
            or max(lats) < miny - pad_deg
            or min(lats) > maxy + pad_deg
        ):
            continue

        in_flags = [poly.contains(Point(lon, lat)) or poly.touches(Point(lon, lat)) for lat, lon in zip(lats, lons)]
        if all(in_flags):
            interior_edges.append(eidx)
            update_seed(u, 0.0, 0.0)
            update_seed(v, 0.0, 0.0)
            continue

        cums = edge_cums[eidx]
        spd = edge_speeds[eidx]

        if any(in_flags):
            for k in range(len(pts) - 1):
                if in_flags[k] != in_flags[k + 1]:
                    lat1, lon1 = lats[k], lons[k]
                    lat2, lon2 = lats[k + 1], lons[k + 1]
                    inter = LineString([(lon1, lat1), (lon2, lat2)]).intersection(bdy)
                    if inter.is_empty:
                        glat, glon = (lat1, lon1) if in_flags[k] else (lat2, lon2)
                    elif inter.geom_type == "Point":
                        glat, glon = inter.y, inter.x
                    elif inter.geom_type in ("LineString", "LinearRing"):
                        glon, glat = inter.coords[0][0], inter.coords[0][1]
                    else:
                        c_pt = inter.centroid
                        glat, glon = c_pt.y, c_pt.x

                    d_seg_start_to_gate = haversine_m(lat1, lon1, glat, glon)
                    d_u_to_gate = min(tot_d, float(cums[k]) + d_seg_start_to_gate)
                    frac = (d_u_to_gate / tot_d) if tot_d > 0 else 0.0

                    gate_coord = [round(glat, 5), round(glon, 5)]
                    if not any(haversine_m(glat, glon, gp[0], gp[1]) < 3.0 for gp in gate_points):
                        gate_points.append(gate_coord)

                    if in_flags[k] and not in_flags[k + 1]:
                        d_rem_v = max(0.0, tot_d - d_u_to_gate)
                        update_seed(v, d_rem_v, d_rem_v / spd)
                        crossing_edges.append([eidx, round(frac, 5), 1, gate_coord[0], gate_coord[1]])
                    else:
                        d_rem_u = max(0.0, d_u_to_gate)
                        update_seed(u, d_rem_u, d_rem_u / spd)
                        crossing_edges.append([eidx, round(frac, 5), -1, gate_coord[0], gate_coord[1]])

        if mode == "open_perimeter" and snap_buffer_m > 0:
            ls = LineString(list(zip(lons, lats)))
            nb_poly, nb_edge = nearest_points(poly, ls)
            ed_min = haversine_m(nb_poly.y, nb_poly.x, nb_edge.y, nb_edge.x)
            if ed_min <= snap_buffer_m:
                for k, (vlat, vlon) in enumerate(zip(lats, lons)):
                    ed_k, _, _ = polygon_edge_distance_m(poly, vlat, vlon)
                    if ed_k <= snap_buffer_m:
                        t_snap = ed_k / WALK_SPEED_MPS
                        d_u = float(cums[k])
                        d_v = max(0.0, tot_d - d_u)
                        update_seed(u, ed_k + d_u, t_snap + d_u / spd)
                        update_seed(v, ed_k + d_v, t_snap + d_v / spd)

    seeds_list = [
        [cnid, round(dm, 2), round(ts, 3)]
        for cnid, (dm, ts) in sorted(seed_best.items())
    ]

    rings = polygon_to_rings(poly, decimals=5)
    return {
        "id": border_id,
        "label": label,
        "short_label": short_label,
        "description": description,
        "osm_id": osm_id,
        "mode": mode,
        "snap_buffer_m": snap_buffer_m if mode == "open_perimeter" else 0.0,
        "bbox": [round(miny, 5), round(minx, 5), round(maxy, 5), round(maxx, 5)],
        "rings": rings,
        "seeds": seeds_list,
        "interior_edges": interior_edges,
        "crossing_edges": crossing_edges,
        "gates": gate_points,
    }


def compute_border_origin(
    net: CompressedWalkNetwork,
    border_id: str,
    label: str,
    short_label: str,
    description: str,
    osm_id: str,
    poly: Polygon | MultiPolygon,
    mode: str = "open_perimeter",
    snap_buffer_m: float = 25.0,
) -> dict[str, Any]:
    """
    Precompute multi-source compressed-graph seeds and boundary-crossing metadata for a polygon:
      - `mode == "walkable_gates"`: ONLY interior nodes + true topological crossings where a
        walkable OSM way crosses `poly.boundary` to the exterior (respecting perimeter fences).
      - `mode == "open_perimeter"`: interior nodes + topological crossings + exterior walkable
        ways within `snap_buffer_m` of the polygon boundary (traversed at `WALK_SPEED_MPS`).
    """
    node_coords = [net.raw_coords[rid] for rid in net.comp_raw_ids]
    return _compute_border_origin_core(
        node_coords=node_coords,
        edges=net.edges,
        edge_polys=net.edge_full_polys,
        edge_cums=net.edge_cum_dists,
        edge_speeds=net.edge_speeds,
        border_id=border_id,
        label=label,
        short_label=short_label,
        description=description,
        osm_id=osm_id,
        poly=poly,
        mode=mode,
        snap_buffer_m=snap_buffer_m,
    )


def compute_border_origin_from_graph(
    nodes: Sequence[Sequence[float]],
    edges: Sequence[Sequence[Any]],
    border_id: str,
    label: str,
    short_label: str,
    description: str,
    osm_id: str,
    poly: Polygon | MultiPolygon,
    mode: str = "open_perimeter",
    snap_buffer_m: float = 25.0,
) -> dict[str, Any]:
    """
    Recompute `border_origin` seeds, interior edges, crossing edges, and gates offline
    directly from serialized bundle `(nodes, edges)`.
    """
    edge_polys: list[list[list[float]]] = []
    edge_cums: list[list[float]] = []
    edge_speeds: list[float] = []
    for e in edges:
        u, v, tot_d, via = int(e[0]), int(e[1]), float(e[2]), e[4]
        is_steps = len(e) >= 6 and int(e[5]) == 1
        spd = STEPS_SPEED_MPS if is_steps else WALK_SPEED_MPS
        pts = [list(nodes[u]), *[list(pt) for pt in via], list(nodes[v])]
        raw_cums = [0.0]
        for k in range(len(pts) - 1):
            raw_cums.append(
                raw_cums[-1]
                + haversine_m(float(pts[k][0]), float(pts[k][1]), float(pts[k + 1][0]), float(pts[k + 1][1]))
            )
        raw_tot = raw_cums[-1]
        if raw_tot > 0 and tot_d > 0:
            scale = tot_d / raw_tot
            cums = [c * scale for c in raw_cums]
        else:
            cums = raw_cums
        edge_polys.append(pts)
        edge_cums.append(cums)
        edge_speeds.append(spd)

    return _compute_border_origin_core(
        node_coords=nodes,
        edges=edges,
        edge_polys=edge_polys,
        edge_cums=edge_cums,
        edge_speeds=edge_speeds,
        border_id=border_id,
        label=label,
        short_label=short_label,
        description=description,
        osm_id=osm_id,
        poly=poly,
        mode=mode,
        snap_buffer_m=snap_buffer_m,
    )


class FastGraphSnapper:
    """
    Continuous polyline segment snapper, binary-heap Dijkstra router, and exact
    travel-time evaluator operating directly on serialized `(nodes, edges)`.
    """

    def __init__(self, nodes: Sequence[Sequence[float]], edges: Sequence[Sequence[Any]]) -> None:
        self.nodes = nodes
        self.edges = edges
        self.adj: list[list[tuple[int, float, float]]] = [[] for _ in range(len(nodes))]
        self.adj_time: list[list[tuple[int, float]]] = [[] for _ in range(len(nodes))]
        self.polys: list[list[list[float]]] = []
        self.cums: list[list[float]] = []
        self.grid: dict[tuple[int, int], list[tuple[int, int]]] = defaultdict(list)

        for eidx, e in enumerate(edges):
            u, v, dm, ts, via = int(e[0]), int(e[1]), float(e[2]), float(e[3]), e[4]
            self.adj[u].append((v, dm, ts))
            self.adj[v].append((u, dm, ts))
            self.adj_time[u].append((v, ts))
            self.adj_time[v].append((u, ts))
            poly = [list(nodes[u]), *[list(pt) for pt in via], list(nodes[v])]
            self.polys.append(poly)
            cd = [0.0]
            for k in range(len(poly) - 1):
                lat1, lon1 = float(poly[k][0]), float(poly[k][1])
                lat2, lon2 = float(poly[k + 1][0]), float(poly[k + 1][1])
                seg = haversine_m(lat1, lon1, lat2, lon2)
                cd.append(cd[-1] + seg)
                gx1 = int(math.floor(min(lon1, lon2) / 0.002))
                gx2 = int(math.floor(max(lon1, lon2) / 0.002))
                gy1 = int(math.floor(min(lat1, lat2) / 0.002))
                gy2 = int(math.floor(max(lat1, lat2) / 0.002))
                for gx in range(gx1, gx2 + 1):
                    for gy in range(gy1, gy2 + 1):
                        self.grid[(gx, gy)].append((eidx, k))
            self.cums.append(cd)

        self.min_gx = min((gx for gx, _ in self.grid), default=0)
        self.max_gx = max((gx for gx, _ in self.grid), default=0)
        self.min_gy = min((gy for _, gy in self.grid), default=0)
        self.max_gy = max((gy for _, gy in self.grid), default=0)

        self.cell_data: dict[tuple[int, int], tuple[float, float, float, float, tuple[Any, ...]]] = {}
        for (cgx, cgy), cands in self.grid.items():
            seg_tuples = []
            for eidx, k in cands:
                pts = self.polys[eidx]
                lat1, lon1 = float(pts[k][0]), float(pts[k][1])
                lat2, lon2 = float(pts[k + 1][0]), float(pts[k + 1][1])
                dy = lat2 - lat1
                dlon = lon2 - lon1
                seg_tuples.append((eidx, k, lat1, lon1, lat2, lon2, dy, dlon))
            self.cell_data[(cgx, cgy)] = (
                cgy * 0.002,
                (cgy + 1) * 0.002,
                cgx * 0.002,
                (cgx + 1) * 0.002,
                tuple(seg_tuples),
            )

    def _project(self, lat: float, lon: float) -> tuple[int, float, float, float, float]:
        """Return `(edge_idx, frac_from_u, snap_dist_m, snap_lat, snap_lon)`."""
        if not self.edges:
            raise ValueError("Cannot snap point onto an empty FastGraphSnapper")

        cos_lat = math.cos(math.radians(lat))
        deg_lat_m = 111195.0
        deg_lon_m = deg_lat_m * cos_lat
        gx, gy = int(math.floor(lon / 0.002)), int(math.floor(lat / 0.002))
        best_d = float("inf")
        best_d2 = float("inf")
        best_e, best_k, best_t = 0, 0, 0.0
        best_slat, best_slon = lat, lon
        seen: set[tuple[int, int]] = set()

        min_gx, max_gx = self.min_gx, self.max_gx
        min_gy, max_gy = self.min_gy, self.max_gy
        cell_data = self.cell_data

        for rad in (1, 3, 8, 20):
            gx1 = max(gx - rad, min_gx)
            gx2 = min(gx + rad, max_gx)
            if gx1 > gx2:
                continue
            gy1 = max(gy - rad, min_gy)
            gy2 = min(gy + rad, max_gy)
            if gy1 > gy2:
                continue

            for dxi in range(-rad, rad + 1):
                cgx = gx + dxi
                if cgx < gx1 or cgx > gx2:
                    continue
                for dyi in range(-rad, rad + 1):
                    cgy = gy + dyi
                    if cgy < gy1 or cgy > gy2:
                        continue
                    c_info = cell_data.get((cgx, cgy))
                    if not c_info:
                        continue
                    lat_min, lat_max, lon_min, lon_max, seg_tuples = c_info
                    dlat = (lat_min - lat) * deg_lat_m if lat < lat_min else ((lat - lat_max) * deg_lat_m if lat > lat_max else 0.0)
                    dlon_c = (lon_min - lon) * deg_lon_m if lon < lon_min else ((lon - lon_max) * deg_lon_m if lon > lon_max else 0.0)
                    c_d2 = dlat * dlat + dlon_c * dlon_c
                    if c_d2 >= best_d2:
                        continue

                    for eidx, k, lat1, lon1, lat2, lon2, dy, dlon in seg_tuples:
                        cand = (eidx, k)
                        if cand in seen:
                            continue
                        seen.add(cand)

                        dx = dlon * cos_lat
                        l2 = dx * dx + dy * dy
                        if l2 <= 1e-18:
                            t, slat, slon = 0.0, lat1, lon1
                        else:
                            t = max(0.0, min(1.0, (((lon - lon1) * cos_lat) * dx + (lat - lat1) * dy) / l2))
                            slat = lat1 + t * dy
                            slon = lon1 + t * dlon

                        dx_m = (slon - lon) * deg_lon_m
                        dy_m = (slat - lat) * deg_lat_m
                        d2 = dx_m * dx_m + dy_m * dy_m
                        if d2 >= best_d2:
                            continue

                        d = haversine_m(lat, lon, slat, slon)
                        if d < best_d:
                            best_d, best_e, best_k, best_t = d, eidx, k, t
                            best_slat, best_slon = slat, slon
                            best_d2 = (best_d + 1.0) ** 2

            if seen and best_d <= rad * 150.0:
                break

        if not seen:
            for eidx, pts in enumerate(self.polys):
                for k in range(len(pts) - 1):
                    lat1, lon1 = float(pts[k][0]), float(pts[k][1])
                    lat2, lon2 = float(pts[k + 1][0]), float(pts[k + 1][1])
                    dx = (lon2 - lon1) * cos_lat
                    dy = lat2 - lat1
                    l2 = dx * dx + dy * dy
                    t = 0.0 if l2 <= 1e-18 else max(0.0, min(1.0, (((lon - lon1) * cos_lat) * dx + (lat - lat1) * dy) / l2))
                    slat = lat1 + t * dy
                    slon = lon1 + t * (lon2 - lon1)
                    dx_m = (slon - lon) * deg_lon_m
                    dy_m = (slat - lat) * deg_lat_m
                    d2 = dx_m * dx_m + dy_m * dy_m
                    if d2 >= best_d2:
                        continue
                    d = haversine_m(lat, lon, slat, slon)
                    if d < best_d:
                        best_d, best_e, best_k, best_t = d, eidx, k, t
                        best_slat, best_slon = slat, slon
                        best_d2 = (best_d + 1.0) ** 2

        cd = self.cums[best_e]
        poly_len = cd[-1]
        d_u = cd[best_k] + best_t * (cd[best_k + 1] - cd[best_k])
        frac = max(0.0, min(1.0, d_u / poly_len)) if poly_len > 0 else 0.0
        return best_e, frac, best_d, best_slat, best_slon

    def snap(self, lat: float, lon: float) -> tuple[int, float, float]:
        """Return `(edge_idx, frac_from_u, snap_dist_m)` rounded for compact POI storage."""
        eidx, frac, dist_m, _, _ = self._project(lat, lon)
        return eidx, round(frac, 4), round(dist_m, 1)

    def snap_origin(self, lat: float, lon: float) -> dict[str, Any]:
        """Snap an arbitrary point origin and return full seed metadata for `dijkstra()`."""
        eidx, frac, best_d, slat, slon = self._project(lat, lon)
        e = self.edges[eidx]
        u, v, tot_d, tot_t = int(e[0]), int(e[1]), float(e[2]), float(e[3])
        snap_t = best_d / WALK_SPEED_MPS
        seeds_map: dict[int, tuple[float, float]] = {
            u: (round(best_d + frac * tot_d, 2), round(snap_t + frac * tot_t, 3))
        }
        t_v = snap_t + (1.0 - frac) * tot_t
        if v not in seeds_map or t_v < seeds_map[v][1]:
            seeds_map[v] = (round(best_d + (1.0 - frac) * tot_d, 2), round(t_v, 3))
        seeds = [[nid, dm, ts] for nid, (dm, ts) in sorted(seeds_map.items())]
        return {
            "edge_idx": eidx,
            "frac_from_u": round(frac, 5),
            "snap_lat": round(slat, 5),
            "snap_lon": round(slon, 5),
            "snap_dist_m": round(best_d, 2),
            "seeds": seeds,
        }

    def dijkstra(self, seeds: Sequence[Sequence[float]]) -> list[float]:
        """Run multi-source binary-heap Dijkstra returning `best_time_s` for every node."""
        bt = [float("inf")] * len(self.nodes)
        pq: list[tuple[float, int]] = []
        for s in seeds:
            nid, t0 = int(s[0]), float(s[2])
            if t0 < bt[nid]:
                bt[nid] = t0
                heapq.heappush(pq, (t0, nid))
        adj = self.adj_time
        while pq:
            tu, u = heapq.heappop(pq)
            if tu > bt[u] + 1e-9:
                continue
            for v, seg_t in adj[u]:
                nt = tu + seg_t
                if nt < bt[v] - 1e-9:
                    bt[v] = nt
                    heapq.heappush(pq, (nt, v))
        return bt

    def eval_times_min(
        self,
        seeds: Sequence[Sequence[float]],
        pois: Sequence[dict[str, Any]],
        interior_set: set[int] | None = None,
    ) -> list[float]:
        """
        Evaluate exact walking travel time in minutes from `seeds` to each pre-snapped POI.
        POIs snapped onto `interior_set` edges incur `0s` network time plus curb snap walk.
        """
        bt = self.dijkstra(seeds)
        out: list[float] = []
        for p in pois:
            eidx = int(p["e"])
            sd = float(p["sd"])
            if interior_set and eidx in interior_set:
                out.append((sd / WALK_SPEED_MPS) / 60.0)
                continue
            e = self.edges[eidx]
            u, v, tot_t = int(e[0]), int(e[1]), float(e[3])
            f = float(p["f"])
            t_s = min(bt[u] + f * tot_t, bt[v] + (1.0 - f) * tot_t) + sd / WALK_SPEED_MPS
            out.append(t_s / 60.0)
        return out
