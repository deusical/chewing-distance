import rawTaxonomy from '../data/taxonomy.json';
import type { PoiCategory, PoiRecord, TaxonomyDomainId } from '../types/data';

export interface TaxonomyTypeDef {
  code: number;
  type: string;
  path: string;
  domain: TaxonomyDomainId;
  domainCode: number;
  group: string;
  groupPath: string;
  label: string;
  /** Compact label for pills and headers (Ramen, Pho, Boba); defaults to `label`. */
  shortLabel: string;
  legacyCat: PoiCategory | null;
}

export interface TaxonomyGroupDef {
  group: string;
  path: string;
  domain: TaxonomyDomainId;
  label: string;
  shortLabel: string;
  types: TaxonomyTypeDef[];
  codes: ReadonlySet<number>;
}

export interface TaxonomyDomainDef {
  domain: TaxonomyDomainId;
  domainCode: number;
  codeRange: [number, number];
  label: string;
  shortLabel: string;
  groups: TaxonomyGroupDef[];
  codes: ReadonlySet<number>;
}

export type LensLevel = 'domain' | 'group' | 'type' | 'union' | 'all';

export interface LensDescriptor {
  path: string;
  level: LensLevel;
  domain: TaxonomyDomainId | null;
  groupPath: string | null;
  label: string;
  /** Every selected part, comma-joined (tooltip text for long multi-part selections). */
  fullLabel: string;
  shortLabel: string;
  nounPlural: string;
  codes: ReadonlySet<number>;
  /** Canonical selection tokens (see `normalizeLens`). */
  tokens: readonly string[];
}

/** Compact names for the most-searched leaf types; every other type uses its full label. */
const TYPE_SHORT_LABELS: Readonly<Record<number, string>> = {
  101: 'Sit-Down',
  102: 'Fast Food',
  106: 'Pizza',
  107: 'Burgers',
  108: 'Wings',
  109: 'Tacos',
  111: 'Chinese',
  112: 'Japanese',
  113: 'Ramen',
  114: 'Korean',
  116: 'Thai',
  117: 'Pho',
  119: 'Indian',
  122: 'Italian',
  125: 'Seafood',
  129: 'Dining Hall',
  140: 'Coffee Shop',
  141: 'Espresso',
  142: 'Study Cafe',
  150: 'Boba',
  151: 'Tea House',
  160: 'Bakery',
  162: 'Ice Cream',
  164: 'Donuts',
  201: 'Supermarket',
  213: 'Co-op & Organic',
  220: 'Convenience',
  301: 'Pharmacy',
  401: 'Subway',
  411: 'Bus Stop',
  420: 'Bikeshare',
  501: 'Public Library',
  502: 'Campus Library',
  510: 'Parks',
  523: 'Bars',
  601: 'Gym',
  706: 'Target & Variety',
};

const DOMAIN_SHORT_LABELS: Record<TaxonomyDomainId, string> = {
  food: 'Food & Drink',
  grocery: 'Grocery',
  health: 'Health',
  transit: 'Transit',
  third_places: 'Third Places',
  fitness: 'Fitness',
  essentials: 'Essentials',
};

const GROUP_DISPLAY_OVERRIDES: Record<
  string,
  { label?: string; shortLabel: string; nounPlural: string }
> = {
  'food.meals': {
    label: 'Meals & Restaurants',
    shortLabel: 'Meals',
    nounPlural: 'meal & restaurant spots',
  },
  'food.coffee': {
    label: 'Coffee & Study Cafes',
    shortLabel: 'Coffee',
    nounPlural: 'coffee & study cafes',
  },
  'food.boba': {
    label: 'Boba & Tea',
    shortLabel: 'Boba & Tea',
    nounPlural: 'boba & tea spots',
  },
  'food.sweet': {
    label: 'Bakeries & Dessert',
    shortLabel: 'Sweets',
    nounPlural: 'bakeries, ice cream & dessert spots',
  },
  'grocery.supermarket': {
    shortLabel: 'Supermarkets',
    nounPlural: 'full-line supermarkets',
  },
  'grocery.specialty': {
    shortLabel: 'Specialty Markets',
    nounPlural: 'specialty & ethnic markets',
  },
  'grocery.convenience': {
    shortLabel: 'Convenience',
    nounPlural: 'convenience & corner stores',
  },
  'health.pharmacy': {
    shortLabel: 'Pharmacies',
    nounPlural: 'pharmacies & drugstores',
  },
  'health.care': {
    shortLabel: 'Urgent Care & Clinics',
    nounPlural: 'clinics & urgent care centers',
  },
  'transit.rail': {
    shortLabel: 'Rail Stations',
    nounPlural: 'rail & metro stations',
  },
  'transit.bus': {
    shortLabel: 'Bus & Shuttles',
    nounPlural: 'bus & shuttle stops',
  },
  'transit.micromobility': {
    shortLabel: 'Bikeshare & Ferry',
    nounPlural: 'bikeshare docks & ferry terminals',
  },
  'third_places.study_culture': {
    shortLabel: 'Libraries & Books',
    nounPlural: 'libraries, bookstores & museums',
  },
  'third_places.outdoors': {
    shortLabel: 'Parks & Plazas',
    nounPlural: 'parks, trails & plazas',
  },
  'third_places.entertainment': {
    shortLabel: 'Cinema & Nightlife',
    nounPlural: 'entertainment & nightlife venues',
  },
  'fitness.gym': {
    shortLabel: 'Gyms & Rec',
    nounPlural: 'gyms, studios & rec centers',
  },
  'essentials.daily': {
    shortLabel: 'Daily Errands',
    nounPlural: 'daily errand & retail spots',
  },
};

