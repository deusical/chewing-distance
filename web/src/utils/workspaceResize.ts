/** Resize observers for expensive content. During a splitter gesture the CSS
 * preview owns geometry; recalculate only after the committed layout settles. */
export const WORKSPACE_RESIZE_END = 'workspace-resize-end';

export function observeSettledWorkspaceSize(elements: HTMLElement[], sync: () => void): () => void {
  let frame = 0;
  const schedule = () => {
    if (elements.some(el => el.closest('[data-workspace-resizing]'))) return;
    if (frame) return;
    frame = requestAnimationFrame(() => {
      frame = 0;
      if (!elements.some(el => el.closest('[data-workspace-resizing]'))) sync();
    });
  };
  const ended = (event: Event) => {
    const target = event.target;
    if (target instanceof HTMLElement && elements.some(el => target.contains(el))) schedule();
  };
  const observer = new ResizeObserver(schedule);
  elements.forEach(el => observer.observe(el));
  document.addEventListener(WORKSPACE_RESIZE_END, ended);
  return () => {
    cancelAnimationFrame(frame);
    observer.disconnect();
    document.removeEventListener(WORKSPACE_RESIZE_END, ended);
  };
}
