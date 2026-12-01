import { describe, expect, it } from 'vitest';
import type { SiteSummary } from '../../types/data';
import {
  buildAnalyticsCsv, escapeCsvCell, evaluateRequirements, formatAnalyticalValue,
  getRequirementSummary, MAX_REQUIREMENTS, sanitizeCustomColumns, sanitizeMetricQuery,
  sanitizeRequirements, serializeCsv, type MetricEvaluator, type Requirement,
} from '../analyticalWorkspace';

const site = (id: string, name = id): SiteSummary => ({ id, name, city: 'A, B', state: 'CA' } as SiteSummary);
const food: Requirement = { id: 'r1', lens: 'food', origin: 'boundary', minutes: 10, minCount: 3 };
const grocery: Requirement = { id: 'r2', lens: 'grocery', origin: 'point', minutes: 15, minCount: 1 };
const evaluate: MetricEvaluator = (s, query) => {
  const value = s.id === 'unknown' && query.lens === 'grocery' ? null
    : s.id === 'zero' || (s.id === 'failed' && query.lens === 'food') ? 0
    : query.lens === 'food' ? 3 : 1;
  return { value, status: value === null ? 'unavailable' : 'known', unit: 'places' };
};

describe('requirements', () => {
  it('passes exact threshold equality and treats no rules as pass', () => {
    expect(evaluateRequirements(site('pass'), [food, grocery], evaluate).status).toBe('pass');
    expect(evaluateRequirements(site('zero'), [], evaluate).status).toBe('pass');
  });
  it('distinguishes zero/fail, unknown, and independent rule results', () => {
    expect(evaluateRequirements(site('zero'), [food, grocery], evaluate).status).toBe('fail');
    const unknown = evaluateRequirements(site('unknown'), [food, grocery], evaluate);
    expect(unknown.status).toBe('unavailable');
    expect(unknown.checks.map((check) => check.status)).toEqual(['pass', 'unavailable']);
  });
  it('a known failure decides AND even when another rule is unavailable', () => {
    const mixed: MetricEvaluator = (_, query) => query.lens === 'food'
      ? { value: 0, status: 'known', unit: 'places' }
      : { value: null, status: 'unavailable', unit: 'places' };
    expect(evaluateRequirements(site('mixed'), [food, grocery], mixed).status).toBe('fail');
  });
  it('evaluates each rule independently and reports coverage of the input sites', () => {
    const calls: unknown[] = [];
    evaluateRequirements(site('pass'), [food, grocery], (s, query) => {
      calls.push(query); return evaluate(s, query);
    });
    expect(calls).toEqual([
      { lens: 'food', origin: 'boundary', minutes: 10, measure: 'count' },
      { lens: 'grocery', origin: 'point', minutes: 15, measure: 'count' },
    ]);
    expect(getRequirementSummary([site('pass'), site('unknown'), site('failed'), site('zero')], [food, grocery], evaluate))
      .toEqual({ pass: 1, unavailable: 1, fail: 2 });
  });
});

describe('shareable definition validation', () => {
  it('canonicalizes aliases, drops invalid definitions and duplicate IDs, caps rows', () => {
    expect(sanitizeRequirements([
      { ...food, lens: 'broad' }, { ...food, lens: 'grocery' },
      { ...grocery, lens: 'grocery,typo' }, { ...grocery, minCount: 1.5 },
      { ...grocery, minutes: 26 }, grocery,
    ])).toEqual([food, grocery]);
    expect(sanitizeRequirements(Array.from({ length: 12 }, (_, i) => ({ ...food, id: 'r' + i }))))
      .toHaveLength(MAX_REQUIREMENTS);
    expect(sanitizeRequirements({})).toEqual([]);
  });
  it('validates query parameters and strips irrelevant fields', () => {
    const q = { lens: 'food', origin: 'boundary', measure: 'count', minutes: 12.5 };
    expect(sanitizeMetricQuery({ ...q, count: 3 })).toEqual(q);
    expect(sanitizeMetricQuery({ ...q, minutes: 10.25 })).toBeNull();
    expect(sanitizeMetricQuery({ ...q, measure: 'gain', fromMinutes: 15 })).toBeNull();
    expect(sanitizeMetricQuery({ ...q, measure: 'gain', fromMinutes: 10 })).toEqual({ ...q, measure: 'gain', fromMinutes: 10 });
    expect(sanitizeMetricQuery({ ...q, measure: 'time_to_count', count: 0 })).toBeNull();
    expect(sanitizeMetricQuery({ ...q, measure: 'time_to_count', count: 2 })).toEqual({ ...q, measure: 'time_to_count', count: 2 });
    expect(sanitizeCustomColumns([{ id: 'c1', query: q }, { id: 'c1', query: q }, { id: 'bad!', query: q }]))
      .toEqual([{ id: 'c1', query: q }]);
  });
});

describe('CSV and metric display', () => {
  it('escapes CSV delimiters, quotes, newlines, and formula prefixes', () => {
    expect(escapeCsvCell('A, B')).toBe('"A, B"');
    expect(escapeCsvCell('a"b')).toBe('"a""b"');
    expect(escapeCsvCell('a\nb')).toBe('"a\nb"');
    for (const cell of ['=SUM(A1)', '+1+2', '-1+2', '@SUM(A1)', '  =1', '\ttext', '＝1', '＋1', '－1', '＠SUM(A1)']) {
      expect(escapeCsvCell(cell)).toBe("'" + cell);
    }
    expect(escapeCsvCell(-5)).toBe('-5');
    expect(escapeCsvCell(0)).toBe('0');
    expect(escapeCsvCell(null)).toBe('');
    expect(serializeCsv([['A', 'B'], [0, null]])).toBe('A,B\r\n0,\r\n');
  });
  it('keeps unavailable and not-reached distinct from known zero in both CSV and display', () => {
    const query = { lens: 'food', origin: 'boundary', measure: 'nearest', minutes: 10 } as const;
    const csv = buildAnalyticsCsv([site('zero', '=unsafe'), site('unknown'), site('nr')],
      [{ id: 'c1', query }], (s) => ({
        value: s.id === 'zero' ? 0 : null,
        status: s.id === 'zero' ? 'known' : s.id === 'unknown' ? 'unavailable' : 'not_reached',
        unit: 'minutes', resolutionMinutes: 1, horizonMinutes: s.id === 'nr' ? 10 : undefined,
      }));
    expect(csv).toContain("zero,'=unsafe,\"A, B\",CA,0,known,minutes,1,");
    expect(csv).toContain('unknown,unknown,"A, B",CA,,unavailable,minutes,1,');
    expect(csv).toContain('nr,nr,"A, B",CA,,not_reached,minutes,1,10');
    expect(formatAnalyticalValue({ value: 0, status: 'known', unit: 'places' })).toBe('0');
    expect(formatAnalyticalValue({ value: null, status: 'unavailable', unit: 'places' })).toBe('—');
    expect(formatAnalyticalValue({ value: null, status: 'not_reached', unit: 'minutes' })).toBe('Not reached');
    expect(formatAnalyticalValue({ value: null, status: 'not_reached', unit: 'minutes', horizonMinutes: 10 })).toBe('>10 min');
  });
  it('exports per-rule values and statuses without discarding non-matches', () => {
    const csv = buildAnalyticsCsv([site('zero'), site('unknown')], [], evaluate, [food, grocery]);
    expect(csv).toContain('Requirements (AND)');
    expect(csv).toContain('zero,zero,"A, B",CA,fail,0,fail,0,fail');
    expect(csv).toContain('unknown,unknown,"A, B",CA,unavailable,3,pass,,unavailable');
  });
});