const DOMAIN_NOUN_PLURAL: Record<TaxonomyDomainId, string> = {
  food: 'places to eat & drink',
  grocery: 'grocery stores & markets',
  health: 'pharmacies & health clinics',
  transit: 'transit stations & stops',
  third_places: 'third places & cultural spots',
  fitness: 'gyms & recreation spots',
  essentials: 'daily essential spots',
};

// Build immutable in-memory registry from canonical taxonomy.json
const byCode = new Map<number, TaxonomyTypeDef>();
const byTypePath = new Map<string, TaxonomyTypeDef>();
const byGroupPath = new Map<string, TaxonomyGroupDef>();
const byDomainId = new Map<TaxonomyDomainId, TaxonomyDomainDef>();
const allCodesMutable = new Set<number>();

export const TAXONOMY_DOMAINS: readonly TaxonomyDomainDef[] =
  rawTaxonomy.domains.map((dom) => {
    const domainId = dom.domain as TaxonomyDomainId;
    const domainCode = Number(dom.domain_code);
    const domainCodes = new Set<number>();

    const groups: TaxonomyGroupDef[] = dom.groups.map((grp) => {
      const grpPath = grp.path;
      const grpCodes = new Set<number>();

      const types: TaxonomyTypeDef[] = grp.types.map((typ) => {
        const code = Number(typ.code);
        const def: TaxonomyTypeDef = {
          code,
          type: typ.type,
          path: typ.path,
          domain: domainId,
          domainCode,
          group: grp.group,
          groupPath: grpPath,
          label: typ.label,
          shortLabel: TYPE_SHORT_LABELS[code] ?? typ.label,
          legacyCat:
            typ.legacy_cat === 'strict' || typ.legacy_cat === 'broad'
              ? typ.legacy_cat
              : null,
        };
        byCode.set(code, def);
        byTypePath.set(def.path, def);
        grpCodes.add(code);
        domainCodes.add(code);
        allCodesMutable.add(code);
        return def;
      });

      const override = GROUP_DISPLAY_OVERRIDES[grpPath];
      const grpDef: TaxonomyGroupDef = {
        group: grp.group,
        path: grpPath,
        domain: domainId,
        label: override?.label ?? grp.label,
        shortLabel: override?.shortLabel ?? grp.label,
        types,
        codes: grpCodes,
      };
      byGroupPath.set(grpPath, grpDef);
      return grpDef;
    });

    const domDef: TaxonomyDomainDef = {
      domain: domainId,
      domainCode,
      codeRange: [dom.code_range[0], dom.code_range[1]],
      label: dom.label,
      shortLabel: DOMAIN_SHORT_LABELS[domainId] ?? dom.label,
      groups,
      codes: domainCodes,
    };
    byDomainId.set(domainId, domDef);
    return domDef;
  });

export const ALL_TAXONOMY_TYPES: readonly TaxonomyTypeDef[] = Array.from(
  byCode.values(),
).sort((a, b) => a.code - b.code);

export const ALL_TAXONOMY_GROUPS: readonly TaxonomyGroupDef[] =
  TAXONOMY_DOMAINS.flatMap((d) => d.groups);

const ALL_CODES_SET: ReadonlySet<number> = allCodesMutable;

