import { inferV2PoiTypeCode, poiMatchesLens, safeParseLensCodes } from '../utils/taxonomy';
import type {
  CategoryMode,
  CustomOriginPin,
  DijkstraResult,
  EvaluatedPoi,
  IndexedBorderOrigin,
  IndexedSite,
  LatLon,
  OwnershipMode,
  PoiRecord,
  RawSiteBundle,
  RawSiteGraphBundle,
  ResolvedOrigin,
  RoutingKpiStats,
  SeedTuple,
  SnapResult,
  SourceFilter,
} from '../types/data';

export const DEFAULT_WALK_MPS = 1.35;
const EARTH_RADIUS_M = 6371008.8;
const DEG_TO_RAD = Math.PI / 180;
const GRID_CELL_DEG = 0.002;

/**
 * Great-circle Haversine distance in meters on WGS-84 mean sphere.
 */
export function haversineM(
  lat1: number,
  lon1: number,
  lat2: number,
  lon2: number,
): number {
  const p1 = lat1 * DEG_TO_RAD;
  const p2 = lat2 * DEG_TO_RAD;
  const dp = (lat2 - lat1) * DEG_TO_RAD;
  const dl = (lon2 - lon1) * DEG_TO_RAD;
  const s1 = Math.sin(dp * 0.5);
  const s2 = Math.sin(dl * 0.5);
  const a = s1 * s1 + Math.cos(p1) * Math.cos(p2) * s2 * s2;
  return 2 * EARTH_RADIUS_M * Math.asin(Math.min(1, Math.sqrt(a)));
}

/**
 * Round-Trip "Lunch Bell" Calculator:
 * Given total break minutes (e.g. 40) and order/eat dwell minutes (e.g. 15),
 * computes effective one-way walking budget: max(1, (breakMins - dwellMins) / 2).
 */
export function computeLunchBellBudget(
  breakMins: number,
  dwellMins: number,
): number {
  const raw = (breakMins - dwellMins) / 2;
  return Math.max(1, Math.round(raw * 10) / 10);
}

/**
 * Pre-indexes a raw campus bundle into flat TypedArray adjacency lists (CSR-linked),
 * cumulative polyline arc-lengths, and a 0.002-deg (~200 m) spatial segment grid.
 */
export function indexSiteGraph(
  raw: RawSiteBundle | RawSiteGraphBundle,
): IndexedSite {
  const nNodes = raw.nodes.length;
  const nEdges = raw.edges.length;
  const nHalfEdges = nEdges * 2;

  const adjHead = new Int32Array(nNodes).fill(-1);
  const adjNext = new Int32Array(nHalfEdges);
  const adjTo = new Int32Array(nHalfEdges);
  const adjEdgeIdx = new Int32Array(nHalfEdges);
  const adjSegD = new Float64Array(nHalfEdges);
  const adjSegT = new Float64Array(nHalfEdges);

  const edgePolys: LatLon[][] = new Array(nEdges);
  const edgeCumD: Float64Array[] = new Array(nEdges);
  const segGrid = new Map<string, [number, number][]>();

  let arcPtr = 0;
  for (let eidx = 0; eidx < nEdges; eidx++) {
    const e = raw.edges[eidx];
    const u = e[0];
    const v = e[1];
    const distM = e[2];
    const timeS = e[3];
    const via = e[4] ?? [];

    // Forward u -> v
    adjTo[arcPtr] = v;
    adjEdgeIdx[arcPtr] = eidx;
    adjSegD[arcPtr] = distM;
    adjSegT[arcPtr] = timeS;
    adjNext[arcPtr] = adjHead[u];
    adjHead[u] = arcPtr++;

    // Reverse v -> u
    adjTo[arcPtr] = u;
    adjEdgeIdx[arcPtr] = eidx;
    adjSegD[arcPtr] = distM;
    adjSegT[arcPtr] = timeS;
    adjNext[arcPtr] = adjHead[v];
    adjHead[v] = arcPtr++;

    const poly: LatLon[] = [raw.nodes[u], ...via, raw.nodes[v]];
    edgePolys[eidx] = poly;

    const cums = new Float64Array(poly.length);
    for (let k = 0; k < poly.length - 1; k++) {
      const pA = poly[k];
      const pB = poly[k + 1];
      cums[k + 1] = cums[k] + haversineM(pA[0], pA[1], pB[0], pB[1]);

      const midLat = (pA[0] + pB[0]) * 0.5;
      const midLon = (pA[1] + pB[1]) * 0.5;
      const gk = `${Math.floor(midLon / GRID_CELL_DEG)},${Math.floor(midLat / GRID_CELL_DEG)}`;
      let bucket = segGrid.get(gk);
      if (!bucket) {
        bucket = [];
        segGrid.set(gk, bucket);
      }
      bucket.push([eidx, k]);
    }
    edgeCumD[eidx] = cums;
  }

  const presetsById: Record<string, (typeof raw.point_presets)[number]> = {};
  for (const p of raw.point_presets) {
    presetsById[p.id] = p;
  }

  const bordersById: Record<string, IndexedBorderOrigin> = {};
  for (const b of raw.border_origins) {
    bordersById[b.id] = {
      ...b,
      interiorSet: new Set(b.interior_edges ?? []),
    };
  }

  return {
    ...raw,
    pois: raw.pois ?? [],
    adjHead,
    adjNext,
    adjTo,
    adjEdgeIdx,
    adjSegD,
    adjSegT,
    edgePolys,
    edgeCumD,
    segGrid,
    presetsById,
    bordersById,
  };
}

