import { observeSettledWorkspaceSize } from '../utils/workspaceResize';
import { Button } from './ui/Controls';
import { formatQueryResult } from '../utils/metricEngine';
import React, { useEffect, useMemo, useRef, useState } from 'react';
import L from 'leaflet';
import { RotateCcw } from 'lucide-react';
import {
  formatMetricValue,
  getMetricValue,
  getSequentialColor,
  getSequentialRamp,
  getUsMapMetricOptionsForContext,
  compactMeasurementLabel,
  type PrimaryMeasurement,
  getPrimaryMeasurementResult,
  type UsMapMetric,
} from '../utils/metrics';
import { getMapScaleBounds, mapSwatchTextColor, normalizeMapValue, summarizeMapCluster } from '../utils/mapMetricScale';
import { getLensDescriptor } from '../utils/taxonomy';
import { getCollectionProfile, type CollectionProfile } from '../utils/collections';
import type {
  NormalizedGroupMetrics,
  SiteSummary,
  ThemeMode,
} from '../types/data';

export interface UsCampusMapProps {
  sites: SiteSummary[];
  metric: UsMapMetric;
  onChangeMetric: (m: UsMapMetric) => void;
  theme: ThemeMode;
  /** Presentation of the active collection (map view, rank, per-1k). */
  profile?: CollectionProfile;
  lens?: string;
  groupMetrics?: NormalizedGroupMetrics | null;
  lunchBellActive?: boolean;
  primaryHorizon?: PrimaryMeasurement;
  selectedSiteId: string | null;
  onSelectSite: (siteId: string | null) => void;
}

const US_CENTER: [number, number] = [38.8, -96.5];
const US_ZOOM = 4;
const DEFAULT_PROFILE = getCollectionProfile('universities');

// A viewport belongs to one collection and survives toggling Map/Table/Scatter.
// Keep it in memory for this session; filters and metric changes do not reset it.
const collectionCameras = new Map<string, { center: L.LatLng; zoom: number; selection: string | null }>();

function saveCamera(map: L.Map, collection: string, selection: string | null) {
  collectionCameras.set(collection, { center: map.getCenter(), zoom: map.getZoom(), selection });
}

function restoreCamera(map: L.Map, profile: CollectionProfile, sites: SiteSummary[]): string | null {
  const camera = collectionCameras.get(profile.id);
  if (camera) {
    map.setView(camera.center, camera.zoom, { animate: false });
    return camera.selection;
  }
  showHomeView(map, profile, sites);
  return null;
}

function formatMedian(value: number | null, metric: UsMapMetric, primaryHorizon: PrimaryMeasurement): string {
  if (metric === 'border_10m_broad') return formatMetricValue(value, metric, primaryHorizon);
  // Count medians can end in .5 even though individual counts are integers.
  if (value !== null && !['eats_per_1k', 'indie_pct_10m', 'bubble_ratio'].includes(metric)) {
    return value.toLocaleString(undefined, { maximumFractionDigits: 1 });
  }
  return formatMetricValue(value, metric);
}

/** Show a collection's home view: the US, a fixed regional view, or the sites' bounds. */
function showHomeView(map: L.Map, profile: CollectionProfile, sites: SiteSummary[]): void {
  if (profile.map === 'us') {
    map.setView(US_CENTER, US_ZOOM, { animate: false });
  } else if (profile.map === 'fit') {
    const pts = sites.map((s) => [s.lat, s.lon] as [number, number]);
    if (pts.length === 0) map.setView(US_CENTER, US_ZOOM, { animate: false });
    else map.fitBounds(L.latLngBounds(pts), { padding: [40, 40], maxZoom: 13, animate: false });
  } else {
    map.setView(profile.map.center, profile.map.zoom, { animate: false });
  }
}
const HAWAII_CENTER: [number, number] = [21.2988, -157.8171];
const HAWAII_ZOOM = 12;