// ============================================================================
// Lens selection grammar
//
// A lens is a comma-separated list of selection tokens, each one of:
//   `all`                          every place
//   `<domain>`                     e.g. `food`, `grocery`
//   `<domain>.<group>`             e.g. `food.boba`, `health.pharmacy`
//   `<domain>.<group>.<type>`      e.g. `food.meals.ramen_noodles`
// Legacy aliases (`broad`, `strict`, `sweet`, `food.drinks_sweet`) and the old `|` separator
// are still accepted on input and rewritten to canonical tokens by `normalizeLens`.
//
// Every POI is counted once, under its primary type only, so any union of tokens is an exact
// sum of its leaf types. `normalizeLens` therefore removes redundant tokens (a type inside a
// selected group, a group inside a selected domain) and collapses complete sets upwards
// (every type of a group -> the group, every group of a domain -> the domain).
// ============================================================================

export const ALL_LENS_TOKEN = 'all';
export const DEFAULT_LENS = 'food';

const SWEET_GROUP_PATHS: readonly string[] = [
  'food.coffee',
  'food.boba',
  'food.sweet',
];

const LEGACY_LENS_ALIASES: Readonly<Record<string, readonly string[]>> = {
  broad: ['food'],
  strict: ['food.meals'],
  sweet: SWEET_GROUP_PATHS,
  'food.drinks_sweet': SWEET_GROUP_PATHS,
  '*': [ALL_LENS_TOKEN],
};

const DOMAIN_ORDER = new Map<string, number>(
  TAXONOMY_DOMAINS.map((d, i) => [d.domain, i]),
);
const GROUP_ORDER = new Map<string, number>(
  TAXONOMY_DOMAINS.flatMap((d) => d.groups).map((g, i) => [g.path, i]),
);

export function isLensToken(token: string): boolean {
  return (
    token === ALL_LENS_TOKEN ||
    byDomainId.has(token as TaxonomyDomainId) ||
    byGroupPath.has(token) ||
    byTypePath.has(token)
  );
}

/** Splits a raw lens into known, de-duplicated tokens (aliases expanded, unknown tokens dropped). */
export function parseLensTokens(raw?: string | null): string[] {
  if (!raw) return [];
  const out = new Set<string>();
  for (const part of raw.split(/[,|]/)) {
    const tok = part.trim().toLowerCase();
    if (!tok) continue;
    const expanded = LEGACY_LENS_ALIASES[tok] ?? [tok];
    for (const t of expanded) {
      if (isLensToken(t)) out.add(t);
    }
  }
  return [...out];
}

function tokenSortKey(token: string): [number, number, number] {
  const dom = byDomainId.get(token as TaxonomyDomainId);
  if (dom) return [DOMAIN_ORDER.get(dom.domain) ?? 0, 0, 0];
  const grp = byGroupPath.get(token);
  if (grp) {
    return [DOMAIN_ORDER.get(grp.domain) ?? 0, 1, GROUP_ORDER.get(grp.path) ?? 0];
  }
  const typ = byTypePath.get(token);
  if (typ) return [DOMAIN_ORDER.get(typ.domain) ?? 0, 2, typ.code];
  return [-1, 0, 0];
}

/**
 * Canonical form of a token list: no redundant tokens, complete sets collapsed upwards, sorted
 * in taxonomy order. Never empty (falls back to the default `food` lens).
 */
export function normalizeLensTokens(tokens: readonly string[]): string[] {
  const known = new Set(tokens.filter(isLensToken));
  if (known.has(ALL_LENS_TOKEN)) return [ALL_LENS_TOKEN];

  const domains = new Set<string>();
  const groups = new Set<string>();
  const types = new Set<string>();
  for (const tok of known) {
    if (byDomainId.has(tok as TaxonomyDomainId)) domains.add(tok);
    else if (byGroupPath.has(tok)) groups.add(tok);
    else types.add(tok);
  }

  // Drop tokens already covered by a broader selected token.
  for (const g of [...groups]) {
    if (domains.has(byGroupPath.get(g)!.domain)) groups.delete(g);
  }
  for (const t of [...types]) {
    const def = byTypePath.get(t)!;
    if (domains.has(def.domain) || groups.has(def.groupPath)) types.delete(t);
  }

  // Collapse complete sets upwards.
  for (const dom of TAXONOMY_DOMAINS) {
    if (domains.has(dom.domain)) continue;
    for (const grp of dom.groups) {
      if (groups.has(grp.path)) continue;
      if (grp.types.every((t) => types.has(t.path))) {
        grp.types.forEach((t) => types.delete(t.path));
        groups.add(grp.path);
      }
    }
    if (dom.groups.every((g) => groups.has(g.path))) {
      dom.groups.forEach((g) => groups.delete(g.path));
      domains.add(dom.domain);
    }
  }
  if (domains.size === TAXONOMY_DOMAINS.length) return [ALL_LENS_TOKEN];

  const result = [...domains, ...groups, ...types].sort((a, b) => {
    const ka = tokenSortKey(a);
    const kb = tokenSortKey(b);
    return ka[0] - kb[0] || ka[1] - kb[1] || ka[2] - kb[2];
  });
  return result.length > 0 ? result : [DEFAULT_LENS];
}

