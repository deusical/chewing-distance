"""Unit tests for `chewing_distance.graph` degree-2 compression, snapping, and border routing."""

from __future__ import annotations

import math
from shapely.geometry import box

from chewing_distance.geo import haversine_m
from chewing_distance.graph import (
    STEPS_SPEED_MPS,
    WALK_SPEED_MPS,
    FastGraphSnapper,
    build_compressed_walk_network,
    compute_border_origin,
)


def _wkt_line(coords_lat_lon: list[tuple[float, float]]) -> str:
    pairs = ", ".join(f"{lon:.7f} {lat:.7f}" for lat, lon in coords_lat_lon)
    return f"LINESTRING({pairs})"


def _build_synthetic_ways() -> list[dict[str, str]]:
    """
    Build a synthetic walkable network centered around (37.8720, -122.2590) with:
      - Junction A (37.8700, -122.2600) to Junction B (37.8700, -122.2560) via an 8-segment curved degree-2 footway
      - Junction A to Junction C (37.8730, -122.2600) via a 2-part path: regular footway -> highway=steps -> footway
      - Junction C to Junction B via a curved northeast connector
      - Junction B self-loop promenade (tests degree-2 cycle splitting so u != v)
      - Campus internal path crossing out of a box around (37.8700, -122.2600)
      - A motorway and a disconnected tiny island (both must be excluded)
    """
    curved_ab = [
        (37.8700 + 0.00025 * math.sin(math.pi * k / 8), -122.2600 + 0.0005 * k)
        for k in range(9)
    ]
    foot_a_mid1 = [(37.8700, -122.2600), (37.8706, -122.2601), (37.8712, -122.2600)]
    steps_mid = [(37.8712, -122.2600), (37.8716, -122.26005), (37.8720, -122.2600)]
    foot_mid2_c = [(37.8720, -122.2600), (37.8725, -122.2599), (37.8730, -122.2600)]
    curved_cb = [
        (37.8730, -122.2600),
        (37.8726, -122.2588),
        (37.8720, -122.2576),
        (37.8710, -122.2566),
        (37.8700, -122.2560),
    ]
    loop_b = [
        (37.8700, -122.2560),
        (37.8695, -122.2554),
        (37.8692, -122.2560),
        (37.8695, -122.2566),
        (37.8700, -122.2560),
    ]
    west_gate_spur = [
        (37.8700, -122.2600),
        (37.8700, -122.2610),
        (37.8700, -122.2625),
    ]
    motorway_ignored = [(37.8700, -122.2600), (37.8730, -122.2560)]
    disconnected_island = [(37.8800, -122.2500), (37.8805, -122.2500)]

    return [
        {"hw": "footway", "wkt": _wkt_line(curved_ab)},
        {"hw": "footway", "wkt": _wkt_line(foot_a_mid1)},
        {"hw": "steps", "wkt": _wkt_line(steps_mid)},
        {"hw": "footway", "wkt": _wkt_line(foot_mid2_c)},
        {"hw": "residential", "wkt": _wkt_line(curved_cb)},
        {"hw": "path", "wkt": _wkt_line(loop_b)},
        {"hw": "footway", "wkt": _wkt_line(west_gate_spur)},
        {"hw": "motorway", "wkt": _wkt_line(motorway_ignored)},
        {"hw": "footway", "wkt": _wkt_line(disconnected_island)},
    ]


def test_compressed_walk_network_matches_raw_dijkstra_under_20ms() -> None:
    ways = _build_synthetic_ways()
    net = build_compressed_walk_network(ways, center_lat=37.8715, center_lon=-122.2585, radius_m=2500.0)

    # Degree-2 chains should compress substantially and eliminate self-loops
    assert len(net.nodes) < len(net.raw_coords)
    assert len(net.edges) < net.raw_undir_edges
    for e in net.edges:
        assert e[0] != e[1], f"Self-loop found in compressed edge: {e}"

    # Verify steps super-edge is flagged with e[5] == 1 and slower speed (0.85 m/s)
    steps_edges = [e for e in net.edges if len(e) == 6 and e[5] == 1]
    assert len(steps_edges) == 1
    se = steps_edges[0]
    assert math.isclose(se[3], se[2] / STEPS_SPEED_MPS, abs_tol=0.01)

    # Verify compressed vs raw Dijkstra matches within < 0.02s across ALL junctions & intermediate degree-2 nodes
    for c_src, r_src in enumerate(net.comp_raw_ids):
        bt_raw, _ = net.dijkstra_raw([(r_src, 0.0, 0.0)])
        bt_cmp, _ = net.dijkstra_compressed([(c_src, 0.0, 0.0)])

        for c_dst, r_dst in enumerate(net.comp_raw_ids):
            assert abs(bt_raw[r_dst] - bt_cmp[c_dst]) < 0.02

        for rnid in range(len(net.raw_coords)):
            eidx, _, _, t_u, _, t_v = net.raw_node_locator[rnid]
            u, v = net.edges[eidx][0], net.edges[eidx][1]
            t_interp = min(bt_cmp[u] + t_u, bt_cmp[v] + t_v)
            assert abs(bt_raw[rnid] - t_interp) < 0.02


