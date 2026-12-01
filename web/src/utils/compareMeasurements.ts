import { getRequiredDomainsForLens } from './taxonomy';
import { getDomainCoverage, hasPublishedDomains } from './domainCoverage';
import type { SiteSummary } from '../types/data';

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
export function hasPublishedCompareDomains(summary: SiteSummary, lens: string): boolean {
  return hasPublishedDomains(summary, lens);
}

/** All types and groups of an explicitly empty domain have zero destinations.
 * Never infer this from a failed shard request or an unknown domain. */
export function publishedZeroCompareCurve(summary: SiteSummary, token: string): number[] | null {
  const domains = getRequiredDomainsForLens(token);
  return domains.length > 0 && domains.every(domain => getDomainCoverage(summary, domain) === 'zero')
    ? Array<number>(26).fill(0) : null;
}
