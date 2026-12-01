import {
  ALL_LENS_TOKEN,
  DEFAULT_LENS,
  getDomainById,
  getGroupByPath,
  getTypeByPath,
  lensTokens,
  normalizeLensTokens,
  TAXONOMY_DOMAINS,
} from './taxonomy';
import type { TaxonomyDomainId } from '../types/data';

/**
 * Pure edit operations for the multi-select lens. A lens is a comma-separated list of
 * selection tokens (see `normalizeLens`); every function takes and returns that string, always
 * in canonical form.
 *
 * Interaction rules (shared by Explorer, Rankings and Compare):
 *  - A group chip or type checkbox is a toggle.
 *  - When the broader parent is already selected (`All` of a domain, or a whole group), tapping
 *    something inside it NARROWS to that item instead of toggling it off, exactly like picking a
 *    specific option while `All` is active in any filter bar.
 *  - Emptying a domain's selection falls back to the whole domain rather than to nothing.
 */

export interface SelectionState {
  all: boolean;
  domains: ReadonlySet<string>;
  groups: ReadonlySet<string>;
  types: ReadonlySet<string>;
}

export function getSelectionState(lens: string): SelectionState {
  const domains = new Set<string>();
  const groups = new Set<string>();
  const types = new Set<string>();
  let all = false;
  for (const tok of lensTokens(lens)) {
    if (tok === ALL_LENS_TOKEN) all = true;
    else if (getDomainById(tok)) domains.add(tok);
    else if (getGroupByPath(tok)) groups.add(tok);
    else types.add(tok);
  }
  return { all, domains, groups, types };
}

export function tokenDomain(token: string): TaxonomyDomainId | null {
  return (
    getDomainById(token)?.domain ??
    getGroupByPath(token)?.domain ??
    getTypeByPath(token)?.domain ??
    null
  );
}

/** Domains that have at least one selected part (drives the domain chips' selected dots). */
export function getSelectedDomains(lens: string): Set<TaxonomyDomainId> {
  const out = new Set<TaxonomyDomainId>();
  for (const tok of lensTokens(lens)) {
    if (tok === ALL_LENS_TOKEN) return new Set(TAXONOMY_DOMAINS.map((d) => d.domain));
    const dom = tokenDomain(tok);
    if (dom) out.add(dom);
  }
  return out;
}

/** True when `lens` is exactly the untouched default (all of Food & Drink). */
export function isDefaultLens(lens: string): boolean {
  const tokens = lensTokens(lens);
  return tokens.length === 1 && tokens[0] === DEFAULT_LENS;
}

/** Whether the whole domain (`All` chip) is selected, directly or via `all`. */
export function isDomainFullySelected(lens: string, domain: TaxonomyDomainId): boolean {
  const s = getSelectionState(lens);
  return s.all || s.domains.has(domain);
}

/** Whether a group is selected as a whole (its own token, its domain, or `all`). */
export function isGroupSelected(lens: string, groupPath: string): boolean {
  const s = getSelectionState(lens);
  const grp = getGroupByPath(groupPath);
  return s.all || s.groups.has(groupPath) || (grp !== undefined && s.domains.has(grp.domain));
}

/** True when a group chip should read as the explicit choice (not merely implied by `All`). */
export function isGroupExplicit(lens: string, groupPath: string): boolean {
  return getSelectionState(lens).groups.has(groupPath);
}

export type TypeSelectionState = 'explicit' | 'implied' | 'none';

/**
 * `explicit`: the type is itself a selected token. `implied`: it is included only because its
 * group or domain is selected. `none`: not selected.
 */
export function getTypeSelectionState(lens: string, typePath: string): TypeSelectionState {
  return getTypeSelectionStateFromSelection(getSelectionState(lens), typePath);
}

/** Reuse a parsed selection while rendering all types in a picker. */
export function getTypeSelectionStateFromSelection(s: SelectionState, typePath: string): TypeSelectionState {
  if (s.types.has(typePath)) return 'explicit';
  const typ = getTypeByPath(typePath);
  if (!typ) return 'none';
  if (s.all || s.domains.has(typ.domain) || s.groups.has(typ.groupPath)) return 'implied';
  return 'none';
}

export type GroupSelectionState = TypeSelectionState | 'partial';

