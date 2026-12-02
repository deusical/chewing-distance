import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  BarChart3,
  Check,
  GitCompareArrows,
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
  campusCount: number;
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
  campusCount,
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
        <span className="brand-logo" aria-hidden="true">
          <MapPin size={16} />
        </span>
        <span className="brand-name">Chewing Distance</span>
        {campusCount > 0 && (
          <span className="brand-badge">{campusCount.toLocaleString()} places</span>
        )}
      </div>

      <nav className="nav-tabs" role="tablist" aria-label="Primary views">
        <button
          type="button"
          role="tab"
          className="nav-tab"
          aria-label="Explorer"
          aria-selected={view === 'map'}
          onClick={() => onChangeView('map')}
        >
          <MapPin size={14} aria-hidden="true" />
          <span className="tab-label-full">Explorer</span>
          <span className="tab-label-short" aria-hidden="true">
            Explorer
          </span>
        </button>
        <button
          type="button"
          role="tab"
          className="nav-tab"
          aria-label="Rankings & Insights"
          aria-selected={view === 'rankings'}
          onClick={() => onChangeView('rankings')}
        >
          <BarChart3 size={14} aria-hidden="true" />
          <span className="tab-label-full">Rankings &amp; Insights</span>
          <span className="tab-label-short" aria-hidden="true">
            Rankings
          </span>
        </button>
        <button
          type="button"
          role="tab"
          className="nav-tab"
          aria-description={`${compareCount} of ${MAX_COMPARE_SITES} places selected`}
          aria-selected={view === 'compare'}
          onClick={() => onChangeView('compare')}
        >
          <GitCompareArrows size={14} aria-hidden="true" />
          <span>Compare</span>
          <span className="tab-count">
            {compareCount}/{MAX_COMPARE_SITES}
          </span>
        </button>
      </nav>

      <div className="nav-actions">
        <button
          type="button"
          className="cmd-trigger"
          onClick={onOpenCommandModal}
          disabled={!placesReady}
          aria-label="Find a place… Ctrl K"
          aria-keyshortcuts="Control+K"
          title={placesReady ? 'Find a place (Ctrl+K or /)' : 'Search is available when places have loaded'}
        >
          <Search size={14} />
          <span className="cmd-label">Find a place…</span>
          <span className="kbd-pill">Ctrl K</span>
        </button>

        <button
          type="button"
          className="share-btn"
          data-active={copied}
          data-copied={copied}
          onClick={handleShare}
          aria-label={copied ? 'Copied! Link copied to clipboard' : 'Share: Copy shareable link to current view'}
          title="Copy shareable link to current view"
        >
          {copied ? <Check size={14} /> : <Share2 size={14} />}
          <span className="share-label" aria-live="polite">
            {copied ? 'Copied!' : 'Share'}
          </span>
        </button>

        <button
          type="button"
          className="theme-btn"
          onClick={onToggleTheme}
          aria-label={`Switch to ${theme === 'dark' ? 'light' : 'dark'} theme`}
          title={`Switch to ${theme === 'dark' ? 'light' : 'dark'} theme`}
        >
          {theme === 'dark' ? <Sun size={15} /> : <Moon size={15} />}
        </button>
      </div>
    </header>
  );
};