/**
 * TypedArray binary min-heap Dijkstra with parent node & edge pointers.
 * Runs in ~0.3–0.8 ms on 20,000-node campus pedestrian networks.
 */
export function runDijkstra(
  site: IndexedSite,
  seeds: SeedTuple[],
): DijkstraResult {
  const n = site.nodes.length;
  const bestT = new Float64Array(n).fill(Infinity);
  const bestD = new Float64Array(n).fill(Infinity);
  const parentNode = new Int32Array(n).fill(-1);
  const parentEdge = new Int32Array(n).fill(-1);

  let cap = Math.max(64, n * 2);
  let heapN = new Int32Array(cap);
  let heapT = new Float64Array(cap);
  let heapLen = 0;

  const push = (node: number, t: number): void => {
    if (heapLen >= cap) {
      cap *= 2;
      const nextN = new Int32Array(cap);
      const nextT = new Float64Array(cap);
      nextN.set(heapN);
      nextT.set(heapT);
      heapN = nextN;
      heapT = nextT;
    }
    let i = heapLen++;
    while (i > 0) {
      const p = (i - 1) >> 1;
      if (heapT[p] <= t) break;
      heapN[i] = heapN[p];
      heapT[i] = heapT[p];
      i = p;
    }
    heapN[i] = node;
    heapT[i] = t;
  };

  for (let i = 0; i < seeds.length; i++) {
    const s = seeds[i];
    const nid = s[0];
    const d0 = s[1];
    const t0 = s[2];
    if (nid >= 0 && nid < n && t0 < bestT[nid]) {
      bestT[nid] = t0;
      bestD[nid] = d0;
      push(nid, t0);
    }
  }

  const { adjHead, adjNext, adjTo, adjEdgeIdx, adjSegD, adjSegT } = site;

  while (heapLen > 0) {
    const u = heapN[0];
    const tu = heapT[0];
    heapLen--;
    if (heapLen > 0) {
      const lastN = heapN[heapLen];
      const lastT = heapT[heapLen];
      let i = 0;
      while (true) {
        const l = (i << 1) + 1;
        const r = l + 1;
        let sm = i;
        let smT = lastT;
        if (l < heapLen && heapT[l] < smT) {
          sm = l;
          smT = heapT[l];
        }
        if (r < heapLen && heapT[r] < smT) {
          sm = r;
        }
        if (sm === i) break;
        heapN[i] = heapN[sm];
        heapT[i] = heapT[sm];
        i = sm;
      }
      heapN[i] = lastN;
      heapT[i] = lastT;
    }

    if (tu > bestT[u] + 1e-9) continue;
    const du = bestD[u];

    for (let arc = adjHead[u]; arc !== -1; arc = adjNext[arc]) {
      const v = adjTo[arc];
      const nt = tu + adjSegT[arc];
      if (nt < bestT[v] - 1e-9) {
        bestT[v] = nt;
        bestD[v] = du + adjSegD[arc];
        parentNode[v] = u;
        parentEdge[v] = adjEdgeIdx[arc];
        push(v, nt);
      }
    }
  }

  return { bestT, bestD, parentNode, parentEdge };
}

/**
 * Continuous orthogonal projection of an arbitrary map coordinate (lat, lon)
 * onto the nearest walkable street/footpath segment.
 */