/**
 * Normalizes any raw or legacy lens string into its canonical comma-separated token list.
 * Falls back to `'food'` when nothing valid remains.
 */
export function normalizeLens(raw?: string | null): string {
  return normalizeLensTokens(parseLensTokens(raw)).join(',');
}

export function lensTokens(lens: string): string[] {
  return normalizeLensTokens(parseLensTokens(lens));
}

export function tokenCodes(token: string): ReadonlySet<number> {
  if (token === ALL_LENS_TOKEN) return ALL_CODES_SET;
  return (
    byDomainId.get(token as TaxonomyDomainId)?.codes ??
    byGroupPath.get(token)?.codes ??
    (byTypePath.get(token) ? new Set([byTypePath.get(token)!.code]) : new Set())
  );
}

/**
 * Compiles any lens (single token, legacy alias, or comma list) into the Set of leaf type codes
 * (`100..799`) it selects. Throws when the lens contains no known token.
 */
export function parseLensCodes(lens: string): ReadonlySet<number> {
  const tokens = parseLensTokens(lens);
  if (tokens.length === 0) {
    throw new Error(`Unknown taxonomy lens query: "${lens}"`);
  }
  const norm = normalizeLensTokens(tokens);
  if (norm.length === 1) return tokenCodes(norm[0]);
  const acc = new Set<number>();
  for (const tok of norm) for (const c of tokenCodes(tok)) acc.add(c);
  return acc;
}

export function safeParseLensCodes(lens: string): ReadonlySet<number> {
  try {
    return parseLensCodes(lens);
  } catch {
    return byDomainId.get(DEFAULT_LENS as TaxonomyDomainId)!.codes;
  }
}

export function getTypeByCode(code: number | undefined | null): TaxonomyTypeDef | undefined {
  if (code == null) return undefined;
  return byCode.get(code);
}

export function getTypeByPath(path: string): TaxonomyTypeDef | undefined {
  return byTypePath.get(path.trim().toLowerCase());
}

export function getGroupByPath(path: string): TaxonomyGroupDef | undefined {
  return byGroupPath.get(path.trim().toLowerCase());
}

export function getDomainById(domain: string): TaxonomyDomainDef | undefined {
  return byDomainId.get(domain.trim().toLowerCase() as TaxonomyDomainId);
}

export function codeToLegacyCat(code: number | undefined | null): PoiCategory {
  if (code == null) return 'broad';
  const def = byCode.get(code);
  if (def?.legacyCat === 'strict') return 'strict';
  if (code >= 101 && code <= 139) return 'strict';
  return 'broad';
}

/** Compact label for a selection token (pills, headers). */
function tokenShortLabel(token: string): string {
  if (token === ALL_LENS_TOKEN) return 'All Places';
  const dom = byDomainId.get(token as TaxonomyDomainId);
  if (dom) return dom.shortLabel;
  const grp = byGroupPath.get(token);
  if (grp) return grp.shortLabel;
  return byTypePath.get(token)?.shortLabel ?? token;
}

function tokenLongLabel(token: string): string {
  if (token === ALL_LENS_TOKEN) return 'All Walkable Places';
  const dom = byDomainId.get(token as TaxonomyDomainId);
  if (dom) return dom.label;
  const grp = byGroupPath.get(token);
  if (grp) return grp.label;
  return byTypePath.get(token)?.label ?? token;
}

export function getLensTokenLabel(token: string): string {
  return tokenShortLabel(token);
}

const MAX_JOINED_SHORT_LABEL = 30;

