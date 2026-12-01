import { IconButton } from './ui/Controls';
import { Maximize2, Minimize2 } from 'lucide-react';
import { useRef, type RefObject } from 'react';

/** The visible seam is independent of the wider, transparent pointer target. */
export function WorkspaceSplitHandle({
  container, value, onChange, label = 'Resize leaderboard and visualization',
  min = 30, max = 70, reset = 50, step = 5, unit = 'percent', controls,
  orientation = 'vertical', onReset,
}: {
  container: RefObject<HTMLElement>; value: number; onChange: (value: number) => void;
  label?: string; min?: number; max?: number; reset?: number; step?: number;
  unit?: 'percent' | 'pixels'; controls?: string;
  orientation?: 'vertical' | 'horizontal'; onReset?: () => void;
}) {
  const grabOffset = useRef(0);
  const clamp = (n: number) => Math.max(min, Math.min(max, Math.round(n)));
  const horizontal = orientation === 'horizontal';
  const coordinate = (e: { clientX: number; clientY: number }) => horizontal ? e.clientY : e.clientX;
  const start = (bounds: DOMRect) => horizontal ? bounds.top : bounds.left;
  const extent = (bounds: DOMRect) => horizontal ? bounds.height : bounds.width;
  const resize = (position: number) => {
    const bounds = container.current?.getBoundingClientRect();
    if (!bounds || !extent(bounds)) return;
    const pixels = position - start(bounds) - grabOffset.current;
    onChange(clamp(unit === 'pixels' ? pixels : pixels / extent(bounds) * 100));
  };
  return <div className="workspace-split-handle" role="separator" tabIndex={0} aria-label={label}
    aria-controls={controls} aria-orientation={orientation} aria-valuemin={min} aria-valuemax={max} aria-valuenow={value}
    aria-valuetext={unit === 'pixels' ? `${value} pixels` : undefined}
    title="Drag to resize; double-click to reset"
    onPointerDown={e => {
      if (e.button !== 0) return;
      e.currentTarget.setPointerCapture(e.pointerId);
      e.preventDefault();
      const bounds = container.current?.getBoundingClientRect();
      grabOffset.current = bounds ? coordinate(e) - start(bounds) - (unit === 'pixels' ? value : value / 100 * extent(bounds)) : 0;
    }}
    onPointerMove={e => { if (e.currentTarget.hasPointerCapture(e.pointerId)) resize(coordinate(e)); }}
    onDoubleClick={() => onReset ? onReset() : onChange(clamp(reset))}
    onKeyDown={e => {
      const decrease = horizontal ? 'ArrowUp' : 'ArrowLeft';
      const increase = horizontal ? 'ArrowDown' : 'ArrowRight';
      if (e.key === decrease || e.key === increase) { e.preventDefault(); onChange(clamp(value + (e.key === decrease ? -step : step))); }
      if (e.key === 'Home' || e.key === 'End') { e.preventDefault(); onChange(e.key === 'Home' ? min : max); }
    }}>
    <span className="workspace-split-grip" aria-hidden="true" />
  </div>;
}

export function PaneExpandButton({ expanded, paneName, onClick }: {
  expanded: boolean; paneName: string; onClick: () => void;
}) {
  const label = expanded ? 'Restore both panels' : `Expand ${paneName}`;
  return <IconButton className="rankings-panel-focus" label={label} onClick={onClick}>
    {expanded ? <Minimize2 size={15} /> : <Maximize2 size={15} />}
  </IconButton>;
}
