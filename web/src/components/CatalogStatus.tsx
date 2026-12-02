import { AlertCircle, Loader2, MapPinOff } from 'lucide-react';
import { Button, Panel } from './ui/Controls';

export function CatalogStatus({ error, onRetry }: { error: string | null; onRetry: () => void }) {
  return (
    <div className="catalog-status-layout">
      <Panel as="div" className="catalog-status-panel">
        {error ? (
          <>
            <div className="catalog-status-message" role="alert">
              <AlertCircle size={24} aria-hidden="true" />
              <h1>Couldn't load places</h1>
              <p>The place catalog is temporarily unavailable. Try again to continue with your current view.</p>
              <p className="catalog-status-detail">{error}</p>
            </div>
            <Button onClick={onRetry}>Retry loading places</Button>
          </>
        ) : (
          <div className="catalog-status-message" role="status">
            <Loader2 size={24} className="spin" aria-hidden="true" />
            <h1>Loading places…</h1>
            <p>Explore what you can reach on foot, rank places by walking access, or compare them side by side.</p>
          </div>
        )}
      </Panel>
    </div>
  );
}

export function MissingPlace({ onFind, onRankings }: { onFind: () => void; onRankings: () => void }) {
  return (
    <div className="catalog-status-layout">
      <Panel as="div" className="catalog-status-panel">
        <div className="catalog-status-message" role="status">
          <MapPinOff size={24} aria-hidden="true" />
          <h1>Place not in catalog</h1>
          <p>The place in this link is not part of the current published dataset. Search for another place or browse the rankings.</p>
        </div>
        <div className="catalog-status-actions">
          <Button onClick={onFind}>Find another place</Button>
          <Button variant="quiet" onClick={onRankings}>Browse rankings</Button>
        </div>
      </Panel>
    </div>
  );
}
