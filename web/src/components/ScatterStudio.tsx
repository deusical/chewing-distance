import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  computeLogTicks,
  compactMeasurementLabel,
  formatMetricValue,
  getControlSlotColor,
  getMetricValue,
  getPrimaryMeasurementResult,
  getScatterOptionsForContext,
  projectScaleValue,
  type PrimaryMeasurement,
  type ScatterXMetric,
  type ScatterYMetric,
} from '../utils/metrics';
import { getLensDescriptor } from '../utils/taxonomy';
import { measurementQuery, metricUnit } from '../utils/metricEngine';
import { getCollectionProfile, type CollectionProfile } from '../utils/collections';
import type {
  NormalizedGroupMetrics,
  ScaleMode,
  SiteSummary,
  ThemeMode,
} from '../types/data';

const DEFAULT_PROFILE = getCollectionProfile('universities');

export interface ScatterStudioProps {
  sites: SiteSummary[];
  xMetric: ScatterXMetric;
  yMetric: ScatterYMetric;
  scaleMode: ScaleMode;
  onChangeX: (x: ScatterXMetric) => void;
  onChangeY: (y: ScatterYMetric) => void;
  onChangeScaleMode: (mode: ScaleMode) => void;
  theme: ThemeMode;
  /** Presentation of the active collection (rank, enrollment, legend labels). */
  profile?: CollectionProfile;
  lens?: string;
  groupMetrics?: NormalizedGroupMetrics | null;
  lunchBellActive?: boolean;
  primaryHorizon?: PrimaryMeasurement;
  selectedSiteId: string | null;
  onSelectSite: (siteId: string | null) => void;
}

function niceTicks(minVal: number, maxVal: number, count = 5): number[] {
  if (!Number.isFinite(minVal) || !Number.isFinite(maxVal)) return [0, 1];
  if (Math.abs(maxVal - minVal) < 1e-9) return [minVal];
  const rawStep = (maxVal - minVal) / Math.max(1, count);
  const mag = Math.pow(10, Math.floor(Math.log10(rawStep)));
  const residual = rawStep / mag;
  const step =
    residual <= 1.5
      ? 1 * mag
      : residual <= 3
        ? 2 * mag
        : residual <= 7
          ? 5 * mag
          : 10 * mag;

  const lo = Math.floor(minVal / step) * step;
  const hi = Math.ceil(maxVal / step) * step;
  const ticks: number[] = [];
  for (let v = lo; v <= hi + step * 0.5; v += step) {
    ticks.push(Math.round(v * 1e6) / 1e6);
    if (ticks.length > 14) break;
  }
  return ticks;
}

function formatAxisTick(
  v: number,
  metric: ScatterXMetric | ScatterYMetric,
  axisMax: number,
): string {
  if (metric === 'usnews_rank') return `#${Math.round(v)}`;
  if (metric === 'indie_pct_10m') return `${Math.round(v)}%`;
  if (v === 0) return '0';
  if (axisMax >= 10000) {
    const k = v / 1000;
    return Number.isInteger(k) ? `${k}K` : `${k.toFixed(1)}K`;
  }
  return v.toLocaleString();
}