export function snapPoint(
  site: IndexedSite,
  lat: number,
  lon: number,
  walkMps: number = DEFAULT_WALK_MPS,
): SnapResult {
  if (site.edges.length === 0) {
    return {
      lat,
      lon,
      snapLat: lat,
      snapLon: lon,
      snapDistM: 0,
      edgeIdx: 0,
      fracFromU: 0,
      seeds: [],
    };
  }

  const cosLat = Math.cos(lat * DEG_TO_RAD);
  const gx = Math.floor(lon / GRID_CELL_DEG);
  const gy = Math.floor(lat / GRID_CELL_DEG);

  let bestD = Infinity;
  let bestE = 0;
  let bestK = 0;
  let bestT = 0;
  let bestLat = lat;
  let bestLon = lon;
  const seen = new Set<number>();

  const testCand = (eidx: number, k: number): void => {
    const poly = site.edgePolys[eidx];
    const lat1 = poly[k][0];
    const lon1 = poly[k][1];
    const lat2 = poly[k + 1][0];
    const lon2 = poly[k + 1][1];
    const dx = (lon2 - lon1) * cosLat;
    const dy = lat2 - lat1;
    const len2 = dx * dx + dy * dy;

    let t = 0;
    let slat = lat1;
    let slon = lon1;
    if (len2 > 1e-18) {
      t = ((lon - lon1) * cosLat * dx + (lat - lat1) * dy) / len2;
      if (t <= 0) {
        t = 0;
      } else if (t >= 1) {
        t = 1;
        slat = lat2;
        slon = lon2;
      } else {
        slat = lat1 + t * dy;
        slon = lon1 + t * (lon2 - lon1);
      }
    }
    const d = haversineM(lat, lon, slat, slon);
    if (d < bestD) {
      bestD = d;
      bestE = eidx;
      bestK = k;
      bestT = t;
      bestLat = slat;
      bestLon = slon;
    }
  };

  for (const rad of [1, 3, 8, 20]) {
    for (let dx = -rad; dx <= rad; dx++) {
      for (let dy = -rad; dy <= rad; dy++) {
        const bucket = site.segGrid.get(`${gx + dx},${gy + dy}`);
        if (!bucket) continue;
        for (let i = 0; i < bucket.length; i++) {
          const eidx = bucket[i][0];
          const k = bucket[i][1];
          const key = eidx * 16384 + k;
          if (!seen.has(key)) {
            seen.add(key);
            testCand(eidx, k);
          }
        }
      }
    }
    if (seen.size > 0 && bestD <= rad * 150) break;
  }

  // Fallback exhaustive scan if click was far outside the spatial grid rings
  if (bestD === Infinity) {
    for (let eidx = 0; eidx < site.edgePolys.length; eidx++) {
      const poly = site.edgePolys[eidx];
      for (let k = 0; k < poly.length - 1; k++) {
        testCand(eidx, k);
      }
    }
  }

  const e = site.edges[bestE];
  const u = e[0];
  const v = e[1];
  const totD = e[2];
  const totT = e[3];
  const cums = site.edgeCumD[bestE];
  const dFromU = cums[bestK] + bestT * (cums[bestK + 1] - cums[bestK]);
  const cumsTot = cums[cums.length - 1];
  const denom = cumsTot > 0 ? cumsTot : totD;
  const frac = denom > 0 ? Math.max(0, Math.min(1, dFromU / denom)) : 0;
  const snapT = bestD / walkMps;

  return {
    lat,
    lon,
    snapLat: bestLat,
    snapLon: bestLon,
    snapDistM: bestD,
    edgeIdx: bestE,
    fracFromU: frac,
    seeds: [
      [u, bestD + frac * totD, snapT + frac * totT],
      [v, bestD + (1 - frac) * totD, snapT + (1 - frac) * totT],
    ],
  };
}

/**
 * Slices a polyline from u [0 .. frac] (when fromU = true)
 * or from v [1 - frac .. 1] (when fromU = false).
 */
export function slicePolyline(
  poly: LatLon[],
  cums: ArrayLike<number>,
  frac: number,
  fromU: boolean,
): LatLon[] {
  if (frac >= 0.999) return poly;
  if (frac <= 0.001) return [];
  const tot = cums[cums.length - 1];
  if (tot <= 0) return poly;

  if (fromU) {
    const target = frac * tot;
    const out: LatLon[] = [poly[0]];
    for (let k = 0; k < poly.length - 1; k++) {
      if (cums[k + 1] >= target - 1e-6) {
        const seg = cums[k + 1] - cums[k];
        const r = seg > 0 ? Math.max(0, Math.min(1, (target - cums[k]) / seg)) : 0;
        out.push([
          poly[k][0] + r * (poly[k + 1][0] - poly[k][0]),
          poly[k][1] + r * (poly[k + 1][1] - poly[k][1]),
        ]);
        break;
      } else {
        out.push(poly[k + 1]);
      }
    }
    return out;
  } else {
    const startD = (1 - frac) * tot;
    const out: LatLon[] = [];
    for (let k = 0; k < poly.length - 1; k++) {
      if (cums[k + 1] >= startD - 1e-6) {
        if (out.length === 0) {
          const seg = cums[k + 1] - cums[k];
          const r = seg > 0 ? Math.max(0, Math.min(1, (startD - cums[k]) / seg)) : 0;
          out.push([
            poly[k][0] + r * (poly[k + 1][0] - poly[k][0]),
            poly[k][1] + r * (poly[k + 1][1] - poly[k][1]),
          ]);
        }
        out.push(poly[k + 1]);
      }
    }
    return out;
  }
}

/**
 * Interpolates a single point at fraction f in [0..1] along a polyline.
 */
export function pointAlongPolyline(
  poly: LatLon[],
  cums: ArrayLike<number>,
  frac: number,
): LatLon {
  if (poly.length === 0) return [0, 0];
  if (frac <= 0) return poly[0];
  if (frac >= 1) return poly[poly.length - 1];
  const tot = cums[cums.length - 1];
  if (tot <= 0) return poly[0];
  const target = frac * tot;
  for (let k = 0; k < poly.length - 1; k++) {
    if (cums[k + 1] >= target - 1e-6) {
      const seg = cums[k + 1] - cums[k];
      const r = seg > 0 ? Math.max(0, Math.min(1, (target - cums[k]) / seg)) : 0;
      return [
        poly[k][0] + r * (poly[k + 1][0] - poly[k][0]),
        poly[k][1] + r * (poly[k + 1][1] - poly[k][1]),
      ];
    }
  }
  return poly[poly.length - 1];
}

