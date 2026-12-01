import { IconButton } from './ui/Controls';
import { Maximize2, Minimize2 } from 'lucide-react';
import { useEffect, useRef, type RefObject } from 'react';
import { flushSync } from 'react-dom';
import { WORKSPACE_RESIZE_END } from '../utils/workspaceResize';

/** The visible seam is independent of the wider, transparent pointer target. */
export function WorkspaceSplitHandle({
  container, value, onChange, label = 'Resize leaderboard and visualization',
  min = 30, max = 70, reset = 50, step = 5, unit = 'percent', controls,
  orientation = 'vertical', onReset, resizePane, onDragStart,
}: {
  container: RefObject<HTMLElement>; value: number; onChange: (value: number) => void;
  label?: string; min?: number; max?: number; reset?: number; step?: number;
  unit?: 'percent' | 'pixels'; controls?: string;
  orientation?: 'vertical' | 'horizontal'; onReset?: () => void;
  resizePane?: RefObject<HTMLElement>; onDragStart?: () => void;
}) {
  const drag = useRef<{
    host: HTMLElement; handle: HTMLElement; pointer: number; start: number; scale: number;
    initial: number; next: number; frame: number;
    preview: (next: number) => void; restore: () => void;
  } | null>(null);
  const clamp = (n: number) => Math.max(min, Math.min(max, Math.round(n)));
  const horizontal = orientation === 'horizontal';
  const coordinate = (e: { clientX: number; clientY: number }) => horizontal ? e.clientY : e.clientX;
  const display = (n: number) => unit === 'pixels' ? `${n}px` : `${n}%`;
  const finish = (commit: boolean) => {
    const d = drag.current;
    if (!d) return;
    drag.current = null;
    cancelAnimationFrame(d.frame);
    if (d.handle.hasPointerCapture(d.pointer)) d.handle.releasePointerCapture(d.pointer);
    // Restore the React-owned inline property before its one final state update.
    d.restore();
    const next = commit ? d.next : d.initial;
    d.handle.setAttribute('aria-valuenow', String(next));
    if (unit === 'pixels') d.handle.setAttribute('aria-valuetext', `${next} pixels`);
    if (commit && next !== d.initial) flushSync(() => onChange(next));
    d.host.removeAttribute('data-workspace-resizing');
    d.host.dispatchEvent(new Event(WORKSPACE_RESIZE_END, { bubbles: true }));
  };
  useEffect(() => () => {
    const d = drag.current;
    if (!d) return;
    cancelAnimationFrame(d.frame);
    d.restore();
    d.host.removeAttribute('data-workspace-resizing');
    d.host.dispatchEvent(new Event(WORKSPACE_RESIZE_END, { bubbles: true }));
    drag.current = null;
  }, []);
  return <div className="workspace-split-handle" role="separator" tabIndex={0} aria-label={label}
    aria-controls={controls} aria-orientation={orientation} aria-valuemin={min} aria-valuemax={max} aria-valuenow={value}
    aria-valuetext={unit === 'pixels' ? `${value} pixels` : undefined}
    title="Drag to resize; double-click to reset"
    onPointerDown={e => {
      if (e.button !== 0 || !e.isPrimary || drag.current) return;
      const host = container.current;
      if (!host) return;
      const bounds = host.getBoundingClientRect();
      const extent = horizontal ? bounds.height : bounds.width;
      if (!extent) return;
      const handle = e.currentTarget;
      const pane = resizePane?.current;
      if (horizontal && !pane) return;
      const edits: [HTMLElement, string, (next: number) => string][] = horizontal && pane
        ? [[pane, 'height', display], [pane, 'max-height', display]]
        : [[host, 'grid-template-columns', n => `minmax(0, ${display(n)}) minmax(0, 1fr)`], [handle, 'left', display]];
      const prior = edits.map(([el, property]) => el.style.getPropertyValue(property));
      const preview = (next: number) => edits.forEach(([el, property, format]) => el.style.setProperty(property, format(next)));
      const restore = () => edits.forEach(([el, property], i) => {
        if (prior[i]) el.style.setProperty(property, prior[i]);
        else el.style.removeProperty(property);
      });
      handle.focus({ preventScroll: true });
      handle.setPointerCapture(e.pointerId);
      e.preventDefault();
      onDragStart?.();
      const initial = horizontal && pane ? Math.round(pane.getBoundingClientRect().height) : value;
      drag.current = { host, handle, pointer: e.pointerId,
        start: coordinate(e), scale: unit === 'pixels' ? 1 : 100 / extent,
        initial, next: initial, frame: 0, preview, restore };
      host.setAttribute('data-workspace-resizing', orientation);
    }}
    onPointerMove={e => {
      const d = drag.current;
      if (!d || d.pointer !== e.pointerId) return;
      d.next = clamp(d.initial + (coordinate(e) - d.start) * d.scale);
      if (d.frame) return;
      d.frame = requestAnimationFrame(() => {
        d.frame = 0;
        d.preview(d.next);
        d.handle.setAttribute('aria-valuenow', String(d.next));
        if (unit === 'pixels') d.handle.setAttribute('aria-valuetext', `${d.next} pixels`);
      });
    }}
    onPointerUp={e => {
      const d = drag.current;
      if (!d || d.pointer !== e.pointerId) return;
      d.next = clamp(d.initial + (coordinate(e) - d.start) * d.scale);
      finish(true);
    }}
    onPointerCancel={e => { if (drag.current?.pointer === e.pointerId) finish(false); }}
    onLostPointerCapture={e => { if (drag.current?.pointer === e.pointerId) finish(false); }}
    onDoubleClick={() => onReset ? onReset() : onChange(clamp(reset))}
    onKeyDown={e => {
      if (drag.current) { if (e.key === 'Escape') { e.preventDefault(); finish(false); } return; }
      const decrease = horizontal ? 'ArrowUp' : 'ArrowLeft';
      const increase = horizontal ? 'ArrowDown' : 'ArrowRight';
      if (e.key === decrease || e.key === increase) {
        e.preventDefault();
        // The horizontal pane can have a pending observer notification after
        // a resize. Read its actual height for consecutive keyboard steps.
        const current = horizontal && resizePane?.current ? Math.round(resizePane.current.getBoundingClientRect().height) : value;
        onChange(clamp(current + (e.key === decrease ? -step : step)));
      }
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