export function getGroupSelectionState(s: SelectionState, groupPath: string): GroupSelectionState {
  const group = getGroupByPath(groupPath);
  if (!group) return 'none';
  if (s.groups.has(groupPath)) return 'explicit';
  if (s.all || s.domains.has(group.domain)) return 'implied';
  return group.types.some(type => s.types.has(type.path)) ? 'partial' : 'none';
}

function finalize(tokens: Iterable<string>, fallbackDomain: TaxonomyDomainId): string {
  const list = [...tokens];
  return list.length === 0 ? fallbackDomain : normalizeLensTokens(list).join(',');
}

/** Replaces the whole selection with one whole domain (the "Replace" choice). */
export function replaceWithDomain(domain: TaxonomyDomainId): string {
  return domain;
}

/** Adds a whole domain to the selection, absorbing its already-selected groups and types. */
export function addDomain(lens: string, domain: TaxonomyDomainId): string {
  const s = getSelectionState(lens);
  if (s.all) return ALL_LENS_TOKEN;
  return finalize([...lensTokens(lens), domain], domain);
}

/** A category click switches to that domain, or browses/adds it in Combine mode.
 * Preserve an existing narrower selection when switching to one of its domains. */
export function selectDomain(lens: string, domain: TaxonomyDomainId, combine: boolean): string {
  if (combine) {
    return getSelectedDomains(lens).has(domain)
      ? normalizeLensTokens(lensTokens(lens)).join(',')
      : addDomain(lens, domain);
  }
  return finalize(lensTokens(lens).filter((token) => tokenDomain(token) === domain), domain);
}

/** `All` chip: selects the whole domain, or removes it when it is the only thing selected there. */
export function toggleDomain(lens: string, domain: TaxonomyDomainId): string {
  const tokens = lensTokens(lens);
  if (tokens.includes(ALL_LENS_TOKEN)) {
    // Narrow `all` down to everything except this domain.
    return finalize(
      TAXONOMY_DOMAINS.filter((d) => d.domain !== domain).map((d) => d.domain),
      domain,
    );
  }
  if (tokens.includes(domain)) {
    return finalize(
      tokens.filter((t) => t !== domain),
      domain,
    );
  }
  return addDomain(lens, domain);
}

/** Group chip toggle (see the interaction rules at the top of this file). */
export function toggleGroup(lens: string, groupPath: string): string {
  const grp = getGroupByPath(groupPath);
  if (!grp) return normalizeLensTokens(lensTokens(lens)).join(',');
  const tokens = lensTokens(lens);

  if (tokens.includes(ALL_LENS_TOKEN)) return groupPath;
  if (tokens.includes(grp.domain)) {
    // Narrow the whole domain to just this group.
    return finalize(
      [...tokens.filter((t) => t !== grp.domain), groupPath],
      grp.domain,
    );
  }
  if (tokens.includes(groupPath)) {
    return finalize(
      tokens.filter((t) => t !== groupPath),
      grp.domain,
    );
  }
  return finalize([...tokens, groupPath], grp.domain);
}

/** Leaf-type checkbox toggle (see the interaction rules at the top of this file). */
export function toggleType(lens: string, typePath: string): string {
  const typ = getTypeByPath(typePath);
  if (!typ) return normalizeLensTokens(lensTokens(lens)).join(',');
  const tokens = lensTokens(lens);

  if (tokens.includes(typePath)) {
    return finalize(
      tokens.filter((t) => t !== typePath),
      typ.domain,
    );
  }
  if (tokens.includes(ALL_LENS_TOKEN)) return typePath;
  // Implied by a selected domain or group: narrow that parent down to this type.
  if (tokens.includes(typ.domain) || tokens.includes(typ.groupPath)) {
    return finalize(
      [...tokens.filter((t) => t !== typ.domain && t !== typ.groupPath), typePath],
      typ.domain,
    );
  }
  return finalize([...tokens, typePath], typ.domain);
}

/** Removes one selected token (a pill's ✕); never leaves the selection empty. */
export function removeToken(lens: string, token: string): string {
  const rest = lensTokens(lens).filter((t) => t !== token);
  return rest.length === 0 ? DEFAULT_LENS : normalizeLensTokens(rest).join(',');
}
