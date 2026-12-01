"""Unit tests for `chewing_distance.geo` geodesic and polygon ring helpers."""

from __future__ import annotations

import math
import pytest

from chewing_distance.geo import bbox_around, dist_to_rings_m, haversine_m, point_in_ring


def test_haversine_identity_and_symmetry() -> None:
    lat1, lon1 = 37.87024, -122.25951  # Sather Gate
    lat2, lon2 = 37.87010, -122.26810  # Downtown Berkeley BART
    assert haversine_m(lat1, lon1, lat1, lon1) == 0.0
    d_ab = haversine_m(lat1, lon1, lat2, lon2)
    d_ba = haversine_m(lat2, lon2, lat1, lon1)
    assert math.isclose(d_ab, d_ba, rel_tol=1e-12)
    assert 740.0 <= d_ab <= 770.0


def test_haversine_known_meridian_and_parallel_scaling() -> None:
    # 1 degree of latitude is ~111,195 m on mean spherical Earth (R = 6,371,008.8 m)
    one_deg_lat = haversine_m(0.0, 0.0, 1.0, 0.0)
    assert math.isclose(one_deg_lat, 111195.08, abs_tol=1.0)

    # At 60 degrees North, 1 degree of longitude is ~half of 1 degree at the equator
    eq_lon = haversine_m(0.0, 0.0, 0.0, 1.0)
    lat60_lon = haversine_m(60.0, 0.0, 60.0, 1.0)
    assert math.isclose(lat60_lon / eq_lon, 0.5, rel_tol=1e-4)


def test_bbox_around_extents_and_validation() -> None:
    clat, clon = 40.7295, -73.9965
    s, w, n, e = bbox_around(clat, clon, 1000.0)
    assert s < clat < n
    assert w < clon < e
    assert math.isclose(haversine_m(clat, clon, n, clon), 1000.0, rel_tol=0.005)
    assert math.isclose(haversine_m(clat, clon, clat, e), 1000.0, rel_tol=0.005)

    with pytest.raises(ValueError, match="non-negative"):
        bbox_around(clat, clon, -10.0)


def test_point_in_ring_and_dist_to_rings() -> None:
    # ~222m x ~175m rectangle around (37.871, -122.259)
    ring = [
        [37.8700, -122.2600],
        [37.8700, -122.2580],
        [37.8720, -122.2580],
        [37.8720, -122.2600],
        [37.8700, -122.2600],
    ]

    # Strictly inside
    assert point_in_ring(37.8710, -122.2590, ring) is True
    assert dist_to_rings_m(37.8710, -122.2590, [ring]) == 0.0

    # Directly on vertex and boundary edge
    assert point_in_ring(37.8700, -122.2600, ring) is True
    assert point_in_ring(37.8710, -122.2580, ring) is True
    assert dist_to_rings_m(37.8710, -122.2580, [ring]) == 0.0

    # Due north of top edge (37.8720 -> 37.8730 is 0.001 deg lat)
    assert point_in_ring(37.8730, -122.2590, ring) is False
    expected_north = haversine_m(37.8720, -122.2590, 37.8730, -122.2590)
    assert math.isclose(dist_to_rings_m(37.8730, -122.2590, [ring]), expected_north, abs_tol=0.05)

    # Diagonal northeast of NE corner (37.8720, -122.2580) -> nearest point is the NE corner
    expected_corner = haversine_m(37.8720, -122.2580, 37.8730, -122.2570)
    assert math.isclose(dist_to_rings_m(37.8730, -122.2570, [ring]), expected_corner, abs_tol=0.1)


def test_dist_to_multi_ring_and_empty() -> None:
    ring1 = [
        [37.870, -122.260],
        [37.870, -122.259],
        [37.871, -122.259],
        [37.871, -122.260],
        [37.870, -122.260],
    ]
    ring2 = [
        [37.880, -122.260],
        [37.880, -122.259],
        [37.881, -122.259],
        [37.881, -122.260],
        [37.880, -122.260],
    ]
    # Inside second ring -> 0.0
    assert dist_to_rings_m(37.8805, -122.2595, [ring1, ring2]) == 0.0
    # Empty rings -> inf
    assert math.isinf(dist_to_rings_m(37.870, -122.260, []))
