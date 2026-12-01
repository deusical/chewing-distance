import type { ArrivalMetricsState, ArrivalSite, ArrivalBin } from '../utils/metricEngine';
import { getTypeByCode } from '../utils/taxonomy';
import { resolveDataBaseUrl, assertJsonResponse } from './siteLoader';

const object = (v: unknown): v is Record<string, unknown> => !!v && typeof v === 'object' && !Array.isArray(v);
const hashMap = (v: unknown): v is Record<string, string> => object(v) && Object.values(v).every(x => typeof x === 'string' && x.length > 0);
function bins(raw: unknown): ArrivalBin[] | null {
  if (!Array.isArray(raw)) return null;
  let prev = -1;
  for (const cell of raw) {
    if (!Array.isArray(cell) || cell.length !== 2 || !Number.isInteger(cell[0]) || cell[0] <= prev ||
        cell[0] > 50 || !Number.isSafeInteger(cell[1]) || cell[1] <= 0) return null;
    prev = cell[0];
  }
  return raw as ArrivalBin[];
}

/** Reject a malformed site as a whole: missing type in a valid row means zero. */
export function parseArrivalMetrics(raw: unknown): ArrivalMetricsState | null {
  if (!object(raw) || raw.schema_version !== '1.0' || raw.counting !== 'primary_type' ||
      raw.bin_seconds !== 30 || raw.max_seconds !== 1500 || !object(raw.sites)) return null;
  const bySite: Record<string, ArrivalSite> = Object.create(null);
  for (const [id, row] of Object.entries(raw.sites)) {
    if (!/^[a-z0-9_-]+$/.test(id) || !object(row) || typeof row.graph_hash !== 'string' ||
        !row.graph_hash || !hashMap(row.poi_hashes) || !object(row.types)) continue;
    const types: ArrivalSite['types'] = Object.create(null);
    let invalid = false;
    for (const [key, pair] of Object.entries(row.types)) {
      const code = getTypeByCode(Number(key));
      if (!code || key !== String(code.code) || !row.poi_hashes[code.domain] ||
          !Array.isArray(pair) || pair.length !== 2) { invalid = true; break; }
      const a = bins(pair[0]), b = bins(pair[1]);
      if (!a || !b || (!a.length && !b.length)) { invalid = true; break; }
      types[key] = [a, b];
    }
    if (!invalid) bySite[id] = { graph_hash: row.graph_hash, poi_hashes: row.poi_hashes, types };
  }
  return Object.keys(bySite).length ? { status: 'ready', bySite } : null;
}

const unavailable = (reason: 'not_published' | 'failed' = 'failed'): ArrivalMetricsState =>
  ({ status: 'unavailable', reason, bySite: {} });
export async function fetchArrivalMetrics(base = resolveDataBaseUrl(import.meta.env.VITE_DATA_BASE_URL)): Promise<ArrivalMetricsState> {
  try {
    const response = await fetch(`${base}/metrics_arrivals.json`);
    if (response.status === 404) return unavailable('not_published');
    if (!response.ok) return unavailable();
    assertJsonResponse(response, 'Arrival metrics');
    return parseArrivalMetrics(await response.json()) ?? unavailable();
  } catch {
    return unavailable();
  }
}
