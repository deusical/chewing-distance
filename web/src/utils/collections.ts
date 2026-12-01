import type {
  CollectionDef,
  CollectionId,
  CollectionsManifest,
  CollectionSliceDef,
  SiteSummary,
} from '../types/data';

/** Placeholder before the published manifest loads. Collections are data, never bundled. */
export const EMPTY_COLLECTIONS: CollectionsManifest = { schema_version: '0', collections: [] };

export const DEFAULT_COLLECTION_ID: CollectionId = 'universities';

export interface SlicePillOption {
  id: string;
  label: string;
  manifestSliceId?: string;
}

/** Everything the UI needs to present a collection, resolved from its `display` settings. */
export interface CollectionProfile {
  id: CollectionId;
  title: string;
  shortTitle: string;
  leaderboardPrefix: string;
  defaultLeaderboardTitle: string | null;
  studioTitle: string;
  siteNoun: string;
  siteNounPlural: string;
  rank: { column: string; pill: string; axis: string; source: string } | null;
  enrollment: { noun: string; axis: string; per1kLabel: string } | null;
  /** Per-1k rates exist (the collection's denominator is enrollment). */
  per1k: boolean;
  lunchBell: boolean;
  map: 'us' | 'fit' | { center: [number, number]; zoom: number; label: string };
  stateFilter: boolean;
  showControl: boolean;
  controlLabels: Record<string, string>;
  defaultControl: string | null;
  tagSliceKinds: string[] | null;
  pills: SlicePillOption[];
  moreSlicesLabel: string;
  note: string | null;
}

const GENERIC_TAG_SLICE_KINDS = ['conference', 'cohort', 'region', 'region_sub', 'district'];

function capitalize(s: string): string {
  return s ? s[0].toUpperCase() + s.slice(1) : s;
}

/**
 * Resolve a collection's presentation from the published `collections.json`, falling back to
 * generic defaults, so a new collection needs no code.
 */
export function getCollectionProfile(
  collectionId: CollectionId,
  manifest: CollectionsManifest = EMPTY_COLLECTIONS,
): CollectionProfile {
  const def = getCollectionDef(collectionId, manifest);
  const d = def?.display ?? {};
  const name = def?.name ?? collectionId.replace(/_/g, ' ');
  const title = d.title ?? name;
  const [noun, nounPlural] = d.site_noun ?? ['site', 'sites'];
  const pills: SlicePillOption[] = d.pills
    ? d.pills.map((p) => ({ id: p.id, label: p.label, manifestSliceId: p.slice }))
    : [
        { id: 'all', label: 'All' },
        ...(def?.slices ?? [])
          .filter((sl) => sl.kind !== 'district')
          .map((sl) => ({ id: normalizeSliceId(sl.id), label: sl.label, manifestSliceId: sl.id })),
      ];
  const map: CollectionProfile['map'] = d.map
    ? d.map === 'us'
      ? 'us'
      : { center: d.map.center, zoom: d.map.zoom, label: d.map.label ?? title }
    : 'fit';
  return {
    id: collectionId,
    title,
    shortTitle: def?.short_name ?? title,
    leaderboardPrefix: d.leaderboard_prefix ?? title,
    defaultLeaderboardTitle: d.default_leaderboard_title ?? null,
    studioTitle: d.studio_title ?? `${title} Walkability Studio`,
    siteNoun: noun,
    siteNounPlural: nounPlural,
    rank: d.rank ?? null,
    enrollment: d.enrollment
      ? { noun: d.enrollment.noun, axis: d.enrollment.axis, per1kLabel: d.enrollment.per_1k_label }
      : null,
    per1k: def?.denominator === 'per_1k_ug' && Boolean(d.enrollment),
    lunchBell: def?.default_break_mins != null,
    map,
    stateFilter: d.state_filter ?? map === 'us',
    showControl: d.show_control ?? true,
    controlLabels: d.control_labels ?? {},
    defaultControl: d.default_control ?? null,
    tagSliceKinds: d.tag_slice_kinds ?? (def?.conference_tags_file ? null : GENERIC_TAG_SLICE_KINDS),
    pills,
    moreSlicesLabel: d.more_slices_label ?? 'More',
    note: d.note ?? null,
  };
}

