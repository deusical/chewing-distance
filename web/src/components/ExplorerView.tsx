import { Button, Field, Select } from './ui/Controls';
import { AnchoredPopover } from './ui/Overlays';
import { WorkspaceSplitHandle } from './WorkspaceControls';
import { observeSettledWorkspaceSize } from '../utils/workspaceResize';
import React, {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import L from 'leaflet';
import 'leaflet/dist/leaflet.css';
import {
  Check,
  ChevronDown,
  ChartColumn,
  ChevronUp,
  Clock,
  Compass,
  Focus,
  Info,
  List,
  Loader2,
  Map as MapIcon,
  Plus,
  Rows2,
  Search,
  ShieldAlert,
  SlidersHorizontal,
  X,
  ChevronRight,
} from 'lucide-react';
import {
  buildRouteToPoi,
  computeIsoRingContours,
  computeLunchBellBudget,
  DEFAULT_WALK_MPS,
  evaluatePois,
  poiWalkSeconds,
  resolveOrigin,
  runDijkstra,
  snapPoint,
} from '../engine/router';
import { fetchSiteBundle, getCachedSite } from '../services/siteLoader';
import {
  getCollectionProfile,
  getSiteCollectionContext,
} from '../utils/collections';
import {
  getLensDescriptor,
  getTypeByCode,
  inferV2PoiTypeCode,
  TAXONOMY_DOMAINS,
} from '../utils/taxonomy';
import {
  formatCustomOriginId,
  parseCustomOriginCoords,
} from '../utils/urlState';
import { buildReachabilityNetworkSegments } from '../utils/mapReachability';
import { makeBasemapGroup, readCssToken } from '../utils/mapVisuals';
import { LensPicker } from './LensPicker';
import { ExplorerDestinationRow } from './ExplorerDestinationRow';
import { ExplorerInsights } from './ExplorerInsights';
import { getDomainCoverage } from '../utils/domainCoverage';
import { buildMix, detourStats, nearestMinutes, peerPhrase, peerStats, typicalGroupShares } from '../utils/insights';
import type {
  BasemapMode,
  CollectionId,
  CollectionsManifest,
  CustomOriginPin,
  DijkstraResult,
  EvaluatedPoi,
  IndexedSite,
  LatLon,
  NormalizedGroupMetrics,
  OwnershipMode,
  ResolvedOrigin,
  SiteSummary,
  SourceFilter,
  ThemeMode,
} from '../types/data';

const WALK_PRESETS = [5, 10, 15, 20, 25];
/** Keep in step with the panel's slide in app.css. */
const INSIGHTS_SLIDE_MS = 260;
const INSIGHTS_PANEL_PX = 340;
/** Matches the phone layout in app.css, where Insights is its own pane. */
const NARROW_QUERY = '(max-width: 960px)';

export interface ExplorerViewProps {
  siteId: string;
  siteSummary: SiteSummary | undefined;
  collections: CollectionsManifest;
  originId: string;
  walkMins: number;
  lens: string;
  ownershipMode: OwnershipMode;
  srcFilter: SourceFilter;
  lunchMode: boolean;
  breakMins: number;
  dwellMins: number;
  showCircle: boolean;
  theme: ThemeMode;
  walkMps: number;
  inCompare: boolean;
  insightsOpen: boolean;
  sites: readonly SiteSummary[];
  groupMetrics: NormalizedGroupMetrics | null;
  onChangeInsights: (open: boolean) => void;
  onChangeOrigin: (originId: string) => void;
  onChangeWalkMins: (mins: number) => void;
  onChangeLens: (lens: string) => void;
  onChangeOwnership: (own: OwnershipMode) => void;
  onChangeSrcFilter: (src: SourceFilter) => void;
  onChangeLunchMode: (enabled: boolean) => void;
  onChangeBreakMins: (mins: number) => void;
  onChangeDwellMins: (mins: number) => void;
  onChangeShowCircle: (show: boolean) => void;
  onToggleCompare: (siteId: string) => void;
  onOpenCommandModal: () => void;
  onJumpToCollection?: (collection: CollectionId, slice?: string) => void;
}

function matchesDestinationQuery(item: EvaluatedPoi, query: string): boolean {
  const q = query.trim().toLowerCase();
  if (!q) return true;
  const p = item.poi;
  return [p.name, p.addr, p.cuisine, getTypeByCode(p.t)?.label, p.tag]
    .some((value) => value?.toLowerCase().includes(q));
}

function tooltipText(text: string): HTMLElement {
  const content = document.createElement('span');
  content.textContent = text;
  return content;
}

export const ExplorerView: React.FC<ExplorerViewProps> = ({
  siteId,
  siteSummary,
  collections,
  originId,
  walkMins,
  lens,
  ownershipMode,
  srcFilter,
  lunchMode,
  breakMins,
  dwellMins,
  showCircle,
  theme,
  walkMps = DEFAULT_WALK_MPS,
  inCompare,
  insightsOpen,
  sites,
  groupMetrics,
  onChangeInsights,
  onChangeOrigin,
  onChangeWalkMins,
  onChangeLens,
  onChangeOwnership,
  onChangeSrcFilter,
  onChangeLunchMode,
  onChangeBreakMins,
  onChangeDwellMins,
  onChangeShowCircle,
  onToggleCompare,
  onOpenCommandModal,
  onJumpToCollection,
}) => {
  const [loadedSite, setSite] = useState<IndexedSite | null>(
    () => getCachedSite(siteId) ?? null,
  );
  const site = loadedSite?.id.toLowerCase() === siteId.trim().toLowerCase() ? loadedSite : null;
  const [retryCount, setRetryCount] = useState(0);
  const loadScope = JSON.stringify([siteId, lens, retryCount]);
  const [bundleLoad, setBundleLoad] = useState<{
    scope: string; status: 'loading' | 'ready' | 'error'; error?: string;
  }>({ scope: loadScope, status: 'loading' });
  const loadingSite = bundleLoad.scope !== loadScope || bundleLoad.status === 'loading';
  const loadError = bundleLoad.scope === loadScope && bundleLoad.status === 'error'
    ? bundleLoad.error ?? 'Walking data unavailable' : null;
  const dataReady = !loadingSite && !loadError && site !== null;
  const [customOrigin, setCustomOrigin] = useState<CustomOriginPin | null>(null);
  const [basemap, setBasemap] = useState<BasemapMode>(
    theme === 'light' ? 'streets' : 'dark',
  );
  const [venueQuery, setVenueQuery] = useState('');
  const [requestedPoiId, setSelectedPoiId] = useState<string | null>(null);
  const [dirTab, setDirTab] = useState<'reachable' | 'traps'>('reachable');
  const [visibleCount, setVisibleCount] = useState<number>(200);

  // Multi-device responsive layout & progressive disclosure state (<= 960px contract)
  const [mobilePane, setMobilePane] = useState<'split' | 'map' | 'list' | 'insights'>(
    () => (insightsOpen && window.innerWidth <= 960 ? 'insights' : 'split'));
  const [filtersOpen, setFiltersOpen] = useState<boolean>(false);
  const [secondaryOpen, setSecondaryOpen] = useState<boolean>(false);
  const [legendOpen, setLegendOpen] = useState<boolean>(false);

  const prevSiteIdRef = useRef<string>(siteId);
  const workspaceRef = useRef<HTMLDivElement>(null);
  const [workspaceWidth, setWorkspaceWidth] = useState(() => window.innerWidth);
  const [preferredSidebarWidth, setPreferredSidebarWidth] = useState<number | null>(null);
  // Preserve the compact desktop default and leave room for map controls.
  const defaultSidebarWidth = workspaceWidth <= 1200 ? 375 : 425;
  const maxSidebarWidth = Math.max(375, Math.min(720, workspaceWidth - 480));
  const sidebarWidth = Math.min(maxSidebarWidth, preferredSidebarWidth ?? defaultSidebarWidth);
  useLayoutEffect(() => {
    const workspace = workspaceRef.current;
    if (!workspace) return;
    const measure = () => setWorkspaceWidth(workspace.clientWidth);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(workspace);
    return () => observer.disconnect();
  }, []);
  const sidebarRef = useRef<HTMLElement>(null);
  const sidebarControlsRef = useRef<HTMLDivElement>(null);
  const [preferredControlsHeight, setPreferredControlsHeight] = useState<number | null>(null);
  const [sidebarSize, setSidebarSize] = useState({ height: 0, controls: 0 });
  useLayoutEffect(() => {
    const sidebar = sidebarRef.current;
    const controls = sidebarControlsRef.current;
    if (!sidebar || !controls) return;
    const measure = () => {
      if (sidebar.clientHeight === 0) return;
      const next = { height: sidebar.clientHeight, controls: controls.offsetHeight };
      setSidebarSize(previous => previous.height === next.height && previous.controls === next.controls ? previous : next);
    };
    measure();
    return observeSettledWorkspaceSize([sidebar, controls], measure);
  }, []);
  // Reserve the shared divider, search header and one scrollable result row.
  const resultsReserve = 110;
  const maxControlsHeight = Math.max(0, sidebarSize.height - resultsReserve);
  const minControlsHeight = Math.min(64, Math.floor(maxControlsHeight * 0.6));
  const mapHostRef = useRef<HTMLDivElement>(null);
  const directoryRef = useRef<HTMLDivElement>(null);
  const selectedRowRef = useRef<HTMLDivElement>(null);
  const [reveal, setReveal] = useState<{ id: string; focus?: boolean } | null>(null);
  const mapRef = useRef<L.Map | null>(null);
  const canvasRef = useRef<L.Canvas | null>(null);
  const tileGroupRef = useRef<L.LayerGroup | null>(null);
  const layersRef = useRef<{
    context: L.LayerGroup;
    network: L.LayerGroup;
    origin: L.LayerGroup;
    poi: L.LayerGroup;
    route: L.LayerGroup;
  } | null>(null);
  const lastCenteredSiteRef = useRef<string | null>(null);
  const pendingInitialFitRef = useRef<(() => void) | null>(null);
  const resizeFitRef = useRef<(() => void) | null>(null);
  const fitCurrentWalkRef = useRef<(() => void) | null>(null);
  const fitButtonRef = useRef<HTMLButtonElement>(null);
  const activeSiteRef = useRef<IndexedSite | null>(null);
  activeSiteRef.current = dataReady ? site : null;

  const selectedPoiIdRef = useRef<string | null>(null);

  const onChangeOriginRef = useRef(onChangeOrigin);
  onChangeOriginRef.current = onChangeOrigin;

  const walkMpsRef = useRef(walkMps);
  walkMpsRef.current = walkMps;

  const effectiveWalkMins = lunchMode
    ? computeLunchBellBudget(breakMins, dwellMins)
    : walkMins;

  const activeLensDesc = useMemo(() => getLensDescriptor(lens), [lens]);

  const collectionCtx = useMemo(
    () => getSiteCollectionContext(siteId, siteSummary, collections),
    [siteId, siteSummary, collections],
  );

  // Don't reframe a changed walking query on subsequent layout resizes.
  useEffect(() => {
    resizeFitRef.current = null;
  }, [siteId, originId, effectiveWalkMins, walkMps, showCircle, lens, ownershipMode, srcFilter]);

  // Sync basemap automatically when global theme flips (unless user chose satellite)
  useEffect(() => {
    setBasemap((prev) => {
      if (prev === 'satellite') return prev;
      return theme === 'light' ? 'streets' : 'dark';
    });
  }, [theme]);

  // Lazy-load campus bundle + per-domain POI shards on `siteId` or `lens` change
  useEffect(() => {
    let cancelled = false;
    const isSiteChange = prevSiteIdRef.current !== siteId;
    if (isSiteChange) {
      prevSiteIdRef.current = siteId;
      selectedPoiIdRef.current = null;
      setSelectedPoiId(null);
    }

    const cached = getCachedSite(siteId);
    if (isSiteChange) {
      setSite(cached ?? null);
    }
    setBundleLoad({ scope: loadScope, status: 'loading' });

    fetchSiteBundle(siteId, lens, { summary: siteSummary })
      .then((loaded) => {
        if (cancelled) return;
        setSite((prev) => (prev === loaded ? prev : loaded));
        setBundleLoad({ scope: loadScope, status: 'ready' });
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        setBundleLoad({ scope: loadScope, status: 'error',
          error: err instanceof Error ? err.message : 'Failed to load walking data' });
      });

    return () => {
      cancelled = true;
    };
  }, [siteId, lens, siteSummary, loadScope]);

  // Normalize originId when switching to a campus where previous originId doesn't exist
  useEffect(() => {
    if (!site || site.id.toLowerCase() !== siteId.trim().toLowerCase()) return;
    if (parseCustomOriginCoords(originId) !== null) return;
    if (originId === 'custom' && customOrigin?.siteKey === site.id) return;
    if (originId === 'border:__first__' && site.border_origins[0]) {
      onChangeOrigin(`border:${site.border_origins[0].id}`);
      return;
    }
    if (originId === 'point:__first__' && site.point_presets[0]) {
      onChangeOrigin(`point:${site.point_presets[0].id}`);
      return;
    }
    if (originId.startsWith('border:')) {
      const bid = originId.slice(7);
      if (site.bordersById[bid]) return;
    } else if (originId.startsWith('point:')) {
      const pid = originId.slice(6);
      if (site.presetsById[pid]) return;
    }
    const fallback =
      site.id === 'uc_berkeley' && site.presetsById['sather_gate']
        ? 'point:sather_gate'
        : site.border_origins[0]
          ? `border:${site.border_origins[0].id}`
          : site.point_presets[0]
            ? `point:${site.point_presets[0].id}`
            : '';
    if (fallback && fallback !== originId) {
      onChangeOrigin(fallback);
    }
  }, [site, siteId, originId, customOrigin, onChangeOrigin]);

  // Initialize Leaflet Canvas Map once
  useEffect(() => {
    const el = mapHostRef.current;
    if (!el || mapRef.current) return;

    const renderer = L.canvas({ padding: 0.4 });
    const map = L.map(el, {
      center: site?.center ?? [37.87206, -122.2585],
      zoom: site?.default_zoom ?? 15,
      zoomSnap: 0.25,
      maxZoom: 20,
      renderer,
      zoomControl: true,
    });

    const initialTiles = makeBasemapGroup(basemap).addTo(map);
    const context = L.layerGroup().addTo(map);
    const network = L.layerGroup().addTo(map);
    const origin = L.layerGroup().addTo(map);
    const poi = L.layerGroup().addTo(map);
    const route = L.layerGroup().addTo(map);

    map.on('click', (ev: L.LeafletMouseEvent) => {
      if (selectedPoiIdRef.current !== null) {
        selectedPoiIdRef.current = null;
        setSelectedPoiId(null);
        layersRef.current?.route.clearLayers();
        return;
      }
      const curSite = activeSiteRef.current;
      if (!curSite) return;
      const nextOriginId = formatCustomOriginId(ev.latlng.lat, ev.latlng.lng);
      const parsed = parseCustomOriginCoords(nextOriginId);
      const pinLat = parsed ? parsed.lat : ev.latlng.lat;
      const pinLon = parsed ? parsed.lon : ev.latlng.lng;
      const snapped = snapPoint(curSite, pinLat, pinLon, walkMpsRef.current);
      setCustomOrigin({ siteKey: curSite.id, ...snapped });
      onChangeOriginRef.current(nextOriginId);
    });

    mapRef.current = map;
    canvasRef.current = renderer;
    tileGroupRef.current = initialTiles;
    layersRef.current = { context, network, origin, poi, route };

    // Any explicit camera movement (including a selected venue pan) ends
    // responsive auto-framing. Programmatic fits re-arm it after completion.
    map.on('movestart zoomstart', () => { resizeFitRef.current = null; });
    const stopObserving = observeSettledWorkspaceSize([el], () => {
      if (el.clientWidth < 100 || el.clientHeight < 100) return;
      map.invalidateSize({ pan: true, animate: false });
      (pendingInitialFitRef.current ?? resizeFitRef.current)?.();
    });

    return () => {
      stopObserving();
      // Remove vector paths before Leaflet tears down the shared renderer.
      Object.values({ context, network, origin, poi, route }).forEach((layer) => layer.clearLayers());
      map.remove();
      mapRef.current = null;
      canvasRef.current = null;
      tileGroupRef.current = null;
      layersRef.current = null;
      lastCenteredSiteRef.current = null;
      pendingInitialFitRef.current = null;
      resizeFitRef.current = null;
      fitCurrentWalkRef.current = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Swap basemap tiles cleanly
  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    if (tileGroupRef.current) {
      map.removeLayer(tileGroupRef.current);
    }
    tileGroupRef.current = makeBasemapGroup(basemap).addTo(map);
  }, [basemap]);

  // 1. Decoupled Street-Graph Dijkstra (never re-runs on lens, walkMins, ownership, or shard merge)
  const dijkstraState = useMemo<{
    origin: ResolvedOrigin;
    dj: DijkstraResult;
    dijkstraMs: number;
  } | null>(() => {
    if (!site) return null;
    const origin = resolveOrigin(site, originId, customOrigin, walkMps);
    const t0 = performance.now();
    const dj = runDijkstra(site, origin.seeds);
    return { origin, dj, dijkstraMs: performance.now() - t0 };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [site?.id, site?.adjHead, originId, customOrigin, walkMps]);

  const coverageLimit = Math.min(siteSummary?.valid_until_min ?? Infinity,
    dijkstraState?.origin.kind === 'border' ? dijkstraState.origin.border?.valid_until_min ?? Infinity : Infinity);
  const outsideCoverage = effectiveWalkMins > coverageLimit;

  // 2. Live reachable counts per taxonomy leaf code across ALL unrestricted POIs on `site`
  //    (independent of `lens` so RefineLensPicker shows live counts for every group & leaf type)
  const liveCodeCounts = useMemo<ReadonlyMap<number, number> | null>(() => {
    if (!dataReady || !site || !dijkstraState || outsideCoverage) return null;
    const { origin, dj } = dijkstraState;
    const counts = new Map<number, number>();
    // Explicit zero only for a domain whose data was actually loaded.
    for (const domain of TAXONOMY_DOMAINS) {
      if (site.loadedDomains?.has(domain.domain)) {
        for (const code of domain.codes) counts.set(code, 0);
      }
    }

    for (let i = 0; i < site.pois.length; i++) {
      const p = site.pois[i];
      if (p.rest) continue;
      if (ownershipMode === 'indie' && p.ch === 1) continue;
      if (ownershipMode === 'chain' && p.ch !== 1) continue;
      if (srcFilter !== 'all' && !p.src.includes(srcFilter)) continue;

      const walkS = poiWalkSeconds(site, origin, dj, p, walkMps);
      if (walkS / 60 <= effectiveWalkMins) {
        const tCode = typeof p.t === 'number' ? p.t : inferV2PoiTypeCode(p);
        if (counts.has(tCode)) counts.set(tCode, counts.get(tCode)! + 1);
      }
    }

    return counts;
  }, [dataReady, site, dijkstraState, effectiveWalkMins, ownershipMode, srcFilter, walkMps, outsideCoverage]);

  // 3. O(1) per-POI evaluation against active `lens` and `effectiveWalkMins`
  const routingState = useMemo<{
    origin: ResolvedOrigin;
    dj: DijkstraResult;
    evalPois: EvaluatedPoi[];
    kpi: ReturnType<typeof evaluatePois>['kpi'];
  } | null>(() => {
    if (!dataReady || !site || !dijkstraState) return null;
    const t0 = performance.now();
    const { evalPois, kpi } = evaluatePois(
      site,
      dijkstraState.origin,
      dijkstraState.dj,
      {
        walkMins: effectiveWalkMins,
        lens,
        ownershipMode,
        srcFilter,
        computeCrowFlies: showCircle,
        walkMps,
      },
      dijkstraState.dijkstraMs,
    );
    kpi.elapsedMs = dijkstraState.dijkstraMs + (performance.now() - t0);
    return {
      origin: dijkstraState.origin,
      dj: dijkstraState.dj,
      evalPois,
      kpi,
    };
  }, [
    dataReady,
    site,
    dijkstraState,
    effectiveWalkMins,
    lens,
    ownershipMode,
    srcFilter,
    showCircle,
    walkMps,
  ]);

  // Keep directory, selection and route on the same current result set.
  // Sorting a few thousand evaluated destinations is cheap compared with routing;
  // deferred rows could otherwise select a destination from a previous query.
  const directoryItems = useMemo(() => {
    const traps = showCircle && dirTab === 'traps';
    return (routingState?.evalPois ?? [])
      .filter((item) => (traps ? item.crowTrap : item.reachable) && matchesDestinationQuery(item, venueQuery))
      .sort((a, b) => a.walkMin - b.walkMin);
  }, [routingState, showCircle, dirTab, venueQuery]);
  const selectedIndex = directoryItems.findIndex((item) => item.poi.id === requestedPoiId);
  const selectedPoi = selectedIndex >= 0 ? directoryItems[selectedIndex] : null;
  const selectedPoiId = selectedPoi?.poi.id ?? null;
  selectedPoiIdRef.current = selectedPoiId;
  // A selected map marker can be outside the current page of directory results.
  const renderedCount = Math.max(visibleCount, selectedIndex + 1);

  useLayoutEffect(() => {
    setVisibleCount(200);
    if (directoryRef.current) directoryRef.current.scrollTop = 0;
  }, [directoryItems]);

  useEffect(() => {
    // Preserve the requested ID while loading another lens, then reconcile it
    // against the actual result set. Never draw an unverified route meanwhile.
    if (!loadingSite && requestedPoiId !== null && selectedPoiId === null) {
      setSelectedPoiId(null);
    }
  }, [loadingSite, requestedPoiId, selectedPoiId]);

  // Reveal map selections inside the directory, without scrolling the page.
  useLayoutEffect(() => {
    if (!reveal) return;
    if (reveal.id !== selectedPoiId) {
      if (!loadingSite) setReveal(null);
      return;
    }
    const dir = directoryRef.current;
    const row = selectedRowRef.current;
    if (!dir || !row || !dir.clientHeight) return;
    const outer = dir.getBoundingClientRect();
    const inner = row.getBoundingClientRect();
    if (inner.top < outer.top || inner.bottom > outer.bottom) {
      dir.scrollTop += inner.top - outer.top;
    }
    if (reveal.focus) row.querySelector('button')?.focus({ preventScroll: true });
    setReveal(null);
  }, [reveal, selectedPoiId, loadingSite, mobilePane]);

  const selectMapPoi = useCallback((item: EvaluatedPoi) => {
    // Map markers include results outside the active directory search/tab.
    // Reveal their own result set so the locked route has a corresponding row.
    setDirTab(item.crowTrap ? 'traps' : 'reachable');
    setVenueQuery((query) => matchesDestinationQuery(item, query) ? query : '');
    setSelectedPoiId(item.poi.id);
    setReveal({ id: item.poi.id });
  }, []);

  // Border-mode crow-flies barrier contours (Marching Squares iso-distance loops)
  const activeBorder =
    routingState?.origin.kind === 'border' ? routingState.origin.border : null;

  const borderCrowContours = useMemo<LatLon[][]>(() => {
    if (!showCircle || !activeBorder) return [];
    return computeIsoRingContours(
      activeBorder.rings,
      effectiveWalkMins * walkMps * 60,
      52,
    );
  }, [showCircle, activeBorder, effectiveWalkMins, walkMps]);

  const drawRoute = useCallback(
    (item: EvaluatedPoi | null) => {
      const layers = layersRef.current;
      const renderer = canvasRef.current;
      if (!layers || !renderer) return;
      layers.route.clearLayers();
      if (!item || !site || !routingState) return;

      const rCol = readCssToken('--route-highlight', '#f43f5e');
      // A straight-line barrier trap can be disconnected in the walking graph.
      // Keep its destination marker, but never draw a fictitious connecting route.
      if (Number.isFinite(item.walkMin)) {
        const coords = buildRouteToPoi(site, routingState.dj, routingState.origin, item.poi);
        L.polyline(coords, {
          renderer, color: rCol, weight: 4.5, opacity: 0.95, interactive: false,
        }).addTo(layers.route);
      }

      L.circleMarker([item.poi.lat, item.poi.lon], {
        renderer,
        radius: 8.5,
        color: '#ffffff',
        weight: 2.5,
        fillColor: rCol,
        fillOpacity: 1,
        interactive: false,
      }).addTo(layers.route);
    },
    [site, routingState],
  );

  const restoreLockedRoute = useCallback(() => {
    const locked = routingState?.evalPois.find(item => item.poi.id === selectedPoiIdRef.current);
    drawRoute(locked ?? null);
  }, [routingState, drawRoute]);

  const clearRoute = useCallback(() => {
    selectedPoiIdRef.current = null;
    setSelectedPoiId(null);
    setReveal(null);
    drawRoute(null);
  }, [drawRoute]);

  const selectPoiRow = useCallback((item: EvaluatedPoi) => {
    selectedPoiIdRef.current = item.poi.id;
    setSelectedPoiId(item.poi.id);
    drawRoute(item);
    const pan = () => {
      if (selectedPoiIdRef.current !== item.poi.id) return;
      const map = mapRef.current;
      resizeFitRef.current = null;
      map?.invalidateSize({ pan: false });
      map?.panTo([item.poi.lat, item.poi.lon], { animate: !window.matchMedia('(prefers-reduced-motion: reduce)').matches });
    };
    if (window.innerWidth <= 960 && mobilePane === 'list') {
      setMobilePane('split');
      setReveal({ id: item.poi.id, focus: true });
      requestAnimationFrame(pan);
    } else {
      pan();
    }
  }, [drawRoute, mobilePane]);

  // Render street network, borders, context fences, and POI pins on Canvas
  // (Decoupled from `selectedPoiId` so clicking a POI never rebuilds 20,000+ polylines/pins)
  useEffect(() => {
    const map = mapRef.current;
    const renderer = canvasRef.current;
    const layers = layersRef.current;
    if (!map || !renderer || !layers) return;

    layers.context.clearLayers();
    layers.network.clearLayers();
    layers.origin.clearLayers();
    layers.poi.clearLayers();
    layers.route.clearLayers();
    fitCurrentWalkRef.current = null;
    if (!site || !routingState) return;

    const { origin, dj, evalPois } = routingState;
    const limitM = effectiveWalkMins * walkMps * 60;

    // 1. Context Polygons (e.g. SFO Airport exclusion) & Barrier Fences
    if (site.context_polygons) {
      for (const cp of site.context_polygons) {
        L.polygon(cp.rings, {
          renderer,
          color: '#64748b',
          weight: 1.2,
          dashArray: '5,5',
          fillColor: '#64748b',
          fillOpacity: 0.12,
          interactive: false,
        }).addTo(layers.context);
      }
    }
    if (site.context_lines) {
      const fCol = readCssToken('--fence-color', '#ef4444');
      for (const cl of site.context_lines) {
        for (const line of cl.lines) {
          L.polyline(line, {
            renderer,
            color: fCol,
            weight: 3,
            dashArray: '6,5',
            opacity: 0.88,
            interactive: false,
          }).addTo(layers.context);
        }
      }
    }

    // 2. Batched Street Polylines with Exact Partial Super-Edge Slicing
    const {
      unreachable: unreachCoords,
      outer: outerReachCoords,
      core: coreReachCoords,
    } = buildReachabilityNetworkSegments(site, origin, dj, effectiveWalkMins);

    // Frame reachable geometry rather than the entire downloaded graph.
    // Recompute the explicit Fit walk action for every current query; only the
    // first normalized view of a site is fitted automatically.
    {
      const bounds = L.latLngBounds([]);
      for (const line of outerReachCoords) for (const point of line) bounds.extend(point);
      for (const line of coreReachCoords) for (const point of line) bounds.extend(point);
      if (origin.kind === 'border') {
        for (const ring of origin.border.rings) for (const point of ring) bounds.extend(point);
        for (const gate of origin.border.gates ?? []) bounds.extend(gate);
        for (const contour of borderCrowContours) for (const point of contour) bounds.extend(point);
      } else {
        bounds.extend([origin.lat, origin.lon]);
        bounds.extend([origin.snapLat, origin.snapLon]);
        if (showCircle) bounds.extend(L.latLng(origin.lat, origin.lon).toBounds(limitM * 2));
      }
      for (const item of evalPois) {
        if (item.reachable) bounds.extend([item.poi.lat, item.poi.lon]);
      }
      // Keep some neighborhood context even when the reachable graph is tiny.
      if (bounds.isValid()) bounds.extend(bounds.getCenter().toBounds(180));
      let fittedWidth = 0;
      let fittedHeight = 0;
      const fit = (force = false) => {
        const host = mapHostRef.current;
        if (!host || host.clientWidth < 100 || host.clientHeight < 100) return;
        if (!force && host.clientWidth === fittedWidth && host.clientHeight === fittedHeight) return;
        map.invalidateSize({ pan: true, animate: false });
        const compact = host.clientHeight < 450 || host.clientWidth < 500;
        if (bounds.isValid()) {
          map.fitBounds(bounds, {
            animate: false,
            paddingTopLeft: compact ? [12, 44] : [28, 44],
            paddingBottomRight: compact ? [12 + insightsInsetRef.current, 20] : [28 + insightsInsetRef.current, 36],
            maxZoom: 18,
          });
        } else {
          map.setView(site.center, site.default_zoom ?? 15, { animate: false });
        }
        lastCenteredSiteRef.current = site.id;
        pendingInitialFitRef.current = null;
        fittedWidth = host.clientWidth;
        fittedHeight = host.clientHeight;
        resizeFitRef.current = () => fit();
      };
      fitCurrentWalkRef.current = () => fit(true);
      if (lastCenteredSiteRef.current !== site.id && originId === origin.id) {
        pendingInitialFitRef.current = () => fit();
        fit();
      }
    }

    L.polyline(unreachCoords, {
      renderer,
      color: readCssToken('--unreach-road', 'rgba(148,163,184,0.18)'),
      weight: 1.2,
      interactive: false,
    }).addTo(layers.network);

    L.polyline(outerReachCoords, {
      renderer,
      color: readCssToken('--reach-outer', '#2563eb'),
      weight: 2.6,
      opacity: 0.8,
      interactive: false,
    }).addTo(layers.network);

    L.polyline(coreReachCoords, {
      renderer,
      color: readCssToken('--reach-core', '#38bdf8'),
      weight: 3.1,
      opacity: 0.94,
      interactive: false,
    }).addTo(layers.network);

    // 3. Crow-Flies Moat (circle for point/custom, iso-contours for border) & Origin Geometry
    const trapCol = readCssToken('--poi-trap', '#eab308');
    const bCol = readCssToken('--border-poly', '#a855f7');

    if (showCircle && origin.kind !== 'border') {
      L.circle([origin.lat, origin.lon], {
        renderer,
        radius: limitM,
        color: trapCol,
        weight: 1.6,
        dashArray: '6,5',
        fillColor: trapCol,
        fillOpacity: 0.05,
        interactive: false,
      }).addTo(layers.origin);
    }

    if (showCircle && origin.kind === 'border') {
      for (const loop of borderCrowContours) {
        L.polyline(loop, {
          renderer,
          color: trapCol,
          weight: 1.8,
          dashArray: '6,5',
          opacity: 0.9,
          interactive: false,
        }).addTo(layers.origin);
      }
    }

    if (origin.kind === 'border') {
      L.polygon(origin.border.rings, {
        renderer,
        color: bCol,
        weight: 2.5,
        fillColor: bCol,
        fillOpacity: 0.14,
        interactive: false,
      }).addTo(layers.origin);

      (origin.border.gates ?? []).forEach((g) => {
        L.circleMarker(g, {
          renderer,
          radius: 3.5,
          color: '#ffffff',
          weight: 1,
          fillColor: bCol,
          fillOpacity: 0.95,
          interactive: false,
        }).addTo(layers.origin);
      });
    } else {
      L.polyline(
        [
          [origin.lat, origin.lon],
          [origin.snapLat, origin.snapLon],
        ],
        {
          renderer,
          color: bCol,
          weight: 1.8,
          dashArray: '3,3',
          interactive: false,
        },
      ).addTo(layers.origin);

      L.circleMarker([origin.lat, origin.lon], {
        renderer,
        radius: 13,
        color: bCol,
        weight: 2,
        fillColor: bCol,
        fillOpacity: 0.22,
        interactive: false,
      }).addTo(layers.origin);

      L.circleMarker([origin.lat, origin.lon], {
        renderer,
        radius: 6.5,
        color: '#ffffff',
        weight: 2,
        fillColor: bCol,
        fillOpacity: 1,
        interactive: false,
      }).addTo(layers.origin);
    }

    // 4. POIs: background unreachable -> barrier traps -> reachable pins
    const colStrict = readCssToken('--poi-strict', '#f97316');
    const colBroad = readCssToken('--poi-broad', '#10b981');
    const colDim = readCssToken('--poi-dim', 'rgba(148,163,184,0.25)');
    const ringCol = readCssToken('--surface-1', '#161922');

    for (let i = 0; i < evalPois.length; i++) {
      const item = evalPois[i];
      if (item.reachable || item.crowTrap) continue;
      L.circleMarker([item.poi.lat, item.poi.lon], {
        renderer,
        radius: 3,
        stroke: false,
        fillColor: colDim,
        fillOpacity: 0.65,
        interactive: false,
      }).addTo(layers.poi);
    }

    for (let i = 0; i < evalPois.length; i++) {
      const item = evalPois[i];
      if (!item.crowTrap) continue;
      const m = L.circleMarker([item.poi.lat, item.poi.lon], {
        renderer,
        radius: 5.6,
        color: ringCol,
        weight: 1.8,
        fillColor: trapCol,
        fillOpacity: 0.96,
      }).addTo(layers.poi);
      m.bindTooltip(
        tooltipText(`${item.poi.name} · ${Number.isFinite(item.walkMin) ? item.walkMin.toFixed(1) + ' min actual walk' : 'No route in available graph'} (crow-flies barrier trap)`),
        { direction: 'top', offset: [0, -5] },
      );
      m.on('mouseover', () => drawRoute(item));
      m.on('mouseout', restoreLockedRoute);
      m.on('click', (ev) => {
        L.DomEvent.stopPropagation(ev);
        selectMapPoi(item);
      });
    }

    for (let i = 0; i < evalPois.length; i++) {
      const item = evalPois[i];
      if (!item.reachable) continue;
      const fill = item.poi.cat === 'strict' ? colStrict : colBroad;
      const m = L.circleMarker([item.poi.lat, item.poi.lon], {
        renderer,
        radius: 5.8,
        color: ringCol,
        weight: 1.8,
        fillColor: fill,
        fillOpacity: 0.96,
      }).addTo(layers.poi);
      m.bindTooltip(
        tooltipText(`${item.poi.name} · ${item.walkMin.toFixed(1)} min (${Math.round(item.walkDistM)} m)`),
        { direction: 'top', offset: [0, -5] },
      );
      m.on('mouseover', () => drawRoute(item));
      m.on('mouseout', restoreLockedRoute);
      m.on('click', (ev) => {
        L.DomEvent.stopPropagation(ev);
        selectMapPoi(item);
      });
    }

    // Restore locked route if still present
    restoreLockedRoute();
    return () => {
      pendingInitialFitRef.current = null;
      fitCurrentWalkRef.current = null;
    };
  }, [
    site,
    siteId,
    originId,
    routingState,
    borderCrowContours,
    effectiveWalkMins,
    walkMps,
    showCircle,
    theme,
    basemap,
    drawRoute,
    restoreLockedRoute,
    selectMapPoi,
  ]);

  // Lightweight route-only sync on POI selection changes (<0.2 ms, zero network/pin rebuilds)
  useEffect(() => {
    drawRoute(selectedPoi);
  }, [selectedPoi, directoryItems, drawRoute]);

  const handleResetToBorder = useCallback(() => {
    if (!site) return;
    const fallback = site.border_origins[0]
      ? `border:${site.border_origins[0].id}`
      : site.point_presets[0]
        ? `point:${site.point_presets[0].id}`
        : '';
    if (fallback) {
      setCustomOrigin(null);
      onChangeOrigin(fallback);
    }
  }, [site, onChangeOrigin]);

  useEffect(() => {
    if (dirTab === 'traps' && (!showCircle || (routingState && routingState.kpi.barrierTrapCount === 0))) {
      setDirTab('reachable');
    }
  }, [showCircle, dirTab, routingState]);

  const kpi = routingState?.kpi;
  const hasFence = Boolean(site?.context_lines && site.context_lines.length > 0);
  const metersLimit = Math.round(effectiveWalkMins * walkMps * 60);

  const colProfile = getCollectionProfile(collectionCtx.collectionId, collections);
  const showRankBadge =
    colProfile.rank != null &&
    (site?.usnews_rank ?? siteSummary?.usnews_rank) != null;
  const ctxBadgeLabel = [collectionCtx.collectionShort, ...collectionCtx.tags].join(
    ' · ',
  );
  const cityState = [
    site?.city ?? siteSummary?.city,
    site?.state ?? siteSummary?.state,
  ]
    .filter(Boolean)
    .join(', ');
  const placeMetadata = [
    cityState,
    colProfile.showControl && collectionCtx.tags.length === 0
      ? (siteSummary?.control ?? site?.control) : null,
  ].filter(Boolean).join(' · ');
  const originDescription = routingState?.origin.description ??
    'Click anywhere on the map to drop a custom walking pin.';
  // A shared link can carry any minute from 1 to 25; show it as its own chip
  // so the current budget is always visible and selected.
  const walkChoices = WALK_PRESETS.includes(walkMins)
    ? WALK_PRESETS
    : [...WALK_PRESETS, walkMins].sort((a, b) => a - b);

  const secondaryActiveCount =
    (ownershipMode !== 'all' ? 1 : 0) +
    (srcFilter !== 'all' ? 1 : 0) +
    (showCircle ? 1 : 0);

  const kind = routingState?.origin.kind ?? originId.split(':')[0];
  const originKind = kind === 'border' ? 'Boundary' : kind === 'custom' ? 'Custom pin' : 'Point';
  const originLabel = kind === 'custom' ? 'your map pin' : routingState?.origin.label ?? null;

  // Insights: a desktop side panel, or its own pane on narrow screens.
  // Phones show Insights as a pane. Keep that pane in step with the URL and
  // the breakpoint, so Back, a resize, or a desktop open all agree.
  const [narrow, setNarrow] = useState(() => window.matchMedia(NARROW_QUERY).matches);
  useEffect(() => {
    const mq = window.matchMedia(NARROW_QUERY);
    const sync = () => setNarrow(mq.matches);
    mq.addEventListener('change', sync);
    return () => mq.removeEventListener('change', sync);
  }, []);
  useEffect(() => {
    if (!narrow) return;
    setMobilePane(pane => (insightsOpen ? 'insights' : pane === 'insights' ? 'split' : pane));
  }, [narrow, insightsOpen]);
  const insightsShown = insightsOpen || (narrow && mobilePane === 'insights');
  // Keep the panel's content while it slides out, then stop computing it.
  const [insightsLingering, setInsightsLingering] = useState(insightsShown);
  useEffect(() => {
    if (insightsShown) { setInsightsLingering(true); return; }
    const timer = window.setTimeout(() => setInsightsLingering(false), INSIGHTS_SLIDE_MS + 60);
    return () => window.clearTimeout(timer);
  }, [insightsShown]);
  const insightsLive = insightsShown || insightsLingering;
  const showPane = (pane: 'split' | 'map' | 'list') => {
    if (insightsOpen) onChangeInsights(false);
    setMobilePane(pane);
  };
  const [insightsFocus, setInsightsFocus] = useState(0);
  const openInsights = (open: boolean) => {
    onChangeInsights(open);
    if (narrow) setMobilePane(open ? 'insights' : 'split');
    if (open) setInsightsFocus(n => n + 1);
  };
  const coveredDomains = useMemo(() => siteSummary?.graph_hash
    ? TAXONOMY_DOMAINS.map(d => d.domain).filter(d => getDomainCoverage(siteSummary, d) !== 'unavailable')
    : [], [siteSummary]);
  const insightsLoading = insightsShown && !!site && coveredDomains.some(d => !site.loadedDomains?.has(d));
  useEffect(() => {
    if (!insightsLoading) return;
    let active = true;
    fetchSiteBundle(siteId, coveredDomains.join(','), { summary: siteSummary })
      .then(loaded => { if (active) setSite(prev => (prev && prev.id === loaded.id ? loaded : prev)); })
      .catch(() => { /* the panel keeps showing what is loaded */ });
    return () => { active = false; };
  }, [insightsLoading, siteId, coveredDomains, siteSummary]);
  const peerIds = useMemo(() => sites
    .filter(s => s.collection === collectionCtx.collectionId || s.collections?.includes(collectionCtx.collectionId))
    .map(s => s.id), [sites, collectionCtx.collectionId]);
  const peerOrigin = kind === 'border' ? 'boundary' : 'point';
  const typical = useMemo(
    () => (insightsLive ? typicalGroupShares(peerIds, groupMetrics, peerOrigin, effectiveWalkMins) : null),
    [insightsLive, peerIds, groupMetrics, peerOrigin, effectiveWalkMins]);
  // A filtered list has its own mix; comparing it with everyone's would mislead.
  const listFiltered = ownershipMode !== 'all' || srcFilter !== 'all';
  const insightMix = useMemo(
    () => (insightsLive && site && liveCodeCounts
      ? buildMix(liveCodeCounts, site.loadedDomains, listFiltered || !typical ? new Map() : typical.shares)
      : null),
    [insightsLive, site, liveCodeCounts, typical, listFiltered]);
  const typicalBasis = listFiltered ? '' : typical?.sameWalk
    ? `mix for the same walk from each place's ${peerOrigin === 'boundary' ? 'boundary' : 'main point'}`
    : "10-minute mix from each place's boundary";
  const insightPeers = useMemo(
    () => (siteSummary
      ? peerStats(sites, siteSummary, collectionCtx.collectionId, lens, peerOrigin, effectiveWalkMins, groupMetrics)
      : null),
    [sites, siteSummary, collectionCtx.collectionId, lens, peerOrigin, effectiveWalkMins, groupMetrics]);
  const insightDetour = useMemo(
    () => (insightsLive && dataReady && site && dijkstraState
      ? detourStats(site, dijkstraState.origin, dijkstraState.dj,
        { lens, walkMins: effectiveWalkMins, ownershipMode, srcFilter, walkMps })
      : null),
    [insightsLive, dataReady, site, dijkstraState, lens, effectiveWalkMins, ownershipMode, srcFilter, walkMps]);
  const insightNearest = useMemo(
    () => (insightsLive && dataReady && site && dijkstraState
      ? nearestMinutes(site, dijkstraState.origin, dijkstraState.dj, walkMps, new Set(coveredDomains))
      : null),
    [insightsLive, dataReady, site, dijkstraState, walkMps, coveredDomains]);
  // The ranking is of published counts. Say so whenever it isn't the count
  // on screen: another start, a pin, list filters, or past coverage.
  const peersMatchLive = !!insightPeers && !!kpi && !outsideCoverage && !listFiltered
    && kind !== 'custom' && insightPeers.value === kpi.reachableCount;
  // On desktops the panel slides over the map's right side. Pan the map by half
  // its width in step, and leave room for it when fitting the walk.
  const insightsLinkRef = useRef<HTMLButtonElement>(null);
  const insightsInsetRef = useRef(0);
  const insightsInset = insightsOpen && !narrow ? INSIGHTS_PANEL_PX : 0;
  const insightsNarrowRef = useRef(narrow);
  const insightsFirstRef = useRef(true);
  useEffect(() => {
    const previous = insightsInsetRef.current;
    const crossed = insightsNarrowRef.current !== narrow;
    insightsInsetRef.current = insightsInset;
    insightsNarrowRef.current = narrow;
    // Opened from the URL: the first fit already leaves room for the panel.
    if (insightsFirstRef.current) { insightsFirstRef.current = false; return; }
    const map = mapRef.current;
    if (!map || insightsInset === previous) return;
    const reduce = crossed || window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    map.panBy([(insightsInset - previous) / 2, 0], { animate: !reduce, duration: INSIGHTS_SLIDE_MS / 1000, easeLinearity: 0.5 });
  }, [insightsInset, narrow]);
  const filterSummary = `${originKind} \u00b7 ${effectiveWalkMins} min${lunchMode ? ' (lunch)' : ''}${
    secondaryActiveCount > 0 ? ` · +${secondaryActiveCount}` : ''
  }`;

  const advancedFilters = (
    <AnchoredPopover open={secondaryOpen} onOpenChange={setSecondaryOpen}
      label="More filters" className="explorer-advanced-popover"
      trigger={<Button className="explorer-more-filters" data-active={secondaryActiveCount > 0}
        aria-label={`More filters${secondaryActiveCount > 0 ? ` (${secondaryActiveCount})` : ''}`} title="More filters">
        <SlidersHorizontal size={14} aria-hidden="true" />
        {secondaryActiveCount > 0 && <span>{secondaryActiveCount}</span>}
      </Button>}>
      <div className="explorer-advanced-fields">
        <Field label="Ownership">
          <Select value={ownershipMode} onChange={e => onChangeOwnership(e.target.value as OwnershipMode)}>
            <option value="all">All</option>
            <option value="indie">Not marked as chains</option>
            <option value="chain">Chains</option>
          </Select>
        </Field>
        <Field label="Data source">
          <Select value={srcFilter} onChange={e => onChangeSrcFilter(e.target.value as SourceFilter)}>
            <option value="all">All sources</option>
            <option value="osm">OSM</option>
            <option value="overture">Overture</option>
            <option value="foursquare">Foursquare</option>
            <option value="alltheplaces">AllThePlaces</option>
            <option value="gov">Gov</option>
          </Select>
        </Field>
        <label className="secondary-filter-check">
          <input
            type="checkbox"
            checked={showCircle}
            onChange={(e) => onChangeShowCircle(e.target.checked)}
          />
          <span>Show straight-line reach &amp; barriers</span>
        </label>
      </div>
    </AnchoredPopover>
  );

  const isFoodDomain = activeLensDesc.domain === 'food';

  return (
    <div ref={workspaceRef} className="explorer-grid" data-mobile-pane={mobilePane} data-insights={insightsOpen || undefined}
      style={{ '--explorer-sidebar-width': `${sidebarWidth}px` } as React.CSSProperties}>
      {/* Mobile / Tablet Portrait Layout Switcher (hidden on > 960px via CSS) */}
      <div
        className="mobile-pane-bar"
        role="tablist"
        aria-label="Explorer mobile layout"
      >
        <button
          type="button"
          role="tab"
          className="mobile-pane-btn"
          aria-selected={mobilePane === 'map'}
          data-active={mobilePane === 'map'}
          onClick={() => showPane('map')}
        >
          <MapIcon size={13} />
          <span>Map</span>
        </button>
        <button
          type="button"
          role="tab"
          className="mobile-pane-btn"
          aria-selected={mobilePane === 'split'}
          data-active={mobilePane === 'split'}
          onClick={() => showPane('split')}
        >
          <Rows2 size={13} />
          <span>Split</span>
        </button>
        <button
          type="button"
          role="tab"
          className="mobile-pane-btn"
          aria-selected={mobilePane === 'list'}
          data-active={mobilePane === 'list'}
          onClick={() => showPane('list')}
        >
          <List size={13} />
          <span>List ({kpi ? (outsideCoverage ? '≥' : '') + kpi.reachableCount : '—'})</span>
        </button>
        <button
          type="button"
          role="tab"
          className="mobile-pane-btn"
          aria-selected={mobilePane === 'insights'}
          data-active={mobilePane === 'insights'}
          onClick={() => openInsights(true)}
        >
          <ChartColumn size={13} />
          <span>Insights</span>
        </button>
      </div>

      <aside ref={sidebarRef} id="explorer-sidebar" className="explorer-sidebar"
        style={{ '--explorer-results-reserve': `${resultsReserve}px`,
          '--explorer-controls-height': preferredControlsHeight === null ? undefined : `${preferredControlsHeight}px` } as React.CSSProperties}>
        <div ref={sidebarControlsRef} id="explorer-sidebar-controls" className="sb-controls" data-filters-open={filtersOpen}>
          {/* Switch 1: Campus Switcher Card + Inline Collection Context Badge */}
          <div className="campus-picker-card">
            <div className="campus-picker-main">
              <div className="campus-title-row">
                <span
                  className="campus-title"
                  title={site?.name ?? siteSummary?.name ?? siteId}
                >
                  {site?.name ?? siteSummary?.name ?? siteId}
                </span>
                {showRankBadge && (
                  <span className="rank-pill">
                    #{site?.usnews_rank ?? siteSummary?.usnews_rank}
                  </span>
                )}
              </div>
              <div className="campus-sub" title={`${ctxBadgeLabel}${placeMetadata ? ` · ${placeMetadata}` : ''}`}>
                <button
                  type="button"
                  className="context-col-badge"
                  onClick={() =>
                    onJumpToCollection?.(collectionCtx.collectionId)
                  }
                  title={`View ${collectionCtx.collectionLabel} rankings`}
                >
                  <span>{ctxBadgeLabel}</span>
                </button>
                {placeMetadata && <span className="campus-metadata">{placeMetadata}</span>}
              </div>
            </div>

            <div className="campus-picker-actions">
              <Button
                type="button"

                onClick={onOpenCommandModal}
                title="Switch place (Ctrl+K)"
              >
                <Compass size={13} />
                <span>Switch</span>
              </Button>
              <Button
                type="button"

                data-active={inCompare}
                onClick={() => onToggleCompare(siteId)}
                title="Toggle place in comparison"
                aria-pressed={inCompare}
              >
                {inCompare ? <Check size={13} /> : <Plus size={13} />}
                <span>Compare</span>
              </Button>
            </div>
          </div>

          {/* The answer: how many places, within what walk, from where */}
          <div className="kpi-banner">
            <div className="kpi-hero-num">
              {kpi ? (outsideCoverage ? '≥' : '') + kpi.reachableCount.toLocaleString() : '—'}
            </div>
            <div className="kpi-hero-cap">
              {activeLensDesc.nounPlural} within a {effectiveWalkMins}-minute walk
              {originLabel && <> from <strong data-short={originLabel.length <= 28 || undefined}>{originLabel}</strong></>}
              {outsideCoverage && ', in available data'}
            </div>
            {outsideCoverage && kpi && <div className="hint-text" role="status">
              Coverage may be incomplete beyond {coverageLimit} min; results reflect available data only.
            </div>}
            {siteSummary && (
              <button
                ref={insightsLinkRef}
                type="button"
                className="insights-link"
                data-active={insightsShown || undefined}
                aria-expanded={insightsShown}
                aria-controls="explorer-insights"
                aria-label="Insights"
                aria-describedby="insights-link-finding"
                onClick={() => openInsights(!insightsShown)}
              >
                <ChartColumn size={14} aria-hidden="true" />
                <span id="insights-link-finding" className="insights-link-finding">
                  {peersMatchLive && insightPeers
                    ? peerPhrase(insightPeers, collectionCtx.collectionLabel).replace(/^./, c => c.toUpperCase())
                    : 'How this walk compares'}
                </span>
                <span className="insights-link-action">Insights<ChevronRight size={14} aria-hidden="true" /></span>
              </button>
            )}
          </div>

          {/* Switch 2: shared multi-select lens (domains, groups, leaf types) with live counts */}
          <LensPicker
            lens={lens}
            onChangeLens={onChangeLens}
            liveCodeCounts={liveCodeCounts}
            variant="sidebar"
          />

          {/* Switch 3: Mobile Origin & Walk Toggle (hidden on desktop via CSS, visible on <= 960px) */}
          <button
            type="button"
            className="filter-drawer-toggle"
            aria-expanded={filtersOpen}
            aria-controls="explorer-walk-controls"
            data-open={filtersOpen}
            onClick={() => setFiltersOpen((o) => !o)}
          >
            <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
              <SlidersHorizontal size={13} />
              <span>Origin &amp; walk</span>
            </span>
            <span
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                gap: 5,
                fontSize: 11,
                color: 'var(--muted)',
              }}
            >
              <span>{filterSummary}</span>
              {filtersOpen ? <ChevronUp size={13} /> : <ChevronDown size={13} />}
            </span>
          </button>

          {/* Collapsible Origin + Walk Controls + Secondary Drawer */}
          <div id="explorer-walk-controls" className="collapsible-filters" data-open={filtersOpen}>
            <div className="ctrl-row origin-controls">
              <Field label="From" className="origin-field">
              <select
                className="select-input"
                title={originDescription}
                aria-label="Walking start: boundary, landmark or custom pin"
                aria-describedby={originDescription ? 'explorer-origin-description' : undefined}
                value={routingState?.origin.id ?? originId}
                onChange={(e) => {
                  onChangeOrigin(e.target.value);
                }}
                disabled={!site}
              >
                {site && site.border_origins.length > 0 && (
                  <optgroup label="Boundaries (0 min at the perimeter)">
                    {site.border_origins.map((b) => (
                      <option key={b.id} value={`border:${b.id}`}>
                        {b.label}
                      </option>
                    ))}
                  </optgroup>
                )}
                {site && site.point_presets.length > 0 && (
                  <optgroup label="Landmark & Gate Presets">
                    {site.point_presets.map((p) => (
                      <option key={p.id} value={`point:${p.id}`}>
                        {p.label}
                      </option>
                    ))}
                  </optgroup>
                )}
                {routingState?.origin.kind === 'custom' && (
                  <optgroup label="Custom Map Pin">
                    <option value={routingState.origin.id}>
                      {routingState.origin.label}
                    </option>
                  </optgroup>
                )}
              </select>
              </Field>
              {originDescription && (
                <span id="explorer-origin-description" className="visually-hidden">{originDescription}</span>
              )}
              {routingState?.origin.kind === 'custom' && (
                <button
                  type="button"
                  className="origin-reset-btn"
                  aria-label="Reset start to boundary"
                  title="Reset start to boundary"
                  onClick={handleResetToBorder}
                >
                  Reset
                </button>
              )}
            </div>

            <div className="ctrl-row walk-controls">
              <span className="ctrl-row-label" aria-hidden="true">Walk</span>
              <div
                className="walk-options"
                role="group"
                aria-label="One-way walk time"
                title={`≈ ${metersLimit.toLocaleString()} m one way`}
              >
                {!lunchMode &&
                  walkChoices.map((m) => (
                    <button
                      key={m}
                      type="button"
                      className="chip-btn"
                      data-active={walkMins === m}
                      aria-pressed={walkMins === m}
                      onClick={() => onChangeWalkMins(m)}
                    >
                      {m}m
                    </button>
                  ))}
                <button
                  type="button"
                  className="chip-btn"
                  data-active={lunchMode}
                  aria-pressed={lunchMode}
                  onClick={() => onChangeLunchMode(!lunchMode)}
                  title="Compute round-trip one-way walk budget from break length & eat/order dwell time"
                >
                  <Clock size={11} style={{ flexShrink: 0 }} />
                  <span>Lunch Bell</span>
                </button>
              </div>
            </div>
              {lunchMode && (
                <div className="lunch-panel">
                  <div className="lunch-grid">
                    <label className="lunch-field">
                      <span>Total Break (min)</span>
                      <input
                        type="number"
                        className="lunch-num-input"
                        min={10}
                        max={120}
                        step={5}
                        value={breakMins}
                        onChange={(e) =>
                          onChangeBreakMins(
                            Math.max(
                              10,
                              Math.min(120, Number(e.target.value) || 10),
                            ),
                          )
                        }
                      />
                    </label>
                    <label className="lunch-field">
                      <span>Order &amp; Eat Dwell (min)</span>
                      <input
                        type="number"
                        className="lunch-num-input"
                        min={0}
                        max={90}
                        step={5}
                        value={dwellMins}
                        onChange={(e) =>
                          onChangeDwellMins(
                            Math.max(
                              0,
                              Math.min(90, Number(e.target.value) || 0),
                            ),
                          )
                        }
                      />
                    </label>
                  </div>
                  <div className="hint-text">
                    Round-trip formula: max(1, ({breakMins}m break −{' '}
                    {dwellMins}m dwell) ÷ 2) ={' '}
                    <strong style={{ color: 'var(--text)' }}>
                      {effectiveWalkMins} min
                    </strong>{' '}
                    each way
                  </div>
                </div>
              )}
          </div>
        </div>

        <WorkspaceSplitHandle container={sidebarRef} value={sidebarSize.controls}
          label="Resize walking controls and destination list" controls="explorer-sidebar-controls"
          orientation="horizontal" unit="pixels" resizePane={sidebarControlsRef} min={minControlsHeight} max={maxControlsHeight}
          step={24} onChange={setPreferredControlsHeight} onReset={() => setPreferredControlsHeight(null)} />

        {/* Venue Directory Header */}
        <div className="dir-header">
          <Search size={13} style={{ color: 'var(--muted)', flexShrink: 0 }} />
          <input
            type="search"
            className="search-box"
            style={{ minWidth: 0 }}
              placeholder="Search places…"
              aria-label="Filter destinations"
            value={venueQuery}
            onChange={(e) => setVenueQuery(e.target.value)}
          />
          <span
            className="tabular"
            style={{ fontSize: 11, color: 'var(--muted)', whiteSpace: 'nowrap' }}
          >
            {!dataReady ? (loadingSite ? 'Loading…' : 'Unavailable') : directoryItems.length > renderedCount
              ? `${renderedCount} of ${directoryItems.length.toLocaleString()}`
              : `${directoryItems.length.toLocaleString()} places`}
          </span>
          {advancedFilters}
          {showCircle && kpi && kpi.barrierTrapCount > 0 && (
            <Button
              type="button"

              data-active={dirTab === 'traps'}
              aria-pressed={dirTab === 'traps'}
              onClick={() =>
                setDirTab((t) => (t === 'reachable' ? 'traps' : 'reachable'))
              }
              title="Inspect crow-flies barrier traps"
            >
              <ShieldAlert size={12} />
              <span>{kpi.barrierTrapCount} traps</span>
            </Button>
          )}
        </div>

        {/* Ranked Venue Directory */}
        <div className="poi-directory" ref={directoryRef}>
          {loadError && (
            <div
              style={{
                padding: 16,
                color: 'var(--fence-color)',
                fontSize: 12.5,
              }}
            >
              <div role="alert">{loadError}</div>
              <Button type="button" onClick={() => setRetryCount((count) => count + 1)}>Retry</Button>
            </div>
          )}

          {directoryItems.slice(0, renderedCount).map(item => (
            <ExplorerDestinationRow
              key={item.poi.id}
              item={item}
              selected={selectedPoiId === item.poi.id}
              rowRef={selectedPoiId === item.poi.id ? selectedRowRef : undefined}
              onPreview={drawRoute}
              onRestore={restoreLockedRoute}
              onSelect={selectPoiRow}
              onClear={clearRoute}
            />
          ))}

          {directoryItems.length > renderedCount && (
            <button
              type="button"
              className="load-more-btn"
              onClick={() => setVisibleCount((c) => Math.max(c, renderedCount) + 250)}
            >
              Show {Math.min(250, directoryItems.length - renderedCount)} more
            </button>
          )}

          {loadingSite && directoryItems.length === 0 && (
            <div className="directory-status" role="status">Loading walking data…</div>
          )}
          {!loadingSite && !loadError && directoryItems.length === 0 && (
            <div
              className="directory-status"
              role="status"
            >
              {venueQuery.trim()
                ? 'No matching places.'
                : dirTab === 'traps' && showCircle
                  ? 'No matching places beyond walking reach.'
                  : <>No matching {activeLensDesc.nounPlural}{outsideCoverage ? ' in available data' : ''} within a{' '}
                    {effectiveWalkMins}-minute walk. Try a longer walk or a different starting point.</>}
            </div>
          )}
        </div>
      </aside>

      <WorkspaceSplitHandle container={workspaceRef} value={sidebarWidth}
        label="Resize destination list and map" controls="explorer-sidebar" unit="pixels" min={375} max={maxSidebarWidth}
        reset={defaultSidebarWidth} step={25}
        onDragStart={() => { resizeFitRef.current = null; }}
        onChange={width => {
          resizeFitRef.current = null;
          setPreferredSidebarWidth(width === defaultSidebarWidth ? null : width);
        }} />

      {/* Leaflet Canvas Map Stage */}
      <main className="map-stage">
        <div className="map-top-bar">
          <div className="map-hint-pill">
            {loadError ? 'Walking data unavailable' : loadingSite ? 'Loading walking data…' : selectedPoiId
              ? 'Click empty map to clear route'
              : 'Click map to set walking start'}
          </div>

          <div className="explorer-map-actions">
            <button ref={fitButtonRef} type="button" className="explorer-fit-btn" aria-label="Fit walk: current walking area" title="Fit current walking area" disabled={!routingState} onClick={() => fitCurrentWalkRef.current?.()}>
              <Focus size={15} /><span>Fit walk</span>
            </button>
            <div className="basemap-Dock" role="group" aria-label="Basemap style">
              {(
                [
                  ['dark', 'Dark'],
                  ['streets', 'Streets'],
                  ['satellite', 'Satellite'],
                ] as const
              ).map(([id, lbl]) => (
                <button
                  key={id}
                  type="button"
                  className="basemap-btn"
                  data-active={basemap === id}
                  aria-pressed={basemap === id}
                  onClick={() => setBasemap(id)}
                >
                  {lbl}
                </button>
              ))}
            </div>
          </div>
        </div>

        {loadingSite && (
          <div className="map-loading-badge">
            <Loader2 size={15} />
            <span>Loading walking data…</span>
          </div>
        )}
        {loadError && (
          <div className="map-loading-badge">
            <span role="status">Walking data unavailable</span>
            <Button type="button" onClick={() => setRetryCount((count) => count + 1)}>Retry</Button>
          </div>
        )}
        {outsideCoverage && dataReady && <div className="map-loading-badge" role="status">
          Coverage may be incomplete beyond {coverageLimit} min
        </div>}

        <div ref={mapHostRef} className="leaflet-host" />

        {routingState && (
          <div className="explorer-map-context">
            <div aria-live="polite">
              <strong>{selectedPoi ? selectedPoi.poi.name : routingState.origin.label}</strong>
              <span>{selectedPoi
                ? Number.isFinite(selectedPoi.walkMin) ? `${selectedPoi.walkMin.toFixed(1)} min \u00b7 ${Math.round(selectedPoi.walkDistM)} m` : 'No route in available graph'
                : `${originKind} \u00b7 ${effectiveWalkMins} min walk`}</span>
            </div>
            {selectedPoi && <div className="explorer-context-actions">
              <Button onClick={() => {
                setReveal({ id: selectedPoi.poi.id, focus: true });
                setMobilePane('list');
              }}>Show in list</Button>
              <Button onClick={() => {
                fitButtonRef.current?.focus({ preventScroll: true });
                clearRoute();
              }} aria-label="Clear route"><X size={13} /></Button>
            </div>}
          </div>
        )}

        <button
          type="button"
          className="legend-toggle-btn"
          aria-expanded={legendOpen}
          aria-controls="explorer-map-legend"
          data-open={legendOpen}
          onClick={() => setLegendOpen((o) => !o)}
        >
          <Info size={13} />
          <span>Legend</span>
        </button>

        <div id="explorer-map-legend" className="map-legend-card" data-open={legendOpen}>
          {isFoodDomain ? (
            <>
              <div className="legend-item">
                <span
                  className="legend-swatch-dot"
                  style={{ background: 'var(--poi-strict)' }}
                />
                <span>Restaurants &amp; fast food</span>
              </div>
              <div className="legend-item">
                <span
                  className="legend-swatch-dot"
                  style={{ background: 'var(--poi-broad)' }}
                />
                <span>Cafés, boba &amp; sweets</span>
              </div>
            </>
          ) : (
            <div className="legend-item">
              <span
                className="legend-swatch-dot"
                style={{ background: 'var(--poi-broad)' }}
              />
              <span>Reachable {activeLensDesc.nounPlural}</span>
            </div>
          )}
          {showCircle && (
            <div className="legend-item">
              <span
                className="legend-swatch-dot"
                style={{ background: 'var(--poi-trap)' }}
              />
              <span>Nearby, beyond walking reach</span>
            </div>
          )}
          <div className="legend-item">
            <span
              className="legend-swatch-line"
              style={{ background: 'var(--reach-core)' }}
            />
            <span>Reachable paths</span>
          </div>
          <div className="legend-item">
            <span
              className="legend-swatch-line"
              style={{ background: 'var(--border-poly)' }}
            />
            <span>Walking start</span>
          </div>
          {hasFence && (
            <div className="legend-item">
              <span
                className="legend-swatch-line"
                style={{ background: 'var(--fence-color)' }}
              />
              <span>Fenced barrier</span>
            </div>
          )}
        </div>
      </main>

      {siteSummary && (
        <ExplorerInsights
          open={insightsShown}
          focusRequest={insightsFocus}
          walkMins={effectiveWalkMins}
          originLabel={originLabel}
          lens={lens}
          lensNoun={activeLensDesc.nounPlural}
          collectionLabel={collectionCtx.collectionLabel}
          peerOrigin={peerOrigin === 'boundary' ? 'boundary' : 'main point'}
          mix={insightMix}
          peers={insightPeers}
          peersMatchLive={peersMatchLive}
          mixUnavailable={outsideCoverage}
          typicalBasis={typicalBasis}
          detour={insightDetour}
          nearest={insightNearest}
          coverageLimit={Math.min(coverageLimit, 25)}
          loadingDomains={insightsLoading}
          showCircle={showCircle}
          onShowCircle={onChangeShowCircle}
          onPickLens={onChangeLens}
          onClose={() => {
            openInsights(false);
            requestAnimationFrame(() => insightsLinkRef.current?.focus({ preventScroll: true }));
          }}
        />
      )}
    </div>
  );
};