/**
 * Slices a directed sub-polyline from fracStart to fracEnd along the same edge.
 */
export function slicePolylineSubsegment(
  poly: LatLon[],
  cums: ArrayLike<number>,
  fracStart: number,
  fracEnd: number,
): LatLon[] {
  const tot = cums[cums.length - 1];
  if (tot <= 0 || poly.length < 2) return [];
  const fA = Math.max(0, Math.min(1, Math.min(fracStart, fracEnd)));
  const fB = Math.max(0, Math.min(1, Math.max(fracStart, fracEnd)));
  if (fB - fA <= 1e-6) {
    return [pointAlongPolyline(poly, cums, fA)];
  }
  const dA = fA * tot;
  const dB = fB * tot;
  const pts: LatLon[] = [pointAlongPolyline(poly, cums, fA)];
  for (let k = 1; k < poly.length - 1; k++) {
    if (cums[k] > dA + 1e-6 && cums[k] < dB - 1e-6) {
      pts.push(poly[k]);
    }
  }
  pts.push(pointAlongPolyline(poly, cums, fB));
  return fracStart <= fracEnd ? pts : pts.reverse();
}

/**
 * Reconstructs the exact shortest walking route polyline from the current origin to a POI.
 */
export function buildRouteToPoi(
  site: IndexedSite,
  dj: DijkstraResult,
  origin: ResolvedOrigin,
  poi: PoiRecord,
): LatLon[] {
  const eidx = poi.e;
  const e = site.edges[eidx];
  if (!e) return [[poi.lat, poi.lon]];

  const u = e[0];
  const v = e[1];
  const totT = e[3];
  const poly = site.edgePolys[eidx];
  const cums = site.edgeCumD[eidx];

  // Interior campus POI when starting at campus border (0 street walk)
  if (origin.interiorSet && origin.interiorSet.has(eidx)) {
    const snapPt = pointAlongPolyline(poly, cums, poi.f);
    return [snapPt, [poi.lat, poi.lon]];
  }

  // Same-edge check in point/custom mode when walking directly along the edge is faster than looping around
  if (origin.kind !== 'border' && origin.edgeIdx === eidx) {
    const directS = Math.abs(origin.fracFromU - poi.f) * totT;
    const viaNodesS = Math.min(
      dj.bestT[u] + poi.f * totT,
      dj.bestT[v] + (1 - poi.f) * totT,
    );
    if (directS <= viaNodesS + 1e-6) {
      const sub = slicePolylineSubsegment(poly, cums, origin.fracFromU, poi.f);
      return [[origin.lat, origin.lon], ...sub, [poi.lat, poi.lon]];
    }
  }

  const tViaU = dj.bestT[u] + poi.f * totT;
  const tViaV = dj.bestT[v] + (1 - poi.f) * totT;
  const enterViaU = tViaU <= tViaV;
  let cur = enterViaU ? u : v;

  const segments: LatLon[][] = [];
  const tail = enterViaU
    ? slicePolyline(poly, cums, poi.f, true)
    : slicePolyline(poly, cums, 1 - poi.f, false).slice().reverse();
  if (tail.length > 0) segments.push(tail);

  let guard = 0;
  while (cur !== -1 && dj.parentNode[cur] !== -1 && guard++ < 8000) {
    const pNode = dj.parentNode[cur];
    const pEdge = dj.parentEdge[cur];
    const pe = site.edges[pEdge];
    const ep = site.edgePolys[pEdge];
    const forward = pe[0] === pNode && pe[1] === cur;
    segments.push(forward ? ep : ep.slice().reverse());
    cur = pNode;
  }

  // In point/custom mode, connect origin snap point along its starting edge to the root seed node `cur`
  if (origin.kind !== 'border' && cur !== -1) {
    const startEdge = site.edges[origin.edgeIdx];
    const startPoly = site.edgePolys[origin.edgeIdx];
    const startCums = site.edgeCumD[origin.edgeIdx];
    if (startEdge[0] === cur) {
      const headSeg = slicePolylineSubsegment(startPoly, startCums, origin.fracFromU, 0);
      if (headSeg.length > 0) segments.push(headSeg);
    } else if (startEdge[1] === cur) {
      const headSeg = slicePolylineSubsegment(startPoly, startCums, origin.fracFromU, 1);
      if (headSeg.length > 0) segments.push(headSeg);
    }
  }

  segments.reverse();
  const coords: LatLon[] = [];
  if (origin.kind !== 'border') {
    coords.push([origin.lat, origin.lon]);
    coords.push([origin.snapLat, origin.snapLon]);
  } else if (segments.length === 0 && cur !== -1) {
    coords.push(site.nodes[cur]);
  }

  for (let s = 0; s < segments.length; s++) {
    const seg = segments[s];
    for (let i = 0; i < seg.length; i++) {
      coords.push(seg[i]);
    }
  }
  coords.push([poi.lat, poi.lon]);
  return coords;
}

