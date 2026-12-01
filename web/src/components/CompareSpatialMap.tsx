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
import { ExternalLink, Hand, Loader2, RotateCcw } from 'lucide-react';
import { Button, Select } from './ui/Controls';
import {
  buildRouteToPoi,
  evaluatePois,
  resolveOrigin,
  runDijkstra,
} from '../engine/router';
import { fetchSiteBundle } from '../services/siteLoader';
import { getLensDescriptor } from '../utils/taxonomy';
import { coversCompareMinute, hasPublishedCompareDomains } from '../utils/compareMeasurements';
import { buildReachabilityNetworkSegments } from '../utils/mapReachability';
import { makeBasemapGroup, readCssToken } from '../utils/mapVisuals';
import type {
  DijkstraResult,
  EvaluatedPoi,
  IndexedSite,
  ResolvedOrigin,
  SiteSummary,
  ThemeMode,
} from '../types/data';

interface CompareSpatialMapProps {
  summary: SiteSummary;
  lens: string;
  originMode: 'border' | 'point';
  walkMins: number;
  walkMps: number;
  theme: ThemeMode;
  slotColor: string;
  onOpenOnMap: (siteId: string, originMode: 'border' | 'point', lens: string, walkMins?: number) => void;
}

interface SpatialRoutingState {
  site: IndexedSite;
  origin: ResolvedOrigin;
  dj: DijkstraResult;
  evalPois: EvaluatedPoi[];
  reachableCount: number;
}

interface SpatialRouteBase {
  origin: ResolvedOrigin;
  dj: DijkstraResult;
}

interface CompareMapLayers {
  context: L.LayerGroup;
  network: L.LayerGroup;
  origin: L.LayerGroup;
  poi: L.LayerGroup;
  route: L.LayerGroup;
}

function routeLabel(item: EvaluatedPoi | null): string {
  if (!item) return 'Select a place to view its route.';
  return `${item.poi.name} · ${item.walkMin.toFixed(1)} min · ${Math.round(item.walkDistM)} m`;
}

