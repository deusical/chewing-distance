import { Button, SegmentedControl } from './ui/Controls';
import { AnalysisWorkspace } from './AnalysisWorkspace';
import React, {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import { ExternalLink, LineChart, Map as MapIcon, Plus, X } from 'lucide-react';
import {
  DEFAULT_WALK_MPS,
  computePoiReachabilityCurve25,
  resolveOrigin,
  runDijkstra,
} from '../engine/router';
import { fetchSiteBundle } from '../services/siteLoader';
import {
  getCollectionProfile,
  EMPTY_COLLECTIONS,
  getSiteCollectionContext,
  getSiteSearchKeywords,
} from '../utils/collections';
import {
  computeLogTicks,
  formatBubbleRatio,
  getCompareSlotColor,
  getExactLensCountForSite,
  getLensDataStatus,
  projectScaleValue,
} from '../utils/metrics';
import {
  ALL_LENS_TOKEN,
  getDomainById,
  getLensDescriptor,
  getRequiredDomainsForLens,
  lensTokens,
  normalizeLens,
} from '../utils/taxonomy';
import { LensPicker } from './LensPicker';
import { CompareSpatialMap } from './CompareSpatialMap';
import { bestCompareValue, coveredCompareCurve, coversCompareMinute, hasPublishedCompareDomains, isCompareCurve, publishedZeroCompareCurve } from '../utils/compareMeasurements';
import { MAX_COMPARE_SITES } from '../utils/urlState';
import type {
  CollectionsManifest,
  NormalizedGroupMetrics,
  ScaleMode,
  SiteSummary,
  ThemeMode,
} from '../types/data';

export interface CompareViewProps {
  sites: SiteSummary[];
  collections?: CollectionsManifest;
  groupMetrics?: NormalizedGroupMetrics | null;
  compareIds: string[];
  originMode: 'border' | 'point';
  lens: string;
  walkMps?: number;
  theme: ThemeMode;
  scaleMode?: ScaleMode;
  compareMode: 'curves' | 'maps';
  compareWalkMins: number;
  onSetCompareIds: (ids: string[]) => void;
  onChangeOriginMode: (mode: 'border' | 'point') => void;
  onChangeLens: (lens: string) => void;
  onChangeScaleMode?: (mode: ScaleMode) => void;
  onChangeCompareMode: (mode: 'curves' | 'maps') => void;
  onChangeCompareWalkMins: (mins: number) => void;
  onOpenOnMap: (
    siteId: string,
    originMode: 'border' | 'point',
    lens: string,
    walkMins?: number,
  ) => void;
}

const PRESET_MATCHUPS: { label: string; ids: string[] }[] = [
  {
    label: 'Flagship 4 (Berkeley · NYU · Stanford · UOP)',
    ids: ['uc_berkeley', 'nyu', 'stanford', 'uop'],
  },
  {
    label: 'UC Showdown (Berkeley · UCLA · UCSD · Davis)',
    ids: ['uc_berkeley', 'ucla', 'ucsd', 'uc_davis'],
  },
  {
    label: 'Ivy Urban vs Bubble (Columbia · UPenn · Harvard · Princeton)',
    ids: ['columbia', 'upenn', 'harvard', 'princeton'],
  },
  {
    label: 'Technology Universities (MIT · Georgia Tech · CMU · Caltech)',
    ids: ['mit', 'gatech', 'cmu', 'caltech'],
  },
];

const MILESTONES = [5, 10, 15, 20, 25] as const;

function makeCurveCacheKey(
  siteId: string,
  originMode: 'border' | 'point',
  normLens: string,
  walkMps: number,
): string {
  return `${siteId}::${originMode}::${normLens}::${walkMps}`;
}

function getTokenInstantCurve(
  site: SiteSummary,
  originMode: 'border' | 'point',
  token: string,
  groupMetrics?: NormalizedGroupMetrics | null,
): number[] | null {
  const zeroCurve = publishedZeroCompareCurve(site, token);
  if (zeroCurve) return zeroCurve;
  if (token === 'food' || token === 'food.meals') {
    const curve = token === 'food'
      ? (originMode === 'border' ? site.curve_border_broad_0_25 : site.curve_point_broad_0_25)
      : (originMode === 'border' ? site.curve_border_strict_0_25 : site.curve_point_strict_0_25);
    return isCompareCurve(curve) ? curve : null;
  }

  const domain = getDomainById(token)?.domain;
  const curve = domain
    ? (originMode === 'border'
        ? site.domain_curves_border
        : site.domain_curves_point)?.[domain]
    : (() => {
        const gm =
          groupMetrics?.bySite[site.id]?.[token] ??
          groupMetrics?.bySite[site.id.toLowerCase()]?.[token];
        return originMode === 'border' ? gm?.curve_border_0_25 : gm?.curve_point_0_25;
      })();
  return isCompareCurve(curve) ? curve : null;
}

const SWEET_GROUP_TOKENS = ['food.coffee', 'food.boba', 'food.sweet'];

/**
 * Precomputed 26-point curve for a lens, when every part of the selection has one (a
 * selection's curve is the sum of its parts' curves). Returns null when the exact curve has to
 * be computed from the campus POIs.
 */
function getInstantCurve(
  site: SiteSummary,
  originMode: 'border' | 'point',
  normLens: string,
  groupMetrics?: NormalizedGroupMetrics | null,
): number[] | null {
  const tokens = lensTokens(normLens).flatMap(token =>
    token === ALL_LENS_TOKEN ? getRequiredDomainsForLens(token) : [token]);
  const curves: number[][] = [];
  for (const token of tokens) {
    const curve = getTokenInstantCurve(site, originMode, token, groupMetrics);
    if (!curve) {
      // Legacy v2.1 indexes only carry broad and strict curves: coffee + boba + sweet = broad - strict.
      if (
        tokens.length === SWEET_GROUP_TOKENS.length &&
        tokens.every((t) => SWEET_GROUP_TOKENS.includes(t))
      ) {
        const broad = getTokenInstantCurve(site, originMode, 'food', groupMetrics);
        const strict = getTokenInstantCurve(site, originMode, 'food.meals', groupMetrics);
        const derived = broad && strict ? broad.map((v, i) => v - strict[i]) : null;
        return isCompareCurve(derived) ? derived : null;
      }
      return null;
    }
    curves.push(curve);
  }
  if (curves.length === 1) return curves[0];
  if (curves.length === 0) return null;
  const combined = curves[0].map((_, i) => curves.reduce((sum, c) => sum + c[i], 0));
  return isCompareCurve(combined) ? combined : null;
}

function niceMaxTicks(maxVal: number): number[] {
  const hi = Math.max(5, maxVal);
  const rawStep = hi / 4;
  const mag = Math.pow(10, Math.floor(Math.log10(rawStep)));
  const res = rawStep / mag;
  const step =
    res <= 1.5 ? mag : res <= 3 ? 2 * mag : res <= 7 ? 5 * mag : 10 * mag;
  const top = Math.ceil(hi / step) * step;
  const ticks: number[] = [];
  for (let v = 0; v <= top + step * 0.1; v += step) {
    ticks.push(Math.round(v));
  }
  return ticks;
}

export const CompareView: React.FC<CompareViewProps> = ({
  sites,
  collections = EMPTY_COLLECTIONS,
  groupMetrics = null,
  compareIds,
  originMode,
  lens,
  walkMps = DEFAULT_WALK_MPS,
  theme,
  scaleMode,
  compareMode,
  compareWalkMins,
  onSetCompareIds,
  onChangeOriginMode,
  onChangeLens,
  onChangeScaleMode,
  onChangeCompareMode,
  onChangeCompareWalkMins,
  onOpenOnMap,
}) => {
  const [internalScale, setInternalScale] = useState<ScaleMode>('linear');
  const activeScale: ScaleMode = scaleMode ?? internalScale;

  const handleScaleChange = (next: ScaleMode) => {
    setInternalScale(next);
    onChangeScaleMode?.(next);
  };

  const normLens = useMemo(() => normalizeLens(lens), [lens]);
  const lensDesc = useMemo(() => getLensDescriptor(normLens), [normLens]);

  // National per-type numbers (Rankings-style counts) are only needed for the add-school list and
  // the Bubble Ratio / per-1k rows; the curves themselves are computed from campus POIs.
  const lensReady = getLensDataStatus(normLens, groupMetrics) === 'ready';

  // Cached on-demand 26-point curves for fine lenses (e.g. food.boba, food.meals.ramen_noodles, grocery.*)
  const [curveCache, setCurveCache] = useState<Record<string, number[]>>({});
  const [failedCurveKeys, setFailedCurveKeys] = useState<
    Record<string, boolean>
  >({});

  const [hoverMin, setHoverMin] = useState<number | null>(null);
  const [pickerQuery, setPickerQuery] = useState('');
  const [pickerOpen, setPickerOpen] = useState(false);
  const [pickerLeft, setPickerLeft] = useState<number>(0);
  const [hostWidth, setHostWidth] = useState<number>(960);

  const plotWrapRef = useRef<HTMLDivElement>(null);
  const svgRef = useRef<SVGSVGElement>(null);
  const pickerWrapRef = useRef<HTMLDivElement>(null);
  const pickerInputRef = useRef<HTMLInputElement>(null);
  const hasSelectedSites = compareIds.some((id) => sites.some((site) => site.id === id));

  const computePickerLeft = useCallback(() => {
    const wrap = pickerWrapRef.current;
    if (!wrap || typeof window === 'undefined') return 0;
    const rect = wrap.getBoundingClientRect();
    const vw = document.documentElement.clientWidth || window.innerWidth;
    const popW = Math.min(310, Math.max(200, vw - 24));
    const minLeft = 12 - rect.left;
    const maxLeft = vw - 12 - popW - rect.left;
    return Math.round(Math.max(minLeft, Math.min(0, maxLeft)));
  }, []);

  // Clamp Add Campus popover within horizontal viewport bounds on compact phones
  useLayoutEffect(() => {
    if (!pickerOpen) return;
    const syncPosition = () => setPickerLeft(computePickerLeft());
    syncPosition();
    pickerInputRef.current?.focus({ preventScroll: true });
    window.addEventListener('resize', syncPosition);
    return () => window.removeEventListener('resize', syncPosition);
  }, [pickerOpen, hostWidth, compareIds.length, computePickerLeft]);

  // Observe plot container width for responsive multi-device SVG layout
  useEffect(() => {
    if (compareMode !== 'curves') return;
    const el = plotWrapRef.current;
    if (!el) return;
    const measure = () => {
      const w = el.clientWidth;
      if (w > 0) setHostWidth(w);
    };
    measure();
    if (typeof ResizeObserver === 'undefined') return;
    const ro = new ResizeObserver((entries) => {
      const w = entries[0]?.contentRect.width ?? el.clientWidth;
      if (w > 0) setHostWidth(w);
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, [hasSelectedSites, compareMode]);

  // Close Add Campus popover on outside pointerdown or Escape key
  useEffect(() => {
    if (!pickerOpen) return;
    const onPointerDown = (ev: PointerEvent) => {
      if (
        pickerWrapRef.current &&
        !pickerWrapRef.current.contains(ev.target as Node)
      ) {
        setPickerOpen(false);
      }
    };
    const onKeyDown = (ev: KeyboardEvent) => {
      if (ev.key === 'Escape') {
        setPickerOpen(false);
      }
    };
    document.addEventListener('pointerdown', onPointerDown);
    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('pointerdown', onPointerDown);
      document.removeEventListener('keydown', onKeyDown);
    };
  }, [pickerOpen]);

  const comparedEntries = useMemo(() => {
    const byId = new Map(sites.map((s) => [s.id, s]));
    return compareIds
      .map((id, slotIdx) => {
        const site = byId.get(id);
        if (!site) return null;
        const unavailable = !hasPublishedCompareDomains(site, normLens);
        const instant = unavailable ? null : getInstantCurve(site, originMode, normLens, groupMetrics);
        const key = makeCurveCacheKey(site.id, originMode, normLens, walkMps);
        const exactCurve = unavailable ? null : instant ?? curveCache[key] ?? null;
        return {
          site,
          slotIdx,
          key,
          exactCurve,
          failed: exactCurve === null && !!failedCurveKeys[key],
          unavailable,
        };
      })
      .filter((x): x is NonNullable<typeof x> => x !== null);
  }, [
    sites,
    compareIds,
    originMode,
    normLens,
    groupMetrics,
    walkMps,
    curveCache,
    failedCurveKeys,
  ]);

  const pendingSites = useMemo(
    () => compareMode === 'curves'
      ? comparedEntries.filter((e) => e.exactCurve === null && !e.failed && !e.unavailable).map((e) => e.site)
      : [],
    [comparedEntries, compareMode],
  );

  const loadingCurves = pendingSites.length > 0;

  const pendingSignature = useMemo(
    () =>
      pendingSites
        .map((s) => makeCurveCacheKey(s.id, originMode, normLens, walkMps))
        .join('|'),
    [pendingSites, originMode, normLens, walkMps],
  );

  // Keep a latest ref to pendingSites so the async effect only restarts when pendingSignature changes
  const pendingSitesRef = useRef<SiteSummary[]>(pendingSites);
  pendingSitesRef.current = pendingSites;

  useEffect(() => {
    if (!pendingSignature) return;
    const targets = pendingSitesRef.current;
    if (targets.length === 0) return;

    let cancelled = false;

    const loadFineLensCurves = async () => {
      const settled = await Promise.allSettled(
        targets.map(async (site) => {
          const key = makeCurveCacheKey(site.id, originMode, normLens, walkMps);
          const loaded = await fetchSiteBundle(site.id, normLens, {
            summary: site,
          });
          const resolved = resolveOrigin(
            loaded,
            originMode === 'border' ? 'border:__first__' : 'point:__first__',
            null,
            walkMps,
          );
          const dj = runDijkstra(loaded, resolved.seeds);
          const curve = computePoiReachabilityCurve25(
            loaded,
            resolved,
            dj,
            normLens,
            walkMps,
          );
          if (!isCompareCurve(curve)) throw new Error('Invalid reachability curve');
          return { key, curve };
        }),
      );

      if (cancelled) return;

      const resolvedBatch: Record<string, number[]> = {};
      const failedBatch: Record<string, boolean> = {};
      let anyResolved = false;
      let anyFailed = false;

      settled.forEach((res, idx) => {
        const site = targets[idx];
        const key = makeCurveCacheKey(site.id, originMode, normLens, walkMps);
        if (res.status === 'fulfilled') {
          resolvedBatch[res.value.key] = res.value.curve;
          anyResolved = true;
        } else {
          failedBatch[key] = true;
          anyFailed = true;
        }
      });

      if (anyResolved) {
        setCurveCache((prev) => ({ ...prev, ...resolvedBatch }));
      }
      if (anyFailed) {
        setFailedCurveKeys((prev) => ({ ...prev, ...failedBatch }));
      }
    };

    void loadFineLensCurves();

    return () => {
      cancelled = true;
    };
  }, [pendingSignature, originMode, normLens, walkMps]);

  const selectedSeries = useMemo(() => {
    return comparedEntries.map(({ site, slotIdx, exactCurve, failed, unavailable, key }) => {
      return {
        site,
        key,
        slotIdx,
        color: getCompareSlotColor(slotIdx, theme),
        curve: coveredCompareCurve(exactCurve, site.valid_until_min),
        status: exactCurve !== null ? 'ready' as const : unavailable ? 'unavailable' as const : failed ? 'error' as const : 'loading' as const,
      };
    });
  }, [comparedEntries, theme]);

  useEffect(() => {
    if (compareMode === 'maps' && selectedSeries.length > 2) {
      onChangeCompareMode('curves');
    }
  }, [compareMode, selectedSeries.length, onChangeCompareMode]);

  const failedSeries = selectedSeries.filter((s) => s.status === 'error');
  const unavailableSeries = selectedSeries.filter((s) => s.status === 'unavailable');
  const retryCurves = () => setFailedCurveKeys((prev) => {
    const next = { ...prev };
    failedSeries.forEach(({ key }) => delete next[key]);
    return next;
  });

  const svgW = Math.max(320, Math.round(hostWidth));
  const isCompact = svgW < 620;
  const svgH = isCompact ? 290 : 300;
  const pad = isCompact
    ? { top: 20, right: 20, bottom: 38, left: 48 }
    : { top: 24, right: 152, bottom: 44, left: 62 };
  const plotW = Math.max(120, svgW - pad.left - pad.right);
  const plotH = svgH - pad.top - pad.bottom;

  const rawMax = useMemo(
    () => Math.max(5, ...selectedSeries.flatMap((s) => s.curve)),
    [selectedSeries],
  );

  const yTicks = useMemo(
    () =>
      activeScale === 'log' ? computeLogTicks(rawMax) : niceMaxTicks(rawMax),
    [rawMax, activeScale],
  );

  const domainMax = Math.max(yTicks[yTicks.length - 1] || 5, rawMax);
  const projMax = Math.max(1e-6, projectScaleValue(domainMax, activeScale));

  const xScale = useCallback(
    (min: number) => pad.left + (min / 25) * plotW,
    [pad.left, plotW],
  );
  const yScale = useCallback(
    (val: number) =>
      pad.top + plotH - (projectScaleValue(val, activeScale) / projMax) * plotH,
    [pad.top, plotH, activeScale, projMax],
  );

  // Compute collision-free direct end-label vertical positions at 25 min on wide viewports
  const endLabels = useMemo(() => {
    if (isCompact) return [];
    const raw = selectedSeries
      .filter((s) => s.curve[25] !== undefined)
      .map((s) => {
        const endVal = s.curve[25];
        const anchorY = yScale(endVal);
        const displayName =
          s.site.short_name.length > 13
            ? `${s.site.short_name.slice(0, 12).trimEnd()}…`
            : s.site.short_name;
        return {
          id: s.site.id,
          name: displayName,
          endVal,
          color: s.color,
          anchorY,
          labelY: anchorY,
        };
      })
      .sort((a, b) => a.anchorY - b.anchorY);

    const minGap = 18;
    for (let i = 1; i < raw.length; i++) {
      if (raw[i].labelY - raw[i - 1].labelY < minGap) {
        raw[i].labelY = raw[i - 1].labelY + minGap;
      }
    }
    const maxBottom = pad.top + plotH;
    if (raw.length > 0 && raw[raw.length - 1].labelY > maxBottom) {
      raw[raw.length - 1].labelY = maxBottom;
      for (let i = raw.length - 2; i >= 0; i--) {
        if (raw[i + 1].labelY - raw[i].labelY < minGap) {
          raw[i].labelY = Math.max(pad.top, raw[i + 1].labelY - minGap);
        }
      }
    }
    return raw;
  }, [isCompact, selectedSeries, yScale, pad.top, plotH]);

  const availableToAdd = useMemo(() => {
    const q = pickerQuery.trim().toLowerCase();
    return sites
      .filter((s) => !compareIds.includes(s.id))
      .filter((s) => {
        if (!q) return true;
        const keywords = getSiteSearchKeywords(s, collections);
        return `${s.name} ${s.short_name} ${s.city} ${s.state} ${keywords}`
          .toLowerCase()
          .includes(q);
      })
      .map((s) => ({
        site: s,
        ctx: getSiteCollectionContext(s.id, s, collections),
        lensCount: getExactLensCountForSite(s, normLens, 'border_10m', groupMetrics),
      }))
      .sort(
        (a, b) =>
          Number(a.lensCount === null) - Number(b.lensCount === null) ||
          (b.lensCount ?? 0) - (a.lensCount ?? 0) ||
          b.site.border_10m_broad - a.site.border_10m_broad,
      )
      .slice(0, 40);
  }, [
    sites,
    compareIds,
    pickerQuery,
    collections,
    normLens,
    groupMetrics,
  ]);

  const updateHoverFromClientX = useCallback(
    (clientX: number) => {
      const svg = svgRef.current;
      if (!svg) return;
      const rect = svg.getBoundingClientRect();
      if (rect.width <= 0) return;
      const relX = ((clientX - rect.left) / rect.width) * svgW;
      if (relX >= pad.left - 16 && relX <= pad.left + plotW + 16) {
        const clamped = Math.max(pad.left, Math.min(pad.left + plotW, relX));
        const rawMin = Math.round(((clamped - pad.left) / plotW) * 25);
        setHoverMin(Math.max(0, Math.min(25, rawMin)));
      } else {
        setHoverMin(null);
      }
    },
    [svgW, pad.left, plotW],
  );

  const handleSvgKeyDown = (e: React.KeyboardEvent<SVGSVGElement>) => {
    if (e.key === 'ArrowRight') {
      e.preventDefault();
      setHoverMin((m) => Math.min(25, (m ?? 10) + 1));
    } else if (e.key === 'ArrowLeft') {
      e.preventDefault();
      setHoverMin((m) => Math.max(0, (m ?? 10) - 1));
    } else if (e.key === 'Home') {
      e.preventDefault();
      setHoverMin(0);
    } else if (e.key === 'End') {
      e.preventDefault();
      setHoverMin(25);
    } else if (e.key === 'Escape') {
      setHoverMin(null);
    }
  };

  // Best milestone values across compared schools for subtle highlight
  const bestAtMilestone = useMemo(() => {
    const best: Record<number, number | undefined> = {};
    for (const m of MILESTONES) {
      best[m] = selectedSeries.length === compareIds.length
        ? bestCompareValue(selectedSeries.map((s) => s.curve[m])) : undefined;
    }
    return best;
  }, [selectedSeries, compareIds.length]);

  const useCompactTickStyle = domainMax >= 10000;
  const availablePresets = PRESET_MATCHUPS.map((preset) => ({
    ...preset,
    validIds: preset.ids.filter((id) => sites.some((site) => site.id === id)),
  })).filter((preset) => preset.validIds.length >= 2);
  const activePresetValue =
    availablePresets.find(
      (preset) => preset.validIds.join(',') === compareIds.join(','),
    )?.validIds.join(',') ?? '';

  return (
    <AnalysisWorkspace view="compare" mode={compareMode} fitViewport={compareMode === 'maps' && selectedSeries.length === 2}>
        {/* Top Picker & Mode Controls */}
        <section className="surface-card compare-control-card">
          <div className="card-header-row">
            <div>
              <h2 className="card-title">
                Compare places
              </h2>
              <p className="card-subtitle">
                {compareMode === 'maps' ? 'Two places at the same walking budget' : 'Curves: 2–4 places · Maps: 2 places'}
              </p>
            </div>

            <label className="compare-preset-control">
              <span>Preset</span>
              <select
                className="select-input"
                value={activePresetValue}
                onChange={(event) => {
                  if (!event.target.value) return;
                  onSetCompareIds(event.target.value.split(','));
                }}
                aria-label="Replace comparison selection with a preset"
              >
                <option value="">Preset…</option>
                {availablePresets.map((preset) => (
                  <option key={preset.label} value={preset.validIds.join(',')}>
                    {preset.label}
                  </option>
                ))}
              </select>
            </label>
          </div>

          {/* Active School Chips + Add School Picker + Origin & Refine Lens Controls */}
          <div className="compare-control-row">
            <div className="compare-selection">
              {selectedSeries.map((s) => (
                <div
                  key={s.site.id}
                  className="compare-selection-chip"
                >
                  <span
                    className="viz-line-key"
                    style={{ background: s.color }}
                  />
                  <span>{s.site.short_name}</span>
                    <button
                      type="button"
                      onClick={() =>
                        onSetCompareIds(
                          compareIds.filter((id) => id !== s.site.id),
                        )
                      }
                      className="compare-remove-site"
                      aria-label={`Remove ${s.site.short_name}`}
                    >
                      <X size={13} />
                    </button>
                </div>
              ))}

              {compareIds.filter((id) => !sites.some((site) => site.id === id)).map((id) => (
                <Button
                  key={id}
                  type="button"

                  onClick={() => onSetCompareIds(compareIds.filter((selected) => selected !== id))}
                  aria-label={`Remove unavailable place ${id}`}
                >
                  {id} (unavailable) <X size={13} />
                </Button>
              ))}
              {compareIds.length < MAX_COMPARE_SITES && (
                <div ref={pickerWrapRef} style={{ position: 'relative' }}>
                  <Button
                    type="button"
                    className="compare-add-place"
                    aria-label={`Add place (${compareIds.length}/${MAX_COMPARE_SITES})`}
                    aria-expanded={pickerOpen}
                    onClick={() => {
                      if (!pickerOpen) {
                        setPickerLeft(computePickerLeft());
                      }
                      setPickerOpen((o) => !o);
                    }}
                  >
                    <Plus size={13} />
                    <span>Add<span className="compare-add-place-word"> place</span> ({compareIds.length}/{MAX_COMPARE_SITES})</span>
                  </Button>

                  {pickerOpen && (
                    <div
                      className="add-campus-popover"
                      style={{
                        position: 'absolute',
                        top: 'calc(100% + 6px)',
                        left: pickerLeft,
                        zIndex: 120,
                        width: 'min(310px, calc(100vw - 24px))',
                        maxWidth: 'calc(100vw - 24px)',
                        background: 'var(--surface-1)',
                        border: '1px solid var(--border-strong)',
                        borderRadius: 10,
                        boxShadow: 'var(--shadow-lg)',
                        padding: 8,
                        display: 'flex',
                        flexDirection: 'column',
                        gap: 6,
                      }}
                    >
                      <input
                        ref={pickerInputRef}
                        type="search"
                        className="search-box"
                        placeholder="Search places…"
                        aria-label="Search places to compare"
                        value={pickerQuery}
                        onChange={(e) => setPickerQuery(e.target.value)}
                      />
                      <div
                        style={{
                          maxHeight: 240,
                          overflowY: 'auto',
                          display: 'flex',
                          flexDirection: 'column',
                          gap: 2,
                        }}
                      >
                        {availableToAdd.map(({ site: s, ctx, lensCount }) => {
                          const contextLine =
                            ctx.tags.length > 0
                              ? ctx.collectionId !== 'universities'
                                ? `${ctx.collectionShort} · ${ctx.tags.join(' · ')}`
                                : ctx.tags.join(' · ')
                              : ctx.collectionShort;
                          return (
                            <button
                              key={s.id}
                              type="button"
                              onClick={() => {
                                onSetCompareIds(
                                  [...compareIds, s.id],
                                );
                                setPickerOpen(false);
                                setPickerQuery('');
                              }}
                              style={{
                                appearance: 'none',
                                border: 0,
                                background: 'transparent',
                                textAlign: 'left',
                                padding: '7px 8px',
                                borderRadius: 6,
                                cursor: 'pointer',
                                color: 'var(--text)',
                                fontSize: 12,
                                display: 'flex',
                                justifyContent: 'space-between',
                                alignItems: 'center',
                                gap: 8,
                              }}
                            >
                              <span style={{ minWidth: 0, flex: 1 }}>
                                <span style={{ display: 'block' }}>
                                  <strong>{s.short_name}</strong> ({s.state})
                                </span>
                                <span
                                  style={{
                                    display: 'block',
                                    fontSize: 10.5,
                                    color: 'var(--muted)',
                                    overflow: 'hidden',
                                    textOverflow: 'ellipsis',
                                    whiteSpace: 'nowrap',
                                  }}
                                >
                                  {contextLine}
                                </span>
                              </span>
                              <span
                                className="tabular"
                                style={{
                                  color: 'var(--muted)',
                                  fontWeight: 600,
                                  flexShrink: 0,
                                }}
                                title={`10m border ${lensDesc.shortLabel}`}
                              >
                                {lensCount !== null ? lensCount.toLocaleString() : '—'}
                              </span>
                            </button>
                          );
                        })}
                      </div>
                    </div>
                  )}
                </div>
              )}
            </div>

            {/* Workspace + Origin Mode */}
            <div className="compare-mode-controls">
              <SegmentedControl className="compare-view-switch" label="Comparison view" value={compareMode} onChange={onChangeCompareMode}
                options={[
                  { value: 'curves', label: <><LineChart size={13} /> Curves</> },
                  { value: 'maps', label: <><MapIcon size={13} /> Maps</>, disabled: selectedSeries.length !== 2,
                    title: selectedSeries.length === 2 ? 'Compare two places spatially' : 'Maps compares exactly two places' },
                ]} />
              <SegmentedControl label="Origin mode" value={originMode} onChange={onChangeOriginMode}
                options={[{ value: 'border', label: 'Boundary' }, { value: 'point', label: 'Main point' }]} />

            </div>

            <LensPicker lens={lens} onChangeLens={onChangeLens} variant="bar" />
          </div>
        </section>

        {selectedSeries.length === 0 ? (
          <section className="surface-card" role="status">
            <h3 className="card-title">Choose places to compare</h3>
            <p className="card-subtitle">Add places or choose a preset.</p>
          </section>
        ) : (
          <>
        {selectedSeries.length === 1 && (
          <p className="card-subtitle" role="status">Add another place to compare.</p>
        )}
        {compareMode === 'maps' ? (
          selectedSeries.length === 2 ? (
            <section className="analysis-workspace-fill compare-spatial-section">
              <div className="compare-spatial-toolbar surface-card">
                <div>
                  <h3 className="card-title">Walking reach</h3>
                  <p className="card-subtitle">
                    Matched scale on reset · independent pan &amp; zoom
                  </p>
                </div>
                <div className="compare-spatial-toolbar-controls">
                  <div className="compare-walk-budget" role="group" aria-label="Walking budget">
                    <span>Walk</span>
                    {[5, 10, 15, 20, 25].map((mins) => (
                      <Button
                        key={mins}
                        type="button"

                        data-active={compareWalkMins === mins}
                        aria-pressed={compareWalkMins === mins}
                        onClick={() => onChangeCompareWalkMins(mins)}
                      >
                        {mins}m
                      </Button>
                    ))}
                  </div>
                  <div className="compare-spatial-legend" aria-label="Spatial map legend">
                    <span title="Reachable walking network: inner/core and outer reach"><i className="compare-legend-line compare-legend-line-network" />Network</span>
                    <span title="Reachable meals and restaurants"><i className="compare-legend-dot compare-legend-dot-meal" />Meals</span>
                    <span title="Other reachable places in the selected lens"><i className="compare-legend-dot compare-legend-dot-other" />Other places</span>
                    <span title="Selected origin and site footprint"><i className="compare-legend-line compare-legend-line-origin" />Origin</span>
                  </div>
                </div>
              </div>
              <div className="compare-spatial-grid">
                {selectedSeries.map((series) => (
                  <CompareSpatialMap
                    key={series.site.id}
                    summary={series.site}
                    lens={normLens}
                    originMode={originMode}
                    walkMins={compareWalkMins}
                    walkMps={walkMps}
                    theme={theme}
                    slotColor={series.color}
                    onOpenOnMap={onOpenOnMap}
                  />
                ))}
              </div>
            </section>
          ) : (
            <section className="surface-card" role="status">
              <h3 className="card-title">Maps requires two places</h3>
              <p className="card-subtitle">Select two places, or switch to Curves.</p>
            </section>
          )
        ) : (
          <>
        {/* Cumulative Reachability Curve (0–25 min) */}
        <section className="surface-card compare-curve-panel">
          <div
            className="compare-curve-heading"
          >
            <div>
              <h3 className="card-title">
                Reachable {lensDesc.shortLabel} by walk time
              </h3>
              <p className="card-subtitle">
                {originMode === 'border'
                  ? 'From each boundary'
                  : 'From each main point'}{' '}
                {activeScale === 'log' ? ' · Log₁₀(n + 1) Y-axis' : ''}
              </p>
            </div>

            <div className="compare-curve-controls">
              {loadingCurves && (
                <span
                  role="status"
                  aria-live="polite"
                  className="own-tag"
                  style={{
                    borderColor: 'var(--accent)',
                    color: 'var(--text-secondary)',
                    padding: '3px 9px',
                    fontSize: 11.5,
                  }}
                >
                  Computing exact {lensDesc.shortLabel} curves...
                </span>
              )}
              {failedSeries.length > 0 && (
                <span role="alert" style={{ display: 'inline-flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', color: 'var(--danger)', fontSize: 12 }}>
                  Data unavailable: {failedSeries.map((s) => s.site.short_name).join(', ')}.
                  <Button onClick={retryCurves}>Retry</Button>
                </span>
              )}
              {unavailableSeries.length > 0 && (
                <span role="status" style={{ color: 'var(--muted)', fontSize: 12 }}>
                  Coverage unavailable for {unavailableSeries.map((s) => s.site.short_name).join(', ')}.
                </span>
              )}

              {/* Persistent Series Legend with Line Keys */}
              <div className="viz-legend">
                {selectedSeries.map((s) => (
                  <span key={s.site.id} className="viz-legend-item">
                    <span
                      className="viz-line-key"
                      style={{ background: s.color }}
                    />
                    <span>{s.site.short_name}</span>
                  </span>
                ))}
              </div>

              {/* Linear / Log Y-Scale Toggle */}
              <div className="nav-tabs" role="group" aria-label="Y-axis scale">
                <button
                  type="button"
                  className="nav-tab"
                  aria-pressed={activeScale === 'linear'}
                  onClick={() => handleScaleChange('linear')}
                >
                  Linear
                </button>
                <button
                  type="button"
                  className="nav-tab"
                  aria-pressed={activeScale === 'log'}
                  onClick={() => handleScaleChange('log')}
                  title="Log10(n + 1) scale spreads mid-density places clearly alongside dense urban outliers"
                >
                  Log
                </button>
              </div>
            </div>
          </div>

          {selectedSeries.some((s) => s.status === 'ready' && !coversCompareMinute(s.site.valid_until_min, 25)) && (
            <p className="card-subtitle compare-coverage-note">Curves stop at each site's coverage limit. Values outside coverage are unavailable.</p>
          )}
          <div
            ref={plotWrapRef}
            style={{ position: 'relative', width: '100%' }}
          >
            <svg
              ref={svgRef}
              viewBox={`0 0 ${svgW} ${svgH}`}
              tabIndex={0}
              style={{
                width: '100%',
                height: 'auto',
                display: 'block',
                background: 'var(--chart-surface)',
                borderRadius: 10,
                border: '1px solid var(--border)',
                cursor: 'crosshair',
                touchAction: 'pan-y',
              }}
              onPointerDown={(e) => updateHoverFromClientX(e.clientX)}
              onPointerMove={(e) => updateHoverFromClientX(e.clientX)}
              onPointerLeave={(e) => {
                if (e.pointerType === 'mouse') setHoverMin(null);
              }}
              onFocus={() => setHoverMin((prev) => prev ?? 10)}
              onBlur={() => setHoverMin(null)}
              onKeyDown={handleSvgKeyDown}
              role="img"
              aria-label={`Cumulative walkable ${lensDesc.nounPlural} from 0 to 25 minutes (${activeScale} scale). Use Left and Right arrow keys to inspect each minute.`}
            >
              {/* Solid Hairline Y Gridlines */}
              {yTicks.map((yt) => {
                const py = yScale(yt);
                const tickText = useCompactTickStyle
                  ? yt === 0
                    ? '0'
                    : yt >= 1000
                      ? `${Number((yt / 1000).toFixed(1))}K`
                      : yt.toLocaleString()
                  : yt.toLocaleString();
                return (
                  <g key={`cy-${yt}`}>
                    <line
                      x1={pad.left}
                      y1={py}
                      x2={pad.left + plotW}
                      y2={py}
                      stroke="var(--chart-grid)"
                      strokeWidth={1}
                    />
                    <text
                      x={pad.left - 8}
                      y={py + 4}
                      textAnchor="end"
                      fill="var(--muted)"
                      fontSize={isCompact ? 10.5 : 11}
                      style={{ fontVariantNumeric: 'tabular-nums' }}
                    >
                      {tickText}
                    </text>
                  </g>
                );
              })}

              {/* Solid Hairline X Gridlines at 0, 5, 10, 15, 20, 25 min */}
              {[0, 5, 10, 15, 20, 25].map((m) => {
                const px = xScale(m);
                const anchor =
                  isCompact && m === 25
                    ? 'end'
                    : isCompact && m === 0
                      ? 'start'
                      : 'middle';
                return (
                  <g key={`cx-${m}`}>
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
                      y={pad.top + plotH + (isCompact ? 17 : 19)}
                      textAnchor={anchor}
                      fill="var(--muted)"
                      fontSize={isCompact ? 10.5 : 11}
                      style={{ fontVariantNumeric: 'tabular-nums' }}
                    >
                      {svgW < 420 ? `${m}m` : `${m} min`}
                    </text>
                  </g>
                );
              })}

              {/* Axes */}
              <line
                x1={pad.left}
                y1={pad.top + plotH}
                x2={pad.left + plotW}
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

              {/* Only plot measurements for the current query and covered minutes. */}
              <g>
                {/* 2px Series Lines + Ringed Milestone Markers */}
                {selectedSeries.map((s) => {
                  if (s.curve.length === 0) return null;
                  const d = s.curve
                    .slice(0, 26)
                    .map(
                      (val, m) =>
                        `${m === 0 ? 'M' : 'L'} ${xScale(m).toFixed(1)} ${yScale(val).toFixed(1)}`,
                    )
                    .join(' ');

                  return (
                    <g key={`series-${s.site.id}`}>
                      <path
                        d={d}
                        fill="none"
                        stroke={s.color}
                        strokeWidth={2}
                        strokeLinecap="round"
                        strokeLinejoin="round"
                      />
                      {MILESTONES.filter((m) => s.curve[m] !== undefined).map((m) => (
                        <circle
                          key={`ms-${s.site.id}-${m}`}
                          cx={xScale(m)}
                          cy={yScale(s.curve[m])}
                          r={4.2}
                          fill={s.color}
                          stroke="var(--chart-surface)"
                          strokeWidth={2}
                        />
                      ))}
                      {s.curve.length < 26 && (
                        <circle cx={xScale(s.curve.length - 1)} cy={yScale(s.curve[s.curve.length - 1])}
                          r={4} fill="var(--chart-surface)" stroke={s.color} strokeWidth={2}>
                          <title>{s.site.short_name}: coverage ends at {s.curve.length - 1} min</title>
                        </circle>
                      )}
                    </g>
                  );
                })}

                {/* Direct End-Labels at 25m with Leader Connectors (Desktop/Tablet >= 620px) */}
                {!isCompact &&
                  endLabels.map((lbl) => {
                    const endX = xScale(25);
                    return (
                      <g key={`endlbl-${lbl.id}`}>
                        <line
                          x1={endX + 6}
                          y1={lbl.anchorY}
                          x2={endX + 17}
                          y2={lbl.labelY}
                          stroke="var(--chart-axis)"
                          strokeWidth={1}
                        />
                        <line
                          x1={endX + 20}
                          y1={lbl.labelY}
                          x2={endX + 30}
                          y2={lbl.labelY}
                          stroke={lbl.color}
                          strokeWidth={2.5}
                          strokeLinecap="round"
                        />
                        <text
                          x={endX + 34}
                          y={lbl.labelY + 4}
                          fill="var(--text)"
                          fontSize={11.5}
                          fontWeight={600}
                        >
                          {lbl.name} ({lbl.endVal.toLocaleString()})
                        </text>
                      </g>
                    );
                  })}
              </g>

              {/* Crosshair Overlay */}
              {hoverMin !== null && (
                <g pointerEvents="none">
                  <line
                    x1={xScale(hoverMin)}
                    y1={pad.top}
                    x2={xScale(hoverMin)}
                    y2={pad.top + plotH}
                    stroke="var(--text-secondary)"
                    strokeWidth={1}
                  />
                  {selectedSeries.filter((s) => s.curve[hoverMin] !== undefined).map((s) => (
                    <circle
                      key={`ch-${s.site.id}`}
                      cx={xScale(hoverMin)}
                      cy={yScale(s.curve[hoverMin])}
                      r={6}
                      fill={s.color}
                      stroke="var(--chart-surface)"
                      strokeWidth={2}
                    />
                  ))}
                </g>
              )}
            </svg>

            {/* Crosshair Hover/Touch Tooltip (Line keys + Values Lead, Labels Follow) */}
            {hoverMin !== null && (
              <div
                className="viz-tooltip"
                role="status"
                aria-live="polite"
                style={
                  isCompact
                    ? {
                        top: 10,
                        left: hoverMin > 12 ? 54 : undefined,
                        right: hoverMin <= 12 ? 12 : undefined,
                      }
                    : {
                        top: 14,
                        left: hoverMin > 13 ? 72 : undefined,
                        right: hoverMin <= 13 ? 160 : undefined,
                      }
                }
              >
                <div
                  style={{
                    fontWeight: 700,
                    marginBottom: 6,
                    paddingBottom: 4,
                    borderBottom: '1px solid var(--border)',
                  }}
                >
                  Within {hoverMin} min walk (~
                  {Math.round(hoverMin * walkMps * 60)} m) ·{' '}
                  {lensDesc.shortLabel}
                </div>
                <div
                  className="tabular"
                  style={{
                    display: 'grid',
                    gridTemplateColumns: 'auto auto 1fr',
                    alignItems: 'center',
                    columnGap: 8,
                    rowGap: 4,
                  }}
                >
                  {[...selectedSeries]
                    .sort(
                      (a, b) =>
                        (b.curve[hoverMin] ?? -1) - (a.curve[hoverMin] ?? -1),
                    )
                    .map((s) => (
                      <React.Fragment key={s.site.id}>
                        <span
                          className="viz-line-key"
                          style={{ background: s.color }}
                        />
                          <strong
                          style={{
                            color: 'var(--text)',
                            textAlign: 'right',
                            fontWeight: 700,
                          }}
                        >
                          {s.curve[hoverMin]?.toLocaleString() ?? (s.status === 'loading' ? 'Loading…' : '—')}
                        </strong>
                        <span
                          style={{
                            color: 'var(--text-secondary)',
                            overflow: 'hidden',
                            textOverflow: 'ellipsis',
                            whiteSpace: 'nowrap',
                          }}
                        >
                          {s.site.short_name}{s.status === 'error' || s.status === 'unavailable' ? ' (unavailable)' : s.status === 'ready' && s.curve[hoverMin] === undefined ? ' (outside coverage)' : ''}
                        </span>
                      </React.Fragment>
                    ))}
                </div>
              </div>
            )}
          </div>
        </section>

        <section className="surface-card compare-milestones-panel" aria-labelledby="compare-milestones-heading">
          <div className="compare-milestones-heading">
            <h3 id="compare-milestones-heading" className="card-title">Exact walk-time counts</h3>
            <p className="card-subtitle">{lensDesc.shortLabel} · {originMode === 'border' ? 'Boundary' : 'Main point'}</p>
          </div>
          <div className="compare-milestones-scroll">
            <table className="compare-milestones-table">
              <caption className="compare-visually-hidden">Reachable {lensDesc.shortLabel} from each {originMode === 'border' ? 'boundary' : 'main point'} at five walking durations. A dash indicates unavailable data.</caption>
              <thead>
                <tr>
                  <th scope="col">Place</th>
                  {MILESTONES.map(m => <th key={m} scope="col">{m}m</th>)}
                </tr>
              </thead>
              <tbody>
                {selectedSeries.map(s => (
                  <tr key={s.site.id}>
                    <th scope="row">
                      <span className="compare-milestone-name">
                        <span className="compare-site-dot" style={{ background: s.color }} aria-hidden="true" />
                        <span title={s.site.name}>{s.site.short_name}</span>
                      </span>
                    </th>
                    {MILESTONES.map(m => {
                      const val = s.curve[m];
                      const isBest = val !== undefined && val > 0 && val === bestAtMilestone[m];
                      const unavailable = s.status === 'loading' ? 'Loading' : s.status === 'ready' ? 'Outside coverage' : 'Data unavailable';
                      return (
                        <td key={m} className="ms-val" data-best={isBest}
                          title={val === undefined ? unavailable : isBest ? 'Highest covered count' : undefined}
                          aria-label={val === undefined ? unavailable : undefined}>
                          {val?.toLocaleString() ?? '—'}
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="card-subtitle compare-milestones-note">Underlined values are highest when every place has data. — Unavailable.</p>
        </section>

        {/* Site context and structural metrics */}
        <div className="compare-cards-grid" data-count={selectedSeries.length}>
          {selectedSeries.map((s) => {
            const site = s.site;
            const ctx = getSiteCollectionContext(site.id, site, collections);
            const colProfile = getCollectionProfile(ctx.collectionId, collections);

            const per1k =
              colProfile.per1k && site.ug_enrollment && site.ug_enrollment > 0 && s.curve[10] !== undefined
                ? (s.curve[10] * 1000) / site.ug_enrollment
                : null;

            const barrierLost =
              originMode === 'border'
                ? site.border_barrier_lost
                : site.point_barrier_lost;

            const hasValidUntilCap =
              site.valid_until_min != null && site.valid_until_min < 25;
            const hitsPoolCeiling =
              !hasValidUntilCap &&
              lensDesc.domain === 'food' &&
              s.curve[25] !== undefined && s.curve[25] >= site.total_pool_pois &&
              site.total_pool_pois > 25;

            return (
              <article key={site.id} className="compare-card">
                <div className="compare-card-body">
                  <div>
                    <div
                      style={{
                        display: 'flex',
                        justifyContent: 'space-between',
                        alignItems: 'flex-start',
                        gap: 8,
                      }}
                    >
                      <h3
                        className="compare-card-title"
                        style={{
                          margin: 0,
                          fontSize: 15.5,
                          fontWeight: 700,
                          color: 'var(--text)',
                        }}
                      >
                        <span className="compare-site-dot" style={{ background: s.color }} aria-hidden="true" />
                        {site.name}
                      </h3>
                      {colProfile.rank != null &&
                        site.usnews_rank != null && (
                          <span
                            className="rank-pill"
                            title={`${colProfile.rank?.column ?? ''}${site.usnews_rank}`}
                          >
                            {`${colProfile.rank?.pill ?? '#'}${site.usnews_rank}`}
                          </span>
                        )}
                    </div>
                    <div
                      style={{
                        fontSize: 11.5,
                        color: 'var(--muted)',
                        marginTop: 3,
                      }}
                    >
                      {site.city}, {site.state} · {site.control ?? site.group}{' '}
                      ·{' '}
                      {originMode === 'border'
                        ? site.primary_border_label
                        : site.primary_point_label}
                    </div>
                    <div
                      style={{
                        display: 'flex',
                        flexWrap: 'wrap',
                        gap: 5,
                        marginTop: 6,
                      }}
                    >
                      <span className="own-tag">{ctx.collectionShort}</span>
                      {ctx.tags.map((tag) => (
                        <span key={tag} className="own-tag">
                          {tag}
                        </span>
                      ))}
                    </div>
                  </div>

                  {/* Structural Metrics */}
                  <div className="metric-kv-list tabular">
                    {colProfile.per1k && (
                      <div className="metric-kv-row">
                        <span style={{ color: 'var(--muted)' }}>
                          {lensDesc.shortLabel} / 1k {colProfile.enrollment?.noun ?? ''} (10m)
                        </span>
                        <strong style={{ color: 'var(--text)' }}>
                          {per1k !== null ? per1k.toFixed(1) : '—'}
                        </strong>
                      </div>
                    )}
                    <div className="metric-kv-row">
                      <span style={{ color: 'var(--muted)' }}>
                        Not marked as chains (food, 10m)
                      </span>
                      <strong style={{ color: 'var(--text)' }}>
                        {coversCompareMinute(site.valid_until_min, 10) ? `${site.indie_pct_10m.toFixed(1)}%` : '—'}
                      </strong>
                    </div>
                    <div className="metric-kv-row">
                      <span style={{ color: 'var(--muted)' }}>
                        Bubble ratio (boundary / point)
                      </span>
                      <strong style={{ color: 'var(--text)' }}>
                        {lensReady && coversCompareMinute(site.valid_until_min, 10)
                          ? formatBubbleRatio(site, normLens, groupMetrics)
                          : '—'}
                      </strong>
                    </div>
                    <div className="metric-kv-row">
                      <span style={{ color: 'var(--muted)' }}>
                        Unreachable food within 810 m
                      </span>
                      <strong style={{ color: 'var(--text)' }}>
                        {coversCompareMinute(site.valid_until_min, 10) ? `${barrierLost.toLocaleString()} places` : '—'}
                      </strong>
                    </div>
                    {colProfile.enrollment && site.ug_enrollment != null && (
                      <div className="metric-kv-row">
                        <span style={{ color: 'var(--muted)' }}>
                          {colProfile.enrollment.axis}
                        </span>
                        <strong style={{ color: 'var(--text)' }}>
                          {site.ug_enrollment.toLocaleString()}
                        </strong>
                      </div>
                    )}
                  </div>

                  {s.status !== 'ready' && (
                    <div className="compare-card-footnote">
                      {s.status === 'loading' ? 'Computing this curve…' : 'Curve data unavailable.'}
                    </div>
                  )}
                  {(hasValidUntilCap || hitsPoolCeiling) && (
                    <div className="compare-card-footnote">
                      {hasValidUntilCap
                        ? `Coverage ends at ${site.valid_until_min} min; later values unavailable.`
                        : `Curve reaches the dataset limit (${site.total_pool_pois.toLocaleString()} places) by 25 min.`}
                    </div>
                  )}

                  <Button
                    type="button"

                    data-active="true"
                    style={{
                      marginTop: 'auto',
                      justifyContent: 'center',
                      padding: '7px 12px',
                    }}
                    onClick={() => onOpenOnMap(site.id, originMode, normLens)}
                  >
                    <ExternalLink size={13} />
                    <span>Explore</span>
                  </Button>
                </div>
              </article>
            );
          })}
        </div>
          </>
        )}
          </>
        )}
    </AnalysisWorkspace>
  );
};
