import { describe, expect, it } from 'vitest';
import type { NormalizedGroupMetrics, SiteSummary } from '../../types/data';
import { evaluateMetric, measurementId, measurementQuery, parseMeasurement, type MetricQuery } from '../metricEngine';
import { parseLensCodes } from '../taxonomy';
import { fetchArrivalMetrics, parseArrivalMetrics } from '../../services/arrivalMetricsLoader';
import { needsArrivalMetrics, getExactLensCountForSite } from '../metrics';
import { vi } from 'vitest';
import { buildUrlSearch, parseUrlState } from '../urlState';

const foodCode = [...parseLensCodes('food')][0];
const groceryCode = [...parseLensCodes('grocery')][0];
const site = { id: 'test', graph_hash: 'g', poi_hashes: {food:'f', grocery:'r'}, valid_until_min: 25,
  domain_curves_border: {food: Array.from({length:26}, (_,m)=>m ? 4 : 0)},
  domain_curves_point: {food: Array.from({length:26}, (_,m)=>m ? 2 : 0)}
} as unknown as SiteSummary;
const raw = {
  schema_version:'1.0', counting:'primary_type', bin_seconds:30, max_seconds:1500,
  sites: {test:{graph_hash:'g', poi_hashes:{food:'f',grocery:'r'}, types:{
    [foodCode]: [[[1,2],[2,2],[10,1]],[[2,1],[4,1]]],
    [groceryCode]: [[[2,1]],[[4,1]]],
  }}}
};
const groups = {bySite:{}, arrivalMetrics:parseArrivalMetrics(raw)!} as unknown as NormalizedGroupMetrics;
const q: MetricQuery = {lens:'food', origin:'boundary', measure:'count', minutes:1};
const run = (patch: Partial<MetricQuery>, s = site, g: NormalizedGroupMetrics | null = groups) =>
  evaluateMetric(s, {...q, ...patch}, g, () => null);

describe('generalized measurement engine', () => {
  it('counts exact half-minute bins, deduplicates unions and respects origin', () => {
    expect(run({minutes:0.5}).value).toBe(2);
    expect(run({lens:'food,food.meals,grocery'}).value).toBe(5);
    expect(run({origin:'point'}).value).toBe(1);
    expect(run({minutes:0.25}).status).toBe('unavailable');
  });
  it('keeps covered zero, missing domain, and invalid lens distinct', () => {
    expect(run({minutes:0})).toEqual({status:'known',value:0,unit:'places'});
    expect(run({lens:'transit'}).status).toBe('unavailable');
    expect(run({lens:'not-a-lens'}).status).toBe('unavailable');
  });
  it('rejects stale arrival indexes and uses exact legacy whole minutes', () => {
    expect(run({minutes:0.5}, {...site, graph_hash:'changed'}).status).toBe('unavailable');
    expect(run({minutes:1}, {...site, graph_hash:'changed'}).value).toBe(4);
    expect(run({measure:'nearest'}, site, null)).toMatchObject({value:1,resolutionMinutes:1});
  });
  it('computes nearest, Nth place and censored time without interpolation', () => {
    expect(run({measure:'nearest'})).toMatchObject({value:0.5,resolutionMinutes:0.5});
    expect(run({measure:'time_to_count', count:4})).toMatchObject({value:1,status:'known'});
    expect(run({measure:'time_to_count',count:6,minutes:25},{...site,valid_until_min:3}))
      .toMatchObject({status:'not_reached',value:null,horizonMinutes:3});
    expect(run({minutes:4},{...site,valid_until_min:3}).status).toBe('unavailable');
  });
  it('computes gain and ratio, with undefined zero denominator', () => {
    expect(run({measure:'gain',minutes:5,fromMinutes:1}).value).toBe(1);
    expect(run({measure:'ratio'}).value).toBe(4);
    expect(run({measure:'ratio',minutes:0.5}).status).toBe('unavailable');
  });
  it('rejects malformed entire site rows', () => {
    expect(parseArrivalMetrics({...raw, sites:{test:{...raw.sites.test, types:{[foodCode]: [[[1,2],[1,3]],[]]}}}})).toBeNull();
  });
  it('requests optional arrival data only where it can improve an active measurement', () => {
    expect(needsArrivalMetrics(site, q)).toBe(false);
    expect(needsArrivalMetrics(site, {...q, measure:'nearest'})).toBe(true);
    expect(needsArrivalMetrics(site, {...q, lens:'food.meals.ramen_noodles', minutes:7})).toBe(true);
    expect(needsArrivalMetrics(site, {...q, minutes:0.5})).toBe(true);
    expect(needsArrivalMetrics(site, {...q, lens:'transit'})).toBe(false);
    expect(needsArrivalMetrics({...site,valid_until_min:5}, {...q,minutes:10})).toBe(false);
    expect(needsArrivalMetrics(site, {...q,measure:'ratio',minutes:0})).toBe(false);
    expect(getExactLensCountForSite({...site, border_10m_broad:0, poi_hashes:{grocery:'r'}}, 'food')).toBeNull();
  });
  it('distinguishes an unpublished arrival index from a failed request', async () => {
    const fetchMock = vi.fn().mockResolvedValueOnce(new Response('', {status:404}))
      .mockResolvedValueOnce(new Response('', {status:503}))
      .mockResolvedValueOnce(new Response(JSON.stringify(raw), {headers:{'Content-Type':'application/json'}}));
    vi.stubGlobal('fetch', fetchMock);
    try {
      expect(await fetchArrivalMetrics('/test')).toMatchObject({status:'unavailable',reason:'not_published'});
      expect(await fetchArrivalMetrics('/test')).toMatchObject({status:'unavailable',reason:'failed'});
      expect(await fetchArrivalMetrics('/test')).toMatchObject({status:'ready'});
    } finally { vi.unstubAllGlobals(); }
  });
  it('keeps legacy measurement IDs and round-trips analytical URL state', () => {
    expect(measurementId({...q,minutes:10})).toBe('border_10m');
    expect(parseMeasurement('gain:point:5:5')).toBeNull();
    const m = measurementId({...q,measure:'time_to_count',minutes:25,count:12});
    expect(measurementQuery('food',parseMeasurement(m)!)).toMatchObject({measure:'time_to_count',count:12});
    const state = parseUrlState('?view=rankings');
    if (m === 'lunch_bell') throw new Error('unexpected lunch bell');
    const next = {...state,rankingsHorizon:m, rankingsRequirements:[{id:'r1',lens:'food',origin:'boundary' as const,minutes:5,minCount:2}],
      rankingsCustomColumns:[{id:'c1',query:q}],rankingsRequirementFilter:'pass' as const};
    const decoded = parseUrlState(buildUrlSearch(next));
    expect(decoded.rankingsHorizon).toBe(m);
    expect(decoded.rankingsRequirements).toEqual(next.rankingsRequirements);
    expect(decoded.rankingsCustomColumns).toEqual(next.rankingsCustomColumns);
    expect(decoded.rankingsRequirementFilter).toBe('pass');
  });
});