/** Collection ids in display order. */
export function getCollectionOrder(
  manifest: CollectionsManifest = EMPTY_COLLECTIONS,
): CollectionId[] {
  return manifest.collections.map((c) => c.id);
}

export function isKnownCollection(
  collectionId: string,
  manifest: CollectionsManifest = EMPTY_COLLECTIONS,
): boolean {
  return getCollectionOrder(manifest).includes(collectionId);
}

export interface CollectionOption {
  id: CollectionId;
  title: string;
  count: number;
  keywords: string;
}

export function filterCollectionOptions(options: readonly CollectionOption[], query: string): readonly CollectionOption[] {
  const terms = query.toLowerCase().trim().split(/\s+/).filter(Boolean);
  if (!terms.length) return options;
  return options.filter((option) => {
    const hay = `${option.title} ${option.keywords} ${option.id.replace(/_/g, ' ')}`.toLowerCase();
    return terms.every((term) => hay.includes(term));
  });
}

/** `campus` / `Campuses` style noun for UI copy. */
export function siteNounLabel(profile: CollectionProfile, plural = false, title = false): string {
  const n = plural ? profile.siteNounPlural : profile.siteNoun;
  return title ? capitalize(n) : n;
}

const LEGACY_SLUG_FORWARD: Record<string, string> = {
  valparaiso: 'drake',
  catholic_seton: 'belmont',
  pacific_lu: 'butler',
  utk_chatt: 'wvu',
};

const LEGACY_SLUG_REVERSE: Record<string, string> = Object.fromEntries(
  Object.entries(LEGACY_SLUG_FORWARD).map(([k, v]) => [v, k]),
);

function expandSiteIdSet(ids: readonly string[]): Set<string> {
  const out = new Set<string>();
  for (const raw of ids) {
    const id = raw.trim().toLowerCase();
    out.add(id);
    if (LEGACY_SLUG_FORWARD[id]) out.add(LEGACY_SLUG_FORWARD[id]);
    if (LEGACY_SLUG_REVERSE[id]) out.add(LEGACY_SLUG_REVERSE[id]);
  }
  return out;
}

// Collection manifests are immutable snapshots. Reuse membership sets rather
// than expanding the same IDs once per site for every collection count.
const collectionMembershipCache = new WeakMap<CollectionDef, Set<string>>();
function collectionMembership(def: CollectionDef): Set<string> {
  let ids = collectionMembershipCache.get(def);
  if (!ids) {
    ids = expandSiteIdSet(def.site_ids);
    collectionMembershipCache.set(def, ids);
  }
  return ids;
}

export function getCollectionDef(
  collectionId: CollectionId,
  manifest: CollectionsManifest = EMPTY_COLLECTIONS,
): CollectionDef | undefined {
  return manifest.collections.find((c) => c.id === collectionId);
}

export function normalizeSliceId(raw?: string | null): string {
  if (!raw) return 'all';
  const s = raw.trim().toLowerCase();
  if (!s || s === 'all') return 'all';
  if (s === 'uc') return 'uc_system';
  if (s === 'san_francisco') return 'sf';
  if (s.startsWith('district_')) return s.slice('district_'.length);
  if (/^[a-z0-9_]+$/.test(s)) return s;
  return 'all';
}

export function getPrimaryPillsForCollection(
  collectionId: CollectionId,
  manifest: CollectionsManifest = EMPTY_COLLECTIONS,
): readonly SlicePillOption[] {
  return getCollectionProfile(collectionId, manifest).pills;
}