export const ScatterStudio: React.FC<ScatterStudioProps> = ({
  sites,
  xMetric,
  yMetric,
  scaleMode,
  onChangeX,
  onChangeY,
  onChangeScaleMode,
  theme,
  profile = DEFAULT_PROFILE,
  lens = 'food',
  groupMetrics = null,
  lunchBellActive = false,
  primaryHorizon = lunchBellActive ? 'lunch_bell' : 'border_10m',
  selectedSiteId,
  onSelectSite,
}) => {
  const wrapperRef = useRef<HTMLDivElement>(null);
  const bodyRef = useRef<HTMLDivElement>(null);
  const controlsRef = useRef<HTMLDivElement>(null);

  const [hostWidth, setHostWidth] = useState<number>(900);
  const [availableHeight, setAvailableHeight] = useState<number | null>(null);
  const [hoveredId, setHoveredId] = useState<string | null>(null);
  const pinnedId = selectedSiteId;

  const lensDesc = useMemo(() => getLensDescriptor(lens), [lens]);
  const { xOptions, yOptions } = useMemo(
    () =>
      getScatterOptionsForContext(
        lensDesc.shortLabel,
        profile,
        lunchBellActive,
        primaryHorizon,
      ),
    [lensDesc.shortLabel, profile, lunchBellActive, primaryHorizon],
  );

  const hasEnrollment = useMemo(
    () => sites.some((s) => s.ug_enrollment != null && s.ug_enrollment > 0),
    [sites],
  );
  // Fall back when the collection lacks the requested axis (no rank, enrollment or per-1k).
  const effectiveX: ScatterXMetric = xOptions.some((o) => o.id === xMetric)
    ? xMetric
    : profile.enrollment && hasEnrollment
      ? 'ug_enrollment'
      : 'point_10m_broad';
  const effectiveY: ScatterYMetric = yOptions.some((o) => o.id === yMetric)
    ? yMetric
    : 'border_10m_broad';

  useEffect(() => {
    const el = wrapperRef.current;
    const body = bodyRef.current;
    const controls = controlsRef.current;
    if (!el || !body || !controls) return;
    const syncSize = () => {
      if (el.clientWidth > 0) {
        setHostWidth(el.clientWidth);
      }
      // A desktop pane is height-constrained. On narrow layouts the natural
      // chart height remains appropriate for the outer scroll view.
      const gap = parseFloat(getComputedStyle(body).rowGap) || 0;
      setAvailableHeight(window.matchMedia('(min-width: 1181px)').matches
        ? Math.max(0, Math.floor(body.clientHeight - controls.offsetHeight - gap))
        : null);
    };
    syncSize();
    if (typeof ResizeObserver === 'undefined') return;
    const ro = new ResizeObserver(syncSize);
    ro.observe(el);
    ro.observe(body);
    ro.observe(controls);
    return () => ro.disconnect();
  }, []);

  const svgW = Math.max(320, Math.round(hostWidth));
  const isNarrow = svgW < 560;
  const preferredHeight = isNarrow ? 310 : 400;
  // Keep axes readable; exceptionally short panes can still scroll.
  const svgH = availableHeight === null ? preferredHeight : Math.max(240, Math.min(preferredHeight, availableHeight));
  const pad = useMemo(
    () => ({
      top: 22,
      right: isNarrow ? 18 : 32,
      bottom: 44,
      left: isNarrow ? 48 : 64,
    }),
    [isNarrow],
  );
  const plotW = Math.max(80, svgW - pad.left - pad.right);
  const plotH = Math.max(80, svgH - pad.top - pad.bottom);

  const primaryUnit = metricUnit(measurementQuery(lens, primaryHorizon));
  const ratioAxis = effectiveY === 'border_10m_broad' && primaryUnit === 'ratio';
  const isLogDisabled = effectiveY === 'indie_pct_10m';
  const effectiveScale: ScaleMode = isLogDisabled ? 'linear' : scaleMode;

  const points = useMemo(() => {
    const out: {
      site: SiteSummary;
      xVal: number;
      yVal: number;
      color: string;
    }[] = [];

    for (const s of sites) {
      const xv = getMetricValue(
        s,
        effectiveX,
        lens,
        groupMetrics,
        lunchBellActive,
        primaryHorizon,
      );
      const yv = getMetricValue(
        s,
        effectiveY,
        lens,
        groupMetrics,
        lunchBellActive,
        primaryHorizon,
      );
      if (xv === null || yv === null || !Number.isFinite(xv) || !Number.isFinite(yv)) continue;
      const effectiveControl = s.control || profile.defaultControl || '';
      out.push({
        site: s,
        xVal: xv,
        yVal: yv,
        color: getControlSlotColor(effectiveControl, theme),
      });
    }
    return out;
  }, [
    sites,
    effectiveX,
    effectiveY,
    lens,
    groupMetrics,
    lunchBellActive,
    primaryHorizon,
    profile,
    theme,
  ]);

  const censoredSites = useMemo(() => new Set(effectiveY === 'border_10m_broad' ? sites.filter(s => getPrimaryMeasurementResult(s, lens, primaryHorizon, groupMetrics).status === 'not_reached').map(s => s.id) : []), [sites, effectiveY, lens, primaryHorizon, groupMetrics]);

  const { xTicks, yTicks, xScale, yScale } = useMemo(() => {
    if (points.length === 0) {
      return {
        xTicks: [0, 1],
        yTicks: [0, 1],
        xScale: () => pad.left,
        yScale: () => pad.top + plotH,
      };
    }

    let xMin = Math.min(...points.map((p) => p.xVal));
    let xMax = Math.max(...points.map((p) => p.xVal));
    if (effectiveX !== 'usnews_rank' && effectiveX !== 'indie_pct_10m') {
      xMin = Math.min(0, xMin);
    }
    if (xMax === xMin) xMax = xMin + 1;

    const xt = niceTicks(xMin, xMax, isNarrow ? 4 : 6);
    const domX0 = xt[0];
    const domX1 = xt[xt.length - 1];
    const computeX = (v: number) =>
      pad.left + ((v - domX0) / Math.max(1e-9, domX1 - domX0)) * plotW;

    if (effectiveScale === 'log') {
      const yMax = Math.max(0, ...points.map((p) => p.yVal));
      const yt = computeLogTicks(yMax);
      const domY1 = yt[yt.length - 1] || 5;
      const logMax = Math.max(1e-9, projectScaleValue(domY1, 'log'));
      return {
        xTicks: xt,
        yTicks: yt,
        xScale: computeX,
        yScale: (v: number) =>
          pad.top + plotH - (projectScaleValue(v, 'log') / logMax) * plotH,
      };
    }

    let yMin = Math.min(0, ...points.map((p) => p.yVal));
    let yMax = Math.max(...points.map((p) => p.yVal));
    if (effectiveY === 'indie_pct_10m') {
      yMin = Math.max(
        0,
        Math.floor((Math.min(...points.map((p) => p.yVal)) - 5) / 10) * 10,
      );
    }
    if (ratioAxis) {
      // A ratio is centered conceptually on parity, not zero. Keep the observed
      // range and 1? visible without wasting most of the plot on empty space.
      const min = Math.min(1, ...points.map((p) => p.yVal));
      const max = Math.max(1, yMax);
      const margin = Math.max(0.05, (max - min) * 0.08);
      yMin = Math.max(0, min - margin);
      yMax = max + margin;
    }
    if (yMax === yMin) yMax = yMin + 1;

    const yt = niceTicks(yMin, yMax, isNarrow ? 4 : 5);
    const domY0 = yt[0];
    const domY1 = yt[yt.length - 1];

    return {
      xTicks: xt,
      yTicks: yt,
      xScale: computeX,
      yScale: (v: number) =>
        pad.top +
        plotH -
        ((v - domY0) / Math.max(1e-9, domY1 - domY0)) * plotH,
    };
  }, [points, effectiveX, effectiveY, effectiveScale, isNarrow, pad, plotW, plotH, ratioAxis]);

  // Select notable extreme/outlier direct labels without bounding-box collisions
  const directLabels = useMemo(() => {
    if (points.length === 0) return new Set<string>();
    const byYDesc = [...points].sort((a, b) => b.yVal - a.yVal);
    const byXDesc = [...points].sort((a, b) => b.xVal - a.xVal);
    const byXAsc = [...points].sort((a, b) => a.xVal - b.xVal);

    const candidates = [
      ...byYDesc.slice(0, 4),
      ...byXDesc.slice(0, 2),
      ...byXAsc.slice(0, 2),
    ];

    const chosen = new Set<string>();
    const boxes: { x0: number; y0: number; x1: number; y1: number }[] = [];
    const maxLabels = isNarrow ? 2 : 7;

    for (const c of candidates) {
      if (chosen.has(c.site.id)) continue;
      const px = xScale(c.xVal);
      const py = yScale(c.yVal);
      const estW = c.site.short_name.length * 6.4 + 10;
      const box = { x0: px + 8, y0: py - 15, x1: px + 8 + estW, y1: py + 3 };
      if (box.x1 > svgW - pad.right) {
        box.x0 = px - 8 - estW;
        box.x1 = px - 8;
      }
      if (box.x0 < pad.left + 2 || box.y0 < 4) continue;
      const overlaps = boxes.some(
        (b) =>
          !(
            box.x1 < b.x0 ||
            box.x0 > b.x1 ||
            box.y1 < b.y0 ||
            box.y0 > b.y1
          ),
      );
      if (!overlaps) {
        chosen.add(c.site.id);
        boxes.push(box);
      }
      if (chosen.size >= maxLabels) break;
    }
    return chosen;
  }, [points, xScale, yScale, svgW, pad.left, pad.right, isNarrow]);

  const pinnedPoint = useMemo(
    () => points.find((p) => p.site.id === pinnedId) ?? null,
    [points, pinnedId],
  );
  const hoveredPoint = useMemo(
    () => points.find((p) => p.site.id === hoveredId) ?? null,
    [points, hoveredId],
  );
  const activePoint = pinnedPoint ?? hoveredPoint;

  const findNearestWithin = (
    clientX: number,
    clientY: number,
    svgEl: SVGSVGElement,
    maxPx: number,
  ): string | null => {
    const rect = svgEl.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return null;
    const sx = ((clientX - rect.left) / rect.width) * svgW;
    const sy = ((clientY - rect.top) / rect.height) * svgH;
    let bestId: string | null = null;
    let bestD2 = maxPx * maxPx;
    for (const p of points) {
      const dx = xScale(p.xVal) - sx;
      const dy = yScale(p.yVal) - sy;
      const d2 = dx * dx + dy * dy;
      if (d2 <= bestD2) {
        bestD2 = d2;
        bestId = p.site.id;
      }
    }
    return bestId;
  };

  const handleSvgPointerMove = (e: React.PointerEvent<SVGSVGElement>) => {
    if (e.pointerType !== 'mouse') return;
    const nearest = findNearestWithin(e.clientX, e.clientY, e.currentTarget, 26);
    setHoveredId(nearest);
  };

  const handleSvgPointerLeave = (e: React.PointerEvent<SVGSVGElement>) => {
    if (e.pointerType === 'mouse') {
      setHoveredId(null);
    }
  };

  const handleSvgClick = (e: React.MouseEvent<SVGSVGElement>) => {
    const nearest = findNearestWithin(e.clientX, e.clientY, e.currentTarget, 26);
    onSelectSite(nearest);
  };

  const xLabel =
    xOptions.find((o) => o.id === effectiveX)?.label ?? effectiveX;
  const yLabel =
    yOptions.find((o) => o.id === effectiveY)?.label ?? effectiveY;
  const compactAxisLabel = (label: string) => label.replace(` (${lensDesc.shortLabel})`, '');
  const displayYLabel = effectiveY === 'border_10m_broad'
    ? compactMeasurementLabel(primaryHorizon) + (primaryUnit === 'minutes' ? ' (min)' : primaryUnit === 'ratio' ? ' (×)' : '')
    : compactAxisLabel(yLabel);
  const yAxisTitle = effectiveScale === 'log' ? `${yLabel} (log)` : yLabel;
  const displayYAxisTitle = effectiveScale === 'log' ? `${displayYLabel} (log)` : displayYLabel;

  const xAxisMax = Math.abs(xTicks[xTicks.length - 1] ?? 0);
  const yAxisMax = Math.abs(yTicks[yTicks.length - 1] ?? 0);
  // Legend: one swatch per control value present, labelled by the collection.
  const legendItems = useMemo(() => {
    const present = new Set(
      points.map((p) => p.site.control || profile.defaultControl || ''),
    );
    return Object.entries(profile.controlLabels).filter(([ctrl]) => present.has(ctrl));
  }, [points, profile]);

  return (
    <div
      className="rankings-scatter-body"
      ref={bodyRef}
      style={{ display: 'flex', flexDirection: 'column', gap: 12 }}
      onKeyDown={(e) => {
        if (e.key === 'Escape' && pinnedId) {
          onSelectSite(null);
        }
      }}
    >
      {/* Axis Selectors + Linear/Log Y-Scale Toggle + Validated 3-Slot Legend */}
      <div
        className="rankings-scatter-controls"
        ref={controlsRef}
        style={{
          display: 'flex',
          flexWrap: 'wrap',
          justifyContent: 'space-between',
          alignItems: 'center',
          gap: 12,
        }}
      >
        <div
          className="rankings-scatter-axis-controls"
          style={{
            display: 'flex',
            flexWrap: 'wrap',
            alignItems: 'center',
            gap: 10,
          }}
        >
          <label
            className="rankings-scatter-axis-field"
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 6,
              fontSize: 12,
              fontWeight: 600,
              color: 'var(--muted)',
            }}
          >
            <span>X-Axis</span>
            <select
              className="select-input"
              style={{ width: 'auto', maxWidth: '100%', minWidth: 0 }}
              value={effectiveX}
              onChange={(e) => onChangeX(e.target.value as ScatterXMetric)}
            >
              {xOptions.map((o) => (
                <option key={o.id} value={o.id}>
                  {o.label}
                </option>
              ))}
            </select>
          </label>

          <label
            className="rankings-scatter-axis-field"
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 6,
              fontSize: 12,
              fontWeight: 600,
              color: 'var(--muted)',
            }}
          >
            <span>Y-Axis</span>
            <select
              className="select-input"
              style={{ width: 'auto', maxWidth: '100%', minWidth: 0 }}
              value={effectiveY}
              title={yLabel}
              onChange={(e) => onChangeY(e.target.value as ScatterYMetric)}
            >
              {yOptions.map((o) => (
                <option key={o.id} value={o.id}>
                  {o.id === 'border_10m_broad' ? `Primary: ${compactMeasurementLabel(primaryHorizon)}` : o.label}
                </option>
              ))}
            </select>
          </label>

          <div
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 6,
              fontSize: 12,
              fontWeight: 600,
              color: 'var(--muted)',
            }}
          >
            <span>Scale</span>
            <div className="nav-tabs" role="tablist" aria-label="Y-axis scale">
              <button
                type="button"
                role="tab"
                className="nav-tab"
                style={{ padding: '4px 9px', fontSize: 11.5 }}
                aria-selected={effectiveScale === 'linear'}
                onClick={() => onChangeScaleMode('linear')}
              >
                Linear
              </button>
              <button
                type="button"
                role="tab"
                className="nav-tab"
                style={{
                  padding: '4px 9px',
                  fontSize: 11.5,
                  opacity: isLogDisabled ? 0.45 : 1,
                  cursor: isLogDisabled ? 'not-allowed' : 'pointer',
                }}
                aria-selected={effectiveScale === 'log'}
                disabled={isLogDisabled}
                title="Compress the range of larger values on the vertical axis"
                onClick={() => {
                  if (!isLogDisabled) onChangeScaleMode('log');
                }}
              >
                Log
              </button>
            </div>
          </div>
        </div>

        {/* Categorical Legend (3 slots validated --pairs all) */}
        <div className="viz-legend">
          {legendItems.map(([ctrl, label]) => (
            <span key={ctrl} className="viz-legend-item">
              <span
                className="viz-swatch"
                style={{ background: getControlSlotColor(ctrl, theme) }}
              />
              <span>{label}</span>
            </span>
          ))}
          <span style={{ fontSize: 11.5, color: 'var(--muted)' }}>
            {points.length} plotted{censoredSites.size > 0 ? ` · ${censoredSites.size} not reached` : ''}{points.length + censoredSites.size < sites.length ? ` · ${sites.length - points.length - censoredSites.size} unavailable` : ''}
          </span>
        </div>
      </div>

      {/* Responsive 1:1 SVG Scatter Plot */}
      <div ref={wrapperRef} className="rankings-scatter-chart" style={{ position: 'relative', width: '100%' }}>
        <svg
          width={svgW}
          height={svgH}
          viewBox={`0 0 ${svgW} ${svgH}`}
          style={{
            width: '100%',
            height: 'auto',
            display: 'block',
            background: 'var(--chart-surface)',
            borderRadius: 10,
            border: '1px solid var(--border)',
            touchAction: 'manipulation',
          }}
          role="img"
          aria-label={`Scatter plot of ${yAxisTitle} versus ${xLabel}`}
          onPointerMove={handleSvgPointerMove}
          onPointerLeave={handleSvgPointerLeave}
          onClick={handleSvgClick}
        >
          {/* Solid Hairline Gridlines */}
          {yTicks.map((yt) => {
            const py = yScale(yt);
            return (
              <g key={`yg-${yt}`}>
                <line
                  x1={pad.left}
                  y1={py}
                  x2={svgW - pad.right}
                  y2={py}
                  stroke="var(--chart-grid)"
                  strokeWidth={1}
                />
                <text
                  x={pad.left - 8}
                  y={py + 4}
                  textAnchor="end"
                  fill="var(--muted)"
                  fontSize={11}
                  style={{ fontVariantNumeric: 'tabular-nums' }}
                >
                  {formatAxisTick(yt, effectiveY, yAxisMax)}
                </text>
              </g>
            );
          })}

          {xTicks.map((xt) => {
            const px = xScale(xt);
            return (
              <g key={`xg-${xt}`}>
                <line
                  x1={px}
                  y1={pad.top}
                  x2={px}
                  y2={pad.top + plotH}
                  stroke="var(--chart-grid)"
                  strokeWidth={1}
                />
                <text
                  x={px}
                  y={pad.top + plotH + 17}
                  textAnchor="middle"
                  fill="var(--muted)"
                  fontSize={11}
                  style={{ fontVariantNumeric: 'tabular-nums' }}
                >
                  {formatAxisTick(xt, effectiveX, xAxisMax)}
                </text>
              </g>
            );
          })}

          {ratioAxis && points.length > 0 && <line
            x1={pad.left} x2={svgW - pad.right} y1={yScale(1)} y2={yScale(1)}
            stroke="var(--muted)" strokeWidth={1.25} strokeDasharray="5 4"
          ><title>1× parity: equal counts from boundary and main point</title></line>}

          {/* Baseline Axes */}
          <line
            x1={pad.left}
            y1={pad.top + plotH}
            x2={svgW - pad.right}
            y2={pad.top + plotH}
            stroke="var(--chart-axis)"
            strokeWidth={1}
          />
          <line
            x1={pad.left}
            y1={pad.top}
            x2={pad.left}
            y2={pad.top + plotH}
            stroke="var(--chart-axis)"
            strokeWidth={1}
          />

          {/* Axis Titles */}
          <text
            x={pad.left + plotW / 2}
            y={svgH - 8}
            textAnchor="middle"
            fill="var(--text-secondary)"
            fontSize={isNarrow ? 11 : 12}
            fontWeight={600}
          >
            {compactAxisLabel(xLabel)}
          </text>
          {isNarrow ? (
            <text
              x={pad.left}
              y={14}
              textAnchor="start"
              fill="var(--text-secondary)"
              fontSize={11}
              fontWeight={600}
            >
              {displayYAxisTitle}
            </text>
          ) : (
            <text
              transform={`translate(15, ${pad.top + plotH / 2}) rotate(-90)`}
              textAnchor="middle"
              fill="var(--text-secondary)"
              fontSize={12}
              fontWeight={600}
            >
              {displayYAxisTitle}
            </text>
          )}

          {/* Data Marks with 2px Surface Ring + Generous 24px Hit Target */}
          {points.map((p) => {
            const px = xScale(p.xVal);
            const py = yScale(p.yVal);
            const isActive = activePoint?.site.id === p.site.id;
            return (
              <g
                key={p.site.id}
                style={{ cursor: 'pointer' }}
                tabIndex={0}
                role="button"
                aria-label={`${p.site.name}: ${yLabel} ${formatMetricValue(p.yVal, effectiveY, primaryHorizon)}, ${xLabel} ${formatMetricValue(p.xVal, effectiveX, primaryHorizon)}`}
                aria-pressed={pinnedId === p.site.id}
                onMouseEnter={() => setHoveredId(p.site.id)}
                onMouseLeave={() =>
                  setHoveredId((cur) => (cur === p.site.id ? null : cur))
                }
                onFocus={() => setHoveredId(p.site.id)}
                onBlur={() =>
                  setHoveredId((cur) => (cur === p.site.id ? null : cur))
                }
                onClick={(e) => {
                  e.stopPropagation();
                  onSelectSite(p.site.id);
                }}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' || e.key === ' ') {
                    e.preventDefault();
                    onSelectSite(p.site.id);
                  }
                }}
              >
                <circle cx={px} cy={py} r={12} fill="transparent" />
                <circle
                  cx={px}
                  cy={py}
                  r={isActive ? 7.5 : 5.5}
                  fill={p.color}
                  stroke="var(--chart-surface)"
                  strokeWidth={2}
                />
              </g>
            );
          })}

          {/* Direct Outlier Labels (text uses text tokens, never series hue) */}
          {points.map((p) => {
            const isHighlighted =
              activePoint?.site.id === p.site.id || directLabels.has(p.site.id);
            if (!isHighlighted) return null;
            const px = xScale(p.xVal);
            const py = yScale(p.yVal);
            const estW = p.site.short_name.length * 6.4 + 12;
            const flipLeft = px + 9 + estW > svgW - pad.right;
            return (
              <text
                key={`lbl-${p.site.id}`}
                x={flipLeft ? px - 9 : px + 9}
                y={Math.max(pad.top + 10, py - 6)}
                textAnchor={flipLeft ? 'end' : 'start'}
                fill="var(--text)"
                fontSize={11.5}
                fontWeight={600}
                stroke="var(--chart-surface)" strokeWidth={3} paintOrder="stroke" strokeLinejoin="round"
                pointerEvents="none"
              >
                {p.site.short_name}
              </text>
            );
          })}

          {/* Top-layer focus/pin indicator so active mark stays crisp above clusters */}
          {activePoint && (
            <circle
              cx={xScale(activePoint.xVal)}
              cy={yScale(activePoint.yVal)}
              r={8}
              fill={activePoint.color}
              stroke="var(--text)"
              strokeWidth={2}
              pointerEvents="none"
            />
          )}
        </svg>

        {!pinnedId && hoveredPoint && (
          <div
            className="viz-tooltip"
            style={
              isNarrow
                ? {
                    position: 'static',
                    marginTop: 8,
                    width: '100%',
                    maxWidth: '100%',
                    pointerEvents: 'auto',
                  }
                : {
                    top: 10,
                    right: 10,
                    maxWidth: 'min(300px, calc(100% - 20px))',
                    pointerEvents: 'none',
                  }
            }
          >
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                gap: 8,
              }}
            >
              <div
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: 6,
                  minWidth: 0,
                }}
              >
                <span
                  className="viz-swatch"
                  style={{ background: hoveredPoint.color }}
                />
                <strong
                  style={{
                    fontSize: 13,
                    color: 'var(--text)',
                    overflow: 'hidden',
                    textOverflow: 'ellipsis',
                  }}
                >
                  {hoveredPoint.site.name}
                </strong>
              </div>

            </div>

            <div
              style={{
                fontSize: 11,
                color: 'var(--muted)',
                marginTop: 2,
                marginBottom: 6,
              }}
            >
              {hoveredPoint.site.city}, {hoveredPoint.site.state} ·{' '}
              {hoveredPoint.site.control ?? hoveredPoint.site.group}
              {profile.rank && hoveredPoint.site.usnews_rank != null
                ? ` · ${profile.rank.source} #${hoveredPoint.site.usnews_rank}`
                : ''}
            </div>

            {/* Dataviz Tooltip Hierarchy: Strong values lead, muted metric labels follow */}
            <div className="tabular" style={{ display: 'grid', gap: 3 }}>
              <div>
                <strong style={{ color: 'var(--text)' }}>
                  {formatMetricValue(hoveredPoint.yVal, effectiveY, primaryHorizon)}
                </strong>{' '}
                <span style={{ color: 'var(--muted)', fontSize: 11.5 }}>
                  {yLabel}
                </span>
              </div>
              <div>
                <strong style={{ color: 'var(--text)' }}>
                  {formatMetricValue(hoveredPoint.xVal, effectiveX, primaryHorizon)}
                </strong>{' '}
                <span style={{ color: 'var(--muted)', fontSize: 11.5 }}>
                  {xLabel}
                </span>
              </div>
            </div>

            <div style={{ fontSize: 10.5, color: 'var(--muted)', marginTop: 6 }}>
              Click a dot to select its site
            </div>
          </div>
        )}
        {pinnedId && !pinnedPoint && (
          <p className="card-subtitle">
            {pinnedId && censoredSites.has(pinnedId) ? 'The selected site did not reach the target within the indexed time limit.' : 'The selected site cannot be plotted because an axis value is unavailable.'}
          </p>
        )}
      </div>
    </div>
  );
};
