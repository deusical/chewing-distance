import { describe, expect, it } from 'vitest';
import { bestCompareValue, coveredCompareCurve, coversCompareMinute, hasPublishedCompareDomains, isCompareCurve, publishedZeroCompareCurve } from '../compareMeasurements';
import type { SiteSummary } from '../../types/data';

describe('Compare measurement integrity', () => {
  const curve = Array.from({ length: 26 }, (_, i) => i);

  it('retains genuine zero but does not fabricate a curve for missing data', () => {
    const zeros = Array(26).fill(0);
    expect(isCompareCurve(zeros)).toBe(true);
    expect(coveredCompareCurve(zeros, 25)[10]).toBe(0);
    expect(coveredCompareCurve(null, 25)[10]).toBeUndefined();
    expect(isCompareCurve([])).toBe(false);
    expect(isCompareCurve([...curve.slice(0, 25), -1])).toBe(false);
    expect(isCompareCurve([...curve.slice(0, 25), 1])).toBe(false);
    expect(isCompareCurve(Array(26))).toBe(false);
  });

  it('includes the coverage endpoint but never extends beyond it', () => {
    expect(coveredCompareCurve(curve, 23)).toEqual(curve.slice(0, 24));
    expect(coveredCompareCurve(curve, 23.5)[24]).toBeUndefined();
    expect(coversCompareMinute(23, 23)).toBe(true);
    expect(coversCompareMinute(23, 25)).toBe(false);
    expect(coversCompareMinute(undefined, 25)).toBe(true);
    expect(coveredCompareCurve(curve, 0)).toEqual([0]);
  });

  it('does not declare a winner while any compared measurement is unavailable', () => {
    expect(bestCompareValue([0, 12])).toBe(12);
    expect(bestCompareValue([0, 0])).toBe(0);
    expect(bestCompareValue([12, undefined])).toBeUndefined();
    expect(bestCompareValue([12])).toBeUndefined();
  });

  it('uses explicit omitted-domain zeros for all its subtypes, while preserving unknowns and advertised shards', () => {
    const summary = {
      graph_hash: 'graph',
      poi_hashes: { food: 'food-shard', health: 'health-shard' },
      domain_10m: { grocery: [0, 0], health: [0, 0] },
    } as unknown as SiteSummary;
    for (const token of ['grocery', 'grocery.supermarket', 'grocery.supermarket.supermarket']) {
      expect(hasPublishedCompareDomains(summary, token)).toBe(true);
      expect(publishedZeroCompareCurve(summary, token)).toEqual(Array(26).fill(0));
    }
    expect(hasPublishedCompareDomains(summary, 'food,grocery')).toBe(true);
    expect(publishedZeroCompareCurve(summary, 'food,grocery')).toBeNull();
    expect(hasPublishedCompareDomains(summary, 'transit')).toBe(false);
    expect(publishedZeroCompareCurve(summary, 'transit')).toBeNull();
    expect(publishedZeroCompareCurve(summary, 'health')).toBeNull();
    expect(coveredCompareCurve(publishedZeroCompareCurve(summary, 'grocery'), 20)[25]).toBeUndefined();
  });
});