function makeUsTiles(theme: ThemeMode): L.LayerGroup {
  const attr = 'Tiles &copy; Esri &mdash; OpenStreetMap, USGS';
  if (theme === 'light') {
    return L.layerGroup([
      L.tileLayer(
        'https://server.arcgisonline.com/ArcGIS/rest/services/World_Topo_Map/MapServer/tile/{z}/{y}/{x}',
        {
          attribution: attr,
          maxNativeZoom: 19,
          maxZoom: 20,
        },
      ),
    ]);
  }

  return L.layerGroup([
    L.tileLayer(
      'https://server.arcgisonline.com/ArcGIS/rest/services/World_Street_Map/MapServer/tile/{z}/{y}/{x}',
      {
        attribution: attr,
        maxNativeZoom: 19,
        maxZoom: 20,
        className: 'dark-map-tiles',
      },
    ),
  ]);
}

export const UsCampusMap: React.FC<UsCampusMapProps> = ({
  sites,
  metric,
  onChangeMetric,
  theme,
  profile = DEFAULT_PROFILE,
  lens = 'food',
  groupMetrics = null,
  lunchBellActive = false,
  primaryHorizon = lunchBellActive ? 'lunch_bell' : 'border_10m',
  selectedSiteId,
  onSelectSite,
}) => {
  const hostRef = useRef<HTMLDivElement>(null);
  const mapRef = useRef<L.Map | null>(null);
  const canvasRef = useRef<L.SVG | null>(null);
  const tileRef = useRef<L.LayerGroup | null>(null);
  const markerLayerRef = useRef<L.LayerGroup | null>(null);
  const prevCollectionRef = useRef<string>(profile.id);
  const lastSelectionRef = useRef<string | null>(null);

  const inspectedId = selectedSiteId;
  const [mapZoom, setMapZoom] = useState(US_ZOOM);

  const lensDesc = useMemo(() => getLensDescriptor(lens), [lens]);
  const metricOptions = useMemo(
    () =>
      getUsMapMetricOptionsForContext(
        lensDesc.shortLabel,
        profile,
        lunchBellActive,
        primaryHorizon,
      ),
    [lensDesc.shortLabel, profile, lunchBellActive, primaryHorizon],
  );
  const effectiveMetric: UsMapMetric = metricOptions.some((o) => o.id === metric)
    ? metric
    : 'border_10m_broad';

  const inspectedSite = useMemo(
    () => sites.find((s) => s.id === inspectedId) ?? null,
    [sites, inspectedId],
  );

  const hasHawaii = useMemo(
    () => profile.map === 'us' && sites.some((s) => s.state === 'HI'),
    [profile, sites],
  );

  // Use exactly the same finite metric values for the scale and the marks.
  const siteValues = useMemo(() => sites.map((s) => {
    const result = effectiveMetric === 'border_10m_broad' ? getPrimaryMeasurementResult(s, lens, primaryHorizon, groupMetrics) : null;
    const value = result ? result.value : getMetricValue(s, effectiveMetric, lens, groupMetrics, lunchBellActive, primaryHorizon);
    return { s, result, val: value !== null && Number.isFinite(value) ? value : null };
  }), [sites, effectiveMetric, lens, groupMetrics, lunchBellActive, primaryHorizon]);
  const scaleBounds = useMemo(() => getMapScaleBounds(siteValues.map(({ val }) => val)), [siteValues]);

  useEffect(() => {
    const el = hostRef.current;
    if (!el || mapRef.current) return;

    // A collection has only hundreds of marks. SVG is inexpensive here and
    // avoids Leaflet's deferred canvas redraw race during workspace remounts.
    const renderer = L.svg({ padding: 0.4 });
    const map = L.map(el, {
      center: US_CENTER,
      zoom: US_ZOOM,
      maxZoom: 20,
      renderer,
      zoomControl: true,
      scrollWheelZoom: true,
    });
    lastSelectionRef.current = restoreCamera(map, profile, sites);

    tileRef.current = makeUsTiles(theme).addTo(map);
    markerLayerRef.current = L.layerGroup().addTo(map);
    mapRef.current = map;
    canvasRef.current = renderer;

    setMapZoom(map.getZoom());
    map.on('zoomend', () => setMapZoom(map.getZoom()));

    const stopObserving = observeSettledWorkspaceSize([el], () => map.invalidateSize({ pan: true, animate: false }));

    return () => {
      stopObserving();
      map.stop();
      saveCamera(map, prevCollectionRef.current, lastSelectionRef.current);
      // Detach paths while the renderer is still alive.
      markerLayerRef.current?.clearLayers();
      map.remove();
      mapRef.current = null;
      canvasRef.current = null;
      tileRef.current = null;
      markerLayerRef.current = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    const prev = prevCollectionRef.current;
    const map = mapRef.current;
    if (!map || prev === profile.id) return;
    map.stop();
    saveCamera(map, prev, lastSelectionRef.current);
    prevCollectionRef.current = profile.id;
    lastSelectionRef.current = restoreCamera(map, profile, sites);
    setMapZoom(map.getZoom());
    // Re-frame only when the collection changes, not on every slice/filter change.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [profile.id]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    if (tileRef.current) map.removeLayer(tileRef.current);
    tileRef.current = makeUsTiles(theme).addTo(map);
  }, [theme]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    const clearSelection = () => onSelectSite(null);
    map.on('click', clearSelection);
    return () => { map.off('click', clearSelection); };
  }, [onSelectSite]);

  // Reveal a new explicit selection, without undoing a user's manual pan on
  // metric/filter updates or when the same selection survives a remount.
  useEffect(() => {
    const map = mapRef.current;
    if (!map || lastSelectionRef.current === inspectedId) return;
    lastSelectionRef.current = inspectedId;
    if (!inspectedSite) return;
    const location = L.latLng(inspectedSite.lat, inspectedSite.lon);
    if (!map.getBounds().pad(-0.12).contains(location)) map.panTo(location, { animate: false });
  }, [inspectedId, inspectedSite, profile.id]);

  useEffect(() => {
    const layer = markerLayerRef.current;
    const renderer = canvasRef.current;
    const map = mapRef.current;
    if (!layer || !renderer || !map) return;
    layer.clearLayers();

    const surfaceRing = theme === 'dark' ? '#161922' : '#ffffff';
    const metricLabel =
      metricOptions.find((o) => o.id === effectiveMetric)?.label ??
      effectiveMetric;

    const entries = siteValues.map(({ s, val, result }) => ({ s, val, result, pixel: map.project([s.lat, s.lon], mapZoom) }));
    type Entry = typeof entries[number];
    // Group nearby marks in projected screen pixels; cluster counts refer only
    // to sites, never to their potentially overlapping walking catchments.
    const groups: { pixel: L.Point; entries: Entry[] }[] = [];
    for (const entry of entries) {
      const group = groups.find((g) => g.pixel.distanceTo(entry.pixel) < 36);
      if (group) group.entries.push(entry);
      else groups.push({ pixel: entry.pixel, entries: [entry] });
    }
    const singles: Entry[] = [];
    for (const group of groups) {
      if (group.entries.length === 1) {
        singles.push(group.entries[0]);
        continue;
      }
      const position = map.unproject(group.pixel, mapZoom);
      const hasSelection = group.entries.some(({ s }) => s.id === inspectedId);
      const badge = document.createElement('span');
      badge.className = 'rankings-map-cluster';
      if (hasSelection) badge.dataset.selected = 'true';
      const { median, known, total } = summarizeMapCluster(group.entries.map(({ val }) => val));
      const censored = group.entries.filter(({ result }) => result?.status === 'not_reached').length;
      badge.textContent = String(total);
      if (median === null) {
        badge.style.borderStyle = censored === total ? 'dotted' : 'dashed';
        if (censored === total) badge.style.borderColor = '#d69b55';
      } else {
        const color = getSequentialColor(normalizeMapValue(median, scaleBounds), theme);
        badge.style.backgroundColor = color;
        badge.style.color = mapSwatchTextColor(color);
      }
      const clusterLabel = `${total} nearby sites${hasSelection ? ' · contains selected site' : ''}`;
      const medianLabel = `Median ${metricLabel}: ${median === null ? 'Unavailable' : formatMedian(median, effectiveMetric, primaryHorizon)} (${known} of ${total} numeric${censored ? `; ${censored} not reached` : ''}; ${total - known - censored} unavailable)`;
      badge.title = `${clusterLabel}; ${medianLabel}`;
      const marker = L.marker(position, {
        icon: L.divIcon({
          className: 'rankings-cluster-icon',
          html: badge,
          iconSize: [34, 34],
          iconAnchor: [17, 17],
        }),
        title: `${clusterLabel}; ${medianLabel}; open site list`,
        bubblingMouseEvents: false,
      }).addTo(layer);
      const popup = document.createElement('div');
      popup.className = 'rankings-cluster-popup';
      const heading = document.createElement('strong');
      heading.textContent = clusterLabel;
      popup.append(heading);
      const caption = document.createElement('span');
      caption.textContent = medianLabel;
      popup.append(caption);
      const zoom = document.createElement('button');
      zoom.type = 'button';
      zoom.className = 'btn-sm';
      zoom.textContent = 'Zoom in';
      zoom.disabled = mapZoom >= map.getMaxZoom();
      zoom.onclick = () => {
        map.closePopup();
        map.setView(position, Math.min(map.getMaxZoom(), mapZoom + 2));
      };
      popup.append(zoom);
      const list = document.createElement('div');
      list.className = 'rankings-cluster-list';
      for (const { s, val, result } of [...group.entries].sort((a, b) => a.s.name.localeCompare(b.s.name))) {
        const button = document.createElement('button');
        button.type = 'button';
        button.textContent = `${s.name} · ${result?.status === 'not_reached' ? formatQueryResult(result) + ' (not reached)' : val === null ? 'Unavailable' : formatMetricValue(val, effectiveMetric, primaryHorizon)}`;
        button.setAttribute('aria-pressed', String(s.id === inspectedId));
        button.onclick = () => {
          map.closePopup();
          onSelectSite(s.id);
        };
        list.append(button);
      }
      popup.append(list);
      marker.bindPopup(popup, { maxWidth: 300, minWidth: 180 });
    }

    // Paint the selection last so it remains visible above other site marks.
    singles.sort((a, b) => {
      if (a.s.id === inspectedId) return 1;
      if (b.s.id === inspectedId) return -1;
      return (a.val ?? -Infinity) - (b.val ?? -Infinity);
    });
    for (const { s, val, result } of singles) {
      const t = val === null ? 0 : normalizeMapValue(val, scaleBounds);
      const fill = val === null ? 'transparent' : getSequentialColor(t, theme);
      const radius = 5.5 + t * 9.5;
      const isSelected = s.id === inspectedId;

      const marker = L.circleMarker([s.lat, s.lon], {
        renderer,
        radius: isSelected ? radius + 2.5 : radius,
        color: isSelected
          ? theme === 'dark'
            ? '#f1f3f8'
            : '#0f172a'
          : result?.status === 'not_reached' ? '#d69b55' : val === null ? '#94a3b8' : surfaceRing,
        weight: 2, // 2px surface ring per dataviz marks-and-anatomy spec
        fillColor: fill,
        fillOpacity: val === null ? 0 : 0.92,
        dashArray: result?.status === 'not_reached' ? '1 4' : val === null ? '3 2' : undefined,
      }).addTo(layer);

      // Build tooltip safely with textContent (values lead, labels follow)
      const tip = document.createElement('div');
      const headerRow = document.createElement('div');
      const schoolStrong = document.createElement('strong');
      schoolStrong.textContent = s.short_name;
      const locSpan = document.createElement('span');
      locSpan.style.color = 'var(--muted)';
      locSpan.textContent = ` (${s.city}, ${s.state})`;
      headerRow.append(schoolStrong, locSpan);

      const valueRow = document.createElement('div');
      valueRow.className = 'tabular';
      const valStrong = document.createElement('strong');
      valStrong.textContent = result?.status === 'not_reached' ? formatQueryResult(result) + ' (not reached)' : val === null ? 'Unavailable' : formatMetricValue(val, effectiveMetric, primaryHorizon);
      const lblSpan = document.createElement('span');
      lblSpan.style.color = 'var(--muted)';
      lblSpan.textContent = ` ${metricLabel}`;
      valueRow.append(valStrong, lblSpan);

      tip.append(headerRow, valueRow);
      marker.bindTooltip(tip, { direction: 'top', offset: [0, -6] });

      marker.on('click', (e) => {
        L.DomEvent.stopPropagation(e);
        onSelectSite(s.id);
      });
    }
  }, [
    siteValues,
    effectiveMetric,
    metricOptions,
    scaleBounds,
    theme,
    inspectedId,
    mapZoom,
    onSelectSite,
  ]);

  const ramp = getSequentialRamp(theme);
  const resetViewLabel =
    profile.map === 'us'
      ? 'Reset US View'
      : profile.map === 'fit'
        ? 'Reset View'
        : `Reset ${profile.map.label} View`;

  return (
    <div className="rankings-map-body" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
      <div
        style={{
          display: 'flex',
          flexWrap: 'wrap',
          justifyContent: 'space-between',
          alignItems: 'center',
          gap: 10,
        }}
      >
        <div
          className="rankings-map-metric-field"
          style={{
            display: 'flex',
            flexWrap: 'wrap',
            alignItems: 'center',
            gap: 8,
            minWidth: 0,
          }}
        >
          <span
            style={{ fontSize: 12, fontWeight: 600, color: 'var(--muted)' }}
          >
            Map metric
          </span>
          <select
            className="select-input"
            aria-label="Map metric"
            title={metricOptions.find(opt => opt.id === effectiveMetric)?.label}
            style={{ width: 'auto', maxWidth: '100%' }}
            value={effectiveMetric}
            onChange={(e) => onChangeMetric(e.target.value as UsMapMetric)}
          >
            {metricOptions.map((opt) => (
              <option key={opt.id} value={opt.id}>
                {opt.id === 'border_10m_broad' ? `Primary: ${compactMeasurementLabel(primaryHorizon)}` : opt.label}
              </option>
            ))}
          </select>
        </div>

        {/* Sequential Single-Hue Legend + Hawaii Quick Jump + Reset View */}
        <div
          style={{
            display: 'flex',
            flexWrap: 'wrap',
            alignItems: 'center',
            gap: 10,
          }}
        >
          {scaleBounds.known > 0 && <div
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 6,
              fontSize: 11.5,
              color: 'var(--muted)',
            }}
            className="tabular"
          >
            <span>{scaleBounds.min === scaleBounds.max ? 'All known: ' : ''}{formatMetricValue(scaleBounds.min, effectiveMetric, primaryHorizon)}</span>
            <div style={{ display: 'inline-flex', gap: 2 }}>
              {(scaleBounds.min === scaleBounds.max ? [getSequentialColor(0.5, theme)] : ramp).map((hex) => (
                <span
                  key={hex}
                  style={{
                    width: 16,
                    height: 8,
                    borderRadius: 2,
                    background: hex,
                  }}
                />
              ))}
            </div>
            {scaleBounds.min !== scaleBounds.max && <span>{formatMetricValue(scaleBounds.upper, effectiveMetric, primaryHorizon)}{scaleBounds.max > scaleBounds.upper ? '+' : ''}</span>}
          </div>}
          <span className="rankings-map-key"><span className="rankings-unknown-dot" /> Unavailable</span>
          {siteValues.some(({ result }) => result?.status === 'not_reached') && <span className="rankings-map-key"><span className="rankings-unknown-dot" style={{borderColor: '#d69b55', borderStyle: 'dotted'}} /> Not reached</span>}
          <span className="rankings-map-key" title="Cluster number is the number of nearby sites; color is the median metric among sites with known values.">
            <span className="rankings-cluster-key">#</span>
            <span className="rankings-cluster-key-copy">
              <span className="rankings-cluster-key-long">Clusters: count · median</span>
              <span className="rankings-cluster-key-short">Clusters</span>
            </span>
          </span>

          <div style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
            {hasHawaii && (
              <Button
                type="button"

                onClick={() =>
                  mapRef.current?.setView(HAWAII_CENTER, HAWAII_ZOOM)
                }
                title="Jump to Hawaii campuses"
              >
                <span>Hawaii</span>
              </Button>
            )}
            <Button
              type="button"

              aria-label={resetViewLabel}
              title={resetViewLabel}
              onClick={() => {
                if (mapRef.current) showHomeView(mapRef.current, profile, sites);
              }}
            >
              <RotateCcw size={12} />
              <span className="rankings-map-reset-label">
                {resetViewLabel}
              </span>
            </Button>
          </div>
        </div>
      </div>

      <div
        className="rankings-map-stage"
        style={{
          position: 'relative',
          width: '100%',
          borderRadius: 10,
          overflow: 'hidden',
          border: '1px solid var(--border)',
        }}
      >
        <div ref={hostRef} className="leaflet-host" />
      </div>


    </div>
  );
};