export function getLensDescriptor(rawLens: string): LensDescriptor {
  const tokens = lensTokens(rawLens);
  const path = tokens.join(',');
  const codes = parseLensCodes(path);
  const fullLabel = tokens.map(tokenLongLabel).join(', ');

  if (tokens.length === 1) {
    const token = tokens[0];
    if (token === ALL_LENS_TOKEN) {
      return {
        path,
        level: 'all',
        domain: null,
        groupPath: null,
        label: 'All Walkable Places',
        fullLabel,
        shortLabel: 'All Places',
        nounPlural: 'walkable places',
        codes,
        tokens,
      };
    }
    const dom = byDomainId.get(token as TaxonomyDomainId);
    if (dom) {
      return {
        path,
        level: 'domain',
        domain: dom.domain,
        groupPath: null,
        label: dom.label,
        fullLabel,
        shortLabel: dom.shortLabel,
        nounPlural: DOMAIN_NOUN_PLURAL[dom.domain],
        codes,
        tokens,
      };
    }
    const grp = byGroupPath.get(token);
    if (grp) {
      return {
        path,
        level: 'group',
        domain: grp.domain,
        groupPath: grp.path,
        label: grp.label,
        fullLabel,
        shortLabel: grp.shortLabel,
        nounPlural:
          GROUP_DISPLAY_OVERRIDES[grp.path]?.nounPlural ?? grp.label.toLowerCase(),
        codes,
        tokens,
      };
    }
    const typ = byTypePath.get(token)!;
    return {
      path,
      level: 'type',
      domain: typ.domain,
      groupPath: typ.groupPath,
      label: typ.label,
      fullLabel,
      shortLabel: typ.shortLabel,
      nounPlural: `${typ.label.toLowerCase()} spots`,
      codes,
      tokens,
    };
  }

  // Multi-part selection: "Ramen + Pho", or "3 types" when the joined label gets long.
  const joined = tokens.map(tokenShortLabel).join(' + ');
  let shortLabel = joined;
  if (joined.length > MAX_JOINED_SHORT_LABEL) {
    const allTypes = tokens.every((t) => byTypePath.has(t));
    const noTypes = tokens.every((t) => !byTypePath.has(t));
    shortLabel = `${tokens.length} ${allTypes ? 'types' : noTypes ? 'categories' : 'selections'}`;
  }
  const domains = new Set<TaxonomyDomainId>();
  for (const c of codes) {
    const t = byCode.get(c);
    if (t) domains.add(t.domain);
  }
  return {
    path,
    level: 'union',
    domain: domains.size === 1 ? [...domains][0] : null,
    groupPath: null,
    label: shortLabel === joined ? joined : fullLabel,
    fullLabel,
    shortLabel,
    nounPlural:
      shortLabel === joined ? `${joined.toLowerCase()} spots` : 'matching places',
    codes,
    tokens,
  };
}

/**
 * Returns the canonical domain IDs (`food`, `grocery`, ...) whose POI shards must be loaded
 * to evaluate `lens`.
 */
export function getRequiredDomainsForLens(lens: string): TaxonomyDomainId[] {
  const codes = safeParseLensCodes(lens);
  const domains = new Set<TaxonomyDomainId>();
  for (const c of codes) {
    const t = byCode.get(c);
    if (t) domains.add(t.domain);
  }
  return domains.size > 0 ? Array.from(domains) : ['food'];
}

export function lensToLegacyCatMode(lens: string): 'broad' | 'strict' | 'sweet' {
  const tokens = lensTokens(lens);
  if (tokens.length === 1 && tokens[0] === 'food.meals') return 'strict';
  const sweetCodes = new Set<number>();
  for (const p of SWEET_GROUP_PATHS) {
    for (const c of byGroupPath.get(p)?.codes ?? []) sweetCodes.add(c);
  }
  const codes = safeParseLensCodes(lens);
  if (codes.size > 0 && [...codes].every((c) => sweetCodes.has(c))) return 'sweet';
  return 'broad';
}


// ============================================================================
// Client-Side v2.1 Food POI Taxonomy Classifier (`101..168`)
// Guarantees:
//   - `p.cat === 'strict'` -> `101..130` (`food.meals.*`)
//   - `p.cat === 'broad'`  -> `140..168` (`food.coffee.*` | `food.boba.*` | `food.sweet.*`)
// so `food.meals` === `strict`, `food.coffee|food.boba|food.sweet` === `broad` non-meals,
// and `food` === `broad` (100% parity with v2.1 `index.json`!).
// ============================================================================

