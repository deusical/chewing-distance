import L from 'leaflet';
import type { BasemapMode } from '../types/data';

export function makeBasemapGroup(mode: BasemapMode): L.LayerGroup {
  const esriAttr =
    'Tiles &copy; Esri &mdash; OpenStreetMap, USGS | POIs: OSM + Overture + FSQ + ATP + Gov';
  if (mode === 'satellite') {
    return L.layerGroup([
      L.tileLayer(
        'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',
        { attribution: esriAttr, maxNativeZoom: 19, maxZoom: 20 },
      ),
      L.tileLayer(
        'https://server.arcgisonline.com/ArcGIS/rest/services/Reference/World_Boundaries_and_Places/MapServer/tile/{z}/{y}/{x}',
        { maxNativeZoom: 19, maxZoom: 20, opacity: 0.85 },
      ),
    ]);
  }
  if (mode === 'streets') {
    return L.layerGroup([
      L.tileLayer(
        'https://server.arcgisonline.com/ArcGIS/rest/services/World_Topo_Map/MapServer/tile/{z}/{y}/{x}',
        {
          attribution: esriAttr,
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
        attribution: esriAttr,
        maxNativeZoom: 19,
        maxZoom: 20,
        className: 'dark-map-tiles',
      },
    ),
  ]);
}

export function readCssToken(name: string, fallback: string): string {
  if (typeof document === 'undefined') return fallback;
  const val = getComputedStyle(document.documentElement)
    .getPropertyValue(name)
    .trim();
  return val || fallback;
}
