import type { SiteSummary, TaxonomyDomainId } from '../types/data';
import { getRequiredDomainsForLens } from './taxonomy';

export type DomainCoverage = 'shard' | 'zero' | 'unavailable' | 'legacy';

/** Split releases omit empty domain shards, recording [0, 0] in domain_10m.
 * An advertised shard always takes precedence over its reachability counts.
 */
export function getDomainCoverage(summary: SiteSummary, domain: TaxonomyDomainId): DomainCoverage {
  const hashes = summary.poi_hashes;
  if (!summary.graph_hash || hashes == null) return 'legacy';
  if (typeof hashes !== 'object' || Array.isArray(hashes)) return 'unavailable';
  if (Object.prototype.hasOwnProperty.call(hashes, domain)) {
    const hash = hashes[domain];
    return typeof hash === 'string' && hash.trim().length > 0 ? 'shard' : 'unavailable';
  }
  const count = summary.domain_10m?.[domain];
  return Array.isArray(count) && count.length === 2 && count[0] === 0 && count[1] === 0
    ? 'zero' : 'unavailable';
}

/** Legacy bundles retain their existing compatibility/loader-specific checks. */
export function hasPublishedDomains(summary: SiteSummary, lens: string): boolean {
  return getRequiredDomainsForLens(lens).every(domain => getDomainCoverage(summary, domain) !== 'unavailable');
}
