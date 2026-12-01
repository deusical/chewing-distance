import { getRequiredDomainsForLens } from './taxonomy';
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
  return !summary.graph_hash || !summary.poi_hashes ||
    getRequiredDomainsForLens(lens).every((domain) => !!summary.poi_hashes?.[domain]);
}
