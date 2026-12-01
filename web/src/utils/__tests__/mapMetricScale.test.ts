import { describe, expect, it } from 'vitest';
import { getMapScaleBounds, mapSwatchTextColor, normalizeMapValue, summarizeMapCluster } from '../mapMetricScale';

describe('map metric scale', () => {
  it('uses the median of known finite values while retaining the full site count', () => {
    expect(summarizeMapCluster([null, 0, 7, 500, Infinity, NaN])).toEqual({ median: 7, known: 3, total: 6 });
    expect(summarizeMapCluster([5, 0, null])).toEqual({ median: 2.5, known: 2, total: 3 });
    expect(summarizeMapCluster([null, Infinity])).toEqual({ median: null, known: 0, total: 2 });
    expect(summarizeMapCluster([0, null])).toEqual({ median: 0, known: 1, total: 2 });
  });

  it('keeps equal known values distinct from missing data and preserves rare nonzero values', () => {
    const equal = getMapScaleBounds([null, 0, 0]);
    expect(equal).toEqual({ min: 0, max: 0, upper: 0, known: 2 });
    expect(normalizeMapValue(0, equal)).toBe(0.5);
    const rare = getMapScaleBounds([...Array<number>(99).fill(0), 12]);
    expect(rare.upper).toBe(12);
    expect(normalizeMapValue(0, rare)).toBe(0);
    expect(normalizeMapValue(12, rare)).toBe(1);
    expect(getMapScaleBounds([null, NaN]).known).toBe(0);
  });

  it('clips outliers at the same threshold for sites and cluster medians', () => {
    const bounds = getMapScaleBounds([...Array.from({ length: 20 }, (_, i) => i), 1000]);
    expect(bounds.upper).toBe(19);
    expect(normalizeMapValue(1000, bounds)).toBe(1);
    expect(normalizeMapValue(9.5, bounds)).toBe(0.5);
  });

  it('uses legible text over both light and dark map colors', () => {
    expect(mapSwatchTextColor('#9ec5f4')).toBe('#000000');
    expect(mapSwatchTextColor('#184f95')).toBe('#ffffff');
  });
});