/**
 * Ray-casting point-in-polygon-ring test.
 */
export function pointInRing(lat: number, lon: number, ring: LatLon[]): boolean {
  let inside = false;
  for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
    const yi = ring[i][0];
    const xi = ring[i][1];
    const yj = ring[j][0];
    const xj = ring[j][1];
    const intersect =
      yi > lat !== yj > lat &&
      lon < ((xj - xi) * (lat - yi)) / (yj - yi || 1e-12) + xi;
    if (intersect) inside = !inside;
  }
  return inside;
}

/**
 * Shortest straight-line distance in meters from (lat, lon) to a set of polygon rings
 * (returns 0 if inside any ring).
 */
export function distToRingsM(
  lat: number,
  lon: number,
  rings: LatLon[][],
): number {
  for (let r = 0; r < rings.length; r++) {
    if (pointInRing(lat, lon, rings[r])) return 0;
  }
  const cosLat = Math.cos(lat * DEG_TO_RAD);
  let best = Infinity;
  for (let r = 0; r < rings.length; r++) {
    const ring = rings[r];
    for (let i = 0; i < ring.length - 1; i++) {
      const lat1 = ring[i][0];
      const lon1 = ring[i][1];
      const lat2 = ring[i + 1][0];
      const lon2 = ring[i + 1][1];
      const dx = (lon2 - lon1) * cosLat;
      const dy = lat2 - lat1;
      const l2 = dx * dx + dy * dy;
      let t =
        l2 > 1e-18
          ? ((lon - lon1) * cosLat * dx + (lat - lat1) * dy) / l2
          : 0;
      t = Math.max(0, Math.min(1, t));
      const d = haversineM(lat, lon, lat1 + t * dy, lon1 + t * (lon2 - lon1));
      if (d < best) best = d;
    }
  }
  return best;
}

/**
 * Computes smooth closed iso-distance contour polylines at `radiusM` meters around `rings`
 * using linear-interpolated Marching Squares over `distToRingsM(lat, lon, rings) - radiusM`.
 */