const BOBA_RE =
  /\b(boba|bubble[_\s-]?tea|pearl[_\s-]?tea|milk[_\s-]?tea|tapioca|gong\s*cha|kung\s*fu\s*tea|sharetea|yi\s*fang|yifang|tiger\s*sugar|happy\s*lemon|ding\s*tea|chatime|moge\s*t(?:ee|ea)|chicha\s*san\s*chen|tpumps|feng\s*cha|sunright|7\s*leaves|asha\s*tea|plentea|urban\s*ritual|raretea|u-cha|ten\s*ren|teaspoon|itzaboba|coco\s*fresh|the\s*alley|koi\s*the|macu\s*tea|heytea|nayuki|daboba|xing\s*fu\s*tang|rb\s*tea|presotea|teapioca|boba\s*guys|sweetheart\s*cafe|tea\s*era|tea\s*maru|omomo|wushiland|85\s*tea|fantasia\s*coffee\s*(?:&|and)\s*tea|t4\b|tea\s*for\s*u|quicklys?|lollicup|whale\s*tea|tsaocaa|tbaar|vivi\s*bubble|taichi\s*bubble)\b/i;

const TEA_HOUSE_RE =
  /\b(tea\s*house|teahouse|tea\s*room|tearoom|matcha|cha\s*house|chahouse|argo\s*tea|sweetwaters|davidstea|teavana|steep\s*tea|samovar)\b/i;

const DONUT_RE =
  /\b(donut|doughnut|krispy\s*kreme|shipley|voodoo\s*doughnut|winchell|yum\s*yum\s*donuts|sidecar\s*doughnuts|mochinut|mister\s*donut|duck\s*donuts)\b/i;

