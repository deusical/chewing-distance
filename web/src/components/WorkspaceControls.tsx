import { IconButton } from './ui/Controls';
import { Maximize2, Minimize2 } from 'lucide-react';
import { useRef, type RefObject } from 'react';

/** The visible seam is independent of the wider, transparent pointer target. */
export function WorkspaceSplitHandle({
  container, value, onChange, label = 'Resize leaderboard and visualization',
  min = 30, max = 70, reset = 50, step = 5, unit = 'percent', controls,
}: {
  container: RefObject<HTMLDivElement>; value: number; onChange: (value: number) => void;
  label?: string; min?: number; max?: number; reset?: number; step?: number;
  unit?: 'percent' | 'pixels'; controls?: string;
}) {
  const grabOffset = useRef(0);
  const clamp = (n: number) => Math.max(min, Math.min(max, Math.round(n)));
  const resize = (x: number) => {
    const bounds = container.current?.getBoundingClientRect();
    if (!bounds?.width) return;
    const pixels = x - bounds.left - grabOffset.current;
    onChange(clamp(unit === 'pixels' ? pixels : pixels / bounds.width * 100));
  };
  return <div className="workspace-split-handle" role="separator" tabIndex={0} aria-label={label}
    aria-controls={controls} aria-orientation="vertical" aria-valuemin={min} aria-valuemax={max} aria-valuenow={value}
    aria-valuetext={unit === 'pixels' ? `${value} pixels` : undefined}
    title="Drag to resize; double-click to reset"
    onPointerDown={e => {
      if (e.button !== 0) return;
      e.currentTarget.setPointerCapture(e.pointerId);
      e.preventDefault();
      const bounds = container.current?.getBoundingClientRect();
      grabOffset.current = unit === 'pixels' && bounds ? e.clientX - bounds.left - value : 0;
      if (unit === 'percent') resize(e.clientX);
    }}
    onPointerMove={e => { if (e.currentTarget.hasPointerCapture(e.pointerId)) resize(e.clientX); }}
    onDoubleClick={() => onChange(clamp(reset))}
    onKeyDown={e => {
      if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') { e.preventDefault(); onChange(clamp(value + (e.key === 'ArrowLeft' ? -step : step))); }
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