export function getSecondarySlicesForCollection(
  collectionId: CollectionId,
  manifest: CollectionsManifest = EMPTY_COLLECTIONS,
): CollectionSliceDef[] {
  const def = getCollectionDef(collectionId, manifest);
  if (!def) return [];
  const primaryIds = new Set(
    getPrimaryPillsForCollection(collectionId, manifest).flatMap((p) =>
      p.manifestSliceId ? [p.id, p.manifestSliceId] : [p.id],
    ),
  );
  return def.slices.filter(
    (sl) => sl.kind !== 'district' && !primaryIds.has(sl.id),
  );
}

/** District slices of a collection (e.g. school districts), for a district filter. */
export function getDistrictOptions(
  collectionId: CollectionId,
  manifest: CollectionsManifest = EMPTY_COLLECTIONS,
): { id: string; sliceId: string; label: string; count: number; siteIds: Set<string> }[] {
  const def = getCollectionDef(collectionId, manifest);
  if (!def) return [];
  return def.slices
    .filter((sl) => sl.kind === 'district')
    .map((sl) => {
      const bare = sl.id.startsWith('district_')
        ? sl.id.slice('district_'.length)
        : sl.id;
      return {
        id: bare,
        sliceId: sl.id,
        label: sl.label,
        count: sl.count,
        siteIds: expandSiteIdSet(sl.site_ids),
      };
    });
}

export function getSiteCollectionId(
  siteOrId: SiteSummary | string,
  manifest: CollectionsManifest = EMPTY_COLLECTIONS,
): CollectionId {
  const id = (typeof siteOrId === 'string' ? siteOrId : siteOrId.id)
    .trim()
    .toLowerCase();

  if (
    typeof siteOrId !== 'string' &&
    siteOrId.collection &&
    isKnownCollection(siteOrId.collection, manifest)
  ) {
    return siteOrId.collection;
  }

  for (const col of manifest.collections) {
    const expanded = collectionMembership(col);
    if (expanded.has(id)) {
      return col.id;
    }
  }

  if (typeof siteOrId !== 'string') {
    if (
      siteOrId.control === 'High School' ||
      siteOrId.group?.toLowerCase().includes('high school')
    ) {
      return 'hs_bay_area';
    }
    if (
      siteOrId.group?.includes('LAC') ||
      siteOrId.rank_system === 'usnews_lac'
    ) {
      return 'liberal_arts';
    }
  }

  return DEFAULT_COLLECTION_ID;
}

export function matchesCollection(
  site: SiteSummary,
  collectionId: CollectionId,
  manifest: CollectionsManifest = EMPTY_COLLECTIONS,
): boolean {
  if (site.collections?.includes(collectionId)) return true;
  const def = getCollectionDef(collectionId, manifest);
  if (def) {
    const idSet = collectionMembership(def);
    if (idSet.has(site.id.toLowerCase())) return true;
  }
  return getSiteCollectionId(site, manifest) === collectionId;
}

export function matchesSlice(
  site: SiteSummary,
  collectionId: CollectionId,
  rawSlice: string,
  manifest: CollectionsManifest = EMPTY_COLLECTIONS,
): boolean {
  const norm = normalizeSliceId(rawSlice);
  if (norm === 'all') return true;

  // Legacy university rank slices (`top50`, `top200`)
  if (norm === 'top50') {
    return (
      site.group.includes('Top 50') ||
      (site.usnews_rank != null && site.usnews_rank <= 54)
    );
  }
  if (norm === 'top200') {
    return (
      site.group.includes('Top 50') ||
      site.group.includes('Top 200') ||
      (site.usnews_rank != null && site.usnews_rank <= 210)
    );
  }
  if (norm === 'public') return site.control === 'Public';
  if (norm === 'private') return site.control === 'Private';

  const def = getCollectionDef(collectionId, manifest);
  if (def) {
    const candidateSliceIds = [
      norm,
      norm === 'sf' ? 'san_francisco' : '',
      `district_${norm}`,
    ].filter(Boolean);

    for (const cid of candidateSliceIds) {
      const found = def.slices.find((sl) => sl.id.toLowerCase() === cid);
      if (found) {
        return expandSiteIdSet(found.site_ids).has(site.id.toLowerCase());
      }
    }
  }

  // Fallback check against site metadata
  const slugify = (v: string) =>
    v
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, '_')
      .replace(/^_+|_+$/g, '');
  const meta = getSiteConferenceMeta(site);
  if (meta.conference && slugify(meta.conference) === norm) return true;
  if (meta.cohorts.some((c) => slugify(c) === norm)) return true;

  if (site.district && site.district.toLowerCase() === norm) return true;
  return false;
}

