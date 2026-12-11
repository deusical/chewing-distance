import { evaluatePois, poiWalkSeconds } from '../engine/router';
import type {
  DijkstraResult,
  IndexedSite,
  NormalizedGroupMetrics,
  OwnershipMode,
  ResolvedOrigin,
  SiteGroupMetricRecord,
  SiteSummary,
  SourceFilter,
  TaxonomyDomainId,
} from '../types/data';
import type { MetricOrigin } from './metricEngine';
import { evaluateAccessibilityMetric } from './metrics';
import { getTypeByCode, inferV2PoiTypeCode, TAXONOMY_DOMAINS } from './taxonomy';

/* Explorer's Insights panel: pure summaries of the current walk, the site's
   collection and the street network. Nothing here fetches or renders. */

export interface MixGroup {
  path: string;
  label: string;
  count: number;
  /** "3× typical", "rare here" or null when the share is ordinary. */
  note: string | null;
}

export interface MixDomain {
  domain: TaxonomyDomainId;
  label: string;
  total: number;
  groups: MixGroup[];
}

const median = (values: number[]): number | null => {
  if (!values.length) return null;
  const sorted = [...values].sort((a, b) => a - b);
  const mid = sorted.length >> 1;
  return sorted.length % 2 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
};

function groupCount(rec: SiteGroupMetricRecord | undefined, origin: MetricOrigin, minutes: number): number | undefined {
  if (!rec) return undefined;
  if (origin === 'boundary') return rec.curve_border_0_25?.[minutes] ?? (minutes === 10 ? rec.border_10m : minutes === 15 ? rec.border_15m : undefined);
  return rec.curve_point_0_25?.[minutes] ?? (minutes === 10 ? rec.point_10m : undefined);
}

export interface TypicalShares {
  shares: Map<string, number>;
  /** False when peers publish no counts for this walk and the 10-minute
   * boundary mix stands in. */
  sameWalk: boolean;
}

/** Median share of each group within its domain, across peers with enough
 * places, for the same walk from each peer's boundary or main point. Falls
 * back to the 10-minute boundary mix, which every site publishes. */
export function typicalGroupShares(
  peerIds: readonly string[],
  groups: NormalizedGroupMetrics | null | undefined,
  origin: MetricOrigin = 'boundary',
  minutes = 10,
): TypicalShares {
  const sameWalk = !!groups && peerIds.some(id => {
    const row = groups.bySite[id];
    return !!row && Object.values(row).some(rec => groupCount(rec, origin, minutes) !== undefined);
  });
  const shares = typicalSharesAt(peerIds, groups, sameWalk ? origin : 'boundary', sameWalk ? minutes : 10);
  return { shares, sameWalk };
}

function typicalSharesAt(
  peerIds: readonly string[],
  groups: NormalizedGroupMetrics | null | undefined,
  origin: MetricOrigin,
  minutes: number,
): Map<string, number> {
  const typical = new Map<string, number>();
  if (!groups) return typical;
  for (const domain of TAXONOMY_DOMAINS) {
    const shares = new Map<string, number[]>(domain.groups.map(g => [g.path, []]));
    for (const id of peerIds) {
      const row = groups.bySite[id];
      if (!row) continue;
      const counts = domain.groups.map(g => groupCount(row[g.path], origin, minutes));
      if (counts.some(c => typeof c !== 'number')) continue;
      const total = (counts as number[]).reduce((a, b) => a + b, 0);
      if (total < 10) continue;
      domain.groups.forEach((g, i) => shares.get(g.path)!.push((counts[i] as number) / total));
    }
    for (const [path, list] of shares) {
      const m = median(list);
      if (m !== null) typical.set(path, m);
    }
  }
  return typical;
}

function mixNote(count: number, total: number, typicalShare: number | undefined): string | null {
  if (typicalShare === undefined || total < 10) return null;
  const expected = typicalShare * total;
  if (count >= 3 && typicalShare > 0 && count / expected >= 2) {
    const ratio = count / expected;
    return `${ratio >= 3 ? Math.round(ratio) : Math.round(ratio * 10) / 10}× typical`;
  }
  if (expected >= 5 && count / expected <= 0.34) return count === 0 ? 'none here' : 'rare here';
  return null;
}

/** Live counts within the walk, grouped by domain and group, for loaded domains. */
export function buildMix(
  codeCounts: ReadonlyMap<number, number>,
  loadedDomains: ReadonlySet<string> | undefined,
  typical: ReadonlyMap<string, number>,
): MixDomain[] {
  const mix: MixDomain[] = [];
  for (const domain of TAXONOMY_DOMAINS) {
    if (!loadedDomains?.has(domain.domain)) continue;
    const counts = domain.groups.map(g => [...g.codes].reduce((sum, code) => sum + (codeCounts.get(code) ?? 0), 0));
    const total = counts.reduce((a, b) => a + b, 0);
    mix.push({
      domain: domain.domain,
      label: domain.label,
      total,
      groups: domain.groups.map((g, i) => ({
        path: g.path,
        label: g.shortLabel,
        count: counts[i],
        note: mixNote(counts[i], total, typical.get(g.path)),
      })),
    });
  }
  return mix;
}

