/** A published coverage cap is inclusive. Missing caps mean no declared limit. */
export function coversCompareMinute(validUntil: number | null | undefined, minute: number): boolean {
  return Number.isFinite(minute) && minute >= 0 &&
    (validUntil == null || (Number.isFinite(validUntil) && minute <= validUntil));
}

/** Reject incomplete or invalid curves rather than silently substituting zero. */
export function isCompareCurve(value: unknown): value is number[] {
  return Array.isArray(value) && value.length === 26 &&
    Array.from(value).every((n, i) =>
      typeof n === 'number' && Number.isSafeInteger(n) && n >= 0 &&
      (i === 0 || n >= value[i - 1]));
}

/** Only covered samples are eligible for plotting and comparisons. */
export function coveredCompareCurve(curve: number[] | null, validUntil: number | null | undefined): number[] {
  return curve?.filter((_, minute) => coversCompareMinute(validUntil, minute)) ?? [];
}

export function bestCompareValue(values: readonly (number | undefined)[]): number | undefined {
  // A winner among only the measured sites could be misleading.
  return values.length > 1 && values.every((v) => v !== undefined)
    ? Math.max(...values as number[])
    : undefined;
}
import { getRequiredDomainsForLens } from './taxonomy';
import type { IndexedSite, SiteSummary } from '../types/data';

export function hasPublishedCompareDomains(summary: SiteSummary, lens: string): boolean {
  return !summary.graph_hash || !summary.poi_hashes ||
    getRequiredDomainsForLens(lens).every((domain) => !!summary.poi_hashes?.[domain]);
}

/** Legacy monolithic releases guarantee food; do not infer coverage of other
 * domains from an empty POI set without independent published evidence. */
export function assertCompareDomainCoverage(summary: SiteSummary, site: IndexedSite, lens: string): void {
  if (!hasPublishedCompareDomains(summary, lens)) throw new Error('Destination coverage unavailable');
  if (!site.isSplitBundle && getRequiredDomainsForLens(lens).some((domain) =>
    domain !== 'food' && !site.loadedDomains?.has(domain) &&
    summary.domain_curves_border?.[domain] === undefined &&
    summary.domain_curves_point?.[domain] === undefined)) {
    throw new Error('Destination coverage unavailable in this legacy bundle');
  }
}