const ICE_CREAM_RE =
  /\b(ice[_\s-]?cream|gelato|gelateria|sorbet|creamery|baskin|ben\s*(?:&|and)\s*jerry|cold\s*stone|haagen|jeni'?s|salt\s*(?:&|and)\s*straw|smitten|humphry\s*slocombe|bi-rite\s*creamery|mitchell'?s\s*ice\s*cream|carvel|dairy\s*queen|rita'?s\s*italian\s*ice|handel'?s|bruster'?s|graeter'?s|culver'?s|fentons)\b/i;

const FROYO_RE =
  /\b(frozen[_\s-]?yogurt|froyo|pinkberry|yogurtland|menchie|16\s*handles|red\s*mango|sweetfrog|tcby|shaved?\s*ice|snow\s*ice|bingsoo|bingsu|sul\s*(?:&|and)\s*beans|iceskimo|hui\s*lau\s*shan|meet\s*fresh)\b/i;

const JUICE_SMOOTHIE_RE =
  /\b(juice|smoothie|acai|açaí|jamba|nekter|pressed\s*juicery|smoothie\s*king|tropical\s*smoothie|robeks|planet\s*smoothie|booster\s*juice|playa\s*bowls|vitality\s*bowl|blue\s*bowl|sunlife\s*organics|joe\s*(?:&|and)\s*the\s*juice)\b/i;

const COOKIE_CUPCAKE_RE =
  /\b(cookie|cookies|cupcake|cupcakes|crumbl|insomnia\s*cookies|mrs\.?\s*fields|milk\s*bar|tiff'?s\s*treats|sprinkles|kara'?s\s*cupcakes|susiecakes|nothing\s*bundt| Georgetown\s*cupcake)\b/i;

const CHOC_CANDY_RE =
  /\b(chocolate|chocolatier|confectionery|candy|sweet\s*shop|see'?s\s*candies|ghirardelli|godiva|lindt|laderach|läderach|kilwins|sugarfina|dandelion\s*chocolate)\b/i;

const PATISSERIE_RE =
  /\b(patisserie|pâtisserie|cake\s*shop|cakes|lady\s*m|sheng\s*kee|beard\s*papa|paris\s*baguette|tous\s*les\s*jours|85\s*°?c|85c|maman|mille\s*crepe|macaron)\b/i;

const BAKERY_BAGEL_RE =
  /\b(bakery|bakeshop|bakehouse|boulangerie|panaderia|panadería|pasteleria|pastelería|bagel|bagels|pastry|pastries|tartine|acme\s*bread|levain|noah'?s|einstein\s*bros|bruegger|au\s*bon\s*pain|boudin|la\s*farine|starter\s*bakery|boichik|beauty'?s\s*bagel|posh\s*bagel|house\s*of\s*bagels)\b/i;

const DESSERT_CREPE_RE =
  /\b(dessert|crepe|crêpe|creperie|crêperie|pretzel|auntie\s*anne|wetzel|cinnabon|cinnaholic|churro|waffle|taiyaki|somisomi|somi\s*somi|millet\s*crepe|sweet\s*hut|mango\s*mango)\b/i;

const ESPRESSO_ROASTER_RE =
  /\b(roaster|roasters|roastery|espresso|blue\s*bottle|intelligentsia|stumptown|verve|sightglass|four\s*barrel|ritual\s*coffee|counter\s*culture|la\s*colombe|equator\s*coffees|philz|onyx\s*coffee)\b/i;

const COFFEE_SHOP_RE =
  /\b(coffee|starbucks|peet'?s|dunkin|dutch\s*bros|caribou|tim\s*hortons|coffee\s*bean|7\s*brew|scooter'?s\s*coffee|bluestone\s*lane|gregorys|caffe\s*nero|blank\s*street|pret\s*a\s*manger|caffè|caffe)\b/i;

const STRICT_CUISINE_RULES: readonly [RegExp, number][] = [
  [/\b(ramen|udon|soba|tsukemen|marugame|ippudo|ichiran|menya|noodle\s*house)\b/i, 113],
  [/\b(pho|vietnamese|banh\s*mi|bánh\s*mì|bun\s*bo)\b/i, 117],
  [/\b(sushi|omakase|izakaya|hibachi|teriyaki|tonkatsu|yakitori|poke\s*bar|japanese|gyudon|yoshinoya)\b/i, 112],
  [/\b(korean|k-bbq|kbbq|bibimbap|tofu\s*house|soondubu|bonchon|bb\.q\s*chicken)\b/i, 114],
  [/\b(thai|pad\s*thai)\b/i, 116],
  [/\b(filipino|indonesian|malaysian|singaporean|burmese|cambodian|lao|laotian)\b/i, 118],
  [/\b(chinese|dim\s*sum|szechuan|sichuan|hunan|cantonese|taiwanese|dumpling|xiao\s*long|din\s*tai\s*fung|panda\s*express)\b/i, 111],
  [/\b(indian|south\s*asian|pakistani|nepali|tibetan|bangladeshi|sri\s*lankan|curry|tandoori|biryani|dosa|chaat)\b/i, 119],
  [/\b(mexican|taco|tacos|taqueria|taquería|burrito|quesadilla|tex-mex|chipotle|qdoba|moe'?s|taco\s*bell|del\s*taco|baja\s*fresh|rubio'?s|el\s*pollo\s*loco)\b/i, 109],
  [/\b(peruvian|colombian|brazilian|cuban|puerto\s*rican|salvadoran|pupusa|venezuelan|arepa|argentinian|empanada|caribbean|jamaican|latin)\b/i, 110],
  [/\b(pizza|pizzeria|pie\s*ology|blaze\s*pizza|mod\s*pizza|domino'?s|papa\s*john|little\s*caesars|pizza\s*hut|sbarro)\b/i, 106],
  [/\b(burger|burgers|hot\s*dog|shake\s*shack|in-n-out|five\s*guys|mcdonald|wendy'?s|burger\s*king|carl'?s\s*jr|hardee|jack\s*in\s*the\s*box|sonic\s*drive|whataburger|smashburger|habit\s*burger|white\s*castle|checkers|rally'?s|culver'?s|steak\s*'n\s*shake)\b/i, 107],
  [/\b(wing|wings|fried\s*chicken|chick-fil-a|popeyes|kfc|raising\s*cane|wingstop|buffalo\s*wild\s*wings|zaxby|bojangles|church'?s\s*chicken|jollibee|dave'?s\s*hot\s*chicken)\b/i, 108],
  [/\b(deli|delicatessen|sandwich|sandwiches|sub|subs|hoagie|panini|jersey\s*mike|jimmy\s*john|subway|firehouse\s*subs|potbelly|quiznos|mcalister|jason'?s\s*deli|ike'?s\s*love|mendocino\s*farms|panera|pret\s*a\s*manger)\b/i, 105],
  [/\b(halal|shawarma|falafel|kebab|kabob|middle\s*eastern|lebanese|persian|iranian|turkish|syrian|afghan|yemeni|halal\s*guys)\b/i, 121],
  [/\b(mediterranean|greek|gyro|cava|mezze|pita)\b/i, 120],
  [/\b(italian|pasta|trattoria|osteria|olive\s*garden|vapiano|eataly)\b/i, 122],
  [/\b(french|spanish|tapas|paella|german|polish|british|irish|european|bistro|brasserie)\b/i, 123],
  [/\b(bbq|barbecue|bar-b-q|smokehouse|southern|soul\s*food|cajun|creole)\b/i, 124],
  [/\b(seafood|oyster|crab|lobster|fish\s*(?:&|and)\s*chips|clam|ceviche|red\s*lobster|long\s*john\s*silver)\b/i, 125],
  [/\b(steakhouse|steak\s*house|chophouse|brazilian\s*steak|gastropub)\b/i, 126],
  [/\b(salad|sweetgreen|chopt|just\s*salad|tender\s*greens|vegan|vegetarian|plant[_\s-]?based|poke|aca[ií]\s*bowl|grain\s*bowl)\b/i, 127],
  [/\b(ethiopian|eritrean|nigerian|west\s*african|senegalese|moroccan|african)\b/i, 128],
  [/\b(breakfast|brunch|pancake|ihop|waffle\s*house|first\s*watch|snooze)\b/i, 104],
  [/\b(diner|denny'?s|mel'?s\s*drive)\b/i, 103],
  [/\b(food\s*court|dining\s*hall|dining\s*commons|student\s*union\s*dining)\b/i, 129],
  [/\b(food\s*truck|street\s*food|taco\s*truck|cart)\b/i, 130],
  [/\b(asian|pan-asian|noodle|wok)\b/i, 115],
];

export function inferV2PoiTypeCode(poi: PoiRecord): number {
  if (typeof poi.t === 'number' && byCode.has(poi.t)) {
    return poi.t;
  }

  const hay = `${poi.name ?? ''} ${poi.cuisine ?? ''} ${poi.tag ?? ''}`;

  if (poi.cat === 'broad') {
    // Broad in v2.1 = Coffee, Boba/Tea, or Bakeries/Sweets/Smoothies (140..168)
    // Check Boba & Tea first so "Sweetheart Cafe (bubble_tea)" or "Fantasia Coffee & Tea" -> boba!
    if (BOBA_RE.test(hay)) return 150;
    if (TEA_HOUSE_RE.test(hay)) return 151;
    // Note: Dunkin is primarily coffee+donuts; keep Dunkin in coffee_shop unless explicitly donut-only shop
    if (DONUT_RE.test(hay) && !/\bdunkin\b/i.test(poi.name ?? '')) return 164;
    if (FROYO_RE.test(hay)) return 163;
    if (ICE_CREAM_RE.test(hay)) return 162;
    if (JUICE_SMOOTHIE_RE.test(hay)) return 166;
    if (COOKIE_CUPCAKE_RE.test(hay)) return 165;
    if (CHOC_CANDY_RE.test(hay)) return 168;
    if (PATISSERIE_RE.test(hay)) return 161;
    if (BAKERY_BAGEL_RE.test(hay)) return 160;
    if (DESSERT_CREPE_RE.test(hay)) return 167;
    if (ESPRESSO_ROASTER_RE.test(hay)) return 141;
    if (COFFEE_SHOP_RE.test(hay)) return 140;
    return 142; // study_cafe / general cafe
  }

  // `poi.cat === 'strict'` -> Meals & Restaurants (101..130)
  if (Boolean(poi.dining)) return 129;
  for (const [re, code] of STRICT_CUISINE_RULES) {
    if (re.test(hay)) return code;
  }
  const tagLower = (poi.tag ?? '').toLowerCase();
  if (
    tagLower.includes('fast food') ||
    tagLower.includes('fast_food') ||
    tagLower.includes('722513')
  ) {
    return 102;
  }
  return 101;
}

/**
 * Ensures a POI record carries both a canonical `t` code (`100..799`) and legacy `cat` (`strict` | `broad`).
 */
export function enrichPoiTaxonomy(poi: PoiRecord): PoiRecord {
  const hasValidT = typeof poi.t === 'number' && byCode.has(poi.t);
  const t = hasValidT ? poi.t! : inferV2PoiTypeCode(poi);
  const cat: PoiCategory =
    poi.cat === 'strict' || poi.cat === 'broad' ? poi.cat : codeToLegacyCat(t);
  if (poi.t === t && poi.cat === cat) return poi;
  return { ...poi, t, cat };
}

/**
 * True when the POI's primary type is in the lens. Matching is primary-type only (the optional
 * secondary `t2` never counts), mirroring how the pipeline's national metrics count every POI
 * exactly once, so Explorer lists agree with Rankings.
 */
export function poiMatchesLens(
  poi: PoiRecord,
  lensOrCodes: string | ReadonlySet<number>,
): boolean {
  const codes =
    typeof lensOrCodes === 'string'
      ? safeParseLensCodes(lensOrCodes)
      : lensOrCodes;
  return codes.has(typeof poi.t === 'number' ? poi.t : inferV2PoiTypeCode(poi));
}
