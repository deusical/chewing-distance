import { slicePolyline } from '../engine/router';
import type {
  DijkstraResult,
  IndexedSite,
  LatLon,
  ResolvedOrigin,
} from '../types/data';

export interface ReachabilityNetworkSegments {
  unreachable: LatLon[][];
  outer: LatLon[][];
  core: LatLon[][];
}

/**
 * Splits the compressed walk graph into batched unreachable / outer / core
 * polylines for a walking budget. Shared by Explorer and spatial Compare so
 * both views use the same reachability rendering semantics.
 */
export function buildReachabilityNetworkSegments(
  site: IndexedSite,
  origin: ResolvedOrigin,
  dj: DijkstraResult,
  walkMins: number,
): ReachabilityNetworkSegments {
  const limitS = walkMins * 60;
  const halfS = limitS * 0.5;
  const unreachable: LatLon[][] = [];
  const outer: LatLon[][] = [];
  const core: LatLon[][] = [];

  for (let eidx = 0; eidx < site.edges.length; eidx++) {
    const e = site.edges[eidx];
    const u = e[0];
    const v = e[1];
    const totT = e[3];
    const poly = site.edgePolys[eidx];

    if (origin.interiorSet && origin.interiorSet.has(eidx)) {
      core.push(poly);
      continue;
    }

    const tu = dj.bestT[u];
    const tv = dj.bestT[v];
    if (tu > limitS && tv > limitS) {
      unreachable.push(poly);
      continue;
    }

    const maxEnd = Math.max(tu, tv);
    if (maxEnd <= halfS) {
      core.push(poly);
    } else if (maxEnd <= limitS) {
      outer.push(poly);
    } else {
      unreachable.push(poly);
      const cums = site.edgeCumD[eidx];
      const remU =
        totT > 0 ? Math.max(0, Math.min(1, (limitS - tu) / totT)) : 0;
      const remV =
        totT > 0 ? Math.max(0, Math.min(1, (limitS - tv) / totT)) : 0;
      if (remU > 0.005) {
        const stub = slicePolyline(poly, cums, remU, true);
        if (stub.length >= 2) {
          (tu <= halfS * 0.6 ? core : outer).push(stub);
        }
      }
      if (remV > 0.005 && remU + remV < 1.0) {
        const stub = slicePolyline(poly, cums, remV, false);
        if (stub.length >= 2) {
          (tv <= halfS * 0.6 ? core : outer).push(stub);
        }
      }
    }
  }

  return { unreachable, outer, core };
}
