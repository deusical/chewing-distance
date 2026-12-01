import { Button, Panel, Toolbar } from './ui/Controls';
import { MeasurementPicker } from './MeasurementPicker';
import { QuerySelect } from './QueryFields';
import { WorkspaceSplitHandle, PaneExpandButton } from './WorkspaceControls';
import { RequirementsPanel, CustomColumnsPanel } from './RequirementsPanel';
import { buildAnalyticsCsv, downloadAnalyticsCsv, customMetricColumnLabel, evaluateRequirements, formatAnalyticalValue, requirementQuery, type Requirement, type CustomMetricColumn } from '../utils/analyticalWorkspace';
import { measurementQuery, formatQueryValue, formatQueryResult, lowerIsBetter, type MetricQuery, type PrimaryMeasurement } from '../utils/metricEngine';
import { AnalysisWorkspace } from './AnalysisWorkspace';
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  ArrowDown,
  ArrowUp,
  Check,
  ExternalLink,
  Globe,
  Info,
  Loader2,
  Plus,
  RotateCcw,
  ScatterChart,
  Search,
  Download,
  ListFilter,
  Columns3,
  Table2,
  X,
} from 'lucide-react';
import {
  DEFAULT_COLLECTION_ID,
  EMPTY_COLLECTIONS,
  getCollectionDef,
  getCollectionOrder,
  getCollectionProfile,
  getDistrictOptions,
  getPrimaryPillsForCollection,
  getSecondarySlicesForCollection,
  getSiteCollectionContext,
  getSiteSearchKeywords,
  matchesCollection,
  matchesSlice,
  normalizeSliceId,
  siteNounLabel,
} from '../utils/collections';
import {
  computeBubbleRatio,
  formatBubbleRatio,
  formatMetricValue,
  getMetricValue,
  getUsMapMetricOptionsForContext,
  getScatterOptionsForContext,
  getEatsPer1k,
  getExactLensCountForSite,
  getLensDataStatus,
  needsArrivalMetrics,
  measurementLabel,
  evaluateAccessibilityMetric,
  getPrimaryMeasurementResult,
  type RankingsHorizon,
  type RankingsSortColumn,
  type ScatterXMetric,
  type ScatterYMetric,
  type UsMapMetric,
} from '../utils/metrics';
import {
  getLensDescriptor,
  getTypeByPath,
  normalizeLens,
} from '../utils/taxonomy';
import { LensPicker } from './LensPicker';
import { CollectionPicker } from './CollectionPicker';
import { ScatterStudio } from './ScatterStudio';
import { UsCampusMap } from './UsCampusMap';
import type {
  CollectionId,
  CollectionsManifest,
  NormalizedGroupMetrics,
  ScaleMode,
  SiteSummary,
  ThemeMode,
} from '../types/data';

export type RequirementFilter = 'all' | 'pass' | 'fail' | 'unavailable';

export interface RankingsViewProps {
  sites: SiteSummary[];
  collections?: CollectionsManifest;
  groupMetrics?: NormalizedGroupMetrics | null;
  theme: ThemeMode;
  compareIds: string[];
  collection?: CollectionId;
  slice?: string;
  lens?: string;
  lunchBellActive?: boolean;
  horizon?: RankingsHorizon;
  requirements?: Requirement[];
  customColumns?: CustomMetricColumn[];
  requirementFilter?: RequirementFilter;
  onChangeRequirements?: (value: Requirement[]) => void;
  onChangeCustomColumns?: (value: CustomMetricColumn[]) => void;
  onChangeRequirementFilter?: (value: RequirementFilter) => void;
  onLoadArrivalMetrics?: () => void;
  stateFilter?: string;
  studioMode?: 'map' | 'scatter';
  mapMetric?: UsMapMetric;
  xMetric?: ScatterXMetric;
  yMetric?: ScatterYMetric;
  scaleMode?: ScaleMode;
  sortCol?: RankingsSortColumn;
  sortAsc?: boolean;
  selectedSiteId?: string | null;
  workspaceMode?: 'split' | 'table' | 'visual';
  searchQuery?: string;
  onChangeSelectedSite?: (id: string | null) => void;
  onChangeWorkspaceMode?: (mode: 'split' | 'table' | 'visual') => void;
  onChangeSearchQuery?: (query: string) => void;
  onChangeCollection?: (col: CollectionId) => void;
  onChangeSlice?: (slice: string) => void;
  onChangeLens?: (lens: string) => void;
  /** Re-requests `metrics_types.json` after it was unavailable. */
  onRetryTypeMetrics?: () => void;
  onChangeLunchBell?: (active: boolean) => void;
  onChangeHorizon?: (horizon: RankingsHorizon) => void;
  onChangeStateFilter?: (st: string) => void;
  onChangeStudioMode?: (m: 'map' | 'scatter') => void;
  onChangeMapMetric?: (m: UsMapMetric) => void;
  onChangeXMetric?: (x: ScatterXMetric) => void;
  onChangeYMetric?: (y: ScatterYMetric) => void;
  onChangeScaleMode?: (s: ScaleMode) => void;
  onChangeSort?: (col: RankingsSortColumn, asc: boolean) => void;
  onExploreSite: (siteId: string, opts?: { lunchBell?: boolean; horizon?: PrimaryMeasurement }) => void;
  onToggleCompare: (siteId: string) => void;
}

