import { useRef, type Ref } from 'react';
import { ExternalLink, X } from 'lucide-react';
import { Button } from './ui/Controls';
import { getTypeByCode } from '../utils/taxonomy';
import type { EvaluatedPoi } from '../types/data';

const SOURCE_LABELS: Record<string, string> = {
  osm: 'OSM', overture: 'OVT', foursquare: 'FSQ', alltheplaces: 'ATP', gov: 'GOV',
};

interface ExplorerDestinationRowProps {
  item: EvaluatedPoi;
  selected: boolean;
  rowRef?: Ref<HTMLDivElement>;
  onPreview: (item: EvaluatedPoi) => void;
  onRestore: () => void;
  onSelect: (item: EvaluatedPoi) => void;
  onClear: () => void;
}

/** The route selector and its contextual actions are separate native controls.
 * A selected row must never wrap links or buttons inside another button. */
export function ExplorerDestinationRow({ item, selected, rowRef, onPreview, onRestore, onSelect, onClear }: ExplorerDestinationRowProps) {
  const selectRef = useRef<HTMLButtonElement>(null);
  const p = item.poi;
  const isTrap = item.crowTrap && !item.reachable;
  const dotColor = isTrap ? 'var(--poi-trap)' : p.cat === 'strict' ? 'var(--poi-strict)' : 'var(--poi-broad)';
  const typeLabel = getTypeByCode(p.t)?.label;
  const category = p.cuisine?.replace(/;/g, ', ').replace(/_/g, ' ') || typeLabel || p.tag?.replace(/^amenity=/, '').replace(/^shop=/, '');
  const description = [p.addr, category].filter(Boolean).join(' · ') || typeLabel || (p.cat === 'strict' ? 'Restaurant' : 'Cafe / Bakery');

  return (
    <div ref={rowRef} className="poi-item" data-selected={selected}>
      <button ref={selectRef} type="button" className="poi-item-select" aria-pressed={selected}
        onMouseEnter={() => onPreview(item)} onMouseLeave={onRestore}
        onFocus={() => onPreview(item)} onBlur={onRestore} onClick={() => onSelect(item)}>
        <span className="poi-item-left">
          <span className="poi-title-line">
            <span className="poi-dot" style={{ background: dotColor }} aria-hidden="true" />
            <span className="poi-title" title={p.name}>{p.name}</span>
            {p.ch === 1 && <span className="own-tag">Chain</span>}
            {Boolean(p.dining) && <span className="own-tag">Campus Dining</span>}
          </span>
          <span className="poi-subline" title={description}>{description}</span>
          {selected && <span className="src-row" aria-label="Sources">
            {p.src.map(s => <span key={s} className="src-pill" title={s}>{SOURCE_LABELS[s] ?? s}</span>)}
          </span>}
        </span>
        <span className="poi-item-right">
          <span className="poi-mins" data-trap={isTrap || undefined}>{Number.isFinite(item.walkMin) ? `${item.walkMin.toFixed(1)} min` : 'No route'}</span>
          <span className="poi-meters">{Number.isFinite(item.walkDistM) ? `${Math.round(item.walkDistM)} m` : 'In available graph'}</span>
        </span>
      </button>
      {selected && <div className="poi-selected-actions">
        <a href={`https://www.google.com/maps/search/?api=1&query=${encodeURIComponent(`${p.name} ${p.addr ?? ''}`.trim())}`}
          target="_blank" rel="noopener noreferrer" className="btn-sm">
          <ExternalLink size={11} /><span>Open in Maps</span>
        </a>
        <Button onClick={() => {
          // Restore focus before clearing so focus-preview cannot redraw the route.
          selectRef.current?.focus({ preventScroll: true });
          onClear();
        }}><X size={11} /><span>Clear route</span></Button>
      </div>}
    </div>
  );
}
