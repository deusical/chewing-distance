import { Button } from './ui/Controls';
import { Modal, ModalClose } from './ui/Overlays';
import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Check, Plus, Search, Sparkles, X } from 'lucide-react';
import {
  DEFAULT_COLLECTION_ID,
  getCollectionOrder,
  getCollectionProfile,
  EMPTY_COLLECTIONS,
  getDistrictOptions,
  getSiteCollectionContext,
  getSiteCollectionId,
  getSiteSearchKeywords,
} from '../utils/collections';
import { getExactLensCountForSite, getLensDataStatus } from '../utils/metrics';
import { MAX_COMPARE_SITES } from '../utils/urlState';
import {
  ALL_TAXONOMY_TYPES,
  getLensDescriptor,
  normalizeLens,
  TAXONOMY_DOMAINS,
} from '../utils/taxonomy';
import type {
  CollectionId,
  CollectionsManifest,
  NormalizedGroupMetrics,
  SiteSummary,
} from '../types/data';

export interface CommandModalProps {
  open: boolean;
  sites: SiteSummary[];
  collections?: CollectionsManifest;
  groupMetrics?: NormalizedGroupMetrics | null;
  lens?: string;
  currentSiteId: string;
  compareIds: string[];
  onClose: () => void;
  onSelectSite: (siteId: string) => void;
  onToggleCompare: (siteId: string) => void;
  onSelectLens?: (lens: string) => void;
}

interface SearchableSiteEntry {
  site: SiteSummary;
  colId: CollectionId;
  ctx: ReturnType<typeof getSiteCollectionContext>;
  hay: string;
}

interface RankedSiteEntry extends SearchableSiteEntry {
  /** Null while per-type national numbers are loading or unavailable. */
  lensCount: number | null;
}

