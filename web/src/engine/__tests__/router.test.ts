import { existsSync, readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import {
  buildRouteToPoi,
  computeIsoRingContours,
  computeLunchBellBudget,
  distToRingsM,
  evaluatePois,
  haversineM,
  indexSiteGraph,
  pointInRing,
  resolveOrigin,
  runDijkstra,
  slicePolyline,
  slicePolylineSubsegment,
  snapPoint,
} from '../router';
import type {
  LatLon,
  RawSiteBundle,
  SiteIndexResponse,
} from '../../types/data';

function makeMockSite(): RawSiteBundle {
  // Simple 4-node diamond/grid around (37.870, -122.260)
  // Node 0: (37.8700, -122.2600)
  // Node 1: (37.8710, -122.2600) (~111.2m north)
  // Node 2: (37.8700, -122.2588) (~105.4m east)
  // Node 3: (37.8710, -122.2588) (~north-east corner)
  const nodes: LatLon[] = [
    [37.87, -122.26],
    [37.871, -122.26],
    [37.87, -122.2588],
    [37.871, -122.2588],
  ];

  return {
    id: 'mock_u',
    name: 'Mock University',
    short_name: 'Mock U',
    city: 'Berkeley',
    state: 'CA',
    center: [37.8705, -122.2594],
    default_zoom: 15,
    radius_m: 1200,
    point_presets: [
      {
        id: 'main_gate',
        label: 'Main Gate',
        description: 'South-west gate at node 0',
        lat: 37.87,
        lon: -122.26,
        snap: {
          edge_idx: 0,
          frac_from_u: 0,
          snap_lat: 37.87,
          snap_lon: -122.26,
          snap_dist_m: 0,
          seeds: [
            [0, 0, 0],
            [1, 111.2, 82.37],
          ],
        },
      },
    ],
    border_origins: [
      {
        id: 'campus_border',
        label: 'Campus Border',
        description: 'Mock perimeter',
        rings: [
          [
            [37.8695, -122.2605],
            [37.8695, -122.2598],
            [37.8702, -122.2598],
            [37.8702, -122.2605],
            [37.8695, -122.2605],
          ],
        ],
        seeds: [[0, 0, 0]],
        interior_edges: [0],
      },
    ],
    nodes,
    edges: [
      // Edge 0: 0 -> 1 (fast direct path, 80s) with one intermediate bend
      [0, 1, 112, 80, [[37.8705, -122.26]]],
      // Edge 1: 1 -> 3 (fast path, 78s)
      [1, 3, 106, 78, []],
      // Edge 2: 0 -> 2 (slow path, 150s)
      [0, 2, 200, 150, []],
      // Edge 3: 2 -> 3 (slow path, 150s)
      [2, 3, 200, 150, []],
    ],
    pois: [
      {
        id: 'p_interior',
        name: 'Campus Cafe',
        lat: 37.8705,
        lon: -122.2601,
        cat: 'broad',
        src: ['osm', 'overture'],
        e: 0,
        f: 0.5,
        sd: 6.75, // 5 seconds off street at 1.35 m/s
        ch: null,
      },
      {
        id: 'p_northeast',
        name: 'Corner Ramen',
        lat: 37.8711,
        lon: -122.2588,
        cat: 'strict',
        src: ['foursquare', 'overture'],
        e: 1,
        f: 0.5, // halfway along edge 1 (1 -> 3)
        sd: 13.5, // 10 seconds off street
        ch: null,
      },
      {
        id: 'p_chain_far',
        name: 'Faraway Burger Chain',
        lat: 37.8702,
        lon: -122.2594, // Close in crow-flies to node 0 (~78m), but snapped to slow edge 3!
        cat: 'strict',
        src: ['alltheplaces', 'osm'],
        e: 3,
        f: 0.1, // Closer to node 2 (slow) or node 3 (78+80 + 0.9*150 = 293s)
        sd: 13.5,
        ch: 1,
      },
    ],
  };
}

describe('haversineM', () => {
  it('returns 0 for identical coordinates and is symmetric', () => {
    expect(haversineM(37.872, -122.258, 37.872, -122.258)).toBe(0);
    const d1 = haversineM(37.87, -122.26, 37.88, -122.25);
    const d2 = haversineM(37.88, -122.25, 37.87, -122.26);
    expect(d1).toBeCloseTo(d2, 9);
  });

  it('computes 1 degree of latitude accurately (~111.195 km)', () => {
    const d = haversineM(37.0, -122.0, 38.0, -122.0);
    expect(d).toBeGreaterThan(111100);
    expect(d).toBeLessThan(111300);
  });
});

describe('slicePolyline & slicePolylineSubsegment', () => {
  const poly: LatLon[] = [
    [0, 0],
    [0, 1],
    [0, 2],
  ];
  const cums = new Float64Array([0, 100, 200]);

  it('slices exact partial fractions from U and from V', () => {
    expect(slicePolyline(poly, cums, 0, true)).toEqual([]);
    expect(slicePolyline(poly, cums, 1, true)).toEqual(poly);

    const halfFromU = slicePolyline(poly, cums, 0.25, true);
    expect(halfFromU).toHaveLength(2);
    expect(halfFromU[0]).toEqual([0, 0]);
    expect(halfFromU[1][0]).toBeCloseTo(0, 6);
    expect(halfFromU[1][1]).toBeCloseTo(0.5, 6);

    const quarterFromV = slicePolyline(poly, cums, 0.25, false);
    expect(quarterFromV).toHaveLength(2);
    expect(quarterFromV[0][1]).toBeCloseTo(1.5, 6);
    expect(quarterFromV[1]).toEqual([0, 2]);
  });

  it('slices directed subsegments in both forward and reverse directions', () => {
    const fwd = slicePolylineSubsegment(poly, cums, 0.25, 0.75);
    expect(fwd).toHaveLength(3); // [0, 0.5] -> [0, 1] -> [0, 1.5]
    expect(fwd[0][1]).toBeCloseTo(0.5, 6);
    expect(fwd[1][1]).toBeCloseTo(1.0, 6);
    expect(fwd[2][1]).toBeCloseTo(1.5, 6);

    const rev = slicePolylineSubsegment(poly, cums, 0.75, 0.25);
    expect(rev).toHaveLength(3);
    expect(rev[0][1]).toBeCloseTo(1.5, 6);
    expect(rev[2][1]).toBeCloseTo(0.5, 6);
  });
});

describe('runDijkstra & buildRouteToPoi', () => {
  it('finds the shortest time path across a diamond network and reconstructs exact routes', () => {
    const site = indexSiteGraph(makeMockSite());
    const dj = runDijkstra(site, [[0, 0, 0]]);

    // Node 0 -> Node 1 (80s) -> Node 3 (80 + 78 = 158s), beating 0 -> 2 -> 3 (300s)
    expect(dj.bestT[0]).toBe(0);
    expect(dj.bestT[1]).toBeCloseTo(80, 6);
    expect(dj.bestT[3]).toBeCloseTo(158, 6);
    expect(dj.parentNode[3]).toBe(1);
    expect(dj.parentEdge[3]).toBe(1);

    const origin = resolveOrigin(site, 'point:main_gate', null);
    const route = buildRouteToPoi(site, dj, origin, site.pois[1]);
    expect(route.length).toBeGreaterThanOrEqual(4);
    expect(route[0]).toEqual([37.87, -122.26]);
    expect(route[route.length - 1]).toEqual([
      site.pois[1].lat,
      site.pois[1].lon,
    ]);
  });

  it('evaluates POIs, ownership filters, and crow-flies barrier traps accurately', () => {
    const site = indexSiteGraph(makeMockSite());
    const origin = resolveOrigin(site, 'point:main_gate', null);
    const dj = runDijkstra(site, origin.seeds);

    // At walkMins = 3 min (180s):
    // - p_interior: 0.5*80 + 5 = 45s (0.75 min) -> reachable
    // - p_northeast: 80 + 0.5*78 + 10 = 129s (2.15 min) -> reachable
    // - p_chain_far: min(150 + 0.1*150, 158 + 0.9*150) + 10 = 175s? Wait:
    //   Let's check at walkMins = 2.5 min (150s = 202.5m crow-flies):
    //   p_chain_far walk time = 150 + 15 + 10 = 175s (2.92 min > 2.5 min),
    //   while crow-flies distance from (37.87, -122.26) to (37.8702, -122.2594) is ~57m <= 202.5m!
    const { evalPois, kpi } = evaluatePois(site, origin, dj, {
      walkMins: 2.5,
      catMode: 'broad',
      ownershipMode: 'all',
      srcFilter: 'all',
      computeCrowFlies: true,
    });

    expect(kpi.reachableCount).toBe(2);
    expect(kpi.strictCount).toBe(1);
    expect(kpi.sweetCount).toBe(1);
    expect(kpi.indiePct).toBe(100);
    expect(kpi.barrierTrapCount).toBe(1);

    const trap = evalPois.find((x) => x.poi.id === 'p_chain_far');
    expect(trap?.reachable).toBe(false);
    expect(trap?.crowTrap).toBe(true);
  });
});

describe('snapPoint, distToRingsM, and computeLunchBellBudget', () => {
  it('projects arbitrary click coordinates orthogonally onto the nearest walkable segment', () => {
    const site = indexSiteGraph(makeMockSite());
    // Click slightly west of the midpoint of Edge 0 ([37.87, -122.26] -> [37.871, -122.26])
    const snapped = snapPoint(site, 37.8705, -122.2602);
    expect(snapped.edgeIdx).toBe(0);
    expect(snapped.snapLat).toBeCloseTo(37.8705, 4);
    expect(snapped.snapLon).toBeCloseTo(-122.26, 4);
    expect(snapped.fracFromU).toBeCloseTo(0.5, 2);
    expect(snapped.snapDistM).toBeGreaterThan(10);
    expect(snapped.snapDistM).toBeLessThan(25);
    expect(snapped.seeds).toHaveLength(2);
  });

  it('detects polygon interior (0 m) and exterior distance accurately', () => {
    const ring: LatLon[] = [
      [37.87, -122.26],
      [37.87, -122.259],
      [37.871, -122.259],
      [37.871, -122.26],
      [37.87, -122.26],
    ];
    expect(pointInRing(37.8705, -122.2595, ring)).toBe(true);
    expect(distToRingsM(37.8705, -122.2595, [ring])).toBe(0);
    expect(distToRingsM(37.872, -122.2595, [ring])).toBeGreaterThan(100);
  });

  it('computes round-trip lunch-bell one-way walk budgets with 1-minute floor', () => {
    expect(computeLunchBellBudget(40, 15)).toBe(12.5);
    expect(computeLunchBellBudget(50, 20)).toBe(15);
    expect(computeLunchBellBudget(15, 20)).toBe(1);
  });

  it('resolves deep-linked custom:lat,lon origins without requiring prior local state', () => {
    const site = indexSiteGraph(makeMockSite());
    const resolved = resolveOrigin(site, 'custom:37.87050,-122.26020', null);
    expect(resolved.kind).toBe('custom');
    expect(resolved.id).toBe('custom:37.87050,-122.26020');
    if (resolved.kind === 'custom') {
      expect(resolved.edgeIdx).toBe(0);
      expect(resolved.seeds).toHaveLength(2);
    }
  });

  it('builds closed iso-distance crow-flies contours around polygon rings', () => {
    const ring: LatLon[] = [
      [37.87, -122.26],
      [37.87, -122.259],
      [37.871, -122.259],
      [37.871, -122.26],
      [37.87, -122.26],
    ];
    const contours = computeIsoRingContours([ring], 250, 40);
    expect(contours.length).toBeGreaterThanOrEqual(1);
    for (const loop of contours) {
      expect(loop.length).toBeGreaterThan(8);
      for (const pt of loop) {
        const d = distToRingsM(pt[0], pt[1], [ring]);
        expect(Math.abs(d - 250)).toBeLessThan(12);
      }
    }
  });
});

// Optional: runs only when a local v2 dataset is present in the ignored public/data folder.
const LOCAL_INDEX = new URL('../../../public/data/index.json', import.meta.url);

describe.skipIf(!existsSync(LOCAL_INDEX))('real campus bundle parity (uc_berkeley & uop)', () => {
  const indexJson = (
    existsSync(LOCAL_INDEX) ? JSON.parse(readFileSync(LOCAL_INDEX, 'utf-8')) : { sites: [] }
  ) as SiteIndexResponse;

  for (const sid of ['uop', 'uc_berkeley']) {
    it(`matches index.json 10-minute counts and barrier traps on ${sid}`, () => {
      const summary = indexJson.sites.find((s) => s.id === sid);
      expect(summary).toBeDefined();

      const raw = JSON.parse(
        readFileSync(
          new URL(`../../../public/data/sites/${sid}.json`, import.meta.url),
          'utf-8',
        ),
      ) as RawSiteBundle;

      const site = indexSiteGraph(raw);

      // Border 10m check
      const borderOrigin = resolveOrigin(site, 'border:__first__', null);
      const djBorder = runDijkstra(site, borderOrigin.seeds);
      const borderRes = evaluatePois(site, borderOrigin, djBorder, {
        walkMins: 10,
        catMode: 'broad',
        ownershipMode: 'all',
        srcFilter: 'all',
        computeCrowFlies: true,
        walkMps: indexJson.walk_speed_mps,
      });

      expect(borderRes.kpi.reachableCount).toBe(summary!.border_10m_broad);
      expect(borderRes.kpi.strictCount).toBe(summary!.border_10m_strict);
      expect(borderRes.kpi.barrierTrapCount).toBe(summary!.border_barrier_lost);

      // Primary point preset 10m check
      const pointOrigin = resolveOrigin(site, 'point:__first__', null);
      const djPoint = runDijkstra(site, pointOrigin.seeds);
      const pointRes = evaluatePois(site, pointOrigin, djPoint, {
        walkMins: 10,
        catMode: 'broad',
        ownershipMode: 'all',
        srcFilter: 'all',
        computeCrowFlies: true,
        walkMps: indexJson.walk_speed_mps,
      });

      expect(pointRes.kpi.reachableCount).toBe(summary!.point_10m_broad);
      expect(pointRes.kpi.strictCount).toBe(summary!.point_10m_strict);
      expect(pointRes.kpi.barrierTrapCount).toBe(summary!.point_barrier_lost);
    });
  }
});

