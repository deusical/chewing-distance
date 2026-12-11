import type { SiteSummary } from '../types/data';
import { getLensDescriptor, normalizeLens, parseLensTokens } from './taxonomy';
import type { MetricQuery, MetricResult } from './metricEngine';
export type { MetricQuery, MetricResult } from './metricEngine';

export type MetricEvaluator = (site: SiteSummary, query: MetricQuery) => MetricResult;

export interface Requirement {
  id: string;
  lens: string;
  origin: MetricQuery['origin'];
  minutes: number;
  minCount: number;
}
export interface CustomMetricColumn {
  id: string;
  query: MetricQuery;
}
export type RequirementStatus = 'pass' | 'fail' | 'unavailable';
export interface RequirementCheck {
  requirement: Requirement;
  result: MetricResult;
  status: RequirementStatus;
}
export interface RequirementEvaluation {
  status: RequirementStatus;
  checks: RequirementCheck[];
}
export interface RequirementSummary {
  pass: number;
  fail: number;
  unavailable: number;
}

export const MAX_REQUIREMENTS = 6;
export const MAX_CUSTOM_COLUMNS = 6;
export const MAX_METRIC_MINUTES = 25;
export const MAX_TARGET_COUNT = 1000000;
/** Fields cap typed targets well above any site's place count; links keep the wider limit. */
export const MAX_TARGET_INPUT = 10000;

export function requirementQuery(requirement: Requirement): MetricQuery {
  return {
    lens: requirement.lens,
    origin: requirement.origin,
    measure: 'count',
    minutes: requirement.minutes,
  };
}

export function evaluateRequirements(
  site: SiteSummary,
  requirements: readonly Requirement[],
  evaluate: MetricEvaluator,
): RequirementEvaluation {
  const checks = requirements.map((requirement): RequirementCheck => {
    const result = evaluate(site, requirementQuery(requirement));
    const status = result.status !== 'known' || result.value === null || !Number.isFinite(result.value)
      ? 'unavailable'
      : result.value >= requirement.minCount ? 'pass' : 'fail';
    return { requirement, result, status };
  });
  // Logical AND: a confirmed failure is decisive even if another rule is unknown.
  return {
    status: checks.some((check) => check.status === 'fail') ? 'fail'
      : checks.some((check) => check.status === 'unavailable') ? 'unavailable' : 'pass',
    checks,
  };
}

export function getRequirementSummary(
  sites: readonly SiteSummary[],
  requirements: readonly Requirement[],
  evaluate: MetricEvaluator,
): RequirementSummary {
  const summary = { pass: 0, fail: 0, unavailable: 0 };
  for (const site of sites) summary[evaluateRequirements(site, requirements, evaluate).status]++;
  return summary;
}

export function originLabel(origin: MetricQuery['origin']): string {
  return origin === 'boundary' ? 'Boundary' : 'Main point';
}

export function customMetricColumnLabel(query: MetricQuery): string {
  const lens = getLensDescriptor(query.lens).fullLabel;
  const origin = originLabel(query.origin);
  switch (query.measure) {
    case 'count': return `${lens} · ${query.minutes} min · ${origin}`;
    case 'nearest': return `Nearest ${lens} · ${origin} · ≤${query.minutes} min`;
    case 'time_to_count': return `Time to ${query.count ?? 1} ${lens} · ${origin} · ≤${query.minutes} min`;
    case 'gain': return `${lens} gain · ${query.fromMinutes ?? 0}–${query.minutes} min · ${origin}`;
    case 'ratio': return `${lens} boundary/main point ratio · ${query.minutes} min`;
  }
}

export function formatAnalyticalValue(result: MetricResult): string {
  if (result.status === 'not_reached') return result.horizonMinutes === undefined ? 'Not reached' : `>${result.horizonMinutes} min`;
  if (result.status !== 'known' || result.value === null || !Number.isFinite(result.value)) return '—';
  if (result.unit === 'ratio') return `${result.value.toLocaleString(undefined, { maximumFractionDigits: 2 })}×`;
  if (result.unit === 'minutes') return `${result.value.toLocaleString(undefined, { maximumFractionDigits: 2 })} min`;
  return result.value.toLocaleString();
}

function record(input: unknown): Record<string, unknown> | null {
  return input !== null && typeof input === 'object' && !Array.isArray(input)
    ? input as Record<string, unknown> : null;
}
function validId(input: unknown): input is string {
  return typeof input === 'string' && /^[a-zA-Z0-9_-]{1,64}$/.test(input);
}
function validLens(input: unknown): input is string {
  return typeof input === 'string' && input.length <= 2048 && input.length > 0
    && input.split(/[,|]/).every((token) => parseLensTokens(token).length > 0);
}
function validOrigin(input: unknown): input is MetricQuery['origin'] {
  return input === 'boundary' || input === 'point';
}
function validMinutes(input: unknown): input is number {
  return typeof input === 'number' && Number.isInteger(input * 2) && input >= 0 && input <= MAX_METRIC_MINUTES;
}
function validCount(input: unknown, minimum: number): input is number {
  return typeof input === 'number' && Number.isInteger(input) && input >= minimum && input <= MAX_TARGET_COUNT;
}