export const CompareSpatialMap: React.FC<CompareSpatialMapProps> = ({
  summary,
  lens,
  originMode,
  walkMins,
  walkMps,
  theme,
  slotColor,
  onOpenOnMap,
}) => {
  const [retry, setRetry] = useState(0);
  const requestKey = JSON.stringify([summary.id, summary.graph_hash, summary.hash, summary.poi_hashes, lens, retry]);
  const [result, setResult] = useState<{ key: string; site: IndexedSite | null; error: string | null } | null>(null);
  const currentResult = result?.key === requestKey ? result : null;
  const site = currentResult?.site ?? null;
  const loading = currentResult === null;
  const loadError = currentResult?.error ?? null;
  const covered = coversCompareMinute(summary.valid_until_min, walkMins);
  const published = hasPublishedCompareDomains(summary, lens);
  const [selectedPoiId, setSelectedPoiId] = useState<string | null>(null);
  const [coarsePointer, setCoarsePointer] = useState(() => window.matchMedia('(pointer: coarse)').matches);
  const [panEnabled, setPanEnabled] = useState(false);
  const mapHostRef = useRef<HTMLDivElement>(null);
  const mapRef = useRef<L.Map | null>(null);
  const rendererRef = useRef<L.Canvas | null>(null);
  const tileGroupRef = useRef<L.LayerGroup | null>(null);
  const layersRef = useRef<CompareMapLayers | null>(null);
  const selectedPoiIdRef = useRef<string | null>(null);
  const lastFitKeyRef = useRef('');
  selectedPoiIdRef.current = selectedPoiId;

  const lensDesc = useMemo(() => getLensDescriptor(lens), [lens]);

  useLayoutEffect(() => {
    const layers = layersRef.current;
    if (layers) {
      Object.values(layers).forEach((layer) => layer.clearLayers());
    }
    setSelectedPoiId(null);
    selectedPoiIdRef.current = null;
  }, [requestKey]);

  useEffect(() => {
    let cancelled = false;
    if (!published) {
      setResult({ key: requestKey, site: null, error: 'Destination coverage unavailable in this release' });
      return;
    }
    fetchSiteBundle(summary.id, lens, { summary })
      .then((loaded) => {
        if (!cancelled) {
          setResult({ key: requestKey, site: loaded, error: null });
        }
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setResult({ key: requestKey, site: null, error: err instanceof Error ? err.message : 'Failed to load walking data' });
        }
      });

    return () => {
      cancelled = true;
    };
  }, [summary, lens, requestKey, published]);

  const routeBase = useMemo<SpatialRouteBase | null>(() => {
    if (!site) return null;
    const origin = resolveOrigin(
      site,
      originMode === 'border' ? 'border:__first__' : 'point:__first__',
      null,
      walkMps,
    );
    const dj = runDijkstra(site, origin.seeds);
    return { origin, dj };
    // Split-bundle lens loads shallow-clone IndexedSite while preserving adjHead.
    // Routing only depends on the graph/origin, so do not rerun Dijkstra for
    // category or walking-budget changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [site?.adjHead, originMode, walkMps]);

  const routing = useMemo<SpatialRoutingState | null>(() => {
    if (!site || !routeBase) return null;
    const { origin, dj } = routeBase;
    const { evalPois, kpi } = evaluatePois(
      site,
      origin,
      dj,
      {
        walkMins,
        lens,
        ownershipMode: 'all',
        srcFilter: 'all',
        computeCrowFlies: false,
        walkMps,
      },
    );
    return {
      site,
      origin,
      dj,
      evalPois,
      reachableCount: kpi.reachableCount,
    };
  }, [site, routeBase, walkMins, lens, walkMps]);

  const fitPhysicalScale = useCallback(() => {
    const map = mapRef.current;
    if (!map) return;
    // Fit roughly one walking-radius plus breathing room around the site.
    // LatLng.toBounds is already centered and latitude-aware; passing the old
    // doubled radius made the initial comparison about one zoom level too wide.
    const fitSizeM = Math.max(800, walkMins * walkMps * 60 * 1.2);
    const bounds = L.latLng(summary.lat, summary.lon).toBounds(fitSizeM);
    map.fitBounds(bounds, {
      animate: false,
      padding: [8, 8],
      maxZoom: 18,
    });
  }, [summary.lat, summary.lon, walkMins, walkMps]);

  useEffect(() => {
    const el = mapHostRef.current;
    if (!el || mapRef.current) return;

    const renderer = L.canvas({ padding: 0.35 });
    const map = L.map(el, {
      center: [summary.lat, summary.lon],
      zoom: 15,
      maxZoom: 20,
      renderer,
      zoomControl: true,
      attributionControl: true,
      scrollWheelZoom: false,
      dragging: !coarsePointer,
      touchZoom: true,
    });
    const tiles = makeBasemapGroup(theme === 'dark' ? 'dark' : 'streets').addTo(map);
    const context = L.layerGroup().addTo(map);
    const network = L.layerGroup().addTo(map);
    const origin = L.layerGroup().addTo(map);
    const poi = L.layerGroup().addTo(map);
    const route = L.layerGroup().addTo(map);

    L.control.scale({ maxWidth: 90, metric: true, imperial: true }).addTo(map);

    map.on('click', () => {
      selectedPoiIdRef.current = null;
      setSelectedPoiId(null);
      route.clearLayers();
    });

    mapRef.current = map;
    rendererRef.current = renderer;
    tileGroupRef.current = tiles;
    layersRef.current = { context, network, origin, poi, route };

    const ro = new ResizeObserver(() => {
      map.invalidateSize({ pan: false });
    });
    ro.observe(el);

    return () => {
      ro.disconnect();
      Object.values({ context, network, origin, poi, route }).forEach((layer) => layer.clearLayers());
      map.remove();
      mapRef.current = null;
      rendererRef.current = null;
      tileGroupRef.current = null;
      layersRef.current = null;
    };
    // Site identity is the lifecycle boundary for each comparison pane.
    // Theme and walking-budget changes update tiles/layers without rebuilding Leaflet.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [summary.id, summary.lat, summary.lon]);

  useEffect(() => {
    const query = window.matchMedia('(pointer: coarse)');
    const onChange = () => {
      setCoarsePointer(query.matches);
      setPanEnabled(false);
    };
    query.addEventListener('change', onChange);
    return () => query.removeEventListener('change', onChange);
  }, []);

  useEffect(() => {
    const dragging = mapRef.current?.dragging;
    if (!dragging) return;
    if (coarsePointer && !panEnabled) dragging.disable();
    else dragging.enable();
  }, [coarsePointer, panEnabled, summary.id]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    if (tileGroupRef.current) map.removeLayer(tileGroupRef.current);
    tileGroupRef.current = makeBasemapGroup(theme === 'dark' ? 'dark' : 'streets').addTo(map);
  }, [theme]);

  const drawRoute = useCallback((item: EvaluatedPoi | null) => {
    const renderer = rendererRef.current;
    const route = layersRef.current?.route;
    if (!renderer || !route || !routing) return;
    route.clearLayers();
    if (!item) return;

    const coords = buildRouteToPoi(
      routing.site,
      routing.dj,
      routing.origin,
      item.poi,
    );
    const routeColor = readCssToken('--route-highlight', '#f43f5e');
    L.polyline(coords, {
      renderer,
      color: routeColor,
      weight: 4,
      opacity: 0.96,
      interactive: false,
    }).addTo(route);
    L.circleMarker([item.poi.lat, item.poi.lon], {
      renderer,
      radius: 7.5,
      color: '#ffffff',
      weight: 2,
      fillColor: routeColor,
      fillOpacity: 1,
      interactive: false,
    }).addTo(route);
  }, [routing]);

  useEffect(() => {
    const map = mapRef.current;
    const renderer = rendererRef.current;
    const layers = layersRef.current;
    if (!map || !renderer || !layers || !routing) return;

    const { site: loaded, origin, dj, evalPois } = routing;
    const fitKey = `${loaded.id}:${walkMins}`;
    if (lastFitKeyRef.current !== fitKey) {
      fitPhysicalScale();
      lastFitKeyRef.current = fitKey;
    }

    layers.context.clearLayers();
    layers.network.clearLayers();
    layers.origin.clearLayers();
    layers.poi.clearLayers();
    layers.route.clearLayers();

    if (loaded.context_polygons) {
      for (const cp of loaded.context_polygons) {
        L.polygon(cp.rings, {
          renderer,
          color: '#64748b',
          weight: 1,
          dashArray: '5,5',
          fillColor: '#64748b',
          fillOpacity: 0.08,
          interactive: false,
        }).addTo(layers.context);
      }
    }
    if (loaded.context_lines) {
      const fenceColor = readCssToken('--fence-color', '#ef4444');
      for (const cl of loaded.context_lines) {
        for (const line of cl.lines) {
          L.polyline(line, {
            renderer,
            color: fenceColor,
            weight: 2.2,
            dashArray: '6,5',
            opacity: 0.8,
            interactive: false,
          }).addTo(layers.context);
        }
      }
    }

    const segments = buildReachabilityNetworkSegments(loaded, origin, dj, walkMins);
    L.polyline(segments.unreachable, {
      renderer,
      color: readCssToken('--unreach-road', 'rgba(148,163,184,0.18)'),
      weight: 1,
      interactive: false,
    }).addTo(layers.network);
    L.polyline(segments.outer, {
      renderer,
      color: readCssToken('--reach-outer', '#2563eb'),
      weight: 2.2,
      opacity: 0.8,
      interactive: false,
    }).addTo(layers.network);
    L.polyline(segments.core, {
      renderer,
      color: readCssToken('--reach-core', '#38bdf8'),
      weight: 2.7,
      opacity: 0.95,
      interactive: false,
    }).addTo(layers.network);

    const borderColor = readCssToken('--border-poly', '#a855f7');
    const primaryBorder = loaded.border_origins[0]
      ? loaded.bordersById[loaded.border_origins[0].id]
      : null;
    if (origin.kind === 'border') {
      L.polygon(origin.border.rings, {
        renderer,
        color: borderColor,
        weight: 2.3,
        fillColor: borderColor,
        fillOpacity: 0.12,
        interactive: false,
      }).addTo(layers.origin);
      (origin.border.gates ?? []).forEach((gate) => {
        L.circleMarker(gate, {
          renderer,
          radius: 3,
          color: '#fff',
          weight: 1,
          fillColor: borderColor,
          fillOpacity: 0.95,
          interactive: false,
        }).addTo(layers.origin);
      });
    } else {
      if (primaryBorder) {
        L.polygon(primaryBorder.rings, {
          renderer,
          color: borderColor,
          weight: 1.6,
          dashArray: '5,4',
          fillColor: borderColor,
          fillOpacity: 0.055,
          opacity: 0.75,
          interactive: false,
        }).addTo(layers.origin);
      }
      L.polyline(
        [
          [origin.lat, origin.lon],
          [origin.snapLat, origin.snapLon],
        ],
        {
          renderer,
          color: borderColor,
          weight: 1.5,
          dashArray: '3,3',
          interactive: false,
        },
      ).addTo(layers.origin);
      L.circleMarker([origin.lat, origin.lon], {
        renderer,
        radius: 7,
        color: '#fff',
        weight: 2,
        fillColor: borderColor,
        fillOpacity: 1,
        interactive: false,
      }).addTo(layers.origin);
    }

    const strictColor = readCssToken('--poi-strict', '#f97316');
    const broadColor = readCssToken('--poi-broad', '#10b981');
    const ringColor = readCssToken('--surface-1', '#161922');
    const reachable = evalPois.filter((item) => item.reachable);
    if (selectedPoiIdRef.current && !reachable.some((item) => item.poi.id === selectedPoiIdRef.current)) {
      selectedPoiIdRef.current = null;
      setSelectedPoiId(null);
    }
    const markerRadius =
      reachable.length > 600 ? 2.8
      : reachable.length > 300 ? 3.4
      : reachable.length > 120 ? 4.4
      : 5.3;
    const markerOpacity = reachable.length > 300 ? 0.82 : 0.95;
    const markerWeight = reachable.length > 300 ? 1.05 : 1.4;

    const restoreSelectedRoute = () => {
      const id = selectedPoiIdRef.current;
      const selected = id ? reachable.find((item) => item.poi.id === id) ?? null : null;
      drawRoute(selected);
    };

    for (const item of reachable) {
      const marker = L.circleMarker([item.poi.lat, item.poi.lon], {
        renderer,
        radius: markerRadius,
        color: ringColor,
        weight: markerWeight,
        fillColor: item.poi.cat === 'strict' ? strictColor : broadColor,
        fillOpacity: markerOpacity,
      }).addTo(layers.poi);
      const tooltip = document.createElement('span');
      tooltip.textContent = `${item.poi.name} · ${item.walkMin.toFixed(1)} min (${Math.round(item.walkDistM)} m)`;
      marker.bindTooltip(
        tooltip,
        { direction: 'top', offset: [0, -4] },
      );
      marker.on('mouseover', () => drawRoute(item));
      marker.on('mouseout', restoreSelectedRoute);
      marker.on('click', (ev) => {
        L.DomEvent.stopPropagation(ev);
        selectedPoiIdRef.current = item.poi.id;
        setSelectedPoiId(item.poi.id);
        drawRoute(item);
      });
    }

    restoreSelectedRoute();
  }, [routing, walkMins, theme, fitPhysicalScale, drawRoute]);

  const selectedPoi = useMemo(() => {
    if (!routing || !selectedPoiId) return null;
    return routing.evalPois.find((item) => item.reachable && item.poi.id === selectedPoiId) ?? null;
  }, [routing, selectedPoiId]);
  const reachablePois = useMemo(() =>
    (routing?.evalPois.filter(item => item.reachable) ?? [])
      .sort((a, b) => a.poi.name.localeCompare(b.poi.name) || a.walkMin - b.walkMin),
    [routing]);

  const selectRoute = (id: string) => {
    const item = reachablePois.find(p => p.poi.id === id) ?? null;
    selectedPoiIdRef.current = item?.poi.id ?? null;
    setSelectedPoiId(item?.poi.id ?? null);
    drawRoute(item);
    // Keep the comparable framing whenever the destination is already visible.
    if (item) mapRef.current?.panInside([item.poi.lat, item.poi.lon], {
      padding: [36, 36],
      animate: false,
    });
  };

  const originLabel =
    routing?.origin.label ??
    (originMode === 'border' ? summary.primary_border_label : summary.primary_point_label);

  return (
    <article className="compare-spatial-pane" style={{ '--compare-slot-color': slotColor } as React.CSSProperties}>
      <header className="compare-spatial-pane-header">
        <div className="compare-spatial-pane-title">
          <h3>
            <span className="compare-site-dot" aria-hidden="true" />
            {summary.name}
          </h3>
          <p>{summary.city}, {summary.state}</p>
        </div>
        <div className="compare-spatial-count">
          <strong>{routing && covered ? routing.reachableCount.toLocaleString() : '—'}</strong>
          <span>{lensDesc.shortLabel} · {walkMins} min</span>
          {!covered && <span>Outside coverage</span>}
        </div>
      </header>

      <div className="compare-spatial-origin" title={routing?.origin.description}>
        <span>{originMode === 'border' ? 'Boundary' : 'Main point'}</span>
        <strong>{originLabel}</strong>
      </div>
      {!covered && (
        <p className="card-subtitle" role="status" style={{ margin: 0, padding: '6px 10px' }}>
          Coverage ends at {summary.valid_until_min} min. Map shows available data only; complete count unavailable.
        </p>
      )}

      <div className="compare-spatial-map-stage">
        <div ref={mapHostRef} className="compare-spatial-map-host" role="region" aria-label={`${summary.name} walking reach map`} />
        {loading && (
          <div className="compare-spatial-map-status" role="status">
            <Loader2 size={15} className="spin" />
            Loading {lensDesc.shortLabel.toLowerCase()}…
          </div>
        )}
        {loadError && (
          <div className="compare-spatial-map-status compare-spatial-map-error" role="alert">
            <span>Data unavailable: {loadError}</span>
            {published && <button type="button" className="btn-sm" onClick={() => setRetry((n) => n + 1)}>Retry</button>}
          </div>
        )}
        <div className="compare-map-actions">
          {coarsePointer && (
            <Button className="compare-pan-toggle" aria-pressed={panEnabled}
              data-active={panEnabled}
              onClick={() => setPanEnabled(enabled => !enabled)}
              aria-label={`${summary.name}: ${panEnabled ? 'stop panning and scroll page' : 'enable map panning'}`}>
              <Hand size={14} /> {panEnabled ? 'Scroll page' : 'Pan map'}
            </Button>
          )}
          <Button
            className="compare-spatial-reset"
            onClick={fitPhysicalScale}
            aria-label={`Reset scale for ${summary.name}`}
            title="Reset to the shared physical map scale"
          >
            <RotateCcw size={12} />
            <span>Reset scale</span>
          </Button>
        </div>
      </div>

      <footer className="compare-spatial-pane-footer">
        <div className="compare-route-control">
          <Select aria-label={`Reachable destinations from ${summary.name}`}
            value={selectedPoi?.poi.id ?? ''}
            disabled={loading || !!loadError || reachablePois.length === 0}
            onChange={event => selectRoute(event.target.value)}>
            <option value="">{loading ? 'Loading walking data…' : loadError ? 'Walking data unavailable' :
              reachablePois.length === 0 ? (covered ? 'No reachable places' : 'No places in available data') : 'Choose a reachable place…'}</option>
            {reachablePois.map(item => <option key={item.poi.id} value={item.poi.id}>{routeLabel(item)}</option>)}
          </Select>
          {selectedPoi && <span className="compare-spatial-route-summary" role="status">
            {!covered ? 'Available data: ' : ''}{routeLabel(selectedPoi)}
          </span>}
        </div>
        <button
          type="button"
          className="btn-sm"
          onClick={() => onOpenOnMap(summary.id, originMode, lens, walkMins)}
        >
          <ExternalLink size={12} />
          Explore
        </button>
      </footer>
    </article>
  );
};
