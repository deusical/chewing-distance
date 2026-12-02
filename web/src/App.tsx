import { lowerIsBetter, measurementQuery } from './utils/metricEngine';
import { fetchArrivalMetrics } from './services/arrivalMetricsLoader';
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { CatalogStatus, MissingPlace } from './components/CatalogStatus';
import { DEFAULT_WALK_MPS } from './engine/router';
import { CommandModal } from './components/CommandModal';
import { CompareView } from './components/CompareView';
import { ExplorerView } from './components/ExplorerView';
import { RankingsView } from './components/RankingsView';
import { TopNav } from './components/TopNav';
import {
  fetchCollections,
  fetchCurves,
  fetchGroupMetrics,
  fetchSiteIndex,
  fetchTypeMetrics,
  getInitialCollections,
  getInitialGroupMetrics,
  getInitialTypeMetrics,
  pendingCurveCollections,
} from './services/siteLoader';
import {
  getCollectionProfile,
  getSiteCollectionId,
} from './utils/collections';
import { lensNeedsTypeMetrics, rankingsExplorerMeasurement, getPrimaryMeasurementResult, type PrimaryMeasurement } from './utils/metrics';
import {
  getLensDescriptor,
  lensToLegacyCatMode,
  normalizeLens,
} from './utils/taxonomy';
import {
  buildUrlSearch,
  MAX_COMPARE_SITES,
  parseUrlState,
  resolveAvailableSiteId,
  toggleCompareSelection,
  type UrlAppState,
} from './utils/urlState';
import type {
  CollectionId,
  CollectionsManifest,
  NormalizedGroupMetrics,
  SiteIndexResponse,
  ThemeMode,
} from './types/data';

function loadInitialTheme(): ThemeMode {
  try {
    const saved = localStorage.getItem('cd_theme');
    if (saved === 'light' || saved === 'dark') return saved;
  } catch {
    // Ignore blocked storage
  }
  return 'dark';
}