/** Conference and cohorts (e.g. `UC System`) from the published index row. */
export function getSiteConferenceMeta(site?: SiteSummary): {
  conference: string | null;
  cohorts: string[];
  tags: string[];
} {
  const conference = site?.conference ?? null;
  const tags = site?.tags ?? [];
  return { conference, cohorts: site?.cohorts ?? tags.filter((t) => t !== conference), tags };
}

/**
 * Builds a concise context badge for ExplorerView & CommandModal
 * (e.g. `{ collectionId: 'universities', collectionShort: 'Universities', detail: 'ACC · UC System' }`
 *  or `{ collectionId: 'hs_bay_area', collectionShort: 'Bay Area HS', detail: 'Peninsula · SMUHSD' }`).
 */
export function getSiteCollectionContext(
  siteId: string,
  siteSummary?: SiteSummary,
  manifest: CollectionsManifest = EMPTY_COLLECTIONS,
): {
  collectionId: CollectionId;
  collectionLabel: string;
  collectionShort: string;
  tags: string[];
} {
  const colId = siteSummary
    ? getSiteCollectionId(siteSummary, manifest)
    : getSiteCollectionId(siteId, manifest);
  const profile = getCollectionProfile(colId, manifest);
  const tags: string[] = [];

  const confMeta = getSiteConferenceMeta(siteSummary);
  if (profile.tagSliceKinds) {
    // Tags come from the collection's own slices (regions, districts, cohorts, ...).
    const def = getCollectionDef(colId, manifest);
    const sid = siteId.toLowerCase();
    for (const kind of profile.tagSliceKinds) {
      for (const sl of def?.slices ?? []) {
        if (sl.kind === kind && expandSiteIdSet(sl.site_ids).has(sid) && !tags.includes(sl.label)) {
          tags.push(sl.label);
        }
      }
    }
    if (tags.length === 0) tags.push(...confMeta.cohorts);
  } else {
    if (confMeta.conference && confMeta.conference !== 'Non-Varsity') {
      tags.push(confMeta.conference);
    }
    for (const c of confMeta.cohorts) {
      if (!tags.includes(c)) tags.push(c);
    }
  }

  if (siteSummary?.conference && !tags.includes(siteSummary.conference)) {
    tags.unshift(siteSummary.conference);
  }
  if (siteSummary?.district && !tags.includes(siteSummary.district)) {
    tags.push(siteSummary.district);
  }

  return {
    collectionId: colId,
    collectionLabel: profile.title,
    collectionShort: profile.shortTitle,
    tags: tags.slice(0, 2),
  };
}

/**
 * Returns searchable tag text for a campus (collection name + conference + cohorts + district)
 * so typing "Big Ten", "Ivy League", "ACC", "NESCAC", or "SMUHSD" in Ctrl+K finds matching schools.
 */
export function getSiteSearchKeywords(
  site: SiteSummary,
  manifest: CollectionsManifest = EMPTY_COLLECTIONS,
): string {
  const ctx = getSiteCollectionContext(site.id, site, manifest);
  const conf = getSiteConferenceMeta(site);
  const parts = [
    ctx.collectionLabel,
    ctx.collectionShort,
    ...ctx.tags,
    ...conf.tags,
  ];
  return parts.join(' ');
}
