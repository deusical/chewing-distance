import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  Check,
  MapPin,
  Moon,
  Search,
  Share2,
  Sun,
} from 'lucide-react';
import type { AppView, ThemeMode } from '../types/data';
import { MAX_COMPARE_SITES } from '../utils/urlState';

interface TopNavProps {
  view: AppView;
  onChangeView: (view: AppView) => void;
  placesReady: boolean;
  compareCount: number;
  theme: ThemeMode;
  onToggleTheme: () => void;
  onOpenCommandModal: () => void;
}

function copyTextFallback(text: string): boolean {
  if (typeof document === 'undefined') return false;
  const ta = document.createElement('textarea');
  ta.value = text;
  ta.setAttribute('readonly', '');
  ta.style.position = 'fixed';
  ta.style.top = '-9999px';
  ta.style.opacity = '0';
  document.body.appendChild(ta);
  ta.select();
  let ok = false;
  try {
    ok = document.execCommand('copy');
  } catch {
    ok = false;
  }
  document.body.removeChild(ta);
  return ok;
}

export const TopNav: React.FC<TopNavProps> = ({
  view,
  onChangeView,
  placesReady,
  compareCount,
  theme,
  onToggleTheme,
  onOpenCommandModal,
}) => {
  const [copied, setCopied] = useState(false);
  const copyTimerRef = useRef<number | null>(null);

  useEffect(() => {
    return () => {
      if (copyTimerRef.current !== null) {
        window.clearTimeout(copyTimerRef.current);
      }
    };
  }, []);

  const handleShare = useCallback(async () => {
    const href = typeof window !== 'undefined' ? window.location.href : '';
    if (!href) return;

    let success = false;
    if (typeof navigator !== 'undefined' && navigator.clipboard?.writeText) {
      try {
        await navigator.clipboard.writeText(href);
        success = true;
      } catch {
        success = copyTextFallback(href);
      }
    } else {
      success = copyTextFallback(href);
    }

    if (success) {
      setCopied(true);
      if (copyTimerRef.current !== null) {
        window.clearTimeout(copyTimerRef.current);
      }
      copyTimerRef.current = window.setTimeout(() => {
        setCopied(false);
        copyTimerRef.current = null;
      }, 1800);
    }
  }, []);

  return (
    <header className="top-nav">
      <div className="brand-cluster">
        <MapPin className="brand-logo" size={17} aria-hidden="true" />
        <span className="brand-name">Chewing Distance</span>
      </div>

      <nav className="nav-tabs" role="tablist" aria-label="Primary views">
        <button type="button" role="tab" className="nav-tab"
          aria-selected={view === 'map'} onClick={() => onChangeView('map')}>
          Explorer
        </button>
        <button type="button" role="tab" className="nav-tab"
          aria-selected={view === 'rankings'} onClick={() => onChangeView('rankings')}>
          Rankings
        </button>
        <button type="button" role="tab" className="nav-tab"
          aria-description={`${compareCount} of ${MAX_COMPARE_SITES} places selected`}
          aria-selected={view === 'compare'} onClick={() => onChangeView('compare')}>
          Compare
          {compareCount > 0 && <span className="tab-count">{compareCount}</span>}
        </button>
      </nav>

      <div className="nav-actions">
        <button
          type="button"
          className="cmd-trigger"
          onClick={onOpenCommandModal}
          disabled={!placesReady}
          aria-label="Find a place"
          aria-keyshortcuts="Control+K"
          title={placesReady ? 'Find a place (Ctrl+K or /)' : 'Search is available when places have loaded'}
        >
          <Search size={15} aria-hidden="true" />
          <span className="cmd-label">Find a place</span>
        </button>

        <button
          type="button"
          className="nav-icon-btn"
          data-copied={copied}
          onClick={handleShare}
          aria-label={copied ? 'Copied! Link copied to clipboard' : 'Share: Copy shareable link to current view'}
          title={copied ? 'Link copied' : 'Copy a link to this view'}
        >
          {copied ? <Check size={16} /> : <Share2 size={16} />}
          <span className="visually-hidden" aria-live="polite">{copied ? 'Copied!' : ''}</span>
        </button>

        <button
          type="button"
          className="nav-icon-btn"
          onClick={onToggleTheme}
          aria-label={`Switch to ${theme === 'dark' ? 'light' : 'dark'} theme`}
          title={`Switch to ${theme === 'dark' ? 'light' : 'dark'} theme`}
        >
          {theme === 'dark' ? <Sun size={16} /> : <Moon size={16} />}
        </button>
      </div>
    </header>
  );
};
