import { useLayoutEffect, useRef } from 'react';
import { X } from 'lucide-react';
import { Button } from './ui/Controls';
import type { DetourStats, MixDomain, PeerStats } from '../utils/insights';
import { NEAREST_TARGETS, peerPhrase } from '../utils/insights';

interface Props {
  /** Closed panels stay mounted so they can slide out; they are inert. */
  open: boolean;
  /** Bumped when the reader opens the panel, to move focus into it. */
  focusRequest: number;
  walkMins: number;
  originLabel: string | null;
  lens: string;
  lensNoun: string;
  collectionLabel: string;
  /** Peers are compared from their published boundary or main point. */
  peerOrigin: 'boundary' | 'main point';
  mix: MixDomain[] | null;
  peers: PeerStats | null;
  /** False when the peers' published count for this site differs from the
   * live walk (another start, a pin, or list filters). */
  peersMatchLive: boolean;
  /** The walk is past this site's coverage, so there's no live mix. */
  mixUnavailable: boolean;
  /** How "typical" was measured, for the mix's footnote; empty when the
   * list is filtered and the notes are off. */
  typicalBasis: string;
  detour: DetourStats | null;
  nearest: Map<string, number | null | undefined> | null;
  coverageLimit: number;
  loadingDomains: boolean;
  showCircle: boolean;
  onShowCircle: (show: boolean) => void;
  onPickLens: (lens: string) => void;
  onClose: () => void;
}

const fmt = (n: number) => n.toLocaleString();

const peerScale = (v: number, max: number) => Math.log1p(v) / Math.log1p(Math.max(max, 1));

function PeerHistogram({ values, value }: { values: number[]; value: number }) {
  const max = Math.max(...values, 1);
  const bins = 24;
  const scale = (v: number) => peerScale(v, max);
  const binOf = (v: number) => Math.min(bins - 1, Math.floor(scale(v) * bins));
  const counts = Array<number>(bins).fill(0);
  for (const v of values) counts[binOf(v)]++;
  const tallest = Math.max(...counts);
  const own = binOf(value);
  return (
    <svg className="insights-hist" viewBox={`0 0 ${bins * 10} 40`} preserveAspectRatio="none" aria-hidden="true">
      {counts.map((c, i) => c > 0 && (
        <rect key={i} x={i * 10 + 1} width={8} y={40 - Math.max(2, (c / tallest) * 38)}
          height={Math.max(2, (c / tallest) * 38)} rx={1} data-own={i === own || undefined} />
      ))}
    </svg>
  );
}

/** Placeholder rows while the other categories load, so the list doesn't
 * grow in front of the reader. */
function MixSkeleton() {
  return (
    <div className="insights-skeleton" aria-busy="true" aria-label="Counting places">
      {[72, 48, 56, 40, 64, 52, 44, 60].map((w, i) => <span key={i} style={{ width: `${w}%` }} />)}
    </div>
  );
}

