import { IconButton } from './ui/Controls';
import { Maximize2, Minimize2 } from 'lucide-react';
import type { RefObject } from 'react';

/** The visible seam is independent of the wider, transparent pointer target. */
export function WorkspaceSplitHandle({ container, value, onChange }: {
  container: RefObject<HTMLDivElement>; value: number; onChange: (value: number) => void;
}) {
  const clamp = (n: number) => Math.max(30, Math.min(70, Math.round(n)));
  const resize = (x: number) => {
    const bounds = container.current?.getBoundingClientRect();
    if (bounds?.width) onChange(clamp((x - bounds.left) / bounds.width * 100));
  };
  return <div className="workspace-split-handle" role="separator" tabIndex={0} aria-label="Resize leaderboard and visualization"
    aria-orientation="vertical" aria-valuemin={30} aria-valuemax={70} aria-valuenow={value}
    title="Drag to resize; double-click to reset"
    onPointerDown={e => {
      if (e.button !== 0) return;
      e.currentTarget.setPointerCapture(e.pointerId);
      e.preventDefault();
      resize(e.clientX);
    }}
    onPointerMove={e => { if (e.currentTarget.hasPointerCapture(e.pointerId)) resize(e.clientX); }}
    onDoubleClick={() => onChange(50)}
    onKeyDown={e => {
      if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') { e.preventDefault(); onChange(clamp(value + (e.key === 'ArrowLeft' ? -5 : 5))); }
      if (e.key === 'Home' || e.key === 'End') { e.preventDefault(); onChange(e.key === 'Home' ? 30 : 70); }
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
