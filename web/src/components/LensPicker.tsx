import React, {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import { AnchoredPopover, Modal } from './ui/Overlays';
import { Check, ChevronDown, Minus, Plus, Search, X } from 'lucide-react';
import {
  getDomainById,
  getLensTokenLabel,
  getLensDescriptor,
  lensTokens,
  TAXONOMY_DOMAINS,
} from '../utils/taxonomy';
import {
  getSelectedDomains,
  getSelectionState,
  getTypeSelectionStateFromSelection,
  getGroupSelectionState,
  removeToken,
  selectDomain,
  toggleDomain,
  toggleGroup,
  toggleType,
  tokenDomain,
} from '../utils/lensSelection';
import { DEFAULT_LENS } from '../utils/taxonomy';
import type { LensDataStatus } from '../utils/metrics';
import type { TaxonomyDomainId } from '../types/data';

export interface LensPickerProps {
  /** Canonical comma-separated selection (see `normalizeLens`). */
  lens: string;
  onChangeLens: (nextLens: string) => void;
  /** Reachable places per covered leaf type (Explorer only); absent codes are unavailable. */
  liveCodeCounts?: ReadonlyMap<number, number> | null;
  /** National per-type data state (Rankings only); explains why type selections may be blank. */
  typeDataStatus?: LensDataStatus;
  variant?: 'sidebar' | 'bar';
}

const MAX_PILLS_COLLAPSED = 5;
const SHEET_MEDIA = '(max-width: 560px), (orientation: landscape) and (max-height: 520px)';

function sumCodes(
  codes: ReadonlySet<number>,
  counts?: ReadonlyMap<number, number> | null,
): number | null {
  if (!counts) return null;
  let sum = 0;
  for (const c of codes) {
    const count = counts.get(c);
    if (count === undefined) return null;
    sum += count;
  }
  return sum;
}

/**
 * One lens control for Explorer, Rankings and Compare.
 *
 *  Row 1: the seven domains in a fixed order (they never move or disappear), with
 *  one compact Type disclosure attached to the browsed domain.
 *  Popover: `All`, groups, and leaf types for the browsed domain.
 *  Below: the selection as removable pills with `Clear`.
 *
 * Domain chips switch directly. Combine mode adds new domains and lets users browse
 * already selected domains; selection pills remove individual parts.
 */
export const LensPicker: React.FC<LensPickerProps> = ({
  lens,
  onChangeLens,
  liveCodeCounts = null,
  typeDataStatus,
  variant = 'bar',
}) => {
  const tokens = useMemo(() => lensTokens(lens), [lens]);
  const selection = useMemo(() => getSelectionState(lens), [lens]);
  const selectedDomains = useMemo(() => getSelectedDomains(lens), [lens]);

  const [browseRaw, setBrowseRaw] = useState<TaxonomyDomainId>(
    () => tokenDomain(tokens[0]) ?? 'food',
  );
  const [combineRequested, setCombineRequested] = useState(false);
  const combining = combineRequested || selectedDomains.size > 1;
  const [showAllPills, setShowAllPills] = useState(false);
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [asSheet, setAsSheet] = useState(() => typeof window !== 'undefined' && window.matchMedia(SHEET_MEDIA).matches);
  const [keyboardOpen, setKeyboardOpen] = useState(false);

  const closeButtonRef = useRef<HTMLButtonElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const searchInputRef = useRef<HTMLInputElement>(null);
  const domainRowRef = useRef<HTMLDivElement>(null);
  const restoreAfterTriggerChange = useRef(false);

  // The browsed domain always follows the selection when it leaves that domain (e.g. a
  // shared link or the command palette changed the lens).
  const browse: TaxonomyDomainId = selectedDomains.has(browseRaw)
    ? browseRaw
    : (tokenDomain(tokens[0]) ?? 'food');
  const browseDef = getDomainById(browse) ?? TAXONOMY_DOMAINS[0];
  const multiGroup = browseDef.groups.length > 1;
  const allSelected = selection.all || selection.domains.has(browse);

  // Keep the browsed chip in view in the horizontally scrolling phone row.
  useEffect(() => {
    const el = domainRowRef.current?.querySelector<HTMLElement>(
      `[data-domain="${browse}"]`,
    );
    const row = domainRowRef.current;
    if (!row || !el) return;
    // Reveal the active category horizontally without scrolling the entire
    // rankings workspace or the Explorer's sidebar.
    const bounds = row.getBoundingClientRect();
    const chip = (el.closest('.lens-domain-item') ?? el).getBoundingClientRect();
    if (chip.left < bounds.left) row.scrollLeft += chip.left - bounds.left;
    else if (chip.right > bounds.right - 16) row.scrollLeft += chip.right - bounds.right + 16;
  }, [browse]);

  const closePopover = useCallback(() => {
    setOpen(false);
    setQuery('');
  }, []);

  useEffect(() => {
    const media = window.matchMedia(SHEET_MEDIA);
    const update = (event: MediaQueryListEvent) => {
      restoreAfterTriggerChange.current = open || document.activeElement === triggerRef.current;
      closePopover();
      setAsSheet(event.matches);
    };
    media.addEventListener('change', update);
    return () => media.removeEventListener('change', update);
  }, [closePopover, open]);

  // Changing overlay mode or removing the browsed category can replace the
  // opener. Restore focus after the new trigger mounts and the overlay closes.
  useEffect(() => {
    if (!restoreAfterTriggerChange.current) return;
    restoreAfterTriggerChange.current = false;
    const frame = requestAnimationFrame(() => triggerRef.current?.focus({ preventScroll: true }));
    return () => cancelAnimationFrame(frame);
  }, [asSheet, browse]);

  // A changed domain closes the type list.
  useEffect(() => {
    closePopover();
  }, [browse, closePopover]);

  const changeFromPicker = (next: string) => {
    const nextDomains = getSelectedDomains(next);
    const nextBrowse = nextDomains.has(browseRaw) ? browseRaw : (tokenDomain(lensTokens(next)[0]) ?? 'food');
    if (nextBrowse !== browse) {
      restoreAfterTriggerChange.current = true;
      closePopover();
    }
    onChangeLens(next);
  };

  const handleDomainClick = (domain: TaxonomyDomainId) => {
    setBrowseRaw(domain);
    const next = selectDomain(lens, domain, combining);
    if (next !== lens) onChangeLens(next);
  };

  const toggleCombine = () => {
    if (!combining) {
      setCombineRequested(true);
      return;
    }
    setCombineRequested(false);
    const next = selectDomain(lens, browse, false);
    if (next !== lens) onChangeLens(next);
  };

  const domainCount = sumCodes(browseDef.codes, liveCodeCounts);

  const typeRows = useMemo(() => {
    if (!open) return [];
    const q = query.trim().toLowerCase();
    return browseDef.groups
      .map((grp) => {
        const types = grp.types
          .filter((t) => {
            if (!q) return true;
            return `${t.label} ${t.shortLabel} ${t.type.replace(/_/g, ' ')} ${grp.label}`
              .toLowerCase()
              .includes(q);
          })
          .map((t) => ({
            def: t,
            count: liveCodeCounts?.get(t.code) ?? null,
          }))
          .sort((a, b) =>
            a.count !== null && b.count !== null && a.count !== b.count
              ? b.count - a.count
              : a.def.code - b.def.code,
          );
        return { grp, types };
      })
      .filter((row) => row.types.length > 0);
  }, [open, browseDef, query, liveCodeCounts]);

  const selectedTypeCount = tokens.filter(
    (t) => tokenDomain(t) === browse && t.split('.').length === 3,
  ).length;
  const selectedGroupLabels = browseDef.groups
    .filter((grp) => selection.groups.has(grp.path))
    .map((grp) => grp.shortLabel);
  const subtypeParts = [
    ...selectedGroupLabels,
    ...(selectedTypeCount > 0
      ? [`${selectedTypeCount} type${selectedTypeCount === 1 ? '' : 's'}`]
      : []),
  ];
  const subtypeSummary = allSelected
    ? 'All'
    : subtypeParts.length === 0
      ? 'Custom'
      : subtypeParts.length <= 2
        ? subtypeParts.join(' + ')
        : `${subtypeParts[0]} +${subtypeParts.length - 1}`;

  const allDomains = tokens.length === 1 && selectedDomains.size === TAXONOMY_DOMAINS.length;
  const displayTokens = allDomains ? TAXONOMY_DOMAINS.map((d) => d.domain) : tokens;
  const showPills = combining ||
    displayTokens.length > 1 || (displayTokens.length === 1 && displayTokens[0].includes('.'));
  const pillTokens =
    showAllPills || displayTokens.length <= MAX_PILLS_COLLAPSED + 1
      ? displayTokens
      : displayTokens.slice(0, MAX_PILLS_COLLAPSED);
  const hiddenPills = displayTokens.length - pillTokens.length;

  const typesNote =
    typeDataStatus === 'unavailable'
      ? 'Type-level rankings unavailable.'
      : null;

  const panelContent = open ? (
    <>
    <div className="lens-pop-head">
      <span className="lens-pop-title">{browseDef.shortLabel} types</span>
      <button
        type="button"
        className="lens-icon-btn"
        ref={closeButtonRef}
        aria-label="Close"
        onClick={closePopover}
      >
        <X size={14} />
      </button>
      <div className="lens-pop-search-row">
        <Search size={13} className="lens-pop-search-icon" aria-hidden="true" />
        <input
          ref={searchInputRef}
          type="search"
          aria-label={`Search ${browseDef.shortLabel} types`}
          className="search-box lens-pop-search-input"
          placeholder={`Search ${browseDef.shortLabel.toLowerCase()} types…`}
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
      </div>
    </div>
    <div className="lens-pop-content">
    <div
      className="lens-pop-quick"
      role="group"
      aria-label={`${browseDef.shortLabel} quick type filters`}
    >
      <button
        type="button"
        role="checkbox"
        aria-checked={allSelected ? true : selectedDomains.has(browse) ? 'mixed' : false}
        data-state={selection.all ? 'implied' : allSelected ? 'explicit' : selectedDomains.has(browse) ? 'partial' : 'none'}
        aria-description={selection.all ? 'Included by the all-categories selection. Activate to remove this category.' : undefined}
        className="lens-pop-quick-item"
        data-active={allSelected || undefined}
        onClick={() => changeFromPicker(toggleDomain(lens, browse))}
      >
        <span className="lens-check" aria-hidden="true">
          {allSelected ? <Check size={11} strokeWidth={3} /> : selectedDomains.has(browse) ? <Minus size={11} strokeWidth={3} /> : null}
        </span>
        <span>All {browseDef.shortLabel}</span>
        {domainCount !== null && (
          <span className="lens-count tabular">{domainCount}</span>
        )}
      </button>
      {multiGroup && browseDef.groups.map((grp) => {
        const state = getGroupSelectionState(selection, grp.path);
        const explicit = state === 'explicit';
        const count = sumCodes(grp.codes, liveCodeCounts);
        return (
          <button
            key={grp.path}
            type="button"
            role="checkbox"
            aria-checked={state === 'partial' ? 'mixed' : state !== 'none'}
            data-state={state}
            aria-description={state === 'implied' ? 'Included by a broader selection. Activate to narrow to this group.' : state === 'partial' ? 'Some types in this group are selected. Activate to select the entire group.' : undefined}
            className="lens-pop-quick-item"
            data-active={explicit || undefined}
            onClick={() => changeFromPicker(toggleGroup(lens, grp.path))}
          >
            <span className="lens-check" aria-hidden="true">
              {state === 'partial' ? <Minus size={11} strokeWidth={3} /> : state !== 'none' && <Check size={11} strokeWidth={3} />}
            </span>
            <span>{grp.shortLabel}</span>
            {count !== null && (
              <span className="lens-count tabular">{count}</span>
            )}
          </button>
        );
      })}
    </div>
    {typesNote && <div className="lens-pop-note">{typesNote}</div>}
    <div className="lens-pop-body">
      {typeRows.map(({ grp, types }) => (
        <div key={grp.path} className="lens-pop-section">
          <div className="lens-pop-heading">{grp.label}</div>
          {types.map(({ def, count }) => {
            const state = getTypeSelectionStateFromSelection(selection, def.path);
            return (
              <button
                key={def.code}
                type="button"
                role="checkbox"
                aria-checked={state !== 'none'}
                aria-description={state === 'implied' ? 'Included by a broader selection. Activate to narrow to this type.' : undefined}
                className="lens-type-row"
                data-state={state}
                data-empty={count === 0 || undefined}
                onClick={() => changeFromPicker(toggleType(lens, def.path))}
              >
                <span className="lens-check" aria-hidden="true">
                  {state !== 'none' && <Check size={11} strokeWidth={3} />}
                </span>
                <span className="lens-type-label">{def.label}</span>
                {count !== null && (
                  <span className="lens-count tabular">{count}</span>
                )}
              </button>
            );
          })}
        </div>
      ))}
      {typeRows.length === 0 && (
        <div className="lens-pop-empty" role="status">
          No {browseDef.shortLabel.toLowerCase()} types match &ldquo;
          {query}&rdquo;.
        </div>
      )}
    </div>
    </div>
    <div className="lens-pop-foot">
      <span className="lens-pop-foot-text">
        {allSelected
          ? `All ${browseDef.shortLabel} selected. Choose a group or type to narrow.`
          : selectedTypeCount > 0
            ? `${selectedTypeCount} type${selectedTypeCount === 1 ? '' : 's'} selected`
            : 'Tick types to add them to your selection'}
      </span>
      <button
        type="button"
        className="chip-btn lens-prompt-btn"
        data-primary="true"
        onClick={closePopover}
      >
        Done
      </button>
    </div>
    </>
  ) : null;

  const typeTrigger = (
    <button
      ref={triggerRef}
      type="button"
      className="lens-type-trigger"
      aria-label={`Choose ${browseDef.shortLabel} types: ${subtypeSummary === 'All' ? 'All types' : subtypeSummary}`}
      title={`Choose ${browseDef.shortLabel} types: ${subtypeSummary}`}
      aria-expanded={open}
      aria-haspopup="dialog"
      onClick={asSheet ? (event) => {
        setKeyboardOpen(event.detail === 0);
        setOpen(true);
      } : undefined}
    >
      <strong>{subtypeSummary === 'All' ? 'All types' : subtypeSummary}</strong>
      <ChevronDown size={12} aria-hidden="true" />
    </button>
  );

  return (
    <div className="lens-picker" data-variant={variant}>
      <div className="lens-domain-controls">
      <div
        ref={domainRowRef}
        className="lens-row lens-domains"
        role="group"
        aria-label="Category"
      >
        {TAXONOMY_DOMAINS.map((dom) => {
          const selected = selectedDomains.has(dom.domain);
          const browsing = browse === dom.domain;
          return (
            <div key={dom.domain} className="lens-domain-item" data-browse={browsing || undefined}>
              <button
                type="button"
                className="chip-btn lens-domain-chip"
                data-domain={dom.domain}
                data-selected={selected || undefined}
                data-browse={browsing || undefined}
                aria-pressed={selected}
                onClick={() => handleDomainClick(dom.domain)}
              >
                {selected && !browsing && (
                  <span className="lens-dot" aria-hidden="true" />
                )}
                <span>{dom.shortLabel}</span>
              </button>
              {browsing && (asSheet ? typeTrigger : (
                <AnchoredPopover open={open} onOpenChange={next => next ? setOpen(true) : closePopover()}
                  label={`${browseDef.shortLabel} types`} initialFocus={searchInputRef}
                  className="lens-types-popover" trigger={typeTrigger}>
                  {panelContent}
                </AnchoredPopover>
              ))}
            </div>
          );
        })}
      </div>
      <button
        type="button"
        className="chip-btn lens-combine-btn"
        aria-label="Combine categories"
        aria-pressed={combining}
        title={combining ? `Switch to only ${browseDef.shortLabel}` : 'Combine multiple categories'}
        onClick={toggleCombine}
      >
        {combining ? <Check size={12} aria-hidden="true" /> : <Plus size={12} aria-hidden="true" />}
        <span>Combine</span>
      </button>
      </div>

      {showPills && (variant !== 'sidebar' || combining) && (
        <div className="lens-selection" aria-label="Selected categories">
          <span className="lens-selection-label">Showing</span>
          <span className="lens-pills">
            {pillTokens.map((tok) => {
              const label = getLensTokenLabel(tok);
              return (
                <span key={tok} className="lens-pill">
                  <span className="lens-pill-label" title={label}>{label}</span>
                  <button
                    type="button"
                    className="lens-pill-x"
                    aria-label={`Remove ${label}`}
                    onClick={() => onChangeLens(allDomains ? toggleDomain(lens, tok as TaxonomyDomainId) : removeToken(lens, tok))}
                  >
                    <X size={11} />
                  </button>
                </span>
              );
            })}
            {hiddenPills > 0 && (
              <button
                type="button"
                className="lens-pill-more"
                onClick={() => setShowAllPills(true)}
              >
                +{hiddenPills} more
              </button>
            )}
            {showAllPills && displayTokens.length > MAX_PILLS_COLLAPSED + 1 && (
              <button
                type="button"
                className="lens-pill-more"
                onClick={() => setShowAllPills(false)}
              >
                Show less
              </button>
            )}
          </span>
          <button
            type="button"
            className="lens-clear-btn"
            title={`Reset to ${getLensDescriptor(DEFAULT_LENS).shortLabel}`}
            onClick={() => {
              setCombineRequested(false);
              onChangeLens(DEFAULT_LENS);
            }}
          >
            Reset
          </button>
        </div>
      )}

      {asSheet && <Modal open={open} onClose={closePopover} label={`${browseDef.shortLabel} types`}
        initialFocus={keyboardOpen ? searchInputRef : closeButtonRef} finalFocus={triggerRef}
        className="lens-types-popover lens-types-sheet">
        {panelContent}
      </Modal>}
    </div>
  );
};