def test_fast_graph_snapper_midpoint_and_interior_border_times() -> None:
    # Construct a clean 2-edge graph: node 0 -> node 1 (east, 270m) -> node 2 (east, 270m)
    lat0 = 37.87000
    lon0 = -122.26000
    lon1 = -122.25693  # ~270 m east
    lon2 = -122.25386  # ~540 m east
    d01 = round(haversine_m(lat0, lon0, lat0, lon1), 2)
    d12 = round(haversine_m(lat0, lon1, lat0, lon2), 2)
    t01 = round(d01 / WALK_SPEED_MPS, 3)
    t12 = round(d12 / WALK_SPEED_MPS, 3)

    nodes = [[lat0, lon0], [lat0, lon1], [lat0, lon2]]
    edges = [
        [0, 1, d01, t01, []],
        [1, 2, d12, t12, []],
    ]
    snapper = FastGraphSnapper(nodes, edges)

    # Snap a POI 27m north of the exact midpoint of edge 1 (between node 1 and node 2)
    mid_lon = (lon1 + lon2) * 0.5
    poi_lat = lat0 + (27.0 / 111320.0)
    eidx, frac, sd = snapper.snap(poi_lat, mid_lon)

    assert eidx == 1
    assert math.isclose(frac, 0.5, abs_tol=0.002)
    assert math.isclose(sd, 27.0, abs_tol=0.3)

    poi = {"id": "p_mid", "e": eidx, "f": frac, "sd": sd, "cat": "strict"}

    # Point origin at node 0 (seed [0, 0.0, 0.0]): must traverse edge 0 + half of edge 1 + sd curb walk
    times_from_0 = snapper.eval_times_min([[0, 0.0, 0.0]], [poi])
    expected_min = (t01 + 0.5 * t12 + sd / WALK_SPEED_MPS) / 60.0
    assert math.isclose(times_from_0[0], expected_min, abs_tol=0.005)

    # Border origin where edge 0 is interior and node 1 is on the campus border (seed [1, 0.0, 0.0]):
    # POI on edge 0 (interior) should only take curb-snap walking time (sd / 1.35) / 60.0!
    interior_poi = {"id": "p_inside", "e": 0, "f": 0.4, "sd": 13.5, "cat": "broad"}
    border_times = snapper.eval_times_min([[1, 0.0, 0.0]], [interior_poi, poi], interior_set={0})
    assert math.isclose(border_times[0], (13.5 / WALK_SPEED_MPS) / 60.0, abs_tol=1e-6)
    assert math.isclose(border_times[1], (0.5 * t12 + sd / WALK_SPEED_MPS) / 60.0, abs_tol=0.005)


def test_compute_border_origin_walkable_gates_vs_open_perimeter() -> None:
    ways = _build_synthetic_ways()
    net = build_compressed_walk_network(ways, center_lat=37.8715, center_lon=-122.2585, radius_m=2500.0)

    # Polygon enclosing Junction A (37.8700, -122.2600) with crossing edges heading east, north, and west
    campus_poly = box(-122.2608, 37.8695, -122.2595, 37.8708)

    gates_border = compute_border_origin(
        net=net,
        border_id="test_gates",
        label="Walkable Gates",
        short_label="Gates",
        description="Topological crossings only",
        osm_id="way/1",
        poly=campus_poly,
        mode="walkable_gates",
    )
    open_border = compute_border_origin(
        net=net,
        border_id="test_open",
        label="Open Perimeter",
        short_label="Open",
        description="25m open perimeter buffer",
        osm_id="way/1",
        poly=campus_poly,
        mode="open_perimeter",
        snap_buffer_m=25.0,
    )

    assert len(gates_border["seeds"]) >= 1
    assert len(gates_border["crossing_edges"]) >= 3
    assert len(gates_border["gates"]) >= 3
    assert len(open_border["seeds"]) >= len(gates_border["seeds"])
