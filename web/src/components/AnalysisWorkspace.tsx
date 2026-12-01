import type { ReactNode } from 'react';

type Props = { children: ReactNode; fitViewport: boolean } & (
  | { view: 'rankings'; layout: 'split' | 'table' | 'visual'; mode?: never }
  | { view: 'compare'; mode: 'maps' | 'curves'; layout?: never }
);

/** The shared scroll canvas for analytical views; panels own only their inner layout. */
export function AnalysisWorkspace({ view, layout, mode, fitViewport, children }: Props) {
  return (
    <div className={`analysis-workspace-page ${view}-page`} data-layout={layout} data-mode={mode} data-fit-viewport={fitViewport}>
      <div className="analysis-workspace-scroll">
        <div className="analysis-workspace-content">{children}</div>
      </div>
    </div>
  );
}
