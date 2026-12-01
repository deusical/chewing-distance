/** A missing or non-finite value is unavailable; zero is a valid measurement. */
function finiteValues(values: (number | null)[]): number[] {
  return values.filter((v): v is number => v !== null && Number.isFinite(v)).sort((a, b) => a - b);
}

export function summarizeMapCluster(values: (number | null)[]) {
  const known = finiteValues(values);
  const middle = Math.floor(known.length / 2);
  const median = known.length === 0 ? null : known.length % 2 === 1
    ? known[middle] : known[middle - 1] / 2 + known[middle] / 2;
  return { median, known: known.length, total: values.length };
}

export function getMapScaleBounds(values: (number | null)[]) {
  const known = finiteValues(values);
  if (known.length === 0) return { min: 0, max: 0, upper: 0, known: 0 };
  const min = known[0];
  const max = known[known.length - 1];
  const p95 = known[Math.ceil(known.length * 0.95) - 1];
  // When most sites are zero (or otherwise equal), retain a meaningful scale
  // for the remaining sites rather than divide by a zero-width interval.
  return { min, max, upper: p95 === min ? max : p95, known: known.length };
}

export function normalizeMapValue(value: number, bounds: ReturnType<typeof getMapScaleBounds>): number {
  if (bounds.upper === bounds.min) return 0.5;
  return Math.max(0, Math.min(1, (value - bounds.min) / (bounds.upper - bounds.min)));
}

/** Choose the higher-contrast text color for a sequential ramp swatch. */
export function mapSwatchTextColor(hex: string): '#000000' | '#ffffff' {
  const channels = [1, 3, 5].map((offset) => {
    const c = parseInt(hex.slice(offset, offset + 2), 16) / 255;
    return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  });
  const luminance = 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2];
  return luminance > Math.sqrt(1.05 * 0.05) - 0.05 ? '#000000' : '#ffffff';
}