export const App: React.FC = () => {
  const [indexData, setIndexData] = useState<SiteIndexResponse | null>(null);
  const [indexError, setIndexError] = useState<string | null>(null);
  const [catalogAttempt, setCatalogAttempt] = useState(0);
  const [groupAttempt, setGroupAttempt] = useState(0);
  const [groupStatus, setGroupStatus] = useState<'loading' | 'ready' | 'unavailable'>('loading');
  const [collections, setCollections] = useState<CollectionsManifest>(() =>
    getInitialCollections(),
  );
  const [groupMetrics, setGroupMetrics] = useState<NormalizedGroupMetrics>(() => ({
    ...getInitialGroupMetrics(),
    typeMetrics: getInitialTypeMetrics(),
  }));

  const [urlState, setUrlState] = useState<UrlAppState>(() =>
    parseUrlState(window.location.search),
  );
  const [theme, setTheme] = useState<ThemeMode>(loadInitialTheme);
  const [cmdOpen, setCmdOpen] = useState<boolean>(false);

  const isPopStateRef = useRef<boolean>(false);
  const prevNavKeyRef = useRef<string>(
    `${urlState.view}:${urlState.siteId}:${urlState.collection}`,
  );

  // Apply theme attribute & persist
  useEffect(() => {
    document.documentElement.setAttribute('data-theme', theme);
    try {
      localStorage.setItem('cd_theme', theme);
    } catch {
      // Ignore blocked storage
    }
  }, [theme]);

  // Load the published site index and collections; the app needs both. A catalog
  // release first loads curves for the places this URL shows, then the rest.
  const urlStateRef = useRef(urlState);
  urlStateRef.current = urlState;
  useEffect(() => {
    let active = true;
    Promise.all([fetchSiteIndex(), fetchCollections()])
      .then(async ([index, cols]) => {
        const s = urlStateRef.current;
        const shown = new Set([s.siteId, s.rankingsSelectedSite ?? '', ...s.compareIds]);
        for (const site of index.sites) {
          if (site.collection === s.collection || site.collections?.includes(s.collection)) shown.add(site.id);
        }
        const ready = await fetchCurves(pendingCurveCollections(shown));
        if (!active) return;
        setCollections(cols);
        setIndexData(ready);
        for (const collection of pendingCurveCollections()) {
          fetchCurves([collection])
            .then(next => { if (active) setIndexData(next); })
            .catch(() => { /* Those places show unavailable measurements until reload. */ });
        }
      })
      .catch((err: unknown) => {
        if (active) setIndexError(
          err instanceof Error && err.message ? err.message : 'Failed to load site data',
        );
      });
    return () => { active = false; };
  }, [catalogAttempt]);

  const retryCatalog = useCallback(() => {
    setIndexError(null);
    setGroupStatus('loading');
    setCatalogAttempt(attempt => attempt + 1);
  }, []);

  const retryGroups = useCallback(() => {
    setGroupStatus('loading');
    setGroupAttempt(attempt => attempt + 1);
  }, []);

  useEffect(() => {
    let active = true;
    fetchGroupMetrics().then((gm) => {
      if (!active) return;
      setGroupMetrics((prev) => ({ ...gm, typeMetrics: prev.typeMetrics, arrivalMetrics: prev.arrivalMetrics }));
      setGroupStatus(gm.fromRemote ? 'ready' : 'unavailable');
    });
    return () => { active = false; };
  }, [groupAttempt, catalogAttempt]);

  // metrics_types.json (~72 KB gzip) is only needed once a selection contains a leaf type and
  // a national view (Rankings, Compare, or the command palette's campus counts) is showing it.
  const typeMetricsNeeded = (lensNeedsTypeMetrics(urlState.lens) && (urlState.view !== 'map' || cmdOpen)) ||
    (urlState.view === 'rankings' && (urlState.rankingsRequirements.some(r => lensNeedsTypeMetrics(r.lens)) || urlState.rankingsCustomColumns.some(c => lensNeedsTypeMetrics(c.query.lens))));
  const typeMetricsStatus = groupMetrics.typeMetrics?.status ?? 'idle';
  const loadTypeMetrics = useCallback((retry: boolean) => {
    setGroupMetrics((prev) => ({
      ...prev,
      typeMetrics: { status: 'loading', bySite: {} },
    }));
    fetchTypeMetrics({ retry }).then((typeMetrics) =>
      setGroupMetrics((prev) => ({ ...prev, typeMetrics })),
    );
  }, []);
  useEffect(() => {
    if (typeMetricsNeeded && typeMetricsStatus === 'idle') loadTypeMetrics(false);
  }, [typeMetricsNeeded, typeMetricsStatus, loadTypeMetrics]);

  // Rankings requests the optional index only for measurements that benefit from it.
  const arrivalRequestRef = useRef(false);
  const loadArrivalMetrics = useCallback(() => {
    if (arrivalRequestRef.current) return;
    arrivalRequestRef.current = true;
    setGroupMetrics(prev => ({ ...prev, arrivalMetrics: { status: 'loading', bySite: {} } }));
    fetchArrivalMetrics().then(arrivalMetrics => {
      setGroupMetrics(prev => ({ ...prev, arrivalMetrics }));
    }).finally(() => { arrivalRequestRef.current = false; });
  }, []);

  // Browser Back / Forward support
  useEffect(() => {
    const onPopState = () => {
      isPopStateRef.current = true;
      setUrlState(parseUrlState(window.location.search));
    };
    window.addEventListener('popstate', onPopState);
    return () => window.removeEventListener('popstate', onPopState);
  }, []);

  const sites = useMemo(() => indexData?.sites ?? [], [indexData]);
  const availableSiteIds = useMemo(
    () => new Set(sites.map((s) => s.id)),
    [sites],
  );

  // Normalize legacy/canonical 4-slug aliases on both siteId and compareIds once index loads
  useEffect(() => {
    if (availableSiteIds.size === 0) return;
    setUrlState((prev) => {
      const nextSiteId = resolveAvailableSiteId(prev.siteId, availableSiteIds);
      const nextRankingsSelectedSite = prev.rankingsSelectedSite
        ? resolveAvailableSiteId(prev.rankingsSelectedSite, availableSiteIds)
        : null;
      const nextCompare = Array.from(
        new Set(
          prev.compareIds.map((id) =>
            resolveAvailableSiteId(id, availableSiteIds),
          ),
        ),
      );
      if (
        nextSiteId === prev.siteId &&
        nextRankingsSelectedSite === prev.rankingsSelectedSite &&
        nextCompare.join(',') === prev.compareIds.join(',')
      ) {
        return prev;
      }
      return {
        ...prev,
        siteId: nextSiteId,
        rankingsSelectedSite: nextRankingsSelectedSite,
        compareIds: nextCompare,
      };
    });
  }, [availableSiteIds]);

  // Sync state -> URL query params (pushState on view/site/collection jumps, replaceState on slider/filter tweaks)
  useEffect(() => {
    const navKey = `${urlState.view}:${urlState.siteId}:${urlState.collection}`;
    if (isPopStateRef.current) {
      isPopStateRef.current = false;
      prevNavKeyRef.current = navKey;
      return;
    }
    const nextSearch = buildUrlSearch(urlState);
    if (window.location.search !== nextSearch) {
      if (prevNavKeyRef.current !== navKey) {
        window.history.pushState(null, '', nextSearch);
      } else {
        window.history.replaceState(null, '', nextSearch);
      }
    }
    prevNavKeyRef.current = navKey;
  }, [urlState]);

  // Global Ctrl+K / Cmd+K / `/` shortcut for quick campus jump modal
  useEffect(() => {
    if (!indexData) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setCmdOpen((prev) => !prev);
        return;
      }
      if (e.key === '/' && !cmdOpen && !e.ctrlKey && !e.metaKey && !e.altKey) {
        const tag = (e.target as HTMLElement | null)?.tagName;
        if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
        e.preventDefault();
        setCmdOpen(true);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [cmdOpen, indexData]);

  const currentSiteSummary = useMemo(
    () => sites.find((s) => s.id === resolveAvailableSiteId(urlState.siteId, availableSiteIds)),
    [sites, urlState.siteId, availableSiteIds],
  );

  // Keep document title informative across views, collections & lenses
  useEffect(() => {
    const lensDesc = getLensDescriptor(urlState.lens);
    const colTitle = getCollectionProfile(urlState.collection, collections).title;
    if (urlState.view === 'rankings') {
      document.title =
        urlState.lens === 'food'
          ? `${colTitle} Rankings — Chewing Distance`
          : `${colTitle} ${lensDesc.shortLabel} Rankings — Chewing Distance`;
    } else if (urlState.view === 'compare') {
      document.title = 'Walkability Compare — Chewing Distance';
    } else if (currentSiteSummary) {
      document.title = `${currentSiteSummary.short_name} — Chewing Distance`;
    } else {
      document.title = 'Chewing Distance — Walking Access Explorer';
    }
  }, [urlState.view, urlState.collection, urlState.lens, currentSiteSummary]);

  const handleChangeLens = useCallback((rawLens: string) => {
    const lens = normalizeLens(rawLens);
    setUrlState((prev) => ({
      ...prev,
      lens,
      catMode: lensToLegacyCatMode(lens),
    }));
  }, []);

  const toggleCompare = useCallback((siteId: string) => {
    setUrlState((prev) => {
      const compareIds = toggleCompareSelection(prev.compareIds, siteId);
      return compareIds === prev.compareIds ? prev : { ...prev, compareIds };
    });
  }, []);

  const changeRankingsSelection = useCallback((rankingsSelectedSite: string | null) => {
    setUrlState((s) => s.rankingsSelectedSite === rankingsSelectedSite
      ? s : { ...s, rankingsSelectedSite });
  }, []);

  const jumpToExplorer = useCallback(
    (siteId: string, opts?: { lunchBell?: boolean; horizon?: PrimaryMeasurement }) => {
      setUrlState((prev) => {
        const collection = getSiteCollectionId(siteId, collections);
        const sameCollection = collection === prev.collection;
        const horizon = opts?.horizon ?? (opts?.lunchBell ? 'lunch_bell' : prev.view === 'rankings'
          ? (prev.rankingsLunchBell && getCollectionProfile(prev.collection, collections).lunchBell
            ? 'lunch_bell' : prev.rankingsHorizon) : undefined);
        const summary = sites.find(site => site.id === siteId);
        const resolved = summary && horizon ? getPrimaryMeasurementResult(summary, prev.lens, horizon, groupMetrics).value : null;
        const measurement = horizon ? rankingsExplorerMeasurement(horizon, resolved) : null;
        return {
          ...prev,
          view: 'map',
          siteId,
          collection,
          slice: sameCollection ? prev.slice : 'all',
          rankingsState: sameCollection ? prev.rankingsState : 'ALL',
          rankingsSelectedSite: sameCollection
            ? (prev.view === 'rankings' ? siteId : prev.rankingsSelectedSite)
            : null,
          rankingsQuery: sameCollection ? prev.rankingsQuery : '',
          rankingsLunchBell: sameCollection ? prev.rankingsLunchBell : false,
          originId: measurement?.originId ?? (siteId === prev.siteId ? prev.originId : ''),
          walkMins: measurement?.walkMins ?? prev.walkMins,
          lunchMode: measurement?.lunchMode ?? prev.lunchMode,
          breakMins: measurement?.lunchMode ? 40 : prev.breakMins,
          dwellMins: measurement?.lunchMode ? 15 : prev.dwellMins,
          ownershipMode: measurement ? 'all' : prev.ownershipMode,
          srcFilter: measurement ? 'all' : prev.srcFilter,
        };
      });
    },
    [collections, sites, groupMetrics],
  );

  const jumpToCollection = useCallback(
    (collection: CollectionId, slice: string = 'all') => {
      setUrlState((prev) => ({
        ...prev,
        view: 'rankings',
        collection,
        slice,
        rankingsSelectedSite: prev.collection === collection ? prev.rankingsSelectedSite : null,
        rankingsQuery: prev.collection === collection ? prev.rankingsQuery : '',
      }));
    },
    [],
  );

  const walkMps = indexData?.walk_speed_mps ?? DEFAULT_WALK_MPS;

  return (
    <div className="app-shell">
      <TopNav
        view={urlState.view}
        onChangeView={(view) => setUrlState((s) => ({ ...s, view }))}
        campusCount={sites.length}
        placesReady={indexData !== null}
        compareCount={urlState.compareIds.length}
        theme={theme}
        onToggleTheme={() =>
          setTheme((t) => (t === 'dark' ? 'light' : 'dark'))
        }
        onOpenCommandModal={() => setCmdOpen(true)}
      />

      <div
        role="status"
        aria-live="polite"
        style={urlState.compareIds.length >= MAX_COMPARE_SITES ? {
          flexShrink: 0,
          padding: '6px 12px',
          textAlign: 'center',
          fontSize: 12,
          background: 'var(--surface-1)',
          borderBottom: '1px solid var(--border)',
          color: 'var(--text-secondary)',
        } : undefined}
      >
        {urlState.compareIds.length >= MAX_COMPARE_SITES
          ? 'Compare is full (4 of 4). Remove a place before adding another.'
          : ''}
      </div>

      <div className="app-body">
        {!indexData ? (
          <CatalogStatus error={indexError} onRetry={retryCatalog} />
        ) : urlState.view === 'map' && !currentSiteSummary ? (
          <MissingPlace onFind={() => setCmdOpen(true)} onRankings={() => setUrlState(s => ({ ...s, view: 'rankings' }))} />
        ) : urlState.view === 'map' ? (
          <ExplorerView
            siteId={urlState.siteId}
            siteSummary={currentSiteSummary}
            collections={collections}
            originId={urlState.originId}
            walkMins={urlState.walkMins}
            lens={urlState.lens}
            ownershipMode={urlState.ownershipMode}
            srcFilter={urlState.srcFilter}
            lunchMode={urlState.lunchMode}
            breakMins={urlState.breakMins}
            dwellMins={urlState.dwellMins}
            showCircle={urlState.showCircle}
            theme={theme}
            walkMps={walkMps}
            inCompare={urlState.compareIds.includes(urlState.siteId)}
            onChangeOrigin={(originId) =>
              setUrlState((s) => ({ ...s, originId }))
            }
            onChangeWalkMins={(walkMins) =>
              setUrlState((s) => ({ ...s, walkMins }))
            }
            onChangeLens={handleChangeLens}
            onChangeOwnership={(ownershipMode) =>
              setUrlState((s) => ({ ...s, ownershipMode }))
            }
            onChangeSrcFilter={(srcFilter) =>
              setUrlState((s) => ({ ...s, srcFilter }))
            }
            onChangeLunchMode={(lunchMode) =>
              setUrlState((s) => ({ ...s, lunchMode }))
            }
            onChangeBreakMins={(breakMins) =>
              setUrlState((s) => ({ ...s, breakMins }))
            }
            onChangeDwellMins={(dwellMins) =>
              setUrlState((s) => ({ ...s, dwellMins }))
            }
            onChangeShowCircle={(showCircle) =>
              setUrlState((s) => ({ ...s, showCircle }))
            }
            onToggleCompare={toggleCompare}
            onOpenCommandModal={() => setCmdOpen(true)}
            onJumpToCollection={jumpToCollection}
          />
        ) : urlState.view === 'rankings' ? (
          <RankingsView
            sites={sites}
            collections={collections}
            groupMetrics={groupMetrics}
            groupStatus={groupStatus}
            onRetryGroupMetrics={retryGroups}
            theme={theme}
            compareIds={urlState.compareIds}
            collection={urlState.collection}
            slice={urlState.slice}
            lens={urlState.lens}
            lunchBellActive={urlState.rankingsLunchBell}
            horizon={urlState.rankingsHorizon}
            requirements={urlState.rankingsRequirements}
            customColumns={urlState.rankingsCustomColumns}
            requirementFilter={urlState.rankingsRequirementFilter}
            onChangeRequirements={(rankingsRequirements) => setUrlState(s => ({ ...s, rankingsRequirements, rankingsRequirementFilter: rankingsRequirements.length ? s.rankingsRequirementFilter : 'all' }))}
            onChangeCustomColumns={(rankingsCustomColumns) => setUrlState(s => ({ ...s, rankingsCustomColumns, ...(s.rankingsSort.startsWith('custom:') && !rankingsCustomColumns.some(c => `custom:${c.id}` === s.rankingsSort) ? { rankingsSort: 'border_10m_broad' as const, rankingsSortAsc: lowerIsBetter(measurementQuery(s.lens, s.rankingsHorizon)) } : {}) }))}
            onChangeRequirementFilter={(rankingsRequirementFilter) => setUrlState(s => ({ ...s, rankingsRequirementFilter }))}
            stateFilter={urlState.rankingsState}
            studioMode={urlState.rankingsStudio}
            selectedSiteId={urlState.rankingsSelectedSite}
            searchQuery={urlState.rankingsQuery}
            workspaceMode={urlState.rankingsLayout === 'auto' ? undefined : urlState.rankingsLayout}
            onChangeSelectedSite={changeRankingsSelection}
            onChangeSearchQuery={(rankingsQuery) =>
              setUrlState((s) => ({ ...s, rankingsQuery }))
            }
            onChangeWorkspaceMode={(rankingsLayout) =>
              setUrlState((s) => ({ ...s, rankingsLayout }))
            }
            mapMetric={urlState.rankingsMapMetric}
            xMetric={urlState.rankingsX}
            yMetric={urlState.rankingsY}
            scaleMode={urlState.rankingsScale}
            sortCol={urlState.rankingsSort}
            sortAsc={urlState.rankingsSortAsc}
            onChangeCollection={(collection) =>
              setUrlState((s) => ({
                ...s,
                collection,
                slice: 'all',
                rankingsState: 'ALL',
                rankingsSelectedSite: null,
                rankingsQuery: '',
                rankingsLunchBell: getCollectionProfile(collection, collections).lunchBell
                  ? s.rankingsLunchBell
                  : false,
              }))
            }
            onChangeSlice={(slice) => setUrlState((s) => ({ ...s, slice }))}
            onChangeLens={handleChangeLens}
            onChangeLunchBell={(rankingsLunchBell) =>
              setUrlState((s) => ({ ...s, rankingsLunchBell }))
            }
            onChangeHorizon={(rankingsHorizon) =>
              setUrlState((s) => ({ ...s, rankingsHorizon, rankingsLunchBell: false }))
            }
            onChangeStateFilter={(rankingsState) =>
              setUrlState((s) => ({ ...s, rankingsState }))
            }
            onChangeStudioMode={(rankingsStudio) =>
              setUrlState((s) => ({ ...s, rankingsStudio }))
            }
            onChangeMapMetric={(rankingsMapMetric) =>
              setUrlState((s) => ({ ...s, rankingsMapMetric }))
            }
            onChangeXMetric={(rankingsX) =>
              setUrlState((s) => ({ ...s, rankingsX }))
            }
            onChangeYMetric={(rankingsY) =>
              setUrlState((s) => ({ ...s, rankingsY }))
            }
            onChangeScaleMode={(rankingsScale) =>
              setUrlState((s) => ({ ...s, rankingsScale }))
            }
            onChangeSort={(rankingsSort, rankingsSortAsc) =>
              setUrlState((s) => ({ ...s, rankingsSort, rankingsSortAsc }))
            }
            onRetryTypeMetrics={() => loadTypeMetrics(true)}
            onLoadArrivalMetrics={loadArrivalMetrics}
            onExploreSite={jumpToExplorer}
            onToggleCompare={toggleCompare}
          />
        ) : (
          <CompareView
            sites={sites}
            collections={collections}
            groupMetrics={groupMetrics}
            compareIds={urlState.compareIds}
            originMode={urlState.compareOriginMode}
            lens={urlState.lens}
            walkMps={walkMps}
            scaleMode={urlState.compareScale}
            compareMode={urlState.compareMode}
            compareWalkMins={urlState.compareWalkMins}
            theme={theme}
            onSetCompareIds={(compareIds) =>
              setUrlState((s) => compareIds.length <= MAX_COMPARE_SITES
                ? { ...s, compareIds: [...new Set(compareIds)] }
                : s)
            }
            onChangeOriginMode={(compareOriginMode) =>
              setUrlState((s) => ({ ...s, compareOriginMode }))
            }
            onChangeLens={handleChangeLens}
            onChangeScaleMode={(compareScale) =>
              setUrlState((s) => ({ ...s, compareScale }))
            }
            onChangeCompareMode={(compareMode) =>
              setUrlState((s) => ({ ...s, compareMode }))
            }
            onChangeCompareWalkMins={(compareWalkMins) =>
              setUrlState((s) => ({ ...s, compareWalkMins }))
            }
            onOpenOnMap={(siteId, originMode, nextLens, walkMins) => {
              const norm = normalizeLens(nextLens);
              setUrlState((s) => {
                const collection = getSiteCollectionId(siteId, collections);
                const sameCollection = collection === s.collection;
                return {
                  ...s,
                  view: 'map',
                  siteId,
                  collection,
                  slice: sameCollection ? s.slice : 'all',
                  rankingsState: sameCollection ? s.rankingsState : 'ALL',
                  rankingsSelectedSite: sameCollection ? s.rankingsSelectedSite : null,
                  rankingsQuery: sameCollection ? s.rankingsQuery : '',
                  rankingsLunchBell: sameCollection ? s.rankingsLunchBell : false,
                  lunchMode: false,
                  walkMins: walkMins ?? s.walkMins,
                  originId: originMode === 'border'
                    ? 'border:__first__'
                    : 'point:__first__',
                  lens: norm,
                  catMode: lensToLegacyCatMode(norm),
                };
              });
            }}
          />
        )}
      </div>

      <CommandModal
        open={cmdOpen}
        sites={sites}
        collections={collections}
        groupMetrics={groupMetrics}
        lens={urlState.lens}
        currentSiteId={urlState.siteId}
        compareIds={urlState.compareIds}
        onClose={() => setCmdOpen(false)}
        onSelectSite={jumpToExplorer}
        onToggleCompare={toggleCompare}
        onSelectLens={handleChangeLens}
      />
    </div>
  );
};