export function ExplorerInsights({
  open, focusRequest, walkMins, originLabel, lens, lensNoun, collectionLabel, peerOrigin, mix, peers, peersMatchLive, mixUnavailable, typicalBasis, detour, nearest,
  coverageLimit, loadingDomains, showCircle, onShowCircle, onPickLens, onClose,
}: Props) {
  const ref = useRef<HTMLElement>(null);
  useLayoutEffect(() => { if (ref.current) ref.current.inert = !open; }, [open]);
  const focused = useRef(focusRequest);
  useLayoutEffect(() => {
    if (!open || focused.current === focusRequest) return;
    focused.current = focusRequest;
    const title = ref.current?.querySelector<HTMLElement>('#explorer-insights-title');
    if (!title) return;
    // Chrome can refuse focus for a few frames while the sheet's visibility
    // settles. Retry briefly, unless the reader has already moved on.
    const from = document.activeElement;
    let frame = 0;
    let tries = 0;
    const attempt = () => {
      title.focus({ preventScroll: true });
      if (document.activeElement === title || ++tries > 12 || document.activeElement !== from) return;
      frame = requestAnimationFrame(attempt);
    };
    attempt();
    return () => cancelAnimationFrame(frame);
  }, [open, focusRequest]);
  return (
    <aside ref={ref} id="explorer-insights" className="explorer-insights" data-open={open}
      aria-labelledby="explorer-insights-title"
      onKeyDown={e => { if (e.key === 'Escape' && !e.defaultPrevented) onClose(); }}>
      <header className="insights-head">
        <div>
          <h2 id="explorer-insights-title" tabIndex={-1}>Insights</h2>
          <p>{walkMins}-minute walk{originLabel ? ` from ${originLabel}` : ''}</p>
        </div>
        <button type="button" className="nav-icon-btn" aria-label="Close insights" onClick={onClose}><X size={16} /></button>
      </header>

      <section className="insights-section" aria-labelledby="insights-mix">
        <h3 id="insights-mix">Within reach</h3>
        {mixUnavailable ? <p className="insights-muted">Not available past {coverageLimit} minutes for this place.</p>
          : !mix || loadingDomains ? <MixSkeleton /> : mix.map(d => {
          const top = Math.max(1, ...d.groups.map(g => g.count));
          return (
            <div key={d.domain} className="insights-domain">
              <button type="button" className="insights-row insights-domain-row" aria-pressed={lens === d.domain}
                onClick={() => onPickLens(d.domain)}>
                <span>{d.label}</span><strong>{fmt(d.total)}</strong>
              </button>
              {d.groups.length > 1 && d.groups.map(g => (
                <button key={g.path} type="button" className="insights-row" aria-pressed={lens === g.path}
                  onClick={() => onPickLens(g.path)}>
                  <span className="insights-label" title={g.label}>{g.label}</span>
                  <span className="insights-bar"><span style={{ width: `${(g.count / top) * 100}%` }} /></span>
                  <span className="insights-count">{fmt(g.count)}</span>
                  {g.note && <span className="insights-note" data-kind={g.note.includes('×') ? 'high' : 'low'}>{g.note}</span>}
                </button>
              ))}
            </div>
          );
        })}
        {!mixUnavailable && <p className="insights-foot">
          {typicalBasis ? <>“Typical” is the median {typicalBasis} for {collectionLabel}. </> : 'No “typical” notes while the list is filtered. '}
          Choose a row to show those places.
        </p>}
      </section>

      <section className="insights-section" aria-labelledby="insights-peers">
        <h3 id="insights-peers">Among {collectionLabel}</h3>
        {peers ? <>
          <p className="insights-lead">
            {!peersMatchLive && <>From its {peerOrigin}, this place has </>}
            <strong>{fmt(peers.value)}</strong> {lensNoun} within {walkMins} min: {peerPhrase(peers, collectionLabel)}.
          </p>
          <PeerHistogram values={peers.values} value={peers.value} />
          <div className="insights-axis">
            <span>0</span>
            <span className="insights-median" style={{ left: `${Math.min(80, Math.max(20, peerScale(peers.median, Math.max(...peers.values)) * 100))}%` }}>
              Median {fmt(Math.round(peers.median))}
            </span>
            <span>{fmt(Math.max(...peers.values))}</span>
          </div>
          <p className="insights-foot">Each place measured from its {peerOrigin}, {peers.values.length} places.</p>
        </> : <p className="insights-muted">No comparison for this selection.</p>}
      </section>

      <section className="insights-section" aria-labelledby="insights-detours">
        <h3 id="insights-detours">Cut off by detours</h3>
        {detour && detour.near > 0 ? <>
          <p className="insights-lead">
            <strong>{Math.round((detour.cut / detour.near) * 100)}%</strong> of the {fmt(detour.near)} {lensNoun} within {fmt(Math.round(detour.radiusM))} m in a straight line take longer than {walkMins} min to walk to.
          </p>
          <Button type="button" data-active={showCircle} aria-pressed={showCircle} onClick={() => onShowCircle(!showCircle)}>
            {showCircle ? 'Hide on map' : 'Show on map'}
          </Button>
        </> : <p className="insights-muted">No {lensNoun} within a straight-line {walkMins}-minute distance.</p>}
      </section>

      <section className="insights-section" aria-labelledby="insights-nearest">
        <h3 id="insights-nearest">Nearest</h3>
        <dl className="insights-nearest">
          {NEAREST_TARGETS.map(t => {
            const m = nearest?.get(t.path);
            return (
              <div key={t.path}>
                <dt>{t.label}</dt>
                <dd>{m === null ? 'Not in this data' : m === undefined ? '…' : m > coverageLimit ? `None within ${coverageLimit} min` : `${m < 1 ? '<1' : Math.round(m)} min`}</dd>
              </div>
            );
          })}
        </dl>
      </section>
    </aside>
  );
}