export const CommandModal: React.FC<CommandModalProps> = ({
  open,
  sites,
  collections = EMPTY_COLLECTIONS,
  groupMetrics = null,
  lens = 'food',
  currentSiteId,
  compareIds,
  onClose,
  onSelectSite,
  onToggleCompare,
  onSelectLens,
}) => {
  const [query, setQuery] = useState('');
  const [activeIndex, setActiveIndex] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);
  const resultsRef = useRef<HTMLDivElement>(null);
  const kbNavRef = useRef(false);

  const normLens = useMemo(() => normalizeLens(lens), [lens]);
  const lensDesc = useMemo(() => getLensDescriptor(normLens), [normLens]);
  const lensReady = getLensDataStatus(normLens, groupMetrics) === 'ready';

  // Match domain, group or fine type keywords for helpful lens suggestion when no campuses match
  const matchedLens = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q || q.length < 2) return null;
    for (const dom of TAXONOMY_DOMAINS) {
      if (
        dom.label.toLowerCase().includes(q) ||
        dom.shortLabel.toLowerCase().includes(q) ||
        dom.domain.toLowerCase().includes(q)
      ) {
        return getLensDescriptor(dom.domain);
      }
      for (const grp of dom.groups) {
        if (
          grp.label.toLowerCase().includes(q) ||
          grp.shortLabel.toLowerCase().includes(q) ||
          grp.path.toLowerCase().includes(q)
        ) {
          return getLensDescriptor(grp.path);
        }
      }
    }
    for (const t of ALL_TAXONOMY_TYPES) {
      if (
        t.label.toLowerCase().includes(q) ||
        t.type.toLowerCase().includes(q)
      ) {
        return getLensDescriptor(t.path);
      }
    }
    return null;
  }, [query]);

  useEffect(() => {
    if (open) {
      setQuery('');
      setActiveIndex(0);
      kbNavRef.current = false;
    }
  }, [open]);

  const indexedSites = useMemo<SearchableSiteEntry[]>(() => {
    const districtsByCollection = new Map(
      getCollectionOrder(collections).map((id) => [id, getDistrictOptions(id, collections)]),
    );
    return sites.map((s) => {
      const colId = getSiteCollectionId(s, collections);
      const ctx = getSiteCollectionContext(s.id, s, collections);
      const keywords = getSiteSearchKeywords(s, collections);
      const sidLower = s.id.toLowerCase();
      const extraDistrictKeys = (districtsByCollection.get(colId) ?? [])
        .filter((d) => d.siteIds.has(sidLower))
        .map((d) => `${d.id} ${d.label}`)
        .join(' ');

      const hay = [
        s.name,
        s.short_name,
        s.id.replace(/_/g, ' '),
        s.city,
        s.state,
        s.group,
        s.control ?? '',
        s.conference ?? '',
        s.district ?? '',
        s.region ?? '',
        s.region_sub ?? '',
        ...(s.cohorts ?? []),
        s.usnews_rank != null ? `#${s.usnews_rank}` : '',
        keywords,
        extraDistrictKeys,
      ]
        .join(' ')
        .toLowerCase();

      return { site: s, colId, ctx, hay };
    });
  }, [sites, collections]);

  const filtered = useMemo<RankedSiteEntry[]>(() => {
    const q = query.trim().toLowerCase();
    const withCounts: RankedSiteEntry[] = indexedSites.map((entry) => ({
      ...entry,
      lensCount: lensReady
        ? getExactLensCountForSite(entry.site, normLens, 'border_10m', groupMetrics)
        : null,
    }));

    if (!q) {
      return withCounts.sort(
        (a, b) =>
          Number(a.lensCount === null) - Number(b.lensCount === null) ||
          (b.lensCount ?? 0) - (a.lensCount ?? 0) ||
          b.site.border_10m_broad - a.site.border_10m_broad,
      );
    }

    return withCounts
      .filter((entry) => entry.hay.includes(q))
      .sort((a, b) => {
        const aStarts =
          a.site.short_name.toLowerCase().startsWith(q) ||
          a.site.name.toLowerCase().startsWith(q);
        const bStarts =
          b.site.short_name.toLowerCase().startsWith(q) ||
          b.site.name.toLowerCase().startsWith(q);
        if (aStarts !== bStarts) return aStarts ? -1 : 1;
        return (
          Number(a.lensCount === null) - Number(b.lensCount === null) ||
          (b.lensCount ?? 0) - (a.lensCount ?? 0) ||
          b.site.border_10m_broad - a.site.border_10m_broad
        );
      });
  }, [indexedSites, query, normLens, groupMetrics, lensReady]);

  // Partition into COLLECTION_ORDER keeping only non-empty groups, with a flatList matching exact visual order
  const { groupedSections, flatList } = useMemo(() => {
    const order = getCollectionOrder(collections);
    const buckets = new Map<CollectionId, RankedSiteEntry[]>();
    for (const colId of order) {
      buckets.set(colId, []);
    }
    for (const item of filtered) {
      const target = buckets.get(item.colId) ?? buckets.get(DEFAULT_COLLECTION_ID)!;
      target.push(item);
    }

    const flat: RankedSiteEntry[] = [];
    const sections: {
      colId: CollectionId;
      title: string;
      rows: { item: RankedSiteEntry; flatIdx: number }[];
    }[] = [];

    for (const colId of order) {
      const groupItems = buckets.get(colId) ?? [];
      if (groupItems.length === 0) continue;
      const rows = groupItems.map((item) => {
        const flatIdx = flat.length;
        flat.push(item);
        return { item, flatIdx };
      });
      sections.push({
        colId,
        title: getCollectionProfile(colId, collections).title,
        rows,
      });
    }

    return { groupedSections: sections, flatList: flat };
  }, [filtered, collections]);

  useEffect(() => {
    setActiveIndex(0);
    if (resultsRef.current) {
      resultsRef.current.scrollTop = 0;
    }
  }, [query]);

  useEffect(() => {
    if (!open || !kbNavRef.current) return;
    kbNavRef.current = false;
    if (activeIndex === 0 && resultsRef.current) {
      resultsRef.current.scrollTop = 0;
      return;
    }
    const row = resultsRef.current?.querySelector<HTMLElement>(
      `[data-cmd-idx="${activeIndex}"]`,
    );
    row?.scrollIntoView?.({ block: 'nearest' });
  }, [activeIndex, open]);

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      kbNavRef.current = true;
      setActiveIndex((i) => Math.min(Math.max(0, flatList.length - 1), i + 1));
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      kbNavRef.current = true;
      setActiveIndex((i) => Math.max(0, i - 1));
    } else if (e.key === 'Enter' && e.target === inputRef.current && flatList[activeIndex]) {
      e.preventDefault();
      onSelectSite(flatList[activeIndex].site.id);
      onClose();
    }
  };

  return (
    <Modal open={open} onClose={onClose} label="Find a place" initialFocus={inputRef}
      className="cmd-dialog" onKeyDown={handleKeyDown}>
        <div className="cmd-input-row">
          <Search size={17} style={{ color: 'var(--muted)', flexShrink: 0 }} />
          <input
            ref={inputRef}
            type="text"
            className="cmd-input"
            placeholder={
              typeof window !== 'undefined' && window.innerWidth < 560
                ? `Search ${sites.length.toLocaleString()} places…`
                : `Search ${sites.length.toLocaleString()} places by name, city, collection, or #rank…`
            }
            aria-label="Search places"
            autoComplete="off"
            autoCorrect="off"
            spellCheck={false}
            enterKeyHint="go"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
          <ModalClose render={<Button aria-label="Esc: Close search modal" />}>
            <X size={13} /><span>Esc</span>
          </ModalClose>
        </div>

        <div role="status" aria-live="polite" style={{ padding: '4px 12px', color: 'var(--muted)', fontSize: 12 }}>
          {compareIds.length}/{MAX_COMPARE_SITES} places selected for Compare.
          {compareIds.length >= MAX_COMPARE_SITES && ' Remove a place before adding another.'}
        </div>
        <div ref={resultsRef} className="cmd-results">
          {groupedSections.map((section) => {
            const colProfile = getCollectionProfile(section.colId, collections);
            return (
              <div key={section.colId} className="cmd-group-section">
                <div
                  className="cmd-group-header"
                  style={{
                    position: 'sticky',
                    top: 0,
                    zIndex: 2,
                    padding: '6px 12px',
                    fontSize: 11,
                    fontWeight: 700,
                    letterSpacing: '0.04em',
                    textTransform: 'uppercase',
                    color: 'var(--muted)',
                    background: 'var(--surface-1)',
                    borderBottom: '1px solid var(--border)',
                  }}
                >
                  {section.title} ({section.rows.length})
                </div>

                {section.rows.map(({ item, flatIdx }) => {
                  const { site: s, ctx, lensCount } = item;
                  const inCompare = compareIds.includes(s.id);
                  const isCurrent = s.id === currentSiteId;

                  return (
                    <div
                      key={s.id}
                      className="cmd-row"
                      data-cmd-idx={flatIdx}
                      data-active={flatIdx === activeIndex}
                      onMouseEnter={() => setActiveIndex(flatIdx)}
                      onClick={() => {
                        onSelectSite(s.id);
                        onClose();
                      }}
                    >
                      <div style={{ minWidth: 0, flex: 1 }}>
                        <div
                          style={{
                            display: 'flex',
                            alignItems: 'center',
                            gap: 6,
                            flexWrap: 'wrap',
                          }}
                        >
                          <span
                            style={{
                              fontWeight: 600,
                              fontSize: 13.5,
                              color: 'var(--text)',
                            }}
                          >
                            {s.name}
                          </span>
                          {colProfile.rank && s.usnews_rank != null && (
                            <span className="rank-pill">
                              {`${colProfile.rank.pill}${s.usnews_rank}`}
                            </span>
                          )}
                          {ctx.tags.map((tag) => (
                            <span key={tag} className="own-tag">
                              {tag}
                            </span>
                          ))}
                          {isCurrent && (
                            <span
                              className="own-tag"
                              style={{
                                borderColor: 'var(--accent)',
                                color: 'var(--accent)',
                              }}
                            >
                              Current
                            </span>
                          )}
                        </div>
                        <div
                          style={{
                            fontSize: 11.5,
                            color: 'var(--muted)',
                            marginTop: 2,
                          }}
                        >
                          {s.city}, {s.state} · {s.control ?? s.group} ·{' '}
                          <strong
                            className="tabular"
                            style={{ color: 'var(--text-secondary)' }}
                          >
                            {lensCount !== null ? lensCount.toLocaleString() : '—'}
                          </strong>{' '}
                          border 10m {lensDesc.shortLabel.toLowerCase()}
                          {lensDesc.domain === 'food'
                            ? ` (${s.indie_pct_10m.toFixed(0)}% indie)`
                            : ''}
                        </div>
                      </div>

                      <Button
                        type="button"

                        data-active={inCompare}
                        aria-disabled={!inCompare && compareIds.length >= MAX_COMPARE_SITES}
                        onClick={(e) => {
                          e.stopPropagation();
                          if (inCompare || compareIds.length < MAX_COMPARE_SITES) onToggleCompare(s.id);
                        }}
                        aria-label={inCompare
                          ? `Remove ${s.name} from Compare`
                          : compareIds.length >= MAX_COMPARE_SITES
                            ? `Cannot add ${s.name}: Compare is full. Remove a place first.`
                            : `Add ${s.name} to Compare`}
                        title={
                          inCompare
                            ? 'Remove from Compare'
                            : compareIds.length >= MAX_COMPARE_SITES
                              ? 'Compare is full. Remove a place first.'
                              : 'Add to Compare (up to 4)'
                        }
                      >
                        {inCompare ? <Check size={12} /> : <Plus size={12} />}
                        <span>{inCompare ? 'Compared' : compareIds.length >= MAX_COMPARE_SITES ? 'Full' : 'Compare'}</span>
                      </Button>
                    </div>
                  );
                })}
              </div>
            );
          })}

          {flatList.length === 0 && (
            <div className="cmd-empty-container">
              <div className="cmd-empty-title">
                No places matched &ldquo;{query}&rdquo;
              </div>
              <div className="cmd-empty-hint">
                Try a name (e.g. Berkeley, Apple Park), city, state, collection, conference, or district.
              </div>
              {matchedLens && (
                <div className="cmd-empty-lens-box">
                  <div className="cmd-empty-lens-text">
                    <Sparkles
                      size={14}
                      style={{ color: 'var(--accent)', flexShrink: 0 }}
                    />
                    <span>
                      Looking for <strong>{matchedLens.label}</strong> walkability?
                    </span>
                  </div>
                  <div className="cmd-empty-lens-sub">
                    Filter by {matchedLens.nounPlural} directly in the lens bar on any place map or rankings.
                  </div>
                  {onSelectLens && (
                    <Button
                      type="button"
                      className="cmd-empty-lens-btn"
                      onClick={() => {
                        onSelectLens(matchedLens.path);
                        onClose();
                      }}
                    >
                      <Sparkles size={12} />
                      <span>Switch to {matchedLens.shortLabel} lens</span>
                    </Button>
                  )}
                </div>
              )}
            </div>
          )}
        </div>
    </Modal>
  );
};