export function computeIsoRingContours(
  rings: LatLon[][],
  radiusM: number,
  gridSteps: number = 52,
): LatLon[][] {
  if (!rings.length || radiusM <= 0) return [];

  let minLat = Infinity;
  let maxLat = -Infinity;
  let minLon = Infinity;
  let maxLon = -Infinity;
  let validPts = 0;

  for (let r = 0; r < rings.length; r++) {
    const ring = rings[r];
    for (let i = 0; i < ring.length; i++) {
      const lat = ring[i][0];
      const lon = ring[i][1];
      if (lat < minLat) minLat = lat;
      if (lat > maxLat) maxLat = lat;
      if (lon < minLon) minLon = lon;
      if (lon > maxLon) maxLon = lon;
      validPts++;
    }
  }
  if (validPts < 3) return [];

  const midLat = (minLat + maxLat) * 0.5;
  const cosLat = Math.max(0.2, Math.cos(midLat * DEG_TO_RAD));
  const padM = radiusM * 1.18 + 45;
  const padLat = padM / 111320;
  const padLon = padM / (111320 * cosLat);

  const lat0 = minLat - padLat;
  const lat1 = maxLat + padLat;
  const lon0 = minLon - padLon;
  const lon1 = maxLon + padLon;

  const N = Math.max(16, Math.min(96, Math.round(gridSteps)));
  const stride = N + 1;
  const field = new Float64Array(stride * stride);
  const stepLat = (lat1 - lat0) / N;
  const stepLon = (lon1 - lon0) / N;

  for (let r = 0; r <= N; r++) {
    const lat = lat0 + r * stepLat;
    const rowOff = r * stride;
    for (let c = 0; c <= N; c++) {
      const lon = lon0 + c * stepLon;
      field[rowOff + c] = distToRingsM(lat, lon, rings) - radiusM;
    }
  }

  const interp = (
    latA: number,
    lonA: number,
    vA: number,
    latB: number,
    lonB: number,
    vB: number,
  ): LatLon => {
    const denom = vA - vB;
    const t =
      Math.abs(denom) > 1e-12 ? Math.max(0, Math.min(1, vA / denom)) : 0.5;
    return [latA + t * (latB - latA), lonA + t * (lonB - lonA)];
  };

  // Edge indices: 0 = bottom (bl-br), 1 = right (br-tr), 2 = top (tl-tr), 3 = left (bl-tl)
  const segments: [LatLon, LatLon][] = [];

  for (let r = 0; r < N; r++) {
    const bLat = lat0 + r * stepLat;
    const tLat = bLat + stepLat;
    const r0 = r * stride;
    const r1 = (r + 1) * stride;

    for (let c = 0; c < N; c++) {
      const lLon = lon0 + c * stepLon;
      const rLon = lLon + stepLon;

      const vBL = field[r0 + c];
      const vBR = field[r0 + c + 1];
      const vTR = field[r1 + c + 1];
      const vTL = field[r1 + c];

      const mask =
        (vBL <= 0 ? 1 : 0) |
        (vBR <= 0 ? 2 : 0) |
        (vTR <= 0 ? 4 : 0) |
        (vTL <= 0 ? 8 : 0);

      if (mask === 0 || mask === 15) continue;

      const edgePt = (eIdx: number): LatLon => {
        switch (eIdx) {
          case 0:
            return interp(bLat, lLon, vBL, bLat, rLon, vBR);
          case 1:
            return interp(bLat, rLon, vBR, tLat, rLon, vTR);
          case 2:
            return interp(tLat, lLon, vTL, tLat, rLon, vTR);
          default:
            return interp(bLat, lLon, vBL, tLat, lLon, vTL);
        }
      };

      const centerInside = vBL + vBR + vTR + vTL <= 0;

      switch (mask) {
        case 1:
        case 14:
          segments.push([edgePt(3), edgePt(0)]);
          break;
        case 2:
        case 13:
          segments.push([edgePt(0), edgePt(1)]);
          break;
        case 3:
        case 12:
          segments.push([edgePt(3), edgePt(1)]);
          break;
        case 4:
        case 11:
          segments.push([edgePt(1), edgePt(2)]);
          break;
        case 6:
        case 9:
          segments.push([edgePt(0), edgePt(2)]);
          break;
        case 7:
        case 8:
          segments.push([edgePt(3), edgePt(2)]);
          break;
        case 5:
          if (centerInside) {
            segments.push([edgePt(3), edgePt(2)], [edgePt(0), edgePt(1)]);
          } else {
            segments.push([edgePt(3), edgePt(0)], [edgePt(1), edgePt(2)]);
          }
          break;
        case 10:
          if (centerInside) {
            segments.push([edgePt(3), edgePt(0)], [edgePt(1), edgePt(2)]);
          } else {
            segments.push([edgePt(3), edgePt(2)], [edgePt(0), edgePt(1)]);
          }
          break;
      }
    }
  }

  if (segments.length === 0) return [];

  const ptKey = (pt: LatLon): string =>
    `${Math.round(pt[0] * 1e6)},${Math.round(pt[1] * 1e6)}`;

  const adj = new Map<string, number[]>();
  const segEndpoints = segments.map(([a, b], idx) => {
    const ka = ptKey(a);
    const kb = ptKey(b);
    let la = adj.get(ka);
    if (!la) {
      la = [];
      adj.set(ka, la);
    }
    la.push(idx);
    let lb = adj.get(kb);
    if (!lb) {
      lb = [];
      adj.set(kb, lb);
    }
    lb.push(idx);
    return { a, b, ka, kb };
  });

  const used = new Uint8Array(segments.length);
  const contours: LatLon[][] = [];

  for (let i = 0; i < segments.length; i++) {
    if (used[i]) continue;
    used[i] = 1;
    const chain: LatLon[] = [segEndpoints[i].a, segEndpoints[i].b];
    let headKey = segEndpoints[i].ka;
    let tailKey = segEndpoints[i].kb;

    while (tailKey !== headKey) {
      const cands = adj.get(tailKey);
      if (!cands) break;
      let nextIdx = -1;
      for (let j = 0; j < cands.length; j++) {
        if (!used[cands[j]]) {
          nextIdx = cands[j];
          break;
        }
      }
      if (nextIdx === -1) break;
      used[nextIdx] = 1;
      const ep = segEndpoints[nextIdx];
      if (ep.ka === tailKey) {
        chain.push(ep.b);
        tailKey = ep.kb;
      } else {
        chain.push(ep.a);
        tailKey = ep.ka;
      }
    }

    if (chain.length >= 3) {
      contours.push(chain);
    }
  }

  return contours;
}

/**
 * Resolves an origin string ('border:...', 'point:...', 'custom', or 'custom:lat,lon') against an IndexedSite.
 */