export interface PeerStats {
  /** Every peer's value, including this site's. */
  values: number[];
  value: number;
  median: number;
  /** Share of the other peers with a lower value, 0–1. */
  aheadOf: number;
  /** Other peers with exactly this value. */
  tied: number;
}

/** Where this site falls in its collection for the same count, measured from
 * each place's published boundary or main point. */
export function peerStats(
  sites: readonly SiteSummary[],
  site: SiteSummary,
  collectionId: string,
  lens: string,
  origin: MetricOrigin,
  minutes: number,
  groups: NormalizedGroupMetrics | null | undefined,
): PeerStats | null {
  const query = { lens, measure: 'count' as const, origin, minutes };
  const own = evaluateAccessibilityMetric(site, query, groups);
  if (own.status !== 'known' || own.value === null) return null;
  const values: number[] = [];
  let lower = 0;
  let tied = -1;
  for (const peer of sites) {
    if (peer.collection !== collectionId && !peer.collections?.includes(collectionId)) continue;
    const r = evaluateAccessibilityMetric(peer, query, groups);
    if (r.status !== 'known' || r.value === null) continue;
    values.push(r.value);
    if (peer.id !== site.id && r.value < own.value) lower++;
    if (r.value === own.value) tied++;
  }
  if (values.length < 5) return null;
  return { values, value: own.value, median: median(values)!, aheadOf: lower / (values.length - 1), tied: Math.max(0, tied) };
}

/** "more than 98% of National Universities", "the most in …", "tied for the fewest in …". */
export function peerPhrase(peers: PeerStats, collectionLabel: string): string {
  if (peers.aheadOf >= 1) return `the most in ${collectionLabel}`;
  const others = peers.values.length - 1;
  if (peers.tied > 0 && Math.round(peers.aheadOf * others) + peers.tied === others) return `tied for the most in ${collectionLabel}`;
  if (peers.aheadOf > 0) return `more than ${Math.min(99, Math.round(peers.aheadOf * 100))}% of ${collectionLabel}`;
  return peers.tied > 0 ? `tied for the fewest in ${collectionLabel}` : `the fewest in ${collectionLabel}`;
}

export interface DetourStats {
  /** Places within the walking distance as the crow flies. */
  near: number;
  /** Of those, places the street network puts beyond the walk. */
  cut: number;
  radiusM: number;
}

export function detourStats(
  site: IndexedSite,
  origin: ResolvedOrigin,
  dj: DijkstraResult,
  opts: { lens: string; walkMins: number; ownershipMode: OwnershipMode; srcFilter: SourceFilter; walkMps: number },
): DetourStats {
  const { evalPois } = evaluatePois(site, origin, dj, { ...opts, computeCrowFlies: true });
  const radiusM = opts.walkMins * opts.walkMps * 60;
  let near = 0;
  let cut = 0;
  for (const item of evalPois) {
    if (item.crowM > radiusM) continue;
    near++;
    if (item.crowTrap) cut++;
  }
  return { near, cut, radiusM };
}

export const NEAREST_TARGETS: readonly { path: string; label: string }[] = [
  { path: 'grocery.supermarket', label: 'Supermarket' },
  { path: 'health.pharmacy', label: 'Pharmacy' },
  { path: 'transit.rail', label: 'Train or light rail' },
  { path: 'transit.bus', label: 'Bus stop' },
  { path: 'food.coffee', label: 'Coffee' },
  { path: 'third_places.outdoors', label: 'Park' },
];

/** Minutes to the closest place of each target group, regardless of the walk
 * limit or list filters. Null when this site does not publish the domain,
 * undefined while it is loading;
 * Infinity when nothing is reachable in the street graph. */
export function nearestMinutes(
  site: IndexedSite,
  origin: ResolvedOrigin,
  dj: DijkstraResult,
  walkMps: number,
  /** Domains this site publishes; others read as not in the data. */
  available: ReadonlySet<string>,
): Map<string, number | null | undefined> {
  const best = new Map<string, number>();
  const wanted = new Set(NEAREST_TARGETS.map(t => t.path));
  for (const p of site.pois) {
    if (p.rest) continue;
    const path = getTypeByCode(typeof p.t === 'number' ? p.t : inferV2PoiTypeCode(p))?.groupPath;
    if (!path || !wanted.has(path)) continue;
    const s = poiWalkSeconds(site, origin, dj, p, walkMps);
    if (s < (best.get(path) ?? Infinity)) best.set(path, s);
  }
  const out = new Map<string, number | null | undefined>();
  for (const t of NEAREST_TARGETS) {
    const domain = t.path.split('.')[0];
    out.set(t.path, !available.has(domain) ? null
      : site.loadedDomains?.has(domain) ? (best.get(t.path) ?? Infinity) / 60 : undefined);
  }
  return out;
}