export const RankingsView: React.FC<RankingsViewProps> = ({
  sites,
  collections = EMPTY_COLLECTIONS,
  groupMetrics = null,
  theme,
  compareIds,
  collection: collectionProp,
  slice: sliceProp,
  lens: lensProp,
  lunchBellActive: lunchBellProp,
  horizon: horizonProp,
  requirements: requirementsProp,
  customColumns: customColumnsProp,
  requirementFilter: requirementFilterProp,
  onChangeRequirements, onChangeCustomColumns, onChangeRequirementFilter, onLoadArrivalMetrics,
  stateFilter: stateFilterProp,
  studioMode: studioModeProp,
  mapMetric: mapMetricProp,
  xMetric: xMetricProp,
  yMetric: yMetricProp,
  scaleMode: scaleModeProp,
  sortCol: sortColProp,
  sortAsc: sortAscProp,
  selectedSiteId: selectedSiteIdProp,
  workspaceMode: workspaceModeProp,
  searchQuery: searchQueryProp,
  onChangeSelectedSite,
  onChangeWorkspaceMode,
  onChangeSearchQuery,
  onChangeCollection,
  onChangeSlice,
  onChangeLens,
  onRetryTypeMetrics,
  onChangeLunchBell,
  onChangeHorizon,
  onChangeStateFilter,
  onChangeStudioMode,
  onChangeMapMetric,
  onChangeXMetric,
  onChangeYMetric,
  onChangeScaleMode,
  onChangeSort,
  onExploreSite,
  onToggleCompare,
}) => {
  const [localCollection, setLocalCollection] =
    useState<CollectionId>(DEFAULT_COLLECTION_ID);
  const [localSlice, setLocalSlice] = useState<string>('all');
  const [localLens, setLocalLens] = useState<string>('food');
  const [localLunchBell, setLocalLunchBell] = useState<boolean>(false);
  const [localHorizon, setLocalHorizon] = useState<RankingsHorizon>('border_10m');
  const [localRequirements, setLocalRequirements] = useState<Requirement[]>([]);
  const [localCustomColumns, setLocalCustomColumns] = useState<CustomMetricColumn[]>([]);
  const [localRequirementFilter, setLocalRequirementFilter] = useState<RequirementFilter>('all');
  const requirements = requirementsProp ?? localRequirements;
  const customColumns = customColumnsProp ?? localCustomColumns;
  const requirementFilter = requirementFilterProp ?? localRequirementFilter;
  const [analysisEditor, setAnalysisEditor] = useState<'requirements' | 'columns' | null>(null);
  const toggleEditor = (editor: 'requirements' | 'columns') => setAnalysisEditor(current => current === editor ? null : editor);
  const setRequirements = (value: Requirement[]) => { setLocalRequirements(value); onChangeRequirements?.(value); };
  const setCustomColumns = (value: CustomMetricColumn[]) => { setLocalCustomColumns(value); onChangeCustomColumns?.(value); };
  const setRequirementFilter = (value: RequirementFilter) => { setLocalRequirementFilter(value); onChangeRequirementFilter?.(value); };
  const [showAdvanced, setShowAdvanced] = useState<boolean | null>(null);
  const [localStateFilter, setLocalStateFilter] = useState<string>('ALL');
  const [localSearchQuery, setLocalSearchQuery] = useState<string>('');
  const [localWorkspaceMode, setLocalWorkspaceMode] = useState<'split' | 'table' | 'visual'>(
    () => typeof window !== 'undefined' && window.matchMedia('(max-width: 1180px)').matches ? 'table' : 'split',
  );
  const [localSelectedSiteId, setLocalSelectedSiteId] = useState<string | null>(null);
  const [rowReveal, setRowReveal] = useState<{ id: string } | null>(
    () => selectedSiteIdProp ? { id: selectedSiteIdProp } : null,
  );
  const searchQuery = searchQueryProp ?? localSearchQuery;
  const workspaceMode = workspaceModeProp ?? localWorkspaceMode;
  const selectedSiteId = selectedSiteIdProp !== undefined ? selectedSiteIdProp : localSelectedSiteId;
  const setSearchQuery = (query: string) => {
    setLocalSearchQuery(query);
    onChangeSearchQuery?.(query);
  };
  const setWorkspaceMode = (mode: 'split' | 'table' | 'visual') => {
    setLocalWorkspaceMode(mode);
    onChangeWorkspaceMode?.(mode);
  };
  const setSelectedSiteId = useCallback((id: string | null) => {
    setLocalSelectedSiteId(id);
    onChangeSelectedSite?.(id);
  }, [onChangeSelectedSite]);
  const [tableShare, setTableShare] = useState(50);
  const workspaceRef = useRef<HTMLDivElement>(null);
  const focusPanel = (panel: 'table' | 'visual') => {
    if (panel === 'table' && selectedSiteId) setRowReveal({ id: selectedSiteId });
    setWorkspaceMode(workspaceMode === panel ? 'split' : panel);
  };
  const tableWrapRef = useRef<HTMLDivElement>(null);
  const selectedRowRef = useRef<HTMLTableRowElement>(null);

  const [localStudioMode, setLocalStudioMode] = useState<'map' | 'scatter'>(
    'map',
  );
  const [localMapMetric, setLocalMapMetric] =
    useState<UsMapMetric>('border_10m_broad');
  const [localXMetric, setLocalXMetric] =
    useState<ScatterXMetric>('point_10m_broad');
  const [localYMetric, setLocalYMetric] =
    useState<ScatterYMetric>('border_10m_broad');
  const [localScaleMode, setLocalScaleMode] = useState<ScaleMode>('linear');

  const [localSortCol, setLocalSortCol] =
    useState<RankingsSortColumn>('border_10m_broad');
  const [localSortAsc, setLocalSortAsc] = useState<boolean>(false);

  const collection = collectionProp ?? localCollection;
  const normSlice = normalizeSliceId(sliceProp ?? localSlice);
  const lens = useMemo(
    () => normalizeLens(lensProp ?? localLens),
    [lensProp, localLens],
  );
  const lunchBellRequested = lunchBellProp ?? localLunchBell;
  const horizon = horizonProp ?? localHorizon;
  const stateFilter = stateFilterProp ?? localStateFilter;
  const studioMode = studioModeProp ?? localStudioMode;
  const mapMetric = mapMetricProp ?? localMapMetric;
  const xMetric = xMetricProp ?? localXMetric;
  const yMetric = yMetricProp ?? localYMetric;
  const scaleMode = scaleModeProp ?? localScaleMode;
  const rawSortCol = sortColProp ?? localSortCol;
  const rawSortAsc = sortAscProp ?? localSortAsc;

  const profile = useMemo(
    () => getCollectionProfile(collection, collections),
    [collection, collections],
  );
  const hasRank = profile.rank != null;
  const lunchBellActive = profile.lunchBell && lunchBellRequested;
  const nounPlural = siteNounLabel(profile, true);
  const NounTitle = siteNounLabel(profile, false, true);

  const sortCol: RankingsSortColumn =
    (!hasRank && rawSortCol === 'usnews_rank') ||
    (!profile.per1k && rawSortCol === 'eats_per_1k') ||
    (rawSortCol.startsWith('custom:') && !customColumns.some(c => `custom:${c.id}` === rawSortCol))
      ? 'border_10m_broad'
      : rawSortCol;
  const sortAsc = sortCol !== rawSortCol ? false : rawSortAsc;

  const lensDesc = useMemo(() => getLensDescriptor(lens), [lens]);
  const lensStatus = getLensDataStatus(lens, groupMetrics);
  const isDefaultFoodLens = lens === 'food';
  // Explicit, user-chosen fallback when per-type numbers are unavailable: the parent groups.
  const parentGroupLens = useMemo(
    () =>
      normalizeLens(
        lensDesc.tokens.map((t) => getTypeByPath(t)?.groupPath ?? t).join(','),
      ),
    [lensDesc],
  );
  const primaryHorizon: PrimaryMeasurement = lunchBellActive
    ? 'lunch_bell'
    : horizon;
  const primaryQuery = useMemo(() => measurementQuery(lens, primaryHorizon), [lens, primaryHorizon]);
  const isTimeMeasure = lowerIsBetter(primaryQuery);
  const evaluate = useCallback((site: SiteSummary, q: MetricQuery) => evaluateAccessibilityMetric(site, q, groupMetrics), [groupMetrics]);
  const primaryResult = useCallback((site: SiteSummary) => getPrimaryMeasurementResult(site, lens, primaryHorizon, groupMetrics), [lens, primaryHorizon, groupMetrics]);
  const setCollection = (next: CollectionId) => {
    setLocalCollection(next);
    onChangeCollection?.(next);
  };

  const setSlice = (next: string) => {
    const cleaned = normalizeSliceId(next);
    setLocalSlice(cleaned);
    onChangeSlice?.(cleaned);
  };

  const setLens = (next: string) => {
    setLocalLens(next);
    onChangeLens?.(next);
  };

  const setLunchBell = (next: boolean) => {
    setLocalLunchBell(next);
    onChangeLunchBell?.(next);
  };

  const setMeasurement = (next: PrimaryMeasurement) => {
    if (next === 'lunch_bell') {
      setLunchBell(true);
    } else {
      setLocalHorizon(next);
      onChangeHorizon?.(next);
      setLunchBell(false);
    }
    const q = measurementQuery(lens, next);
    if (q.origin === 'point' && q.measure === 'count' && xMetric === 'point_10m_broad' && yMetric === 'border_10m_broad') {
      setXMetric('boundary_10m');
    } else if (q.origin === 'boundary' && q.measure === 'count' && xMetric === 'boundary_10m' && yMetric === 'border_10m_broad') {
      setXMetric('point_10m_broad');
    }
    setSort('border_10m_broad', lowerIsBetter(q));
    setMapMetric('border_10m_broad');
    setYMetric('border_10m_broad');
  };

  const setStateFilter = (next: string) => {
    setLocalStateFilter(next);
    onChangeStateFilter?.(next);
  };

  const setStudioMode = (next: 'map' | 'scatter') => {
    setLocalStudioMode(next);
    onChangeStudioMode?.(next);
  };

  const setMapMetric = (next: UsMapMetric) => {
    setLocalMapMetric(next);
    onChangeMapMetric?.(next);
  };

  const setXMetric = (next: ScatterXMetric) => {
    setLocalXMetric(next);
    onChangeXMetric?.(next);
  };

  const setYMetric = (next: ScatterYMetric) => {
    setLocalYMetric(next);
    onChangeYMetric?.(next);
  };

  const setScaleMode = (next: ScaleMode) => {
    setLocalScaleMode(next);
    onChangeScaleMode?.(next);
  };

  const setSort = (nextCol: RankingsSortColumn, nextAsc: boolean) => {
    setLocalSortCol(nextCol);
    setLocalSortAsc(nextAsc);
    onChangeSort?.(nextCol, nextAsc);
  };

  const handleSelectCollection = (nextCol: CollectionId) => {
    const next = getCollectionProfile(nextCol, collections);
    setCollection(nextCol);
    setSlice('all');
    setStateFilter('ALL');
    if (
      (!next.rank && rawSortCol === 'usnews_rank') ||
      (!next.per1k && rawSortCol === 'eats_per_1k')
    ) {
      setSort('border_10m_broad', false);
    }
    if (!next.lunchBell && lunchBellRequested) {
      setLunchBell(false);
    }
  };

  const handleExploreSite = (siteId: string) => {
    onExploreSite(siteId, { horizon: primaryHorizon });
  };

  // Loaded site counts per collection for Switch 1 badges
  const collectionOrder = useMemo(() => getCollectionOrder(collections), [collections]);
  const collectionCounts = useMemo(() => {
    const counts: Record<CollectionId, number> = {};
    for (const colId of collectionOrder) {
      counts[colId] = sites.filter((s) => matchesCollection(s, colId, collections)).length;
    }
    return counts;
  }, [sites, collections, collectionOrder]);
  const collectionOptions = useMemo(() => collectionOrder.map((id) => {
    const def = getCollectionDef(id, collections);
    const meta = getCollectionProfile(id, collections);
    return { id, title: meta.title, count: collectionCounts[id] ?? 0,
      keywords: [def?.name, def?.short_name, def?.description, def?.kind].filter(Boolean).join(' ') };
  }), [collectionOrder, collections, collectionCounts]);

  const collectionSites = useMemo(
    () => sites.filter((s) => matchesCollection(s, collection, collections)),
    [sites, collection, collections],
  );

  const activeColDef = useMemo(
    () => getCollectionDef(collection, collections),
    [collection, collections],
  );
  const primaryPills = useMemo(
    () => getPrimaryPillsForCollection(collection, collections),
    [collection, collections],
  );
  const secondarySlices = useMemo(
    () => getSecondarySlicesForCollection(collection, collections),
    [collection, collections],
  );
  const districtOptions = useMemo(
    () => getDistrictOptions(collection, collections),
    [collection, collections],
  );

  const secondarySelectValue = useMemo(() => {
    const hit = secondarySlices.find(
      (sl) => normalizeSliceId(sl.id) === normSlice,
    );
    return hit ? normalizeSliceId(hit.id) : '';
  }, [secondarySlices, normSlice]);

  const districtSelectValue = useMemo(() => {
    const hit = districtOptions.find((d) => d.id === normSlice);
    return hit ? hit.id : 'ALL';
  }, [districtOptions, normSlice]);

  const statesWithCounts = useMemo(() => {
    const counts = new Map<string, number>();
    for (const s of collectionSites) {
      counts.set(s.state, (counts.get(s.state) ?? 0) + 1);
    }
    return [...counts.entries()].sort((a, b) => a[0].localeCompare(b[0]));
  }, [collectionSites]);

  const scopedSites = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return collectionSites.filter((s) => {
      if (!matchesSlice(s, collection, normSlice, collections)) return false;
      if (profile.stateFilter && stateFilter !== 'ALL' && s.state !== stateFilter) {
        return false;
      }
      if (q) {
        const keywords = getSiteSearchKeywords(s, collections);
        const hay =
          `${s.name} ${s.short_name} ${s.city} ${s.state} ${keywords}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [
    collectionSites,
    collection,
    normSlice,
    collections,
    profile.stateFilter,
    stateFilter,
    searchQuery,
  ]);

  const requirementResults = useMemo(() => new Map(scopedSites.map(site => [site.id, evaluateRequirements(site, requirements, evaluate)])), [scopedSites, requirements, evaluate]);
  const activeQueries = useMemo(() => [primaryQuery, ...requirements.map(requirementQuery), ...customColumns.map(c => c.query)], [primaryQuery, requirements, customColumns]);
  const arrivalStatus = groupMetrics?.arrivalMetrics?.status ?? 'idle';
  const arrivalNeeded = useMemo(() => arrivalStatus !== 'ready' &&
    activeQueries.some(q => scopedSites.some(site => needsArrivalMetrics(site, q, groupMetrics))),
    [activeQueries, scopedSites, groupMetrics, arrivalStatus]);
  useEffect(() => {
    if (arrivalNeeded && arrivalStatus === 'idle') onLoadArrivalMetrics?.();
  }, [arrivalNeeded, arrivalStatus, onLoadArrivalMetrics]);
  const arrivalLoading = arrivalNeeded && (arrivalStatus === 'loading' || (arrivalStatus === 'idle' && !!onLoadArrivalMetrics));
  const arrivalUnavailable = arrivalNeeded && arrivalStatus === 'unavailable';
  const typeStatuses = activeQueries.map(q => getLensDataStatus(q.lens, groupMetrics));
  const typeLoading = scopedSites.length > 0 && typeStatuses.includes('loading');
  const typeUnavailable = scopedSites.length > 0 && typeStatuses.includes('unavailable');
  const requirementSummary = useMemo(() => {
    const summary = {pass:0,fail:0,unavailable:0};
    for (const r of requirementResults.values()) summary[r.status]++;
    return summary;
  }, [requirementResults]);
  const filteredSites = useMemo(() => !requirements.length || requirementFilter === 'all' ? scopedSites : scopedSites.filter(site => requirementResults.get(site.id)?.status === requirementFilter), [scopedSites, requirements.length, requirementFilter, requirementResults]);
  const primaryResults = useMemo(() => new Map(filteredSites.map(site => [site.id, primaryResult(site)])), [filteredSites, primaryResult]);
  const customResults = useMemo(() => new Map(filteredSites.map(site => [site.id, customColumns.map(c => evaluate(site,c.query))])), [filteredSites, customColumns, evaluate]);
  const selectedSite = filteredSites.find((s) => s.id === selectedSiteId);
  const activeSiteId = selectedSite?.id ?? null;
  useEffect(() => {
    const loading = arrivalLoading || typeLoading;
    if (selectedSiteId && !activeSiteId && (!scopedSites.some(s => s.id === selectedSiteId) || !loading)) {
      setSelectedSiteId(null);
      setRowReveal(null);
    }
  }, [activeSiteId, selectedSiteId, setSelectedSiteId, scopedSites, arrivalLoading, typeLoading]);

  const selectFromVisualization = useCallback((id: string | null) => {
    setSelectedSiteId(id);
    setRowReveal(id ? { id } : null);
  }, [setSelectedSiteId]);

  // Only explicit visualization selection (or Show row) scrolls the table.
  // Keep the scroll confined to the table, not the outer page or map.
  useEffect(() => {
    if (workspaceMode === 'visual' || !rowReveal || rowReveal.id !== activeSiteId) return;
    const wrap = tableWrapRef.current;
    const row = selectedRowRef.current;
    if (!wrap || !row) return;
    const bounds = wrap.getBoundingClientRect();
    const rowBounds = row.getBoundingClientRect();
    const headerHeight = wrap.querySelector('thead')?.getBoundingClientRect().height ?? 0;
    if (rowBounds.top < bounds.top + headerHeight || rowBounds.bottom > bounds.bottom) {
      wrap.scrollTop += rowBounds.top - bounds.top - headerHeight;
    }
    setRowReveal(null);
  }, [activeSiteId, rowReveal, workspaceMode]);

  const sortedSites = useMemo(() => {
    const copy = [...filteredSites];
    const dir = sortAsc ? 1 : -1;

    copy.sort((a, b) => {
      if (sortCol === 'name') {
        return dir * a.short_name.localeCompare(b.short_name);
      }
      if (sortCol === 'state') {
        const stCmp = a.state.localeCompare(b.state);
        if (stCmp !== 0) return dir * stCmp;
        const av = primaryResults.get(a.id)?.value ?? null;
        const bv = primaryResults.get(b.id)?.value ?? null;
        return av === null ? (bv === null ? 0 : 1) : bv === null ? -1 : (isTimeMeasure ? av - bv : bv - av);
      }
      if (sortCol === 'usnews_rank') {
        if (a.usnews_rank == null && b.usnews_rank == null) return 0;
        if (a.usnews_rank == null) return 1;
        if (b.usnews_rank == null) return -1;
        return dir * (a.usnews_rank - b.usnews_rank);
      }

      const getVal = (s: SiteSummary): number | null => {
        if (sortCol.startsWith('custom:')) return customResults.get(s.id)?.[customColumns.findIndex(c => `custom:${c.id}` === sortCol)]?.value ?? null;
        switch (sortCol) {
          case 'border_10m_broad':
            return primaryResults.get(s.id)?.value ?? null;
          case 'boundary_10m':
            return getExactLensCountForSite(s, lens, 'border_10m', groupMetrics);
          case 'border_10m_strict':
            return getExactLensCountForSite(
              s,
              'food.meals',
              'border_10m',
              groupMetrics,
            );
          case 'point_10m_broad':
            return getExactLensCountForSite(
              s,
              lens,
              'point_10m',
              groupMetrics,
            );
          case 'border_15m_broad':
            return getExactLensCountForSite(
              s,
              lens,
              'border_15m',
              groupMetrics,
            );
          case 'indie_pct_10m':
            return s.indie_pct_10m;
          case 'eats_per_1k':
            return getEatsPer1k(s, 'border', lens, groupMetrics);
          case 'bubble_ratio':
            return computeBubbleRatio(s, lens, groupMetrics);
          default: return null;
        }
      };

      const va = getVal(a);
      const vb = getVal(b);
      if (va === vb) return a.short_name.localeCompare(b.short_name);
      if (va === null) return 1;
      if (vb === null) return -1;
      return dir * (va - vb);
    });

    return copy;
  }, [
    filteredSites,
    sortCol,
    sortAsc,
    lens,
    primaryHorizon,
    groupMetrics, primaryResults, customResults, customColumns, isTimeMeasure,
  ]);

  const summaryStats = useMemo(() => {
    if (filteredSites.length === 0) return null;

    const withPrimary = filteredSites
      .map((s) => ({
        s,
        val: primaryResults.get(s.id)?.value ?? null,
      }))
      .filter((entry): entry is { s: SiteSummary; val: number } => entry.val !== null)
      .sort((a, b) => (isTimeMeasure ? a.val - b.val : b.val - a.val) || a.s.short_name.localeCompare(b.s.short_name));

    const n = withPrimary.length;
    const medianPrimary = n
      ? (withPrimary[Math.floor((n - 1) / 2)].val + withPrimary[Math.floor(n / 2)].val) / 2
      : null;

    return {
      count: filteredSites.length,
      knownPrimary: withPrimary.length,
      topPrimary: withPrimary[0]?.s ?? null,
      topPrimaryVal: withPrimary[0]?.val ?? null,
      medianPrimary,
      zeroPrimary: withPrimary.filter(({ val }) => val === 0).length,
      notReached: [...primaryResults.values()].filter(r=>r.status==='not_reached').length,
    };
  }, [
    filteredSites,
    lens,
    primaryHorizon,
    groupMetrics, primaryResults, isTimeMeasure,
  ]);

  const maxPrimaryCount = useMemo(() => {
    return Math.max(
      1,
      ...filteredSites.map((s) =>
        primaryResults.get(s.id)?.value ?? null,
      ).filter((v): v is number => v !== null),
    );
  }, [filteredSites, primaryResults]);

  const toggleSort = (col: RankingsSortColumn) => {
    if (sortCol === col) {
      setSort(col, !sortAsc);
    } else {
      setSort(
        col,
        col === 'usnews_rank' || col === 'name' || col === 'state' || (col === 'border_10m_broad' && isTimeMeasure) || (col.startsWith('custom:') && customColumns.some(c => `custom:${c.id}` === col && lowerIsBetter(c.query))),
      );
    }
  };

  const renderSortIcon = (col: RankingsSortColumn) => {
    if (sortCol !== col) return null;
    return sortAsc ? (
      <ArrowUp size={12} style={{ verticalAlign: '-1px', marginLeft: 3 }} />
    ) : (
      <ArrowDown size={12} style={{ verticalAlign: '-1px', marginLeft: 3 }} />
    );
  };

  const getAriaSort = (
    col: RankingsSortColumn,
  ): 'ascending' | 'descending' | 'none' => {
    if (sortCol !== col) return 'none';
    return sortAsc ? 'ascending' : 'descending';
  };

  const hasActiveFilters =
    normSlice !== 'all' ||
    (profile.stateFilter && stateFilter !== 'ALL') ||
    searchQuery.trim() !== '' ||
    lens !== 'food' ||
    primaryHorizon !== 'border_10m' || requirements.length > 0;

  const resetAllFilters = () => {
    setSlice('all');
    setStateFilter('ALL');
    setSearchQuery('');
    if (lens !== 'food') setLens('food');
    if (primaryHorizon !== 'border_10m') setMeasurement('border_10m');
    setRequirements([]);
    setRequirementFilter('all');
  };

  // Dynamic Titles & Column Labels
  const leaderboardTitle =
    profile.defaultLeaderboardTitle && isDefaultFoodLens
      ? profile.defaultLeaderboardTitle
      : `${profile.leaderboardPrefix} ${lensDesc.shortLabel} Leaderboard`;
  const studioTitle = profile.studioTitle;
  const regionLabel =
    profile.map === 'us' ? 'the US' : profile.map === 'fit' ? profile.title : `the ${profile.map.label}`;
  const enrollmentNoun = profile.enrollment
    ? profile.enrollment.noun[0].toUpperCase() + profile.enrollment.noun.slice(1)
    : '';

  const primaryColHeader = measurementLabel(primaryHorizon);
  const primaryHeading = primaryHorizon === 'lunch_bell' ? 'Lunch walk'
    : primaryQuery.measure === 'nearest' ? 'Nearest place'
    : primaryQuery.measure === 'time_to_count' ? `Time to ${primaryQuery.count ?? 10} places`
    : primaryQuery.measure === 'gain' ? 'Additional places'
    : primaryQuery.measure === 'ratio' ? 'Boundary / point ratio' : 'Reachable places';
  const primaryOrigin = primaryQuery.origin === 'point' ? 'Main point' : 'Boundary';
  const primaryDetail = primaryQuery.measure === 'ratio' ? `${primaryQuery.minutes} min`
    : primaryQuery.measure === 'gain' ? `${primaryOrigin} · ${primaryQuery.fromMinutes ?? 0}–${primaryQuery.minutes} min`
    : `${primaryOrigin} · ${isTimeMeasure ? '≤' : ''}${primaryQuery.minutes} min`;
  const inspectorMetrics = (() => {
    if (!selectedSite) return [];
    const primary = { label: primaryColHeader, value: formatQueryResult(primaryResult(selectedSite)) };
    const metricItem = (id: UsMapMetric | ScatterXMetric | ScatterYMetric, label: string) => ({
      label, value: id === 'border_10m_broad' ? primary.value : formatMetricValue(getMetricValue(selectedSite, id, lens, groupMetrics, lunchBellActive, primaryHorizon), id, primaryHorizon),
    });
    if (workspaceMode !== 'table' && studioMode === 'scatter') {
      const { xOptions, yOptions } = getScatterOptionsForContext(lensDesc.shortLabel, profile, lunchBellActive, primaryHorizon);
      const x = xOptions.find(o => o.id === xMetric) ?? xOptions.find(o => o.id === (profile.enrollment && filteredSites.some(site => site.ug_enrollment != null && site.ug_enrollment > 0) ? 'ug_enrollment' : 'point_10m_broad'));
      const y = yOptions.find(o => o.id === yMetric) ?? yOptions[0];
      return [...(y.id === 'border_10m_broad' ? [] : [primary]), metricItem(y.id, y.id === 'border_10m_broad' ? primaryColHeader : y.label), ...(x ? [metricItem(x.id, x.label)] : [])];
    }
    const mapOption = workspaceMode !== 'table' && studioMode === 'map'
      ? getUsMapMetricOptionsForContext(lensDesc.shortLabel, profile, lunchBellActive, primaryHorizon).find(o => o.id === mapMetric) : undefined;
    const other = primaryHorizon === 'point_10m' ? 'boundary_10m' : 'point_10m_broad';
    return [primary, ...(mapOption && mapOption.id !== 'border_10m_broad' && mapOption.id !== other ? [metricItem(mapOption.id, mapOption.label)] : []),
      metricItem(other, other === 'boundary_10m' ? '10 min boundary' : '10 min main point'),
      {label: 'Bubble ratio', value: formatBubbleRatio(selectedSite, lens, groupMetrics)},
      {label: 'Indie (Food)', value: `${selectedSite.indie_pct_10m.toFixed(1)}%`}];
  })();

  const centerColHeader = '10 min main point';

  const per1kColHeader = isDefaultFoodLens
    ? `10 min boundary / 1k ${enrollmentNoun}`
    : '10 min boundary / 1k';

  const border15ColHeader = '15 min boundary';

  const fullColumns = showAdvanced ?? false;
  const visible = (col: RankingsSortColumn) => fullColumns || sortCol === col;
  const showState = visible('state');
  const showExternalRank = hasRank && visible('usnews_rank');
  const showMeals = visible('border_10m_strict');
  const showPoint = sortCol === 'point_10m_broad' || (primaryHorizon !== 'point_10m' && (fullColumns || !customColumns.length));
  const showBoundary = sortCol === 'boundary_10m' || primaryHorizon === 'point_10m' ||
    (primaryHorizon !== 'border_10m' && fullColumns);
  const showBubble = fullColumns || sortCol === 'bubble_ratio' || (!customColumns.length && primaryQuery.measure !== 'ratio');
  const showPer1k = profile.per1k && visible('eats_per_1k');
  const showIndie = visible('indie_pct_10m');
  const show15 = sortCol === 'border_15m_broad' || (primaryHorizon !== 'border_15m' && visible('border_15m_broad'));
  const visibleColCount = 3 + [
    showState, showExternalRank, showMeals, showPoint, showBoundary,
    showBubble, showPer1k, showIndie, show15,
  ].filter(Boolean).length + customColumns.length + (requirements.length ? 1 : 0);
  const analyticalKeyColumns = !fullColumns && (customColumns.length > 0 || requirements.length > 0);
  const analyticalMinWidth = 46 + 180 + 140 + customColumns.length * 128
    + (requirements.length ? 96 : 0)
    + (visibleColCount - 3 - customColumns.length - (requirements.length ? 1 : 0)) * 105;
  const sortable = (col: RankingsSortColumn, label: React.ReactNode) => (
    <button type="button" className="rankings-sort-button" onClick={() => toggleSort(col)}>
      {label}{renderSortIcon(col)}
    </button>
  );

  return (
    <AnalysisWorkspace view="rankings" layout={workspaceMode} fitViewport={true}>
        {/* Unified 3-Switch Scope Header Scoping Stat Tiles, Studio, & Leaderboard Table */}
        <section
          className="surface-card rankings-scope"
          aria-label="Collection, scope and measurement"
        >
          {/* Switch 1: Collection Scope Bar */}
          <div
            className="rankings-scope-main"
          >
            <CollectionPicker options={collectionOptions} value={collection} onChange={handleSelectCollection} />

          {/* Collection-Smart Primary Sub-Filter Pills */}
          {(primaryPills.length > 1 || secondarySlices.length > 0) && <div
            className="rankings-cohort-controls"
            data-many={primaryPills.length > 10 || primaryPills.map((p) => p.label).join('').length > 72 || undefined}
            role="group"
            aria-label={`${profile.title} sub-filter`}
          >
            {primaryPills.length > 1 && <div className="pill-row rankings-cohort-pills">{primaryPills.map((p) => {
              const isSelected =
                normSlice === p.id ||
                (p.manifestSliceId != null && normSlice === p.manifestSliceId);
              return (
                <button
                  key={p.id}
                  type="button"
                  className="chip-btn"
                  data-active={isSelected}
                  aria-pressed={isSelected}
                  onClick={() => setSlice(p.id)}
                >
                  {p.label}
                </button>
              );
            })}</div>}
            {secondarySlices.length > 0 && (
              <select
                className="select-input rankings-more-cohorts"
                value={secondarySelectValue}
                onChange={(e) => setSlice(e.target.value || 'all')}
                aria-label={profile.moreSlicesLabel}
              >
                <option value="">{profile.moreSlicesLabel}</option>
                {secondarySlices.map((sl) => {
                  const liveCnt = collectionSites.filter((s) =>
                    matchesSlice(s, collection, sl.id, collections),
                  ).length;
                  const shownCnt = liveCnt > 0 ? liveCnt : sl.count;
                  return (
                    <option key={sl.id} value={normalizeSliceId(sl.id)}>
                      {sl.label} ({shownCnt})
                    </option>
                  );
                })}
              </select>
            )}
            <select
              className="select-input rankings-cohort-select"
              aria-label="Filter by group"
              value={primaryPills.find((p) => normSlice === p.id || normSlice === p.manifestSliceId)?.id ?? (secondarySelectValue || 'all')}
              onChange={(e) => setSlice(e.target.value)}
            >
              {primaryPills.map((p) => <option key={p.id} value={p.id}>{p.id === 'all' ? `All ${nounPlural}` : p.label}</option>)}
              {secondarySlices.map((sl) => <option key={sl.id} value={normalizeSliceId(sl.id)}>{sl.label}</option>)}
            </select>
          </div>}

            <div
              className="rankings-scope-search"
            >
              {districtOptions.length > 0 && (
                <select
                  className="select-input"
                  style={{ width: 'auto' }}
                  value={districtSelectValue}
                  onChange={(e) => {
                    const val = e.target.value;
                    setSlice(val === 'ALL' ? 'all' : val);
                  }}
                  aria-label="Filter by district"
                >
                  <option value="ALL">All Districts</option>
                  {districtOptions.map((d) => (
                    <option key={d.id} value={d.id}>
                      {d.label} ({d.count})
                    </option>
                  ))}
                </select>
              )}

              {profile.stateFilter && (
                <select
                  className="select-input"
                  style={{ width: 'auto' }}
                  value={stateFilter}
                  onChange={(e) => setStateFilter(e.target.value)}
                  aria-label="Filter by US state"
                >
                  <option value="ALL">
                    All States ({collectionSites.length})
                  </option>
                  {statesWithCounts.map(([st, cnt]) => (
                    <option key={st} value={st}>
                      {st} ({cnt})
                    </option>
                  ))}
                </select>
              )}

              <div
                style={{
                  position: 'relative',
                  display: 'flex',
                  alignItems: 'center',
                }}
              >
                <Search
                  size={13}
                  style={{
                    position: 'absolute',
                    left: 9,
                    color: 'var(--muted)',
                    pointerEvents: 'none',
                  }}
                />
                <input
                  type="search"
                  className="search-box"
                  style={{ paddingLeft: 28, width: 205, maxWidth: '100%' }}
                  placeholder={`Filter ${profile.siteNoun} or city...`}
                  aria-label={`Filter ${nounPlural} by name or city`}
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                />
              </div>

              {hasActiveFilters && (
                <Button
                  type="button"

                  onClick={resetAllFilters}
                >
                  <RotateCcw size={12} />
                  <span>Reset</span>
                </Button>
              )}
            </div>
          </div>

          <div className="rankings-scope-options">
          {/* Switch 2: shared multi-select lens (domains, groups, leaf types) */}
          <div
            className="rankings-scope-lens"
          >
            <LensPicker
              lens={lens}
              onChangeLens={setLens}
              typeDataStatus={lensStatus}
              variant="bar"
            />
          </div>
          </div>
          {collectionSites.length > 0 && <>
            <div className="rankings-query-bar">
              <MeasurementPicker measurement={primaryHorizon} lens={lens} lunchAvailable={profile.lunchBell} onChange={setMeasurement} />
              <Toolbar className="rankings-query-actions">
                <Button type="button" variant="quiet"  aria-expanded={analysisEditor === 'requirements'} aria-controls="rankings-analysis-editor"
                  data-active={analysisEditor === 'requirements'} data-configured={requirements.length > 0} onClick={() => toggleEditor('requirements')}>
                  <ListFilter size={15} /> Requirements{requirements.length > 0 ? ` (${requirements.length})` : ''}
                </Button>
                {requirements.length > 0 && <QuerySelect label="Show" ariaLabel="Requirement results" value={requirementFilter} onChange={v => setRequirementFilter(v as RequirementFilter)}>
                  <option value="all">All ({scopedSites.length})</option><option value="pass">Matches ({requirementSummary.pass})</option>
                  <option value="fail">Fails ({requirementSummary.fail})</option><option value="unavailable">Unknown ({requirementSummary.unavailable})</option>
                </QuerySelect>}
                <Button type="button" variant="quiet"  aria-label={`Custom columns${customColumns.length > 0 ? ` (${customColumns.length})` : ''}`} aria-expanded={analysisEditor === 'columns'} aria-controls="rankings-analysis-editor"
                  data-active={analysisEditor === 'columns'} data-configured={customColumns.length > 0} onClick={() => toggleEditor('columns')}>
                  <Columns3 size={15} /> <span><span className="query-columns-prefix">Custom </span>Columns{customColumns.length > 0 ? ` (${customColumns.length})` : ''}</span>
                </Button>
                <Button type="button" variant="quiet" className="rankings-export" aria-label="Export CSV" onClick={() => downloadAnalyticsCsv(buildAnalyticsCsv(sortedSites, [{id:'primary',query:primaryQuery}, ...customColumns], evaluate, requirements), `chewing-distance-${collection}.csv`)}
                  title="Export current filtered rows, primary and custom measurements, and requirement results"><Download size={14} /> <span>Export CSV</span></Button>
              </Toolbar>
            </div>
            {analysisEditor && <div className="rankings-analysis-editor" id="rankings-analysis-editor">
              {analysisEditor === 'requirements'
                ? <RequirementsPanel requirements={requirements} onChange={setRequirements} summary={requirementSummary} defaultLens={lens} onClose={() => setAnalysisEditor(null)} />
                : <CustomColumnsPanel columns={customColumns} onChange={setCustomColumns} defaultQuery={primaryQuery} onClose={() => setAnalysisEditor(null)} />}
            </div>}
          </>}

          {/* Collection note & Lunch-Bell quick preset banner */}
          {(profile.note || profile.lunchBell) && (
            <div
              className="hs-honesty-banner"
              style={{
                display: 'flex',
                flexWrap: 'wrap',
                alignItems: 'center',
                justifyContent: 'space-between',
                gap: 10,
                padding: '10px 12px',
                borderRadius: 8,
                border: '1px solid var(--border)',
                background: 'var(--surface-2, rgba(127, 127, 127, 0.06))',
                fontSize: 12,
                color: 'var(--text-secondary)',
              }}
            >
              <div
                style={{
                  display: 'flex',
                  alignItems: 'flex-start',
                  gap: 8,
                  flex: '1 1 320px',
                  minWidth: 0,
                }}
              >
                <Info
                  size={14}
                  style={{
                    color: 'var(--muted)',
                    flexShrink: 0,
                    marginTop: 2,
                  }}
                />
                <div style={{ lineHeight: 1.45 }}>
                  {profile.note && <span>{profile.note}</span>}
                  {activeColDef && collectionSites.length < activeColDef.count && (
                    <span
                      style={{
                        display: 'block',
                        color: 'var(--muted)',
                        marginTop: 2,
                      }}
                    >
                      {collectionSites.length} of {activeColDef.count}{' '}
                      {nounPlural} published.
                    </span>
                  )}
                </div>
              </div>

              {lunchBellActive && <span>40 min break · 15 min to eat · 12.5 min walk each way</span>}
            </div>
          )}
        </section>

        {/* Empty collection card (the collection's data has not been published yet) */}
        {collectionSites.length === 0 ? (
          <section
            className="surface-card"
            style={{
              padding: '28px 24px',
              display: 'flex',
              flexDirection: 'column',
              alignItems: 'flex-start',
              gap: 12,
            }}
          >
            <div>
              <h2 className="card-title">{profile.title} — Publishing Soon</h2>
              <p
                className="card-subtitle"
                style={{ maxWidth: 680, marginTop: 6, lineHeight: 1.55 }}
              >
                {`The ${activeColDef?.count ?? ''} ${profile.title} ${nounPlural} activate automatically as soon as their data publishes.`}
              </p>
            </div>
            <Button
              type="button"

              data-active="true"
              onClick={() => handleSelectCollection(DEFAULT_COLLECTION_ID)}
            >
              <span>
                Switch to {getCollectionProfile(DEFAULT_COLLECTION_ID, collections).title} (
                {collectionCounts[DEFAULT_COLLECTION_ID] ?? 0})
              </span>
            </Button>
          </section>
        ) : (
          <>
            {(arrivalLoading || typeLoading) && <div className="metric-data-notice" role="status"><Loader2 size={13} className="spin" /> Loading additional measurements. Known values remain available.</div>}
            {arrivalUnavailable && <div className="metric-data-notice" role="status">
              <Info size={13} /> {groupMetrics?.arrivalMetrics?.reason === 'not_published' ? 'Detailed arrival data is not published for this release.' : 'Detailed arrival data could not be loaded.'} Available measurements remain exact; time measurements may use whole-minute resolution. Unavailable values are shown as —.
              {groupMetrics?.arrivalMetrics?.reason !== 'not_published' && onLoadArrivalMetrics && <Button onClick={onLoadArrivalMetrics}>Retry arrival data</Button>}
            </div>}
            {typeUnavailable && <div className="metric-data-notice" role="status">
              <Info size={13} /> Some selected place-type measurements are unavailable. Known values remain available.
              {onRetryTypeMetrics && <Button onClick={onRetryTypeMetrics}>Retry type data</Button>}
              {lensStatus === 'unavailable' && <Button  onClick={() => setLens(parentGroupLens)}>Use {getLensDescriptor(parentGroupLens).shortLabel}</Button>}
            </div>}
            {/* Summary Stat Tiles (Proportional Figures per dataviz rules) */}
            {summaryStats && (
              <div className="stat-row rankings-summary">
                <div className="stat-tile">
                  <span className="stat-label">
                    {siteNounLabel(profile, true, true)}
                  </span>
                  <span className="stat-value">{summaryStats.count}</span>
                  <span className="stat-sub">
                    {profile.title} · {lensDesc.shortLabel}
                  </span>
                </div>
                <div className="stat-tile">
                  <span className="stat-label">
                    {isTimeMeasure ? 'Shortest time' : primaryQuery.measure === 'count' ? 'Most reachable' : 'Highest value'}
                  </span>
                  <span className="stat-value">
                    {formatQueryValue(summaryStats.topPrimaryVal, primaryQuery) ?? '—'}
                  </span>
                  <span className="stat-sub">
                    {summaryStats.topPrimary
                      ? `${summaryStats.topPrimary.short_name} (${summaryStats.topPrimary.city}, ${summaryStats.topPrimary.state})`
                      : 'No available values'}
                  </span>
                </div>
                <div className="stat-tile">
                  <span className="stat-label">
                    {isTimeMeasure ? 'Median among reached' : primaryQuery.measure === 'count' ? 'Median reachable' : 'Median value'}
                  </span>
                  <span className="stat-value">
                    {formatQueryValue(summaryStats.medianPrimary, primaryQuery) ?? '—'}
                  </span>
                  <span className="stat-sub">
                    {measurementLabel(primaryHorizon)} · {lensDesc.shortLabel}
                  </span>
                </div>
                <div className="stat-tile">
                  <span className="stat-label">Coverage</span>
                  <span className="stat-value">
                    {summaryStats.knownPrimary + summaryStats.notReached}/{summaryStats.count}
                  </span>
                  <span className="stat-sub">
                    {summaryStats.zeroPrimary} zero · {summaryStats.notReached > 0 && `${summaryStats.notReached} not reached · `}{summaryStats.count - summaryStats.knownPrimary - summaryStats.notReached} unavailable
                  </span>
                </div>
              </div>
            )}


            <div className="analysis-workspace-fill rankings-workspace-shell" data-layout={workspaceMode}>
              <div className="rankings-mobile-switch" role="group" aria-label="Visible panel">
                <Button type="button" variant="quiet"  data-active={workspaceMode !== 'visual'} aria-pressed={workspaceMode !== 'visual'} onClick={() => { if (selectedSite) setRowReveal({id: selectedSite.id}); setWorkspaceMode('table'); }}><Table2 size={14} /> Leaderboard</Button>
                <Button type="button" variant="quiet"  data-active={workspaceMode === 'visual'} aria-pressed={workspaceMode === 'visual'} onClick={() => setWorkspaceMode('visual')}>{studioMode === 'map' ? <Globe size={14} /> : <ScatterChart size={14} />} {studioMode === 'map' ? 'Map' : 'Chart'}</Button>
              </div>
              <div ref={workspaceRef} className="rankings-workspace" data-layout={workspaceMode} style={{ '--table-share': tableShare + '%' } as React.CSSProperties}>
            {/* Full Sortable Leaderboard Table */}
            <section className="surface-card rankings-table-panel" hidden={workspaceMode === 'visual'}>
              <div className="card-header-row rankings-panel-header">
                <div>
                  <h2 className="card-title" title={lensDesc.fullLabel}>
                    {leaderboardTitle}
                  </h2>
                  <p className="card-subtitle" title={isTimeMeasure ? "Times are rounded up to the indexed interval. A value above the evaluated limit means the target was not reached; unavailable data is distinct." : "Unavailable measurements are not counted as zero."}>
                    — = unavailable{isTimeMeasure && ' · > limit = not reached'}{customColumns.length > 0 && workspaceMode === 'split' && ' · Expand for full width'}
                  </p>
                </div>
                <div className="rankings-panel-actions">
                <div className="rankings-column-mode" role="group" aria-label="Leaderboard columns">
                  <span className="rankings-column-mode-label">Columns</span>
                  <div className="rankings-column-switch">
                    <Button
                      type="button"

                      data-active={!fullColumns}
                      aria-pressed={!fullColumns}
                      onClick={() => setShowAdvanced(false)}
                      title="Show the primary and configured analytical metrics"
                    >
                      Key
                    </Button>
                    <Button
                      type="button"

                      data-active={fullColumns}
                      aria-pressed={fullColumns}
                      onClick={() => setShowAdvanced(true)}
                      title="Show all available ranking metrics"
                    >
                      All
                    </Button>
                  </div>
                </div>
                <PaneExpandButton expanded={workspaceMode === 'table'} paneName="leaderboard" onClick={() => focusPanel('table')} />
                </div>
              </div>

              <div className="table-wrap rankings-table-scroll" ref={tableWrapRef} tabIndex={0} aria-label="Scrollable rankings table">
                <table className={`data-table${fullColumns || customColumns.length || requirements.length ? ' rankings-full-table' : ' rankings-compact-table'}${analyticalKeyColumns ? ' rankings-analytical-key-table' : ''}`} style={analyticalKeyColumns ? { minWidth: `max(100%, ${analyticalMinWidth}px)` } : undefined} data-sort={sortCol}>
                  <thead>
                    <tr>
                      <th className="num rank-col" style={{ width: 46 }}>
                        Rank
                      </th>
                      <th
                        className="sortable sticky-col"
                        aria-sort={getAriaSort('name')}
                      >
                        {sortable('name', NounTitle)}
                      </th>
                      {showState && <th
                        className="sortable col-state"
                        aria-sort={getAriaSort('state')}
                      >
                        {sortable('state', 'State')}
                      </th>}
                      {showExternalRank && (
                        <th
                          className="num sortable col-rank-ext"
                          aria-sort={getAriaSort('usnews_rank')}
                        >
                          {sortable('usnews_rank', profile.rank?.column)}
                        </th>
                      )}
                      <th
                        className="num sortable col-primary-metric"
                        aria-sort={getAriaSort('border_10m_broad')}
                        title={primaryColHeader}
                      >
                        {sortable('border_10m_broad', <span className="rankings-primary-heading"><strong>{primaryHeading}</strong><small>{primaryDetail}</small></span>)}
                      </th>
                      {customColumns.map(c => <th key={c.id} className="num sortable col-custom-metric" aria-sort={getAriaSort(`custom:${c.id}`)} title={customMetricColumnLabel(c.query)}>{sortable(`custom:${c.id}`, customMetricColumnLabel(c.query))}</th>)}
                      {requirements.length > 0 && <th className="col-requirements" title="All minimum access requirements">Requirements</th>}
                      {showBoundary && <th className="num sortable col-reference-metric" aria-sort={getAriaSort('boundary_10m')}>
                        {sortable('boundary_10m', '10 min boundary')}
                      </th>}
                      {showMeals && <th
                        className="num sortable"
                        aria-sort={getAriaSort('border_10m_strict')}
                        title="All meals and restaurants (Food & Drink > Meals) within a 10-minute walk from the boundary, whatever lens is selected"
                      >
                        {sortable('border_10m_strict', '10 min boundary (Meals)')}
                      </th>}
                      {showPoint && <th
                        className="num sortable col-reference-metric"
                        aria-sort={getAriaSort('point_10m_broad')}
                        title={lensDesc.fullLabel}
                      >
                        {sortable('point_10m_broad', centerColHeader)}
                      </th>}
                      {showBubble && <th
                        className="num sortable col-bubble-ratio"
                        aria-sort={getAriaSort('bubble_ratio')}
                        title="10-minute boundary count divided by 10-minute main point count"
                      >
                        {sortable('bubble_ratio', 'Bubble ratio')}
                      </th>}
                      {showPer1k && (
                        <th
                          className="num sortable"
                          aria-sort={getAriaSort('eats_per_1k')}
                          title={lensDesc.fullLabel}
                        >
                          {sortable('eats_per_1k', per1kColHeader)}
                        </th>
                      )}
                      {showIndie && <th
                        className="num sortable"
                        aria-sort={getAriaSort('indie_pct_10m')}
                        title="Share of independent (non-chain) Food & Drink places within a 10-minute walk; it does not change with the lens"
                      >
                        {sortable('indie_pct_10m', 'Indie % (Food)')}
                      </th>}
                      {show15 && <th
                        className="num sortable"
                        aria-sort={getAriaSort('border_15m_broad')}
                        title={lensDesc.fullLabel}
                      >
                        {sortable('border_15m_broad', border15ColHeader)}
                      </th>}
                    </tr>
                  </thead>
                  <tbody>
                    {sortedSites.length === 0 ? (
                      <tr>
                        <td
                          colSpan={visibleColCount}
                          style={{
                            padding: '24px 16px',
                            textAlign: 'center',
                            color: 'var(--muted)',
                          }}
                        >
                          No {nounPlural} match the current filters. {requirements.length > 0 && requirementFilter !== 'all' && <Button type="button"  onClick={() => setRequirementFilter('all')}>Show all requirement results</Button>}{' '}
                          <Button
                            type="button"

                            style={{ marginLeft: 8 }}
                            onClick={resetAllFilters}
                          >
                            Reset Filters
                          </Button>
                        </td>
                      </tr>
                    ) : (
                      sortedSites.map((s, idx) => {
                        const primary = primaryResults.get(s.id) ?? primaryResult(s);
                        const primaryVal = primary.value;
                        const strictVal = getExactLensCountForSite(
                          s,
                          'food.meals',
                          'border_10m',
                          groupMetrics,
                        );
                        const centerVal = getExactLensCountForSite(
                          s,
                          lens,
                          'point_10m',
                          groupMetrics,
                        );
                        const border15Val = getExactLensCountForSite(
                          s,
                          lens,
                          'border_15m',
                          groupMetrics,
                        );
                        const per1k = profile.per1k
                          ? getEatsPer1k(s, 'border', lens, groupMetrics)
                          : null;
                        const barPct = Math.min(
                          100,
                          ((primaryVal ?? 0) / maxPrimaryCount) * 100,
                        );

                        const rawTags = getSiteCollectionContext(
                          s.id,
                          s,
                          collections,
                        ).tags;
                        const dedupedTags = rawTags.filter(
                          (t) => t.toLowerCase() !== s.city.toLowerCase(),
                        );
                        const tagStr = dedupedTags.join(' · ');

                        return (
                          <tr key={s.id}
                            ref={activeSiteId === s.id ? selectedRowRef : undefined}
                            data-selected={activeSiteId === s.id}
                            onClick={() => {
                              setSelectedSiteId(s.id);
                              setRowReveal(null);
                            }}
                          >
                            <td
                              className="num rank-col"
                              style={{ color: 'var(--muted)' }}
                            >
                              {idx + 1}
                            </td>
                            <td className="sticky-col">
                              <div className="school-cell-top">
                                <span className="mobile-rank-num tabular">
                                  {idx + 1}.
                                </span>
                                <button
                                  type="button"
                                  className="school-cell-name"
                                  aria-pressed={activeSiteId === s.id}
                                  onClick={() => {
                                    setSelectedSiteId(s.id);
                                    setRowReveal(null);
                                  }}
                                  style={{
                                    appearance: 'none',
                                    border: 0,
                                    background: 'transparent',
                                    padding: 0,
                                    margin: 0,
                                    textAlign: 'left',
                                    cursor: 'pointer',
                                  }}
                                >
                                  {s.name}
                                </button>
                                {hasRank && s.usnews_rank != null && (
                                  <span className="rank-pill mobile-rank-pill">
                                    #{s.usnews_rank}
                                  </span>
                                )}
                              </div>
                              <div className="school-cell-city">
                                {profile.stateFilter
                                  ? `${s.city}, ${s.state} · ${s.control || s.group}${tagStr ? ` · ${tagStr}` : ''}`
                                  : [s.city, tagStr || s.control || s.group].filter(Boolean).join(' · ')}
                              </div>
                            </td>
                            {showState && <td className="col-state">{s.state}</td>}
                            {showExternalRank && (
                              <td className="num col-rank-ext">
                                {s.usnews_rank != null
                                  ? `#${s.usnews_rank}`
                                  : '—'}
                              </td>
                            )}
                            <td className="num col-primary-metric">
                              <div className="mini-bar-cell">
                                <strong style={{ color: 'var(--text)' }}>
                                  {formatQueryResult(primary)}
                                </strong>
                                {primaryVal !== null && !isTimeMeasure && primaryQuery.measure !== 'ratio' && <div
                                  className="mini-bar-track"
                                  aria-hidden="true"
                                >
                                  <div
                                    className="mini-bar-fill"
                                    style={{ width: `${barPct}%` }}
                                  />
                                </div>}
                              </div>
                            </td>
                            {customColumns.map((c,i) => <td key={c.id} className="num col-custom-metric">{formatQueryResult(customResults.get(s.id)?.[i] ?? evaluate(s,c.query))}</td>)}
                            {requirements.length > 0 && <td className="col-requirements" title={requirementResults.get(s.id)?.checks.map(c => `${getLensDescriptor(c.requirement.lens).shortLabel}: ${formatAnalyticalValue(c.result)} (${c.status})`).join(' \u00b7 ')} data-result={requirementResults.get(s.id)?.status}>{requirementResults.get(s.id)?.status === 'pass' ? 'Match' : requirementResults.get(s.id)?.status === 'fail' ? 'Fail' : 'Unknown'}</td>}
                            {showBoundary && <td className="num col-reference-metric">
                              {getExactLensCountForSite(s, lens, 'border_10m', groupMetrics)?.toLocaleString() ?? '—'}
                            </td>}
                            {showMeals && <td className="num">
                              {strictVal?.toLocaleString() ?? '—'}
                            </td>}
                            {showPoint && <td className="num col-reference-metric">
                              {centerVal?.toLocaleString() ?? '—'}
                            </td>}
                            {showBubble && <td className="num col-bubble-ratio">
                              {formatBubbleRatio(s, lens, groupMetrics)}
                            </td>}
                            {showPer1k && (
                              <td className="num">
                                {per1k !== null ? per1k.toFixed(1) : '—'}
                              </td>
                            )}
                            {showIndie && <td className="num">
                              {s.indie_pct_10m.toFixed(1)}%
                            </td>}
                            {show15 && <td className="num">
                              {border15Val?.toLocaleString() ?? '—'}
                            </td>}

                          </tr>
                        );
                      })
                    )}
                  </tbody>
                </table>
              </div>
            </section>
              {workspaceMode === 'split' && <WorkspaceSplitHandle container={workspaceRef} value={tableShare} onChange={setTableShare} />}
            {/* Overview Map + Interactive SVG Scatter Plot Studio */}
            {workspaceMode !== 'table' && <Panel className="rankings-visual-panel">
              <div className="card-header-row rankings-panel-header">
                <div>
                  <h2 className="card-title" title={studioTitle}>Visualization</h2>
                  <p className="card-subtitle" title={`Explore geographic density across ${regionLabel} or correlate walkability against other metrics`}>
                    {profile.title} · {lensDesc.shortLabel}
                  </p>
                </div>

                <div className="rankings-panel-actions">
                <div
                  className="nav-tabs"
                  role="tablist"
                  aria-label="Studio mode"
                >
                  <button
                    type="button"
                    role="tab"
                    className="nav-tab"
                    aria-selected={studioMode === 'map'}
                    onClick={() => setStudioMode('map')}
                  >
                    <Globe size={14} />
                    <span>Map</span>
                  </button>
                  <button
                    type="button"
                    role="tab"
                    className="nav-tab"
                    aria-selected={studioMode === 'scatter'}
                    onClick={() => setStudioMode('scatter')}
                  >
                    <ScatterChart size={14} />
                    <span>Scatter</span>
                  </button>
                </div>
                <PaneExpandButton expanded={workspaceMode === 'visual'} paneName="visualization" onClick={() => focusPanel('visual')} />
                </div>
              </div>

              {studioMode === 'map' ? (
                <UsCampusMap
                  sites={filteredSites}
                  metric={mapMetric}
                  onChangeMetric={setMapMetric}
                  theme={theme}
                  profile={profile}
                  lens={lens}
                  groupMetrics={groupMetrics}
                  lunchBellActive={lunchBellActive}
                  primaryHorizon={primaryHorizon}
                  selectedSiteId={activeSiteId}
                  onSelectSite={selectFromVisualization}
                />
              ) : (
                <ScatterStudio
                  sites={filteredSites}
                  xMetric={xMetric}
                  yMetric={yMetric}
                  scaleMode={scaleMode}
                  onChangeX={setXMetric}
                  onChangeY={setYMetric}
                  onChangeScaleMode={setScaleMode}
                  theme={theme}
                  profile={profile}
                  lens={lens}
                  groupMetrics={groupMetrics}
                  lunchBellActive={lunchBellActive}
                  primaryHorizon={primaryHorizon}
                  selectedSiteId={activeSiteId}
                  onSelectSite={selectFromVisualization}
                />
              )}
            </Panel>}

              </div>
              {selectedSite && <section className="rankings-site-inspector" aria-label="Selected site" aria-live="polite">
                <div className="rankings-inspector-identity">
                  <strong>{selectedSite.name}</strong>
                  <span>{selectedSite.city}, {selectedSite.state}{(selectedSite.control || selectedSite.group) ? ` · ${selectedSite.control || selectedSite.group}` : ''}{profile.rank && selectedSite.usnews_rank != null ? ` · ${profile.rank.source} #${selectedSite.usnews_rank}` : ''}</span>
                </div>
                <div className="rankings-inspector-metrics">
                  {inspectorMetrics.map((metric, i) => <div key={i} title={metric.label}><strong>{metric.value}</strong><span>{metric.label}</span></div>)}
                </div>
                <div className="rankings-inspector-actions">
                  <Button type="button"  onClick={() => handleExploreSite(selectedSite.id)}><ExternalLink size={13} /> Explore</Button>
                  <Button type="button"  data-active={compareIds.includes(selectedSite.id)} onClick={() => onToggleCompare(selectedSite.id)}>
                    {compareIds.includes(selectedSite.id) ? <Check size={13} /> : <Plus size={13} />}
                    {compareIds.includes(selectedSite.id) ? 'Compared' : 'Compare'}
                  </Button>
                  <Button type="button" className="rankings-inspector-close" aria-label="Clear selected site" title="Clear selection" onClick={() => {setSelectedSiteId(null); setRowReveal(null);}}><X size={14} /></Button>
                </div>
              </section>}
            </div>
          </>
        )}
    </AnalysisWorkspace>
  );
};
