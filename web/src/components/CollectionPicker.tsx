import { useRef, useState } from 'react';
import { AnchoredPopover } from './ui/Overlays';
import { Check, ChevronDown, Layers, Search } from 'lucide-react';
import { filterCollectionOptions, type CollectionOption } from '../utils/collections';
import type { CollectionId } from '../types/data';

interface CollectionPickerProps {
  options: readonly CollectionOption[];
  value: CollectionId;
  onChange: (id: CollectionId) => void;
}

/** A bounded, searchable collection browser, independent of catalog size. */
export function CollectionPicker({ options, value, onChange }: CollectionPickerProps) {
  const panelRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const [query, setQuery] = useState('');
  const [open, setOpen] = useState(false);
  const selected = options.find(option => option.id === value);
  const results = filterCollectionOptions(options, query);
  const choose = (id: CollectionId) => {
    setOpen(false);
    if (id !== value) onChange(id);
  };

  return <div className="collection-picker">
    <AnchoredPopover open={open} onOpenChange={next => { setOpen(next); if (next) setQuery(''); }}
      label="Choose collection" initialFocus={inputRef} matchAnchor className="collection-picker-popover"
      trigger={<button type="button" className="collection-picker-trigger"
        aria-description="Choose collection" title={selected?.title ?? value}>
      <Layers size={15} aria-hidden="true" />
      <strong>{selected?.title ?? value}</strong>
      {selected && <span className="collection-picker-count tabular">{selected.count.toLocaleString()}</span>}
      <ChevronDown size={14} aria-hidden="true" />
    </button>}>
      <div ref={panelRef} className="collection-picker-content"
        onKeyDown={e => {
        if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
          const buttons = Array.from(panelRef.current?.querySelectorAll<HTMLButtonElement>('.collection-picker-option') ?? []);
          if (!buttons.length) return;
          e.preventDefault();
          const current = buttons.indexOf(document.activeElement as HTMLButtonElement);
          const next = current < 0 ? (e.key === 'ArrowDown' ? 0 : buttons.length - 1) : current + (e.key === 'ArrowDown' ? 1 : -1);
          if (next < 0) inputRef.current?.focus();
          else buttons[Math.min(next, buttons.length - 1)]?.focus();
        }
      }}>
        <div className="collection-picker-search">
          <Search size={15} aria-hidden="true" />
          <input ref={inputRef} type="search" className="search-box" aria-label="Search collections" placeholder="Search collections…" value={query} onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Enter' && results.length === 1) { e.preventDefault(); choose(results[0].id); } }} />
        </div>
        <div className="collection-picker-results" aria-label="Available collections">
          {results.map((option) => <button key={option.id} type="button" className="collection-picker-option" aria-current={option.id === value ? 'true' : undefined} onClick={() => choose(option.id)}>
            <span>{option.title}</span>
            <span className="collection-picker-count tabular">{option.count ? option.count.toLocaleString() : 'Not published'}</span>
            <span className="collection-picker-check">{option.id === value && <Check size={15} aria-hidden="true" />}</span>
          </button>)}
          {results.length === 0 && <p className="collection-picker-empty" role="status">No matching collections.</p>}
        </div>
      </div>
    </AnchoredPopover>
  </div>;
}