export function sanitizeMetricQuery(input: unknown): MetricQuery | null {
  const q = record(input);
  if (!q || !validLens(q.lens) || !validOrigin(q.origin) || !validMinutes(q.minutes)) return null;
  const base = { lens: normalizeLens(q.lens), origin: q.origin, minutes: q.minutes };
  switch (q.measure) {
    case 'count':
    case 'nearest':
    case 'ratio':
      return { ...base, measure: q.measure, ...(q.measure === 'ratio' ? { origin: 'boundary' as const } : {}) };
    case 'time_to_count':
      return validCount(q.count, 1) ? { ...base, measure: q.measure, count: q.count } : null;
    case 'gain':
      return validMinutes(q.fromMinutes) && q.fromMinutes < q.minutes
        ? { ...base, measure: q.measure, fromMinutes: q.fromMinutes } : null;
    default:
      return null;
  }
}

export function sanitizeRequirements(input: unknown): Requirement[] {
  if (!Array.isArray(input)) return [];
  const result: Requirement[] = [];
  const seen = new Set<string>();
  for (const item of input) {
    const r = record(item);
    if (!r || !validId(r.id) || seen.has(r.id) || !validLens(r.lens) ||
        !validOrigin(r.origin) || !validMinutes(r.minutes) || !validCount(r.minCount, 1)) continue;
    seen.add(r.id);
    result.push({ id: r.id, lens: normalizeLens(r.lens), origin: r.origin, minutes: r.minutes, minCount: r.minCount });
    if (result.length >= MAX_REQUIREMENTS) break;
  }
  return result;
}

export function sanitizeCustomColumns(input: unknown): CustomMetricColumn[] {
  if (!Array.isArray(input)) return [];
  const result: CustomMetricColumn[] = [];
  const seen = new Set<string>();
  for (const item of input) {
    const c = record(item);
    if (!c || !validId(c.id) || seen.has(c.id)) continue;
    const query = sanitizeMetricQuery(c.query);
    if (!query) continue;
    seen.add(c.id);
    result.push({ id: c.id, query });
    if (result.length >= MAX_CUSTOM_COLUMNS) break;
  }
  return result;
}

export type CsvCell = string | number | boolean | null | undefined;

/** RFC 4180 quoting plus formula-injection protection for untrusted text cells.
 * Numeric values remain numeric, including negative numbers. */
export function escapeCsvCell(cell: CsvCell): string {
  if (cell == null || (typeof cell === 'number' && !Number.isFinite(cell))) return '';
  let text = String(cell);
  if (typeof cell === 'string' && (/^[\s\uFEFF]*[=+\-@＝＋－＠]/.test(text) || /^[\t\r\n]/.test(text))) {
    text = "'" + text;
  }
  return /[",\r\n]/.test(text) ? '"' + text.replace(/"/g, '""') + '"' : text;
}

export function serializeCsv(rows: readonly (readonly CsvCell[])[]): string {
  return rows.map((row) => row.map(escapeCsvCell).join(',')).join('\r\n') + (rows.length ? '\r\n' : '');
}

/** Preserve input row order and explicit metric status/unit. No implicit conversion of null to 0. */
export function buildAnalyticsCsv(
  sites: readonly SiteSummary[],
  columns: readonly CustomMetricColumn[],
  evaluate: MetricEvaluator,
  requirements: readonly Requirement[] = [],
): string {
  const header: CsvCell[] = ['Site ID', 'Site', 'City', 'State'];
  for (const { id, query } of columns) {
    const label = `${customMetricColumnLabel(query)} [${id}]`;
    header.push(label, `${label} status`, `${label} unit`, `${label} resolution (min)`, `${label} horizon (min)`);
  }
  if (requirements.length) {
    header.push('Requirements (AND)');
    for (const requirement of requirements) {
      const label = `${customMetricColumnLabel(requirementQuery(requirement))} ≥ ${requirement.minCount} [${requirement.id}]`;
      header.push(label, `${label} status`);
    }
  }
  return serializeCsv([header, ...sites.map((site) => {
    const row: CsvCell[] = [site.id, site.name, site.city, site.state];
    for (const { query } of columns) {
      const result = evaluate(site, query);
      row.push(result.status === 'known' ? result.value : null, result.status, result.unit, result.resolutionMinutes, result.horizonMinutes);
    }
    if (requirements.length) {
      const outcome = evaluateRequirements(site, requirements, evaluate);
      row.push(outcome.status);
      for (const check of outcome.checks) row.push(check.result.status === 'known' ? check.result.value : null, check.status);
    }
    return row;
  })]);
}

export function downloadAnalyticsCsv(csv: string, filename = 'chewing-distance-rankings.csv'): void {
  // UTF-8 BOM supports spreadsheet readers that otherwise default to legacy encodings.
  const url = URL.createObjectURL(new Blob(['\uFEFF', csv], { type: 'text/csv;charset=utf-8' }));
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = filename;
  document.body.append(anchor);
  anchor.click();
  anchor.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