export function resolveOrigin(
  site: IndexedSite,
  originId: string,
  customOrigin: CustomOriginPin | null,
  walkMps: number = DEFAULT_WALK_MPS,
): ResolvedOrigin {
  if (originId.startsWith('custom:')) {
    const rawCoords = originId.slice(7).split(',');
    if (rawCoords.length === 2) {
      const cLat = Number(rawCoords[0]);
      const cLon = Number(rawCoords[1]);
      if (
        Number.isFinite(cLat) &&
        Number.isFinite(cLon) &&
        cLat >= -90 &&
        cLat <= 90 &&
        cLon >= -180 &&
        cLon <= 180
      ) {
        const snapped =
          customOrigin &&
          customOrigin.siteKey === site.id &&
          Math.abs(customOrigin.lat - cLat) < 1e-6 &&
          Math.abs(customOrigin.lon - cLon) < 1e-6
            ? customOrigin
            : snapPoint(site, cLat, cLon, walkMps);
        return {
          kind: 'custom',
          id: originId,
          label: `Custom Pin (${cLat.toFixed(4)}, ${cLon.toFixed(4)})`,
          description: `Snapped ${snapped.snapDistM.toFixed(0)} m to nearest walkable sidewalk/path. Click map to move or reset to campus border.`,
          lat: snapped.lat,
          lon: snapped.lon,
          snapLat: snapped.snapLat,
          snapLon: snapped.snapLon,
          edgeIdx: snapped.edgeIdx,
          fracFromU: snapped.fracFromU,
          seeds: snapped.seeds,
          interiorSet: null,
        };
      }
    }
  }

  if (originId === 'custom' && customOrigin && customOrigin.siteKey === site.id) {
    return {
      kind: 'custom',
      id: 'custom',
      label: `Custom Pin (${customOrigin.lat.toFixed(4)}, ${customOrigin.lon.toFixed(4)})`,
      description: `Snapped ${customOrigin.snapDistM.toFixed(0)} m to nearest walkable sidewalk/path. Click anywhere else on map to move.`,
      lat: customOrigin.lat,
      lon: customOrigin.lon,
      snapLat: customOrigin.snapLat,
      snapLon: customOrigin.snapLon,
      edgeIdx: customOrigin.edgeIdx,
      fracFromU: customOrigin.fracFromU,
      seeds: customOrigin.seeds,
      interiorSet: null,
    };
  }

  if (originId.startsWith('border:')) {
    const bid = originId.slice(7);
    const b =
      (bid !== '__first__' ? site.bordersById[bid] : undefined) ??
      site.bordersById[site.border_origins[0]?.id];
    if (b) {
      return {
        kind: 'border',
        id: `border:${b.id}`,
        border: b,
        label: b.label,
        description: b.description,
        seeds: b.seeds,
        interiorSet: b.interiorSet,
      };
    }
  }

  if (originId.startsWith('point:')) {
    const pid = originId.slice(6);
    const p =
      (pid !== '__first__' ? site.presetsById[pid] : undefined) ??
      site.point_presets[0];
    if (p) {
      return {
        kind: 'point',
        id: `point:${p.id}`,
        label: p.label,
        description: p.description,
        lat: p.lat,
        lon: p.lon,
        snapLat: p.snap.snap_lat,
        snapLon: p.snap.snap_lon,
        edgeIdx: p.snap.edge_idx,
        fracFromU: p.snap.frac_from_u,
        seeds: p.snap.seeds,
        interiorSet: null,
      };
    }
  }

  // Fallback: prefer primary border origin if available, else first point preset
  if (site.border_origins.length > 0) {
    const b = site.bordersById[site.border_origins[0].id];
    return {
      kind: 'border',
      id: `border:${b.id}`,
      border: b,
      label: b.label,
      description: b.description,
      seeds: b.seeds,
      interiorSet: b.interiorSet,
    };
  }

  const p = site.point_presets[0];
  return {
    kind: 'point',
    id: `point:${p.id}`,
    label: p.label,
    description: p.description,
    lat: p.lat,
    lon: p.lon,
    snapLat: p.snap.snap_lat,
    snapLon: p.snap.snap_lon,
    edgeIdx: p.snap.edge_idx,
    fracFromU: p.snap.frac_from_u,
    seeds: p.snap.seeds,
    interiorSet: null,
  };
}

export interface EvaluatePoisOptions {
  walkMins: number;
  catMode?: CategoryMode;
  lens?: string;
  lensCodes?: ReadonlySet<number>;
  ownershipMode: OwnershipMode;
  srcFilter: SourceFilter;
  computeCrowFlies: boolean;
  walkMps?: number;
}

/**
 * Walking seconds from the origin to one POI, given a completed Dijkstra run:
 * along its snapped edge from the nearer end, then the snap distance on foot.
 * Infinity when the POI's edge is missing or unreached.
 */
export function poiWalkSeconds(
  site: IndexedSite,
  origin: ResolvedOrigin,
  dj: DijkstraResult,
  p: PoiRecord,
  walkMps: number,
): number {
  const snapS = p.sd / walkMps;
  if (origin.interiorSet && origin.interiorSet.has(p.e)) return snapS;
  const e = site.edges[p.e];
  if (!e) return Infinity;
  const viaNodes = Math.min(dj.bestT[e[0]] + p.f * e[3], dj.bestT[e[1]] + (1 - p.f) * e[3]) + snapS;
  if (origin.kind !== 'border' && origin.edgeIdx === p.e) {
    return Math.min(Math.abs(origin.fracFromU - p.f) * e[3] + snapS, viaNodes);
  }
  return viaNodes;
}

/**
 * Evaluates every unrestricted POI in O(1) against a completed Dijkstra run.
 */
export function evaluatePois(
  site: IndexedSite,
  origin: ResolvedOrigin,
  dj: DijkstraResult,
  opts: EvaluatePoisOptions,
  elapsedMs: number = 0,
): { evalPois: EvaluatedPoi[]; kpi: RoutingKpiStats } {
  const walkMps = opts.walkMps ?? DEFAULT_WALK_MPS;
  const limitM = opts.walkMins * walkMps * 60;
  const evalPois: EvaluatedPoi[] = [];
  const activeLensCodes =
    opts.lensCodes ?? (opts.lens ? safeParseLensCodes(opts.lens) : null);

  let reachableCount = 0;
  let strictCount = 0;
  let sweetCount = 0;
  let coffeeCount = 0;
  let bobaCount = 0;
  let bakerySweetCount = 0;
  let indieCount = 0;
  let osmBaselineCount = 0;
  let barrierTrapCount = 0;

  for (let i = 0; i < site.pois.length; i++) {
    const p = site.pois[i];
    if (p.rest) continue;
    if (activeLensCodes) {
      if (!poiMatchesLens(p, activeLensCodes)) continue;
    } else {
      const catMode = opts.catMode ?? 'broad';
      if (catMode === 'strict' && p.cat !== 'strict') continue;
      if (catMode === 'sweet' && p.cat !== 'broad') continue;
    }
    if (opts.ownershipMode === 'indie' && p.ch === 1) continue;
    if (opts.ownershipMode === 'chain' && p.ch !== 1) continue;
    if (opts.srcFilter !== 'all' && !p.src.includes(opts.srcFilter)) continue;

    const walkS = poiWalkSeconds(site, origin, dj, p, walkMps);
    const walkMin = walkS / 60;
    const walkDistM = walkS * walkMps;
    const reachable = walkMin <= opts.walkMins;

    let crowM = Infinity;
    if (opts.computeCrowFlies) {
      crowM =
        origin.kind === 'border'
          ? distToRingsM(p.lat, p.lon, origin.border.rings)
          : haversineM(origin.lat, origin.lon, p.lat, p.lon);
    }
    const crowTrap =
      opts.computeCrowFlies && crowM <= limitM && walkMin > opts.walkMins;

    if (reachable) {
      reachableCount++;
      const tCode = typeof p.t === 'number' ? p.t : inferV2PoiTypeCode(p);
      if (p.cat === 'strict' || (tCode >= 101 && tCode <= 139)) {
        strictCount++;
      } else {
        sweetCount++;
      }
      if (tCode >= 140 && tCode <= 149) coffeeCount++;
      else if (tCode >= 150 && tCode <= 159) bobaCount++;
      else if (tCode >= 160 && tCode <= 169) bakerySweetCount++;
      if (p.ch !== 1) indieCount++;
      if (p.src.includes('osm')) osmBaselineCount++;
    } else if (crowTrap) {
      barrierTrapCount++;
    }

    evalPois.push({
      poi: p,
      walkMin,
      walkDistM,
      crowM,
      reachable,
      crowTrap,
    });
  }

  const indiePct =
    reachableCount > 0
      ? Math.round((indieCount / reachableCount) * 1000) / 10
      : 0;

  return {
    evalPois,
    kpi: {
      reachableCount,
      strictCount,
      sweetCount,
      coffeeCount,
      bobaCount,
      bakerySweetCount,
      indieCount,
      indiePct,
      osmBaselineCount,
      barrierTrapCount,
      elapsedMs,
    },
  };
}

/**
 * Computes exact 26-element cumulative reachability curve (0..25 minutes) for any dotted `lens`
 * against a completed Dijkstra run.
 */
export function computePoiReachabilityCurve25(
  site: IndexedSite,
  origin: ResolvedOrigin,
  dj: DijkstraResult,
  lens: string,
  walkMps: number = DEFAULT_WALK_MPS,
): number[] {
  const codes = safeParseLensCodes(lens);
  const buckets = new Int32Array(26);

  for (let i = 0; i < site.pois.length; i++) {
    const p = site.pois[i];
    if (p.rest) continue;
    if (!poiMatchesLens(p, codes)) continue;

    let walkS: number;
    if (origin.interiorSet && origin.interiorSet.has(p.e)) {
      walkS = p.sd / walkMps;
    } else if (origin.kind !== 'border' && origin.edgeIdx === p.e) {
      const e = site.edges[p.e];
      const directS = Math.abs(origin.fracFromU - p.f) * e[3] + p.sd / walkMps;
      const viaNodes =
        Math.min(
          dj.bestT[e[0]] + p.f * e[3],
          dj.bestT[e[1]] + (1 - p.f) * e[3],
        ) +
        p.sd / walkMps;
      walkS = Math.min(directS, viaNodes);
    } else {
      const e = site.edges[p.e];
      walkS =
        Math.min(
          dj.bestT[e[0]] + p.f * e[3],
          dj.bestT[e[1]] + (1 - p.f) * e[3],
        ) +
        p.sd / walkMps;
    }

    const minBucket = Math.max(0, Math.ceil(walkS / 60 - 1e-9));
    if (minBucket <= 25) {
      buckets[minBucket]++;
    }
  }

  const curve = new Array<number>(26);
  let acc = 0;
  for (let m = 0; m <= 25; m++) {
    acc += buckets[m];
    curve[m] = acc;
  }
  return curve;
}
