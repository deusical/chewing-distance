"""Canonical 3-level POI taxonomy, cross-source classifiers, and conflation compatibility guards."""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

DEFAULT_TAXONOMY_PATH = Path(__file__).resolve().parent.parent / "manifests" / "taxonomy.json"

TAXONOMY_SOURCE_PRECEDENCE: Mapping[str, int] = {
    "alltheplaces": 40,
    "osm": 38,
    "foursquare": 25,
    "overture": 15,
    "gov": 10,
}

# Codes representing broad/untyped catch-alls within their group that may be
# refined by a more specific cuisine/subtype from another source in the same group,
# or generic supermarket (201) losing to a specific grocery type (221/210..216/non-generic 220).
_GENERIC_REFINABLE_CODES = frozenset({101, 102, 142, 201, 220, 601})

# Redundant generic codes that should not pollute `secondary_code` (`t2`) when
# the primary code is already a specific subtype in the same group.
_REDUNDANT_SECONDARY_BY_GROUP: Mapping[str, frozenset[int]] = {
    "food.meals": frozenset({101, 102}),
    "food.coffee": frozenset({142}),
    "fitness.gym": frozenset({601}),
    "third_places.study_culture": frozenset({501, 502}),
}


@dataclass(slots=True, frozen=True)
class TaxonomyType:
    """Immutable descriptor for a canonical 3-level leaf POI type."""

    code: int
    path: str
    domain: str
    domain_code: int
    group: str
    group_path: str
    type: str
    label: str
    legacy_cat: str | None
    ghost_suppression_scope: str | None


@dataclass(slots=True, frozen=True)
class TaxonomyMatch:
    """Classification result for a source POI record."""

    code: int
    path: str
    domain: str
    group: str
    secondary_code: int | None = None
    legacy_cat: str | None = None
    confidence: float = 1.0
    is_generic: bool = False

    @property
    def domain_code(self) -> int:
        return self.code // 100

    @property
    def group_path(self) -> str:
        return f"{self.domain}.{self.group}"

    @property
    def secondary_path(self) -> str | None:
        if self.secondary_code is None:
            return None
        t = get_type_by_code(self.secondary_code)
        return t.path if t is not None else None


@dataclass(slots=True, frozen=True)
class _TaxonomyRegistry:
    schema_version: str
    legacy_aliases: dict[str, str]
    by_code: dict[int, TaxonomyType]
    by_path: dict[str, TaxonomyType]
    lens_index: dict[str, frozenset[int]]
    all_codes: frozenset[int]


def _ascii_lower(text: str | None) -> str:
    if not text:
        return ""
    folded = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode("ascii")
    return folded.lower().strip()


def _has_cjk(text: str | None) -> bool:
    return any("一" <= ch <= "鿿" for ch in (text or ""))


@lru_cache(maxsize=4)
def _load_registry(manifest_path: Path) -> _TaxonomyRegistry:
    raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    by_code: dict[int, TaxonomyType] = {}
    by_path: dict[str, TaxonomyType] = {}
    domain_sets: dict[str, set[int]] = {}
    group_sets: dict[str, set[int]] = {}

    for dom_obj in raw["domains"]:
        d_slug = str(dom_obj["domain"])
        d_code = int(dom_obj["domain_code"])
        ghost_scope = dom_obj.get("ghost_suppression_scope")
        domain_sets.setdefault(d_slug, set())

        for grp_obj in dom_obj["groups"]:
            g_slug = str(grp_obj["group"])
            g_path = str(grp_obj["path"])
            group_sets.setdefault(g_path, set())

            for typ_obj in grp_obj["types"]:
                code = int(typ_obj["code"])
                path = str(typ_obj["path"])
                tt = TaxonomyType(
                    code=code,
                    path=path,
                    domain=d_slug,
                    domain_code=d_code,
                    group=g_slug,
                    group_path=g_path,
                    type=str(typ_obj["type"]),
                    label=str(typ_obj["label"]),
                    legacy_cat=typ_obj.get("legacy_cat"),
                    ghost_suppression_scope=ghost_scope,
                )
                by_code[code] = tt
                by_path[path] = tt
                domain_sets[d_slug].add(code)
                group_sets[g_path].add(code)

    lens_index: dict[str, frozenset[int]] = {}
    for d_slug, codes in domain_sets.items():
        lens_index[d_slug] = frozenset(codes)
    for g_path, codes in group_sets.items():
        lens_index[g_path] = frozenset(codes)
    for path, tt in by_path.items():
        lens_index[path] = frozenset({tt.code})

    legacy_aliases = {str(k).lower(): str(v).lower() for k, v in (raw.get("legacy_aliases") or {}).items()}
    for alias, target in legacy_aliases.items():
        if target in lens_index:
            lens_index[alias] = lens_index[target]

    all_codes = frozenset(by_code.keys())
    lens_index["all"] = all_codes
    lens_index["*"] = all_codes

    return _TaxonomyRegistry(
        schema_version=str(raw["schema_version"]),
        legacy_aliases=legacy_aliases,
        by_code=by_code,
        by_path=by_path,
        lens_index=lens_index,
        all_codes=all_codes,
    )


def load_taxonomy_manifest(path: Path | str | None = None) -> dict[str, Any]:
    """Load and return the raw `taxonomy.json` manifest dictionary."""
    target = Path(path).resolve() if path is not None else DEFAULT_TAXONOMY_PATH
    return json.loads(target.read_text(encoding="utf-8"))


def all_taxonomy_types(path: Path | str | None = None) -> tuple[TaxonomyType, ...]:
    """Return all canonical leaf `TaxonomyType` descriptors ordered by integer `code`."""
    reg = _load_registry(Path(path).resolve() if path is not None else DEFAULT_TAXONOMY_PATH)
    return tuple(reg.by_code[c] for c in sorted(reg.by_code))


def get_type_by_code(code: int) -> TaxonomyType | None:
    """Look up a `TaxonomyType` by its compact integer `code` (`100..799`)."""
    return _load_registry(DEFAULT_TAXONOMY_PATH).by_code.get(int(code))


def get_type_by_path(type_path: str) -> TaxonomyType | None:
    """Look up a `TaxonomyType` by its dotted 3-level `domain.group.type` path."""
    return _load_registry(DEFAULT_TAXONOMY_PATH).by_path.get(type_path.strip().lower())


def code_to_legacy_cat(code: int) -> str | None:
    """Return v2 legacy category (`'strict'`, `'broad'`, or `None`) for `code`."""
    tt = get_type_by_code(code)
    return tt.legacy_cat if tt is not None else None


def _make_match(
    code: int,
    secondary_code: int | None = None,
    confidence: float = 1.0,
    is_generic: bool = False,
) -> TaxonomyMatch:
    tt = _load_registry(DEFAULT_TAXONOMY_PATH).by_code[code]
    sec = secondary_code if (secondary_code is not None and secondary_code != code) else None
    if sec is not None and sec not in _load_registry(DEFAULT_TAXONOMY_PATH).by_code:
        sec = None
    return TaxonomyMatch(
        code=tt.code,
        path=tt.path,
        domain=tt.domain,
        group=tt.group,
        secondary_code=sec,
        legacy_cat=tt.legacy_cat,
        confidence=confidence,
        is_generic=is_generic,
    )


# ---------------------------------------------------------------------------
# Precompiled Brand, Keyword & B2B Noise Patterns
# ---------------------------------------------------------------------------

_B2B_PRACTITIONER_NAME_RE = re.compile(
    r"\b("
    r"psychotherapy|psychologist|psychiatr|counseling|dental|dentist|orthodont|"
    r"periodont|endodont|oral\s+surgery|chiropract|physical\s+therapy|acupuncture|"
    r"dermatolog|pediatric|obstetric|gynecolog|cardiol|urolog|podiatr|veterinar|"
    r"animal\s+hospital|law\s+office|law\s+firm|attorney|legal\s+services|"
    r"realty|real\s+estate|title\s+company|mortgage|insurance\s+agency|"
    r"accounting|accountant|cpa\b|tax\s+service|bookkeeping|wealth\s+management|"
    r"auto\s+repair|auto\s+body|tire\s+center|car\s+wash|smog\s+check|towing|"
    r"construction|plumbing|hvac|roofing|electrician|pest\s+control|self\s+storage|"
    r"funeral\s+home|mortuary|bail\s+bonds|wholesaler|"
    r"(?:restaurant|bakery|building|industrial|medical|janitorial|plumbing|electrical)\s+supply|"
    r"logistics\s+llc|management\s+llc|properties\s+llc|holdings\s+llc|investments\s+llc"
    r")\b",
    re.I,
)

_INDIVIDUAL_DOCTOR_TITLE_RE = re.compile(
    r"(?:,\s*|\b)(?:m\.?d\.?|d\.?d\.?s\.?|d\.?m\.?d\.?|d\.?o\.?|d\.?c\.?|o\.?d\.?|ph\.?d\.?|lcsw|lmft|np|ac-pnp|pnp|fnp|msn|rn|pa-c|pa|aprn|dpt|pt|ot)\s*$",
    re.I,
)

# Government loan program scrapings (SBA 7(a), SBA Small, SBA Express)
_SBA_LOAN_NAME_RE = re.compile(
    r"(?:[-_\s]+sba\b|[-_\s]+7a\s*term\b|\bsba\s+small\b|\b7a\s*term\b|\bsba\s+loan\b|\bsmall\s+7a\s*term\b)",
    re.I,
)

# Industrial B2B, wholesale warehouses, corporate offices & labor unions
_WHOLESALE_MANUFACTURING_RE = re.compile(
    r"\b("
    r"industries|sourcing|distributor|distributors|distribution(?:\s+center|\s+ctr)?|"
    r"manufacturer|manufacturers|manufacturing|logistics|"
    r"commercial\s+supply|food\s+service\s+supply|restaurant\s+supply|"
    r"wholesale\s+(?:food|produce|meat|poultry|seafood|grocery)|"
    r"(?:food|produce|meat|poultry|seafood|snack)\s+wholesale|"
    r"supply\s+co\b|import\s+export|importers?|exporters?|"
    r"corporate\s+office|world\s+headquarters|headquarters/\s*office|corporate\s+headquarters|"
    r"labor\s+union|workers\s+local|local\s+no\.?\s*\d+"
    r")\b",
    re.I,
)

# Non-retail institutions falsely tagged as food/grocery
_NON_RETAIL_NAME_REJECT_RE = re.compile(
    r"\b("
    r"high\s+school|middle\s+school|elementary\s+school|prep\s+school|preschool|kindergarten|"
    r"bartending\s+school|beauty\s+school|barber\s+school|flight\s+school|"
    r"taekwondo|karate|jiu\s*jitsu|bjj\b|judo\b|martial\s+arts|gymnastics|"
    r"design\s+studio|interior\s+design|graphic\s+design|architecture|architects|"
    r"dance\s+studio|photo\s+studio|photography\s+studio|recording\s+studio|"
    r"theatre\s+company|theater\s+company|performing\s+arts\s+center|"
    r"after\s+school\s+program|daycare|child\s+care|"
    r"(?:first\s+presbyterian|catholic|baptist|methodist|episcopal|lutheran|orthodox|anglican)\s+church|"
    r"church\s+of\s+(?:saint|christ|god|jesus)|"
    r"funeral\s+home|mortuary|cemetery"
    r")\b|\.design\b",
    re.I,
)

# FSQ primary categories that disqualify venue from secondary food/grocery leaks
_FSQ_DISQUALIFYING_PRIMARY_RE = re.compile(
    r"(?:"
    r"primary and secondary school|high school|middle school|elementary school|preschool|"
    r"spiritual center|church|mosque|synagogue|temple|"
    r"automotive service|automotive repair|car dealer|parking|"
    r"funeral|cemetery|"
    r"doctor's office|dentist|chiropractor|mental health|"
    r"law office|legal service|real estate|"
    r"residential building|apartment or condo|"
    r"factory|industrial|warehouse|"
    r"government building|embassy|city hall|"
    r"vocational school|flight school|beauty school|bartending school|"
    r"martial arts|taekwondo|karate|"
    r"daycare|child care"
    r")",
    re.I,
)

# Automotive, tire, collision, and parking facilities
_AUTO_PARKING_REJECT_RE = re.compile(
    r"\b("
    r"parking(?:\s+garage|\s+deck|\s+lot)?|garage|"
    r"tires?|tire\s+(?:center|pros|discounters)|"
    r"auto(?:\s+repair|\s+service|\s+collision|\s+body|\s+care|\s+parts|\s+center|\s+clinic)|"
    r"mechanic|body\s+shop|collision(?:\s+repair)?|"
    r"oil\s+change|quick\s+lube|jiffy\s+lube|valvoline|"
    r"smog(?:\s+check|\s+only)?|muffler|transmission|brakes?|"
    r"car\s+wash|detail(?:ing)?|towing|salvage"
    r")\b",
    re.I,
)

# Retail / service descriptor keywords. A name that carries one of these is a recognizable business
# even when it is written as a legal entity ("Palace Pharmacy Inc"), so it is never treated as a shell.
_RETAIL_DESCRIPTOR_RE = re.compile(
    r"\b("
    r"restaurant|restaurants|cafe|cafes|caffe|coffee|tea|teas|boba|bubble\s+tea|"
    r"bakery|bakeshop|pastry|pastries|bread|bagel|bagels|pizza|pizzeria|pizzas|"
    r"diner|diners|bistro|bistros|grill|grille|bar|bars|pub|pubs|brewery|breweries|"
    r"kitchen|kitchens|taco|tacos|taqueria|taquerias|burrito|burritos|burger|burgers|"
    r"sandwich|sandwiches|sub|subs|deli|delis|delicatessen|sushi|ramen|noodle|noodles|"
    r"bbq|barbecue|smokehouse|ice\s+cream|gelato|gelateria|froyo|yogurt|smoothie|smoothies|"
    r"juice|juicery|donut|donuts|doughnut|doughnuts|crepe|crepes|creperie|waffle|waffles|"
    r"churro|churros|wings|chicken|steak|steaks|steakhouse|seafood|oyster|fish|fish\s+and\s+chips|"
    r"eatery|eateries|sweets|candy|candies|chocolate|chocolatier|roaster|roasters|roastery|"
    r"saloon|cantina|creamer|creamery|shawarma|falafel|kebab|kabob|curry|halal|poke|"
    r"market|markets|marketplace|supermarket|supermarkets|supermercado|supermercados|"
    r"grocery|groceries|grocer|grocers|bodega|bodegas|convenience|food\s+mart|mini\s*mart|"
    r"corner\s+store|farm|farms|farmers\s+market|produce|butcher|butchers|fishmonger|"
    r"meat|meats|cheese|cheeses|liquor|liquors|wine|wines|spirits|beer|beers"
    r")\b",
    re.I,
)

# Non-food descriptors (health, fitness, essentials, third places) that likewise mark a real storefront.
_SERVICE_DESCRIPTOR_RE = re.compile(
    r"\b("
    r"pharmacy|pharmacies|drugs?|clinic|clinics|medical|health|healthcare|dental|dentist|dentistry|"
    r"mri|imaging|radiology|oncology|surgery|surgical|dermatology|pediatrics|cardiology|orthopedics?|"
    r"chiropractic|wellness|urology|ob\s*-?\s*gyn|"
    r"urgent\s+care|optical|optometry|eye|vision|therapy|physical\s+therapy|"
    r"yoga|pilates|fitness|gym|crossfit|cycling|spin|studio|studios|barre|boxing|"
    r"salon|barber|barbershop|spa|nails?|laundromat|laundry|cleaners|cleaning|"
    r"books?|bookstore|bookshop|library|theater|theatre|cinema|cinemas|movies?|gallery|museum|"
    r"hardware|bike|bicycle|cycle|mart|store|shop|supply"
    r")\b",
    re.I,
)

# ---------------------------------------------------------------------------
# Legal-entity names ("Yrs Inc", "Spk Investments, Inc") and shell-company detection
# ---------------------------------------------------------------------------

# Legal-entity tokens that can appear anywhere in a registry-style name.
_LEGAL_ENTITY_TOKEN_RE = re.compile(
    r"(?<![\w])(?:l\.l\.c|llc|inc|incorporated|corp|corporation|ltd|pllc)(?![\w])\.?",
    re.I,
)
# Corporate filler words that only count as a legal suffix when they end the name.
_TRAILING_ENTITY_WORD_RE = re.compile(
    r"\b(?:group|holdings|enterprises|associates|solutions|ventures|limited|lp|llp)\.?$",
    re.I,
)
_DBA_SPLIT_RE = re.compile(r"\b(?:d\.?\s*b\.?\s*a|d/b/a)\.?(?=\s|:|-|$)\s*[:\-]?\s*", re.I)

# Holding / management / investment words: a legal entity named with these (and nothing else that
# describes a business) is a corporate shell, not a storefront.
_HOLDING_WORDS_RE = re.compile(
    r"\b(?:management|mgmt|hospitality|holdings?|properties|property|investments?|investors|"
    r"capital(?:\s+markets?)?|partners|opco|propco|realty|manager\s*\d+)\b",
    re.I,
)

# English consonant pairs that may appear inside a pronounceable word. Any other adjacent consonant pair
# in a short letters-only token (e.g. the "hk" of "Ahkl") marks it as a code / initials.
_ALLOWED_CONSONANT_PAIRS = frozenset(
    "bl br by ch ck cl cr ct dg dl dr fl fr ft gh gl gn gr kn ld lf lk lm lp lt mb mm mp nc nd ng nk nn ns nt "
    "ph pl pp pr ps pt rb rc rd rf rg rk rl rm rn rp rs rt rv rw sc sh sk sl sm sn sp ss st sw th tr ts tt tw "
    "wh wr xt zz ff ll rr bb dd gg cc cs ds ls ms ws lc dn bs gs ks rz tz lv lb ly nf rh sf sq sy "
    "bt dm ln nl nm wl".split()
)
_VOWELS = frozenset("aeiouy")

# A legal-entity name made only of bare category nouns ("Pharmacy Inc", "Food Inc.") names no venue and, worse, its
# one-word core fuzzy-matches every nearby venue of that category, chaining distinct pharmacies into one cluster.
_GENERIC_NAME_WORDS = frozenset(
    "the and a of restaurant restaurants cafe caffe coffee tea shop store house kitchen bar grill bistro bakery deli "
    "food foods grocery groceries market supermarket mart pizza pharmacy pharmacies drug drugs drugstore clinic "
    "medical health dental urgent care center centre gym fitness salon nails spa laundromat cleaners hardware "
    "express company co usa us".split()
)

# "First M Last Inc": a personal name with a single-letter middle initial
_PERSONAL_NAME_MIDDLE_INITIAL_RE = re.compile(r"^[a-z][a-z'.\-]+\s+[a-z]\.?\s+[a-z][a-z'.\-]+$", re.I)
# "Dr Harris Moore Dc Llc": a practitioner's own name + credential
_PRACTITIONER_ENTITY_RE = re.compile(r"^(?:dr|doctor)\.?\s+.*\b(?:md|dds|dmd|dc|do|od|dpm|dvm|dpt|lcsw|phd)\.?$", re.I)


def trade_name(name: str | None) -> str:
    """Return the trade name after a DBA marker: `'M. Gross Inc. Dba Poulet'` -> `'Poulet'`."""
    raw = (name or "").strip()
    parts = _DBA_SPLIT_RE.split(raw, maxsplit=1)
    tail = parts[-1].strip() if len(parts) > 1 else ""
    return tail or raw


def has_legal_suffix(name: str | None) -> bool:
    """True if the trade name is written as a legal entity (`LLC`, `Inc`, `Corp`, ..., `Group`, `Associates`)."""
    trade = trade_name(name)
    if not trade:
        return False
    return bool(_LEGAL_ENTITY_TOKEN_RE.search(trade) or _TRAILING_ENTITY_WORD_RE.search(trade.rstrip(" ,;")))


def strip_legal_suffix(name: str | None) -> str:
    """Trade name with legal-entity tokens and trailing corporate filler words removed."""
    core = _LEGAL_ENTITY_TOKEN_RE.sub(" ", trade_name(name))
    core = re.sub(r"[,;]+", " ", core)
    core = re.sub(r"\s+", " ", core).strip(" .-")
    while True:
        stripped = _TRAILING_ENTITY_WORD_RE.sub("", core).strip(" .,-")
        if stripped == core:
            return core
        core = stripped


def _is_code_token(tok: str) -> bool:
    """Digits-only, vowel-less, or unpronounceable short (<=1 vowel) letters-only tokens (`'tbrb'`, `'ahkl'`, `'521'`)."""
    if tok.isdigit():
        return True
    if not tok.isalpha() or len(tok) > 5:
        return False
    vowels = sum(c in _VOWELS for c in tok)
    if vowels == 0:
        return True
    return vowels == 1 and any(
        a not in _VOWELS and b not in _VOWELS and (a + b) not in _ALLOWED_CONSONANT_PAIRS
        for a, b in zip(tok, tok[1:])
    )


def _has_business_descriptor(text: str) -> bool:
    return bool(_RETAIL_DESCRIPTOR_RE.search(text) or _SERVICE_DESCRIPTOR_RE.search(text))


def is_shell_company_name(name: str | None, domain: str | None = None) -> bool:
    """
    True when `name` is a legal entity whose remaining words carry no business descriptor, i.e. a
    holding/management company, an initials-only code, a personal name, or a practitioner's own entity.
    A legal suffix alone never makes a name a shell, and transit names are never judged.
    """
    if domain == "transit" or not has_legal_suffix(name):
        return False
    core = strip_legal_suffix(name)
    if not core:
        return True
    core_fold = _ascii_lower(core)

    toks_all = re.findall(r"[a-z0-9]+", core_fold)
    if toks_all and all(t in _GENERIC_NAME_WORDS for t in toks_all):
        return True
    if _HOLDING_WORDS_RE.search(core_fold):
        return not _has_business_descriptor(_HOLDING_WORDS_RE.sub(" ", core_fold))
    if _has_business_descriptor(core_fold):
        return False
    if _PRACTITIONER_ENTITY_RE.match(core_fold):
        return True
    toks = re.findall(r"[a-z0-9]+", core_fold)
    if toks and all(_is_code_token(t) for t in toks):
        return True
    raw_toks = core.split()
    if len(raw_toks) == 1 and raw_toks[0].isalpha() and raw_toks[0].isupper() and 2 <= len(raw_toks[0]) <= 3:
        return True
    return bool(_PERSONAL_NAME_MIDDLE_INITIAL_RE.match(core_fold))


_OVERTURE_REJECT_RE = re.compile(
    r"(?:^|_)(?:"
    r"doctor|physician|dentist|orthodontist|chiropractor|psychologist|psychiatrist|"
    r"counseling|mental_health|physical_therapy|occupational_therapy|acupuncture|"
    r"veterinarian|animal_hospital|medical_laboratory|diagnostic_imaging|"
    r"lawyer|attorney|legal|law_firm|notary|real_estate|property_management|"
    r"apartment|condominium|housing|accountant|accounting|tax_service|insurance|"
    r"financial_advising|investment|wholesaler|supplier|distributor|manufacturer|"
    r"b2b|corporate_office|business_service|consulting|advertising|marketing_agency|"
    r"software|information_technology|construction|contractor|plumbing|heating|"
    r"automotive|auto_repair|car_dealer|car_wash|parking|storage|moving_company|"
    r"funeral|cemetery|religious|church|mosque|synagogue|temple|hotel|motel|hostel|"
    r"elementary_school|middle_school|high_school|preschool|child_care|day_care|"
    r"vending_machine|food_bank|caterer|food_delivery|meal_delivery|food_consultant"
    r")(?:$|_)",
    re.I,
)

# Standalone Target retail stores (excluding "Starbucks at Target", "CVS at Target", "Target Optical")
_STANDALONE_TARGET_RE = re.compile(
    r"^\s*(?:super\s*|city\s*)?target(?:\s+(?:store|superstore|grocery|express|#\s*\d+))*(?:\s*[-–]\s*[\w\s'.-]+)?\s*$",
    re.I,
)
_GENERAL_MERCH_BRAND_RE = re.compile(
    r"\b(walmart|five\s+below|dollar\s+tree|dollar\s+general|family\s+dollar|"
    r"daiso|miniso|muji|costco\s+wholesale|sam'?s\s+club|tj\s*maxx|marshalls)\b",
    re.I,
)

_PHARMACY_CHAIN_RE = re.compile(
    r"\b(cvs(?:\s*/?\s*pharmacy)?|walgreens|rite\s+aid|duane\s+reade|kinney\s+drugs|bartell\s+drugs)\b",
    re.I,
)
_URGENT_CARE_RE = re.compile(
    r"\b(urgent\s+care|minute\s*clinic|citymd|medexpress|gohealth|concentra|"
    r"carbon\s+health|one\s+medical|zoomcare|afc\s+urgent|walk[- ]in\s+clinic|immediate\s+care)\b",
    re.I,
)
_CAMPUS_CLINIC_RE = re.compile(
    r"\b(student\s+health|campus\s+health|university\s+health|college\s+health|"
    r"tang\s+center|boynton\s+health|mckinley\s+health|hall\s+health|arden\s+health|"
    r"community\s+health\s+(?:center|clinic)|planned\s+parenthood|health\s+services)\b",
    re.I,
)
_OPTICIAN_RE = re.compile(
    r"\b(target\s+optical|warby\s+parker|lenscrafters|pearle\s+vision|america'?s\s+best|"
    r"visionworks|cohen'?s\s+fashion\s+optical|jins\s+eyewear|optician|optical\s+shop)\b",
    re.I,
)

# Grocery brand patterns
_SUPERMARKET_CHAIN_RE = re.compile(
    r"\b("
    r"trader\s+joe'?s?|whole\s+foods|safeway|kroger|aldi\b|publix|h[- ]?e[- ]?b\b|"
    r"costco(?:\s+wholesale)?|wegmans|meijer|sprouts(?:\s+farmers\s+market)?|albertsons|vons\b|ralphs|"
    r"pavilions|stop\s*(?:&|and)\s*shop|giant\s+(?:food|eagle)|shoprite|harris\s+teeter|"
    r"food\s+lion|market\s+basket|hannaford|shaw'?s\b|star\s+market|jewel[- ]osco|"
    r"mariano'?s|hy[- ]vee|fred\s+meyer|qfc\b|king\s+soopers|fry'?s\s+food|"
    r"winco|lidl\b|winn[- ]dixie|piggly\s+wiggly|schnucks|smart\s*(?:&|and)\s*final|"
    r"foodmaxx|save\s+mart|raley'?s|price\s+chopper|tops\s+friendly|acmemarkets|acme\s+markets|"
    r"berkeley\s+bowl|morton\s+williams|gristedes|key\s+food|fairway\s+market|food\s+bazaar|"
    r"save[- ]?a[- ]?lot|grocery\s+outlet|food\s*(?:4|for)\s*less|the\s+fresh\s+market|foodland|"
    r"food\s+city|ingles|stater\s+bros|cub\s+foods|dillons|smith'?s\s+food|lucky\s+supermarkets?|"
    r"gelson'?s|bristol\s+farms|mollie\s+stone'?s|draeger'?s|nob\s+hill\s+foods|"
    r"food\s+town|foodtown|c[- ]town|"
    r"weis\s+markets?|giant\b(?=.*\bfood)|lowes\s+foods|harps\s+food|brookshire'?s|"
    r"united\s+supermarkets?|market\s+street|tom\s+thumb|randalls|jewel\b|"
    r"king\s+kullen|western\s+beef|fine\s+fare(?:\s+supermarket)?|price\s+rite|big\s+y|market\s+32|"
    r"bravo(?:\s+supermarket|\s+market|\s+foods)?|met\s+foods|associated\s+supermarket|"
    r"pioneer\s+supermarket|d'?agostino|westside\s+market|citarella|brooklyn\s+fare|"
    r"roche\s+bros|marc'?s\b|rosauers|cermak\s+fresh|super\s+king|andronico'?s|"
    r"streets\s+market|ideal\s+food\s+basket|compare\s+foods|shop\s+fair|greenwise\s+market|"
    r"decker'?s|food\s+dynasty|the\s+fresh\s+grocer|market\s+of\s+choice|city\s+fresh\s+market|"
    r"key\s+food\s+marketplace|super\s+fresh"
    r")\b",
    re.I,
)
_ASIAN_MARKET_RE = re.compile(
    r"\b("
    r"h[- ]?mart|99\s+ranch|ranch\s+99|mitsuwa|nijiya|marukai|tokyo\s+central|"
    r"seiwa\s+market|uwajimaya|zion\s+market|lotte\s+plaza|assi\s+plaza|galleria\s+market|"
    r"kukje|great\s+wall\s+supermarket|good\s+fortune\s+supermarket|kam\s+man|"
    r"hong\s+kong\s+supermarket|j[- ]mart|ifresh|t\s*&\s*t\s+supermarket|seafood\s+city|"
    r"island\s+pacific|sunrise\s+mart|katagiri|hmart|asian\s+(?:market|supermarket|grocer|food|foods|mart|store)|"
    r"oriental\s+(?:food|foods|mart|store|grocery|grocer|market|supermarket)|"
    r"chinese\s+(?:market|supermarket|grocer)|japanese\s+(?:market|supermarket|grocer)|"
    r"korean\s+(?:market|supermarket|grocer)|vietnamese\s+(?:market|supermarket|grocery|grocer|food)|"
    r"filipino\s+(?:market|supermarket|grocery|grocer|food)|pinoy\s+(?:market|grocer|mart)|"
    r"thai\s+(?:market|supermarket|grocery|grocer|food)|"
    r"seoul\s+(?:market|mart|plaza|grocer)|tokyo\s+(?:market|mart|grocer)|"
    r"mekong\s+market|saigon\s+market|maruichi|sakura\s+market|"
    r"lion\s+(?:market|supermarket)|sf\s+supermarket|dai\s+thanh|hiep\s+thanh|"
    r"maru\s+market|maru\s+maru|maru\s*mart|kim'?s\s+(?:oriental|asian|korean|market)|"
    r"v\s*&\s*c\s+supermarket|k-market"
    r")\b",
    re.I,
)
_LATINO_MARKET_RE = re.compile(
    r"\b("
    r"vallarta\s+supermarket|cardenas\s+market|northgate\s+(?:gonzalez\s+)?market|el\s+super|"
    r"fiesta\s+mart|sedano'?s|presidente\s+supermarket|bravo\s+supermarket|superior\s+grocers|"
    r"carniceria|supermercado|tienda\s+mexicana|latino\s+market|mercado\s+latino|"
    r"tienda\s+(?:latina|hispana|mexicana|guatemalteca|salvadorena|centroamericana|mi\s+guate)|"
    r"abarrotes|tortilleria|mercado\s+(?:latino|hispano|del\s+pueblo|familiar|mexicano|campesino)|"
    r"super\s+mercado|productos\s+(?:centroamericanos|mexicanos|latinos)|"
    r"el\s+puchi\s+grocery|"
    r"el\s+(?:economico|paisa|pueblo|progreso|sol|valle|guero|mercado|mercadito|rancho|rey|charro|primo|tepeyac|tarasco|mexicano|campesino|jalisco|dorado|paisano)|"
    r"la\s+(?:tienda|placita|tapatia|hacienda|esperanza|michoacana|costena|chiquita|morenita|guadalupana|bonita|preferida|oaxaquena)"
    r")\b",
    re.I,
)
_INDIAN_MARKET_RE = re.compile(
    r"\b("
    r"patel\s+brothers|apna\s+baza+r|subzi\s+mandi|sabzi\s+mandi|india\s+cash|india\s+baza+r|"
    r"desi\s+(?:baza+r|market|grocer|grocery|fresh|foods?)|namaste\s+plaza|"
    r"indian\s+(?:grocer|grocery|market|spices|supermarket|foods?|kitchen\s*&\s*grocery)|"
    r"south\s+asian\s+(?:grocer|market)|"
    r"foods?\s+of\s+india|india\s+(?:foods?|market|grocery|grocers?|spices?|baza*r|cash|sweets?\s*&\s*spices?)|"
    r"bharat\s+baza*r|lakshmi\s+(?:baza*r|market|grocer)|laxmi\s+(?:baza*r|market|grocer)|"
    r"dulhan\s+grocery|shree\s+sai\s+ram|annapoorna|"
    r"pakistan\s+(?:market|baza*r|grocer)|bangla\s+(?:baza*r|market|grocer)"
    r")\b",
    re.I,
)
_SPECIALTY_MARKET_RE = re.compile(
    r"\b("
    r"halal|middle\s*east(?:ern)?|arab(?:ic)?|persian|iranian|turkish|lebanese|syrian|yemen(?:i)?|iraqi|afghan|"
    r"mediterranean\s+(?:market|grocery|foods)|jerusalem|mecca|madina|queen\s+of\s+sheeba|sahara\s+market|"
    r"oasis\s+(?:market|grocery)|damascus|shiraz|bosphorus|istanbul|amman|beirut|khorasan|maiwand|balkh|pamir|kabul|ariana|"
    r"africa|african|ethiopia|ethiopian|somali(?:a)?|nigeria|nigerian|ghana(?:ian)?|habesha|kenya|senegal|morocc(?:an)?|eritrea(?:n)?|"
    r"adot|touba|man\s+must\s+wak|sheger|asmera|addis|red\s+sea\s+market|kilimanjaro|"
    r"caribbean|jamaic(?:an)?|haiti(?:an)?|trinidad|west\s*indian|guyanese|motherland|"
    r"european\s+(?:market|food|grocer|deli)|russian\s+(?:market|food|grocer|deli)|slavic|polish\s+(?:market|food|grocer|deli)|polska|ukrain(?:ian)?|balkan|greek\s+(?:market|food|grocer)|hellenic|german\s+(?:market|food|deli)|scandinavian|irish\s+(?:market|food)|babushka|euro\s+market|euro\s+deli|portuguese\s+(?:market|grocer)|"
    r"kosher|glatt|judaica|chassidic|hasidic|"
    r"international\s+(?:market|food|grocer|supermarket)|world\s+(?:market|food|grocer)|global\s+(?:market|food|grocer)|import(?:ed)?\s+(?:market|food|grocer)|ethnic\s+(?:market|food)"
    r")\b",
    re.I,
)
_ORGANIC_MARKET_RE = re.compile(
    r"\b("
    r"natural\s+grocers|erewhon|mom'?s\s+organic|pcc\s+community\s+markets|"
    r"new\s+seasons\s+market|lazy\s+acres|food\s+co[- ]?op|people'?s\s+co[- ]?op|"
    r"organic\s+market|natural\s+foods\s+co[- ]?op"
    r")\b",
    re.I,
)
_CONVENIENCE_CHAIN_RE = re.compile(
    r"\b("
    r"7[- ]?eleven|wawa\b|sheetz|circle\s+k\b|quiktrip|casey'?s\b|cumberland\s+farms|"
    r"royal\s+farms|plaid\s+pantry|buc[- ]ee'?s|stewart'?s\s+shops|kwik\s+trip|"
    r"alltown|familymart|lawson\s+station"
    r")\b",
    re.I,
)
_FUEL_BRAND_RE = re.compile(
    r"\b("
    r"shell\b|chevron\b|exxon\b|mobil\b|texaco\b|arco\b|ampm\b|valero\b|sunoco\b|"
    r"citgo\b|marathon\s+(?:gas|fuel|mart)|speedway\b|conoco\b|phillips\s+66|"
    r"sinclair\s+(?:dino|oil|gas)|love'?s\s+travel|pilot\s+travel|flying\s+j\b|"
    r"murphy\s+usa|kroger\s+fuel|safeway\s+fuel|costco\s+gasoline|h[- ]?e[- ]?b\s+fuel|"
    r"gas\s+station|fuel\s+mart|petrol"
    r")\b",
    re.I,
)
_BODEGA_RE = re.compile(
    r"\b(bodega|corner\s+(?:store|market|grocer)|deli\s+(?:&|and)\s*grocery|deli\s+grocery|"
    r"deli(?:\s+(?:&|and)\s*grocery|\s+grocery|\s+market|\s+and\s+market)?|"
    r"market\s+(?:&|and)\s*deli|grocery\s+(?:&|and)\s*deli|neighborhood\s+market|village\s+market|"
    r"mini\s*mart|food\s*mart|snacks?|express|kwik|quik)\b",
    re.I,
)

# Transit patterns
_SUBWAY_METRO_RE = re.compile(
    r"\b(bart\b|subway\s+station|metro\s+station|wmata|mta\s+subway|cta\s+(?:red|blue|brown|green|orange|pink|purple|yellow)\s+line|"
    r"patco|path\s+station|marta\s+station|mbta\s+(?:red|orange|blue)\s+line)\b",
    re.I,
)
_LIGHT_RAIL_RE = re.compile(
    r"\b(light\s+rail|tram\s+stop|streetcar|trolley\s+station|muni\s+metro|mbta\s+green\s+line|"
    r"max\s+light\s+rail|link\s+light\s+rail|dart\s+rail|valley\s+metro\s+rail|cable\s+car)\b",
    re.I,
)
_COMMUTER_RAIL_RE = re.compile(
    r"\b(amtrak|caltrain|lirr\b|long\s+island\s+rail|metro[- ]north|metra\b|nj\s+transit\s+rail|"
    r"septa\s+regional|marc\s+train|metrolink|brightline|commuter\s+rail)\b",
    re.I,
)
_CAMPUS_SHUTTLE_RE = re.compile(
    r"\b(campus\s+shuttle|university\s+shuttle|saferide|bear\s+transit|marguerite\s+shuttle|"
    r"unitrans|wolfline|cyride|tiger\s*transit|cambus|crimson\s+shuttle|rutgers\s+bus|trolley)\b",
    re.I,
)
_BIKESHARE_RE = re.compile(
    r"\b(citi\s*bike|bay\s+wheels|divvy|capital\s+bikeshare|bluebikes|indego|"
    r"metro\s+bike\s+share|biketown|bcycle|pogoh|cogo\s+bike|bikeshare|bike\s+share)\b",
    re.I,
)

# Fitness patterns
_CLIMBING_RE = re.compile(
    r"\b(bouldering|climbing\s+(?:gym|center|club)|rock\s+climbing|brooklyn\s+boulders|"
    r"movement\s+(?:climbing|gyms|bouldering)|touchstone\s+climbing|pacific\s+pipe|"
    r"berkeley\s+ironworks|earth\s+treks|sender\s+one|bouldering\s+project|"
    r"central\s+rock\s+gym|vital\s+climbing|cliffs\s+at)\b",
    re.I,
)
_YOGA_PILATES_RE = re.compile(
    r"\b(yoga|pilates|pilati\w*|corepower|solidcore|pure\s+barre|club\s+pilates|soulcycle|"
    r"cyclebar|barre\s+studio|spin\s+studio|hot\s+worx)\b",
    re.I,
)
_REC_POOL_RE = re.compile(
    r"\b(natatorium|aquatic\s+center|swimming\s+pool|student\s+recreation|campus\s+recreation|"
    r"recreation\s+center|rec\s+center|recreational\s+sports)\b",
    re.I,
)
_GYM_BRAND_RE = re.compile(
    r"\b(planet\s+fitness|equinox|la\s+fitness|24\s+hour\s+fitness|crunch\s+fitness|"
    r"anytime\s+fitness|gold'?s\s+gym|orangetheory|f45\s+training|crossfit|blink\s+fitness|"
    r"eos\s+fitness|life\s*time\s+fitness|barry'?s\s+bootcamp|ymca\b)\b",
    re.I,
)

# Food & Drink specialized brand/keyword patterns
_DINER_EXCEPTION_RE = re.compile(
    r"\b(neal'?s\s+coffee\s+shop|peter'?s\s+cafe|hong\s+kong\s+style|cha\s+chaan\s+teng|"
    r"waffle\s+house|ihop\b|denny'?s|huddle\s+house|original\s+pancake\s+house)\b",
    re.I,
)
_BOBA_RE = re.compile(
    r"\b(boba|bubble\s+tea|milk\s+tea|fruit\s+tea|gong\s+cha|sharetea|yi\s+fang|"
    r"heytea|tiger\s+sugar|happy\s+lemon|tp\s+tea|feng\s+cha|chicha\s+san\s+chen|"
    r"kung\s+fu\s+tea|7\s+leaves|sunright\s+tea|coco\s+fresh|chatime|"
    r"teaspoon|ding\s+tea|xing\s+fu\s+tang|moge\s+tee|vivi\s+bubble|t4\b|asha\s+tea)\b|"
    r"^the\s+alley\b|"
    r"(?:喜茶|贡茶|貢茶|吃茶三千|老虎堂|一芳)",
    re.I,
)
_TEA_HOUSE_RE = re.compile(
    r"\b(tea\s+house|tea\s+room|teahouse|matcha\s+(?:cafe|bar|house)|nana'?s\s+green\s+tea|"
    r"teavana|lupicia|david'?s\s+tea|harney\s*(?:&|and)\s*sons|cha\s+house)\b",
    re.I,
)
_BAKERY_BRAND_RE = re.compile(
    r"\b(paris\s+baguette|tous\s+les\s+jours|85\s*°?\s*c(?:\s+bakery)?|sheng\s+kee|"
    r"boudin\b|tartine|levain\s+bakery|einstein\s+bros|bruegger'?s|noah'?s\s+bagels|"
    r"st[- ]viateur|ess[- ]a[- ]bagel|bakery|bakeshop|bagel\s+shop|bagels)\b",
    re.I,
)
_PATISSERIE_RE = re.compile(
    r"\b(patisserie|pâtisserie|lady\s+m\b|macaron|custom\s+cakes|cake\s+shop|mille\s+crepe)\b",
    re.I,
)
_COOKIES_CUPCAKES_RE = re.compile(
    r"\b(crumbl|insomnia\s+cookies|nothing\s+bundt|sprinkles\s+cupcakes|milk\s+bar|"
    r"mrs\.?\s+fields|schmackary|cookie\s+shop|cookies|cupcake|cupcakes)\b",
    re.I,
)
_DONUTS_RE = re.compile(
    r"\b(krispy\s+kreme|dunkin'?\b|shipley\s+do[- ]?nuts|voodoo\s+doughnut|duck\s+donuts|"
    r"winchell'?s|sidecar\s+doughnuts|blue\s+star\s+donuts|donut|donuts|doughnut|doughnuts)\b",
    re.I,
)
_ICE_CREAM_RE = re.compile(
    r"\b(baskin[- ]?robbins|cold\s+stone|ben\s*(?:&|and)\s*jerry'?s|haagen[- ]?dazs|"
    r"jeni'?s\s+splendid|salt\s*(?:&|and)\s*straw|handel'?s|graeter'?s|amorino|"
    r"van\s+leeuwen|rita'?s\s+italian\s+ice|paleteria|ice\s+cream|gelato|gelateria|sorbet)\b",
    re.I,
)
_FROYO_RE = re.compile(
    r"\b(yogurtland|pinkberry|menchie'?s|16\s+handles|red\s+mango|sweet\s*frog|tcby\b|"
    r"yogurt\s+park|uji\s+time|frozen\s+yogurt|froyo|shaved\s+ice|snow\s+ice|bingsoo|bingsu|kakigori)\b",
    re.I,
)
_SMOOTHIE_RE = re.compile(
    r"\b(jamba(?:\s+juice)?|smoothie\s+king|tropical\s+smoothie|pressed\s+juicery|"
    r"juice\s+press|nekter|playa\s+bowls|oakberry|vitality\s+bowls|robeks|bambu\b|"
    r"smoothie|juicery|juice\s+bar|acai\s+bowl)\b",
    re.I,
)
_DESSERT_CREPERIE_RE = re.compile(
    r"\b(auntie\s+anne'?s|wetzel'?s\s+pretzels|cinnabon|beard\s+papa'?s|creperie|"
    r"churro|taiyaki|dessert\s+(?:shop|bar|house)|pretzel\s+shop)\b",
    re.I,
)
_CHOCOLATE_CANDY_RE = re.compile(
    r"\b(see'?s\s+candies|godiva|ghirardelli|lindt|kilwins|rocky\s+mountain\s+chocolate|"
    r"it'?sugar|lolli\s+(?:&|and)\s+pops|chocolatier|chocolate\s+shop|confectionery|candy\s+store)\b",
    re.I,
)
_ROASTER_ESPRESSO_RE = re.compile(
    r"\b(blue\s+bottle|intelligentsia|stumptown|verve\s+coffee|la\s+colombe|sightglass|"
    r"philz|counter\s+culture|equator\s+coffees|ritual\s+coffee|onyx\s+coffee|"
    r"roaster|roasters|roastery|espresso\s+bar)\b",
    re.I,
)
_COFFEE_SHOP_RE = re.compile(
    r"\b(starbucks|peet'?s|dutch\s+bros|caribou\s+coffee|tim\s+hortons|blank\s+street|"
    r"gregorys\s+coffee|coffee\s+bean\s*(?:&|and)\s*tea|scooter'?s\s+coffee|7\s+brew|"
    r"compass\s+coffee|caffe\s+nero|coffee\s+shop|coffeehouse|coffee\s+house)\b",
    re.I,
)


# ---------------------------------------------------------------------------
# Internal Food Subtype Classifier (Shared Across OSM / Overture / Foursquare)
# ---------------------------------------------------------------------------

def _classify_meal_cuisine(text: str, name_low: str, is_fast_food_tag: bool = False) -> tuple[int, int | None, bool]:
    """
    Map combined cuisine/category/name signal inside `food.meals` to `(code, secondary_code, is_generic)`.
    """
    combined = f"{text} {name_low}".strip()

    if re.search(r"\b(food[_\s]+court|college[_\s]+cafeteria|dining[_\s]+(?:hall|commons)|cafeteria|student[_\s]+dining)\b", combined):
        return 129, None, False
    if re.search(r"\b(food[_\s]+truck|food[_\s]+stand|street[_\s]+food|night[_\s]+market|cart)\b", combined):
        return 130, None, False

    # Ramen / Udon / Soba / Noodle houses (check before generic Japanese/Chinese)
    if re.search(r"\b(ramen|udon|soba|tsukemen|mazesoba|ippudo|marugame|ichiran|santouka|noodle[_\s]*(?:house|bar|shop|restaurant)|noodles)\b", combined):
        if not re.search(r"\b(pho|vietnamese)\b", combined):
            return 113, None, False

    if re.search(r"\b(vietnamese|pho\b|banh[_\s]*mi|vermicular|bun[_\s]+bo)\b", combined):
        return 117, None, False
    if re.search(r"\b(thai|pad[_\s]+thai)\b", combined):
        return 116, None, False
    if re.search(r"\b(korean|k[-_\s]*bbq|bibimbap|kimchi|bonchon|bb\.q\s+chicken|soondubu|tofu[_\s]+house)\b", combined):
        return 114, None, False
    if re.search(r"\b(sushi|japanese|izakaya|hibachi|teppanyaki|teriyaki|omakase|tempura|yakitori|katsu|donburi|gyudon|shabu|sukiyaki|yoshoku|nabe)\b", combined):
        return 112, None, False
    if re.search(r"\b(chinese|szechuan|sichuan|cantonese|dim[_\s]*sum|dumpling|xiao[_\s]*long|hot[_\s]*pot|hotpot|taiwanese|hunan|shanghainese|fujian|hakka|xinjiang|peking[_\s]+duck|cha[_\s]+chaan[_\s]+teng|hong[_\s]+kong|panda\s+express|din\s+tai\s+fung|wok)\b", combined):
        return 111, None, False
    if re.search(r"\b(filipino|malaysian|malay|indonesian|singaporean|burmese|cambodian|laotian|southeast[_\s]+asian|jollibee)\b", combined):
        return 118, None, False
    if re.search(r"\b(indian|south[_\s]+asian|pakistani|bangladeshi|nepalese|nepali|sri[_\s]+lankan|tibetan|himalayan|bengali|indo[_\s]+chinese|chaat|dosa|tandoori|curry[_\s]+house|biryani)\b", combined):
        return 119, None, False
    if re.search(r"\b(asian[_\s]+fusion|pan[_\s]+asian|asian_restaurant|\basian\b|mongolian)\b", combined):
        return 115, None, False

    if re.search(r"\b(pizza|pizzeria|pie\s+pizzeria|domino'?s|papa\s+john'?s|pizza\s+hut|little\s+caesars|blaze\s+pizza|mod\s+pizza)\b", combined):
        return 106, None, False
    if re.search(r"\b(mexican|taco|tacos|taqueria|burrito|tex[-_\s]*mex|quesadilla|birria|chipotle|qdoba|taco\s+bell|del\s+taco|moe'?s\s+southwest|el\s+pollo\s+loco|baja\s+fresh|rubio'?s)\b", combined):
        return 109, None, False
    if re.search(r"\b(latin[_\s]+american|south[_\s]+american|central[_\s]+american|caribbean|cuban|peruvian|brazilian|churrascaria|colombian|venezuelan|salvadoran|puerto[_\s]+rican|dominican|jamaican|argentin\w*|ecuadorian|guatemalan|honduran|nicaraguan|haitian|bolivian|chilean|uruguayan|paraguayan|trinidadian|empanada|arepa|pupuseria)\b", combined):
        return 110, None, False

    if re.search(r"\b(middle[_\s]+eastern|halal|shawarma|falafel|kebab|kabob|doner|lebanese|persian|iranian|turkish|syrian|israeli|egyptian|arabian|afghan\w*|yemen\w*|kurdish|uzbek|halal\s+guys|naf\s+naf)\b", combined):
        return 121, None, False
    if re.search(r"\b(mediterranean|greek|gyro|gyros|souvlaki|cava\b)\b", combined):
        return 120, None, False

    if re.search(r"\b(italian|trattoria|osteria|pasta|olive\s+garden|maggiano|carrabba|vapiano|eataly)\b", combined):
        return 122, None, False
    if re.search(r"\b(french|bistro|brasserie|spanish|tapas|paella|german|bavarian|british|english|irish[_\s]+restaurant|scottish|polish|russian|ukrainian|eastern[_\s]+european|european|portuguese|iberian|basque|catalan|belgian|austrian|swiss|scandinavian|swedish|hungarian|romanian|georgian|armenian|caucasian|fondue)\b", combined):
        return 123, None, False

    if re.search(r"\b(ethiopian|african|west[_\s]+african|nigerian|senegalese|moroccan|eritrean|somali|mauritian|south[_\s]+african)\b", combined):
        return 128, None, False

    if re.search(r"\b(poke|hawaiian|polynesian|l&l\s+hawaiian|sweetgreen|chopt|just\s+salad|tender\s+greens|salad|vegan|vegetarian|plant[-_\s]*based|gluten[-_\s]*free|health[_\s]+food[_\s]+restaurant|raw[_\s]+food)\b", combined):
        return 127, None, False

    if re.search(r"\b(burger|burgers|hamburger|hot[_\s]*dog|top\s+dog|shake\s+shack|five\s+guys|in[-_\s]*n[-_\s]*out|wendy'?s|mcdonald'?s|burger\s+king|whataburger|culver'?s|smashburger|habit\s+burger|carl'?s\s+jr|hardee'?s|jack\s+in\s+the\s+box|white\s+castle|checkers|rally'?s|sonic\s+drive|steak\s*'?\s*n\s+shake|wienerschnitzel)\b", combined):
        sec = 162 if re.search(r"\b(ice[_\s]+cream|custard|dairy\s+queen|culver)\b", combined) else None
        return 107, sec, False

    if re.search(r"\b(chicken|wings|fried[_\s]+chicken|chick[-_\s]*fil[-_\s]*a|popeyes|kfc\b|raising\s+cane'?s|wingstop|buffalo\s+wild\s+wings|zaxby'?s|bojangles|church'?s\s+chicken|dave'?s\s+hot\s+chicken|pollo\s+campero|slim\s+chickens)\b", combined):
        return 108, None, False

    if re.search(r"\b(deli|delicatessen|sandwich|sandwiches|sub\b|subs\b|hoagie|panini|cheesesteak|subway\b|jersey\s+mike'?s|jimmy\s+john'?s|potbelly|firehouse\s+subs|which\s+wich|penn\s+station|mcalister'?s|jason'?s\s+deli|panera|pret\s+a\s+manger|au\s+bon\s+pain|schlotzsky|capriotti|ike'?s\s+love|mendocino\s+farms|wrap)\b", combined):
        sec = 160 if "panera" in combined or "au bon pain" in combined else None
        return 105, sec, False

    if re.search(r"\b(barbecue|bbq|smokehouse|southern|soul[_\s]+food|cajun|creole|comfort[_\s]+food)\b", combined):
        return 124, None, False

    if re.search(r"\b(seafood|fish[_\s]+and[_\s]+chips|lobster|oyster|crab|clam|poke\s+bar|red\s+lobster|long\s+john\s+silver|legal\s+sea\s+foods|bonefish)\b", combined):
        return 125, None, False

    if re.search(r"\b(steakhouse|steak[_\s]*house|steak\b|gastropub|bar[_\s]+and[_\s]+grill|chophouse|texas\s+roadhouse|outback\s+steakhouse|longhorn|ruth'?s\s+chris|applebee'?s|chili'?s|tgi\s+friday)\b", combined):
        sec = 523 if re.search(r"\b(gastropub|bar[_\s]+and[_\s]+grill)\b", combined) else None
        return 126, sec, False

    if re.search(r"\b(diner|waffle\s+house|denny'?s|huddle\s+house|johnny\s+rockets)\b", combined):
        return 103, None, False

    if re.search(r"\b(breakfast|brunch|pancake|ihop\b|first\s+watch|snooze\b|another\s+broken\s+egg|omelette|waffle[_\s]+restaurant)\b", combined):
        return 104, None, False

    if re.search(r"\b(american|new[_\s]+american|soup|chili|poutine|mac[_\s]+and[_\s]+cheese|buffet|kosher|jewish|canadian|australian|international|molecular|dinner[_\s]+theater)\b", combined):
        sec = 522 if "dinner_theater" in combined or "dinner theater" in combined else None
        return 101, sec, False

    if is_fast_food_tag or re.search(r"\bfast[_\s]+food\b", combined):
        return 102, None, True

    return 101, None, True


def _classify_food_signal(
    tag_signal: str,
    name: str,
    is_meal_hint: bool,
    is_fast_food: bool = False,
) -> TaxonomyMatch:
    """
    Unified food-domain disambiguator handling coffee, boba, bakeries, sweets,
    and 30 meal cuisines while respecting classic diner/HK-cafe exceptions.
    """
    name_fold = _ascii_lower(name)
    sig_raw = _ascii_lower(tag_signal)
    # Strip generic FSQ parent label so it never leaks tea house or coffee into children
    sig_fold = sig_raw.replace("cafe, coffee, and tea house", " ").strip()
    combined = f"{sig_fold} {name_fold}".strip()

    # 1. Diner / Cha Chaan Teng / Waffle House / IHOP exceptions stay in `food.meals`
    if _DINER_EXCEPTION_RE.search(name_fold) or "hong_kong_style_cafe" in sig_fold or "cha chaan teng" in sig_fold:
        if "hong_kong" in combined or "cha chaan" in combined:
            return _make_match(111)
        if re.search(r"\b(ihop|pancake)\b", name_fold):
            return _make_match(104)
        return _make_match(103)

    # 2. Boba & Tea Houses (check raw `name` too for CJK boba chains like 喜茶 / 贡茶)
    is_nutrition_club = bool(
        re.search(r"\b(nutrition\b|nutrition\s+club|loaded\s+tea|shake\s+bar|herbalife)\b", name_fold)
        and not re.search(r"\b(boba|bubble\s+tea)\b", name_fold)
    )
    if not is_nutrition_club:
        if _BOBA_RE.search(name) or _BOBA_RE.search(combined) or "bubble_tea" in sig_fold:
            sec = 140 if ("coffee" in sig_fold or "coffee" in name_fold) else None
            return _make_match(150, secondary_code=sec)
        has_tea_drinks_ctx = (
            "amenity=cafe" in sig_raw
            or "drink" in sig_fold
            or "cafe" in sig_fold
            or re.search(r"\b(tea\s+room|tea\s+house|teahouse|matcha|chai|boba|bubble|cafe|drinks?|bar)\b", combined)
        )
        if _TEA_HOUSE_RE.search(combined):
            return _make_match(151)
        if sig_fold in {"tea_room", "tea_house"}:
            return _make_match(151)
        if sig_fold in {"shop=tea", "tea"} and has_tea_drinks_ctx:
            return _make_match(151)

    # 3. Sweets, Bakeries, Ice Cream, Donuts, Smoothies (before generic cafe/restaurant)
    if _PATISSERIE_RE.search(combined) or "patisserie" in sig_fold or "shop=pastry" in sig_fold or sig_fold == "pastry":
        return _make_match(161)

    if _COOKIES_CUPCAKES_RE.search(combined) or "cupcake" in sig_fold or "cookie" in sig_fold:
        return _make_match(165)

    if _DONUTS_RE.search(combined) or "donut" in sig_fold:
        sec = 140 if ("coffee" in combined or "dunkin" in name_fold) else None
        return _make_match(164, secondary_code=sec)

    if _FROYO_RE.search(combined) or "frozen_yogurt" in sig_fold or "shaved_ice" in sig_fold:
        return _make_match(163)

    # Check burger+ice-cream chains (Dairy Queen, Culver's, Freddy's) before pure ice cream
    if re.search(r"\b(burger|dairy\s+queen|culver'?s|freddy'?s|braum'?s)\b", combined) and (
        "burger" in sig_fold or re.search(r"\b(dairy\s+queen|culver'?s|freddy'?s)\b", name_fold)
    ):
        return _make_match(107, secondary_code=162)

    if _ICE_CREAM_RE.search(combined) or "ice_cream" in sig_fold or "gelato" in sig_fold:
        return _make_match(162)

    if _CHOCOLATE_CANDY_RE.search(combined) or "chocolate" in sig_fold or "confectionery" in sig_fold or "candy" in sig_fold:
        return _make_match(168)

    if _BAKERY_BRAND_RE.search(name_fold) or (
        re.search(r"\b(bakery|bagel_shop|bagel)\b", sig_fold) and not re.search(r"\b(deli|sandwich)\b", sig_fold)
    ):
        sec = 140 if ("cafe" in combined or "coffee" in combined or "85c" in name_fold or "paris baguette" in name_fold) else None
        return _make_match(160, secondary_code=sec)

    if _SMOOTHIE_RE.search(combined) or "smoothie" in sig_fold or "juice" in sig_fold or "acai" in sig_fold:
        return _make_match(166)

    if _DESSERT_CREPERIE_RE.search(combined) or any(
        w in sig_fold for w in ("dessert", "creperie", "pretzel", "waffle_shop", "pie_shop", "churro", "snack_place", "milkshake")
    ):
        return _make_match(167)

    # 4. Coffee & Study Cafes (unless explicit meal restaurant cuisine overrides generic "cafe" word in name)
    is_explicit_meal_cuisine = bool(
        re.search(
            r"\b(diner|breakfast_and_brunch|american_restaurant|chinese_restaurant|vietnamese_restaurant|"
            r"mexican_restaurant|italian_restaurant|thai_restaurant|indian_restaurant|pizza|ramen|sushi)\b",
            sig_fold,
        )
    )
    if not is_explicit_meal_cuisine:
        if _ROASTER_ESPRESSO_RE.search(combined) or "coffee_roaster" in sig_fold:
            return _make_match(141)
        if _COFFEE_SHOP_RE.search(combined) or "coffee_shop" in sig_fold or "shop=coffee" in sig_fold or sig_fold == "coffee":
            return _make_match(140)
        if not is_meal_hint and re.search(r"\b(cafe|caff[e]|cat_cafe|pet_caf|internet_cafe|study)\b", combined):
            is_gen = not bool(re.search(r"\b(study|cat|pet|internet|board\s+game)\b", combined))
            return _make_match(142, is_generic=is_gen)

    # 5. Meal restaurants (`101..130`)
    meal_code, sec_code, is_gen = _classify_meal_cuisine(sig_fold, name_fold, is_fast_food_tag=is_fast_food)
    return _make_match(meal_code, secondary_code=sec_code, is_generic=is_gen)


def _classify_grocery_by_name_and_hint(
    hint: str,
    name: str,
    is_fuel: bool = False,
    is_conv_tag: bool = False,
) -> TaxonomyMatch | None:
    """Classify a grocery/market/convenience/fuel record into `201..222`."""
    name_fold = _ascii_lower(name)
    hint_fold = _ascii_lower(hint)
    hint_clean = hint_fold.replace("_", " ")
    combined = f"{hint_clean} {name_fold}".strip()

    # Reject non-grocery junk (flea markets, flower markets, smoke/vape/CBD/kratom/cannabis/supplements/vitamins)
    if any(bad in hint_clean for bad in ("flea market", "flower market", "florist")):
        return None
    if re.search(r"\b(flea\s+market|flower\s+market)\b", name_fold):
        return None
    if re.search(
        r"\b(smoke\s+shop|vape|tobacco|cigar|hookah|cbd\b|kratom|head\s+shop|dispensary|cannabis|"
        r"adult\s+novelty|enhancement|supplements?|nutrition\s+store|sports\s+nutrition|vitamin\s+shoppe|gnc\b)\b",
        combined,
    ):
        return None

    # Drop parking garages / tire / auto repair falsely tagged with fuel/gas
    is_fuel_brand = bool(_FUEL_BRAND_RE.search(name_fold) or _CONVENIENCE_CHAIN_RE.search(name_fold))
    if _AUTO_PARKING_REJECT_RE.search(name_fold) and not is_fuel_brand and not re.search(
        r"\b(gas|gasoline|convenience|mini\s*mart|food\s*mart|grocery|supermarket|bodega)\b", name_fold
    ):
        return None

    # Fuel / gas stations
    if is_fuel or "gas station" in hint_clean or "fueling station" in hint_clean or "fuel station" in hint_clean or _FUEL_BRAND_RE.search(name_fold):
        return _make_match(222)

    # Liquor / wine / beer stores operate as convenience / beverage stores in this domain
    if re.search(r"\b(liquor|spirits|wine(?:\s+and\s+spirits)?|beer)\b", combined) and not re.search(
        r"\b(supermarket|supermercado|grocery)\b", combined
    ):
        return _make_match(220)

    # Known convenience chains (7-Eleven, Circle K, Wawa, Stewart's, etc.)
    if _CONVENIENCE_CHAIN_RE.search(name_fold):
        return _make_match(220)

    # Full-line supermarket chains take priority (Trader Joe's, Whole Foods, Safeway, Kroger, Aldi, Publix, H-E-B, etc.)
    if _SUPERMARKET_CHAIN_RE.search(name_fold):
        return _make_match(201)

    # Ethnic / specialty / organic / farm markets (evaluated BEFORE generic convenience tag so immigrant grocers route cleanly)
    if _ASIAN_MARKET_RE.search(combined) or _has_cjk(name):
        return _make_match(210)
    if _INDIAN_MARKET_RE.search(combined):
        return _make_match(212)
    if _LATINO_MARKET_RE.search(combined):
        return _make_match(211)
    if _SPECIALTY_MARKET_RE.search(combined):
        return _make_match(216)
    if _ORGANIC_MARKET_RE.search(combined) or "organic" in hint_clean or "health food" in hint_clean or "health market" in hint_clean:
        return _make_match(213)

    if re.search(
        r"\b(farmers?\s+market|marketplace|farm\s+stand|farm\s+market|produce\s+market|produce\s+store|fruit\s+and\s+vegetable|greengrocer|shop=farm)\b",
        combined,
    ) or hint_fold in {"shop=farm", "farm"}:
        return _make_match(214)

    if re.search(
        r"\b(butcher|meat\s+market|seafood(?:\s+market)?|fish\s+market|fishmonger|cheese(?:\s+shop)?|greengrocer|spices?|herb\s+and\s+spice|olive\s+oil|pasta\s+store|specialty\s+foods?|imported\s+food)\b",
        combined,
    ):
        return _make_match(215)

    if _BODEGA_RE.search(combined):
        return _make_match(221)

    # Explicit convenience tag check
    if is_conv_tag or "convenience" in hint_clean:
        return _make_match(220)

    # Require a supermarket signal for 201:
    # OSM/ATP `shop=supermarket`, FSQ "Supermarket" leaf (or id 52f2ab2ebcbc57f1066b8b46),
    # Overture `supermarket`, `_SUPERMARKET_CHAIN_RE`, or name contains supermarket/supermercado/co-op.
    has_supermarket_signal = (
        "shop=supermarket" in hint_fold
        or hint_clean == "supermarket"
        or "supermarket" in hint_clean
        or _SUPERMARKET_CHAIN_RE.search(name_fold) is not None
        or re.search(r"\b(supermarket|supermercado|super\s+market|food\s+co[- ]?op|co[- ]?op\s+market|cooperative)\b", name_fold) is not None
    )

    if has_supermarket_signal:
        is_known_chain = _SUPERMARKET_CHAIN_RE.search(name_fold) is not None
        return _make_match(201, is_generic=not is_known_chain)

    # Otherwise default to 220 convenience with is_generic=True so it does not demote genuine supermarkets
    return _make_match(220, is_generic=True)


def _check_high_priority_brand_overrides(name: str) -> TaxonomyMatch | None:
    """
    Brand-level safety overrides that prevent cross-domain mis-tagging (e.g. Walgreens/CVS
    tagged as grocery, Target Optical tagged as department store, standalone Target tagged
    as supermarket, or climbing/bouldering gyms tagged as generic gyms).
    """
    if not name:
        return None
    name_fold = _ascii_lower(name)

    if _OPTICIAN_RE.search(name_fold):
        return _make_match(312)
    if _URGENT_CARE_RE.search(name_fold):
        return _make_match(310)
    if _PHARMACY_CHAIN_RE.search(name_fold):
        return _make_match(301, secondary_code=220)
    if _STANDALONE_TARGET_RE.match(name_fold):
        sec = 201 if ("supertarget" in name_fold or "super target" in name_fold or "grocery" in name_fold) else None
        return _make_match(706, secondary_code=sec)
    if _GENERAL_MERCH_BRAND_RE.search(name_fold):
        return _make_match(706)
    return None


# ---------------------------------------------------------------------------
# Public Cross-Source Classifiers
# ---------------------------------------------------------------------------

def classify_osm_tags(tags: Mapping[str, Any], name: str = "") -> TaxonomyMatch | None:
    """
    Classify an OpenStreetMap or AllThePlaces tag dictionary into a canonical 3-level `TaxonomyMatch`,
    or `None` if the feature falls outside the 7 walkability domains or is B2B/practitioner noise.
    """
    if not tags and not name:
        return None

    def _t(key: str) -> str:
        val = tags.get(key)
        return str(val).strip() if val is not None else ""

    eff_name = (name or _t("name") or _t("brand") or "").strip()
    name_fold = _ascii_lower(eff_name)

    # Reject explicitly disused / abandoned / construction features
    if any(k.startswith(("disused:", "abandoned:", "demolished:", "was:")) for k in tags) and not (
        _t("amenity") or _t("shop") or _t("railway") or _t("highway") or _t("leisure") or _t("tourism") or _t("healthcare")
    ):
        return None

    if _SBA_LOAN_NAME_RE.search(eff_name):
        return None
    is_known_club = bool(re.search(r"\b(costco|bj'?s|sam'?s\s+club)\b", name_fold))
    if not is_known_club and _WHOLESALE_MANUFACTURING_RE.search(name_fold):
        return None
    if _NON_RETAIL_NAME_REJECT_RE.search(name_fold):
        if not (re.search(r"\bchurch\s+street\b", name_fold) and re.search(r"\b(cafe|bistro|diner|kitchen|bakery|restaurant)\b", name_fold)):
            return None

    am = _t("amenity").lower()
    sh = _t("shop").lower()
    primary_tag = _t("primary_tag").lower()
    if not am and primary_tag.startswith("amenity="):
        am = primary_tag.split("=", 1)[1].strip()
    if not sh and primary_tag.startswith("shop="):
        sh = primary_tag.split("=", 1)[1].strip()

    cuisine = _t("cuisine").lower()
    brand = _t("brand")
    operator = _t("operator")
    origin = _t("origin").lower()
    railway = _t("railway").lower()
    station = _t("station").lower()
    pub_trans = _t("public_transport").lower()
    highway = _t("highway").lower()
    leisure = _t("leisure").lower()
    sport = _t("sport").lower()
    tourism = _t("tourism").lower()
    healthcare = _t("healthcare").lower()
    craft = _t("craft").lower()
    natural = _t("natural").lower()
    place = _t("place").lower()

    full_label_name = f"{eff_name} {brand}".strip() if brand and brand.lower() not in eff_name.lower() else eff_name

    # 1. Compound fuel + convenience check MUST precede brand/shop checks
    if am == "fuel":
        return _make_match(222)
    if am == "charging_station":
        return None

    # 2. Transit (`4xx`) — check before retail/brand rules so "Target Field Station" stays transit!
    if railway in {"subway_entrance"} or station == "subway" or _t("subway").lower() == "yes":
        return _make_match(401)
    if railway == "tram_stop" or station in {"light_rail", "tram"} or _t("light_rail").lower() == "yes" or _t("tram").lower() == "yes":
        return _make_match(402)
    if railway in {"station", "halt"} or (pub_trans == "station" and _t("train").lower() == "yes"):
        if _SUBWAY_METRO_RE.search(f"{full_label_name} {operator} {_t('network')}"):
            return _make_match(401)
        if _LIGHT_RAIL_RE.search(f"{full_label_name} {operator} {_t('network')}"):
            return _make_match(402)
        return _make_match(403)
    if am == "ferry_terminal" or _t("ferry").lower() == "yes":
        return _make_match(421)
    if am == "bicycle_rental":
        return _make_match(420)
    if am == "bus_station" or (pub_trans == "station" and _t("bus").lower() == "yes"):
        return _make_match(410)
    if highway == "bus_stop" or (pub_trans in {"platform", "stop_position"} and _t("bus").lower() != "no"):
        if _CAMPUS_SHUTTLE_RE.search(f"{full_label_name} {operator} {_t('network')}"):
            return _make_match(412)
        return _make_match(411)

    # 3. High-priority cross-domain brand overrides (Walgreens/CVS, Target, Target Optical, Urgent Care)
    brand_override = _check_high_priority_brand_overrides(full_label_name)
    if brand_override is not None:
        return brand_override

    # 4. Health & Pharmacy (`3xx`)
    if am == "pharmacy" or healthcare == "pharmacy" or sh in {"chemist", "pharmacy"}:
        sec = 220 if sh == "convenience" else None
        return _make_match(301, secondary_code=sec)
    if sh == "optician" or healthcare == "optometrist":
        return _make_match(312)
    if healthcare == "urgent_care" or _t("urgent_care").lower() == "yes":
        return _make_match(310)
    if am in {"doctors", "dentist", "veterinary"} or healthcare in {
        "doctor", "dentist", "chiropractor", "psychotherapist", "physiotherapist", "laboratory", "alternative"
    }:
        if _URGENT_CARE_RE.search(full_label_name):
            return _make_match(310)
        if _CAMPUS_CLINIC_RE.search(f"{full_label_name} {operator}"):
            return _make_match(311)
        return None
    if am in {"clinic", "hospital"} or healthcare in {"clinic", "hospital", "centre"}:
        if _B2B_PRACTITIONER_NAME_RE.search(full_label_name) or _INDIVIDUAL_DOCTOR_TITLE_RE.search(full_label_name):
            return None
        if _URGENT_CARE_RE.search(full_label_name):
            return _make_match(310)
        return _make_match(311)

    # 5. Grocery & Markets (`2xx`)
    if sh in {"convenience", "kiosk"}:
        return _classify_grocery_by_name_and_hint(f"{sh} {origin}", full_label_name, is_conv_tag=True)
    if sh in {
        "supermarket", "grocery", "greengrocer", "health_food", "organic",
        "butcher", "seafood", "fishmonger", "cheese", "spices", "farm", "pasta", "olive_oil",
    } or am == "marketplace":
        hint_parts = [sh or am, origin, cuisine]
        if _t("organic").lower() == "only":
            hint_parts.append("organic")
        return _classify_grocery_by_name_and_hint(" ".join(hint_parts), full_label_name)

    # 6. Fitness (`6xx`)
    if leisure in {"fitness_centre", "sports_centre", "swimming_pool", "fitness_station"} or sport in {
        "climbing", "yoga", "pilates", "fitness", "swimming",
    }:
        fit_text = f"{full_label_name} {sport} {leisure}"
        if sport == "climbing" or _CLIMBING_RE.search(fit_text):
            return _make_match(602)
        if sport in {"yoga", "pilates"} or _YOGA_PILATES_RE.search(fit_text):
            return _make_match(603)
        if leisure == "swimming_pool" or sport == "swimming" or _REC_POOL_RE.search(fit_text):
            return _make_match(604)
        if leisure == "sports_centre" and not _GYM_BRAND_RE.search(full_label_name):
            return _make_match(604)
        is_gen = not bool(_GYM_BRAND_RE.search(full_label_name))
        return _make_match(601, is_generic=is_gen)

    # 7. Third Places (`5xx`)
    if am in {"bar", "pub", "biergarten", "nightclub"} or craft in {"brewery", "winery", "distillery", "cider"}:
        return _make_match(523)
    if am == "library":
        lib_ctx = f"{full_label_name} {operator} {_t('operator:type')}".lower()
        if any(w in lib_ctx for w in ("university", "college", "campus", "undergraduate", "law library", "medical library", "science library", "engineering library", "transportation library", "memorial library", "humanities library", "fine arts library", "architecture library", "music library")):
            return _make_match(502)
        return _make_match(501)
    if sh in {"books", "comic"}:
        return _make_match(503)
    if tourism in {"museum", "gallery"} or am == "arts_centre":
        return _make_match(504)
    if leisure in {"park", "garden", "dog_park", "nature_reserve"}:
        return _make_match(510)
    if highway == "trailhead" or natural == "beach" or tourism == "viewpoint" or _t("man_made").lower() == "pier":
        return _make_match(511)
    if place == "square" or (am == "community_centre" and re.search(r"\b(union|student\s+center|commons|quad|plaza)\b", name_fold)):
        return _make_match(512)
    if am == "cinema":
        return _make_match(520)
    if leisure in {"bowling_alley", "amusement_arcade", "escape_game", "miniature_golf", "hackerspace"} or sport == "billiards":
        return _make_match(521)
    if am in {"theatre", "concert_hall", "music_venue"}:
        return _make_match(522)

    # 8. Daily Essentials (`7xx`)
    if sh in {"laundry", "dry_cleaning", "tailor"}:
        return _make_match(701)
    if sh in {"hairdresser", "barber"}:
        return _make_match(702)
    if am in {"post_office", "parcel_locker"} or sh == "copyshop":
        return _make_match(703)
    if am in {"bank", "atm"}:
        return _make_match(704)
    if sh in {"hardware", "doityourself", "stationery", "bicycle", "electronics", "computer", "mobile_phone", "art", "craft"}:
        return _make_match(705)
    if sh in {"department_store", "variety_store", "general", "wholesale"}:
        if sh == "wholesale" and not bool(re.search(r"\b(costco|bj'?s|sam'?s\s+club)\b", name_fold)):
            if _WHOLESALE_MANUFACTURING_RE.search(name_fold):
                return None
        return _make_match(706)

    # 9. Food & Drink (`1xx`)
    food_amenities = {"restaurant", "fast_food", "cafe", "food_court", "ice_cream", "juice_bar", "canteen"}
    food_shops = {
        "bakery", "pastry", "tea", "coffee", "bubble_tea", "deli", "bagel",
        "frozen_yogurt", "confectionery", "chocolate", "donuts", "cupcake",
        "ice_cream", "dessert", "dairy", "pretzel",
    }
    if am in food_amenities or sh in food_shops:
        if am == "food_court":
            return _make_match(129)
        if sh == "deli" and not _BAKERY_BRAND_RE.search(name_fold):
            return _make_match(105)
        sig_parts = [
            f"amenity={am}" if am else "",
            f"shop={sh}" if sh else "",
            cuisine.replace(";", " "),
        ]
        is_meal = am in {"restaurant", "fast_food", "canteen"}
        return _classify_food_signal(" ".join(p for p in sig_parts if p), full_label_name, is_meal_hint=is_meal, is_fast_food=(am == "fast_food"))

    return None


# Exact Overture `primary_category` lookup table for O(1) classification on hot paths
_OVERTURE_EXACT_MAP: Mapping[str, tuple[int, int | None]] = {
    # Food - Coffee & Boba & Sweet
    "coffee_shop": (140, None),
    "coffee_roastery": (141, None),
    "cafe": (142, None),
    "cat_cafe": (142, None),
    "internet_cafe": (142, None),
    "bubble_tea_shop": (150, None),
    "tea_room": (151, None),
    "tea_house": (151, None),
    "bakery": (160, None),
    "bagel_shop": (160, None),
    "patisserie_cake_shop": (161, None),
    "custom_cakes_shop": (161, None),
    "pastry_shop": (161, None),
    "macaron_shop": (161, None),
    "ice_cream_shop": (162, None),
    "gelato_shop": (162, None),
    "frozen_yogurt_shop": (163, None),
    "shaved_ice_shop": (163, None),
    "donut_shop": (164, None),
    "muffin_shop": (160, None),
    "cupcake_shop": (165, None),
    "cookie_shop": (165, None),
    "milk_bar": (165, None),
    "smoothie_juice_bar": (166, None),
    "juice_bar": (166, None),
    "acai_bowls": (166, None),
    "dessert_shop": (167, None),
    "creperie": (167, None),
    "pretzel_shop": (167, None),
    "pie_shop": (167, None),
    "waffle_shop": (167, None),
    "churro_shop": (167, None),
    "candy_store": (168, None),
    "chocolatier": (168, None),
    # Food - Meals
    "diner": (103, None),
    "breakfast_and_brunch_restaurant": (104, None),
    "pancake_house": (104, None),
    "waffle_restaurant": (104, None),
    "sandwich_shop": (105, None),
    "delicatessen": (105, None),
    "cheesesteak_restaurant": (105, None),
    "wrap_restaurant": (105, None),
    "pizza_restaurant": (106, None),
    "pizza_delivery_service": (106, None),
    "burger_restaurant": (107, None),
    "hot_dog_restaurant": (107, None),
    "chicken_restaurant": (108, None),
    "chicken_wings_restaurant": (108, None),
    "mexican_restaurant": (109, None),
    "taco_restaurant": (109, None),
    "texmex_restaurant": (109, None),
    "latin_american_restaurant": (110, None),
    "caribbean_restaurant": (110, None),
    "dominican_restaurant": (110, None),
    "cuban_restaurant": (110, None),
    "peruvian_restaurant": (110, None),
    "brazilian_restaurant": (110, None),
    "salvadoran_restaurant": (110, None),
    "jamaican_restaurant": (110, None),
    "colombian_restaurant": (110, None),
    "venezuelan_restaurant": (110, None),
    "puerto_rican_restaurant": (110, None),
    "ecuadorian_restaurant": (110, None),
    "argentine_restaurant": (110, None),
    "honduran_restaurant": (110, None),
    "empanada_restaurant": (110, None),
    "haitian_restaurant": (110, None),
    "nicaraguan_restaurant": (110, None),
    "guatemalan_restaurant": (110, None),
    "bolivian_restaurant": (110, None),
    "uruguayan_restaurant": (110, None),
    "central_american_restaurant": (110, None),
    "chilean_restaurant": (110, None),
    "south_american_restaurant": (110, None),
    "trinidadian_restaurant": (110, None),
    "paraguayan_restaurant": (110, None),
    "chinese_restaurant": (111, None),
    "dim_sum_restaurant": (111, None),
    "taiwanese_restaurant": (111, None),
    "dumpling_restaurant": (111, None),
    "cantonese_restaurant": (111, None),
    "sichuan_restaurant": (111, None),
    "shanghainese_restaurant": (111, None),
    "hong_kong_style_cafe": (111, None),
    "fujian_restaurant": (111, None),
    "hunan_restaurant": (111, None),
    "wok_restaurant": (111, None),
    "sushi_restaurant": (112, None),
    "japanese_restaurant": (112, None),
    "ramen_restaurant": (113, None),
    "korean_restaurant": (114, None),
    "asian_fusion_restaurant": (115, None),
    "asian_restaurant": (115, None),
    "pan_asian_restaurant": (115, None),
    "mongolian_restaurant": (115, None),
    "thai_restaurant": (116, None),
    "vietnamese_restaurant": (117, None),
    "filipino_restaurant": (118, None),
    "malaysian_restaurant": (118, None),
    "cambodian_restaurant": (118, None),
    "burmese_restaurant": (118, None),
    "indonesian_restaurant": (118, None),
    "southeast_asian_restaurant": (118, None),
    "singaporean_restaurant": (118, None),
    "laotian_restaurant": (118, None),
    "indian_restaurant": (119, None),
    "nepalese_restaurant": (119, None),
    "pakistani_restaurant": (119, None),
    "bangladeshi_restaurant": (119, None),
    "sri_lankan_restaurant": (119, None),
    "himalayan_restaurant": (119, None),
    "south_indian_restaurant": (119, None),
    "indo_chinese_restaurant": (119, None),
    "south_asian_restaurant": (119, None),
    "mediterranean_restaurant": (120, None),
    "greek_restaurant": (120, None),
    "middle_eastern_restaurant": (121, None),
    "halal_restaurant": (121, None),
    "lebanese_restaurant": (121, None),
    "turkish_restaurant": (121, None),
    "falafel_restaurant": (121, None),
    "afghani_restaurant": (121, None),
    "doner_kebab_restaurant": (121, None),
    "persian_restaurant": (121, None),
    "israeli_restaurant": (121, None),
    "egyptian_restaurant": (121, None),
    "syrian_restaurant": (121, None),
    "arabian_restaurant": (121, None),
    "uzbek_restaurant": (121, None),
    "yemenite_restaurant": (121, None),
    "kurdish_restaurant": (121, None),
    "italian_restaurant": (122, None),
    "french_restaurant": (123, None),
    "tapas_bar": (123, 523),
    "spanish_restaurant": (123, None),
    "portuguese_restaurant": (123, None),
    "german_restaurant": (123, None),
    "bistro": (123, None),
    "european_restaurant": (123, None),
    "georgian_restaurant": (123, None),
    "british_restaurant": (123, None),
    "eastern_european_restaurant": (123, None),
    "belgian_restaurant": (123, None),
    "russian_restaurant": (123, None),
    "ukrainian_restaurant": (123, None),
    "scandinavian_restaurant": (123, None),
    "polish_restaurant": (123, None),
    "armenian_restaurant": (123, None),
    "fondue_restaurant": (123, None),
    "irish_restaurant": (123, None),
    "brasserie": (123, None),
    "austrian_restaurant": (123, None),
    "basque_restaurant": (123, None),
    "swiss_restaurant": (123, None),
    "hungarian_restaurant": (123, None),
    "romanian_restaurant": (123, None),
    "catalan_restaurant": (123, None),
    "swedish_restaurant": (123, None),
    "iberian_restaurant": (123, None),
    "barbecue_restaurant": (124, None),
    "southern_american_restaurant": (124, None),
    "comfort_food_restaurant": (124, None),
    "cajun_and_creole_restaurant": (124, None),
    "soul_food": (124, None),
    "seafood_restaurant": (125, None),
    "fish_and_chips_restaurant": (125, None),
    "steakhouse": (126, None),
    "bar_and_grill_restaurant": (126, 523),
    "gastropub": (126, 523),
    "salad_bar": (127, None),
    "vegetarian_restaurant": (127, None),
    "vegan_restaurant": (127, None),
    "poke_restaurant": (127, None),
    "health_food_restaurant": (127, None),
    "hawaiian_restaurant": (127, None),
    "gluten_free_restaurant": (127, None),
    "live_and_raw_food_restaurant": (127, None),
    "polynesian_restaurant": (127, None),
    "african_restaurant": (128, None),
    "ethiopian_restaurant": (128, None),
    "moroccan_restaurant": (128, None),
    "west_african_restaurant": (128, None),
    "senegalese_restaurant": (128, None),
    "nigerian_restaurant": (128, None),
    "south_african_restaurant": (128, None),
    "food_court": (129, None),
    "cafeteria": (129, None),
    "food_truck_stand": (130, None),
    "street_vendor": (130, None),
    "dinner_theater": (101, 522),
    # Nightlife & Bars (`523`)
    "bar": (523, None),
    "cocktail_bar": (523, None),
    "sports_bar": (523, None),
    "lounge": (523, None),
    "brewery": (523, None),
    "wine_bar": (523, None),
    "pub": (523, None),
    "dive_bar": (523, None),
    "irish_pub": (523, None),
    "beer_bar": (523, None),
    "gay_bar": (523, None),
    "hookah_bar": (523, None),
    "winery": (523, None),
    "distillery": (523, None),
    "beer_garden": (523, None),
    "speakeasy": (523, None),
    "hotel_bar": (523, None),
    "tiki_bar": (523, None),
    "whiskey_bar": (523, None),
    "cigar_bar": (523, None),
    "sake_bar": (523, None),
    "airport_lounge": (523, None),
    "wine_tasting_room": (523, None),
    "piano_bar": (523, None),
    "drive_thru_bar": (523, None),
    "cidery": (523, None),
    "champagne_bar": (523, None),
    "nightclub": (523, None),
    "karaoke_bar": (523, None),
    "taproom": (523, None),
    "meadery": (523, None),
    "alcoholic_beverage_venue": (523, None),
    # Health (`3xx`)
    "pharmacy": (301, None),
    "drugstore": (301, 220),
    "urgent_care_clinic": (310, None),
    "walk_in_clinic": (310, None),
    "optician": (312, None),
    "eyewear_and_optician": (312, None),
    # Transit (`4xx`)
    "subway_station": (401, None),
    "metro_station": (401, None),
    "light_rail_station": (402, None),
    "tram_station": (402, None),
    "train_station": (403, None),
    "rail_station": (403, None),
    "bus_station": (410, None),
    "bus_stop": (411, None),
    "bike_rental": (420, None),
    "bicycle_sharing_location": (420, None),
    "ferry_terminal": (421, None),
    # Third Places (`5xx`)
    "library": (501, None),
    "public_library": (501, None),
    "bookstore": (503, None),
    "comic_books_store": (503, None),
    "museum": (504, None),
    "art_museum": (504, None),
    "art_gallery": (504, None),
    "cultural_center": (504, None),
    "park": (510, None),
    "botanical_garden": (510, None),
    "dog_park": (510, None),
    "nature_reserve": (510, None),
    "hiking_trail": (511, None),
    "trailhead": (511, None),
    "beach": (511, None),
    "plaza": (512, None),
    "cinema": (520, None),
    "movie_theater": (520, None),
    "drive_in_theater": (520, None),
    "arcade": (521, None),
    "bowling_alley": (521, None),
    "pool_hall": (521, None),
    "escape_rooms": (521, None),
    "miniature_golf_course": (521, None),
    "music_venue": (522, None),
    "concert_hall": (522, None),
    "theatre": (522, None),
    "performing_arts_venue": (522, None),
    "comedy_club": (522, None),
    # Fitness (`6xx`)
    "gym": (601, None),
    "fitness_center": (601, None),
    "health_club": (601, None),
    "rock_climbing_gym": (602, None),
    "climbing_gym": (602, None),
    "yoga_studio": (603, None),
    "pilates_studio": (603, None),
    "barre_studio": (603, None),
    "swimming_pool": (604, None),
    "recreation_center": (604, None),
    "sports_club_and_league": (604, None),
    # Essentials (`7xx`)
    "laundromat": (701, None),
    "dry_cleaning": (701, None),
    "laundry_services": (701, None),
    "tailor": (701, None),
    "barber": (702, None),
    "barber_shop": (702, None),
    "hair_salon": (702, None),
    "post_office": (703, None),
    "shipping_center": (703, None),
    "courier_and_delivery_services": (703, None),
    "printing_services": (703, None),
    "bank": (704, None),
    "credit_union": (704, None),
    "atm": (704, None),
    "bank_credit_union": (704, None),
    "hardware_store": (705, None),
    "home_improvement_store": (705, None),
    "office_equipment_store": (705, None),
    "stationery_store": (705, None),
    "bike_shop": (705, None),
    "electronics_store": (705, None),
    "mobile_phone_store": (705, None),
    "arts_and_crafts_store": (705, None),
    "department_store": (706, None),
    "discount_store": (706, None),
    "variety_store": (706, None),
    "general_merchandise_store": (706, None),
    "warehouse_store": (706, None),
}


def classify_overture(
    primary_category: str,
    hierarchy: Sequence[str] = (),
    name: str = "",
    *,
    basic_category: str = "",
) -> TaxonomyMatch | None:
    """
    Classify an Overture Maps Foundation place record into a canonical 3-level `TaxonomyMatch`,
    rejecting B2B services and individual practitioner offices (`None`).
    """
    prim = (primary_category or "").strip().lower()
    bas = (basic_category or "").strip().lower()
    hier = [str(h).strip().lower() for h in (hierarchy or ()) if h]
    eff_name = (name or "").strip()
    name_fold = _ascii_lower(eff_name)

    # Reject SBA loan records, wholesale/distribution, non-retail institutions, and corporate noise
    if _SBA_LOAN_NAME_RE.search(eff_name):
        return None
    is_known_club = bool(re.search(r"\b(costco|bj'?s|sam'?s\s+club)\b", name_fold))
    if not is_known_club and _WHOLESALE_MANUFACTURING_RE.search(name_fold):
        return None
    if _NON_RETAIL_NAME_REJECT_RE.search(name_fold):
        if not (re.search(r"\bchurch\s+street\b", name_fold) and re.search(r"\b(cafe|bistro|diner|kitchen|bakery|restaurant)\b", name_fold)):
            return None

    # 1. Explicit B2B / individual practitioner rejection on category
    if prim and _OVERTURE_REJECT_RE.search(prim):
        # Allow campus/student health centers even if tagged `medical_center`
        if _URGENT_CARE_RE.search(name_fold):
            return _make_match(310)
        if _CAMPUS_CLINIC_RE.search(name_fold):
            return _make_match(311)
        return None
    if any(_OVERTURE_REJECT_RE.search(h) for h in (prim, bas, *hier)):
        return None

    # Reject corporate/practitioner noise masquerading under generic categories
    if eff_name and _B2B_PRACTITIONER_NAME_RE.search(name_fold):
        if prim not in {"barber", "barber_shop", "hair_salon", "laundromat", "dry_cleaning"}:
            return None

    # 2. Transit (`4xx`) check first so station names never collide with retail brands
    if prim in {"subway_station", "metro_station", "light_rail_station", "tram_station", "train_station", "rail_station"}:
        if _SUBWAY_METRO_RE.search(name_fold):
            return _make_match(401)
        if _LIGHT_RAIL_RE.search(name_fold):
            return _make_match(402)
        code, sec = _OVERTURE_EXACT_MAP[prim]
        return _make_match(code, secondary_code=sec)
    if prim in {"bus_stop", "bus_station"}:
        if _CAMPUS_SHUTTLE_RE.search(name_fold):
            return _make_match(412)
        return _make_match(410 if prim == "bus_station" else 411)

    # 3. High-priority cross-domain brand overrides (Walgreens/CVS, Target, Target Optical)
    brand_override = _check_high_priority_brand_overrides(eff_name)
    if brand_override is not None:
        return brand_override

    # 4. Grocery / Convenience / Gas Station (`2xx`)
    if prim in {"gas_station", "fueling_station", "truck_stop"} or bas in {"gas_station", "fueling_station"}:
        is_fuel_brand = bool(_FUEL_BRAND_RE.search(name_fold) or _CONVENIENCE_CHAIN_RE.search(name_fold))
        if _AUTO_PARKING_REJECT_RE.search(name_fold) and not is_fuel_brand and not re.search(
            r"\b(gas|gasoline|convenience|mini\s*mart|food\s*mart|grocery|supermarket|bodega)\b", name_fold
        ):
            return None
        return _make_match(222)
    if prim == "convenience_store" or bas == "convenience_store":
        return _classify_grocery_by_name_and_hint(prim or bas, eff_name, is_conv_tag=True)
    if (
        prim in {
            "supermarket", "grocery_store", "organic_grocery_store", "health_food_store",
            "health_market", "farmers_market", "market", "butcher_shop", "meat_market",
            "seafood_market", "fishmonger", "cheese_shop", "produce_store",
            "specialty_foods_store", "imported_food_store", "herb_and_spice_store",
            "olive_oil_store", "pasta_store", "dairy_store",
        }
        or prim.endswith("_grocery_store")
        or (prim.endswith("_market") and prim not in {"night_market", "flea_market", "flower_market"})
    ):
        if prim in {"health_food_store", "health_market"}:
            if _SMOOTHIE_RE.search(name_fold) or re.search(r"^\s*pressed\b", name_fold):
                return _make_match(166)
            if re.search(r"^\s*lemonade\b", name_fold):
                return _make_match(101)
        return _classify_grocery_by_name_and_hint(prim, eff_name)

    # 5. Health Clinics (`3xx` — carefully filtering out individual MD/DDS offices)
    if prim in {"hospital", "medical_center", "clinic", "community_health_center", "student_health_center"}:
        if _INDIVIDUAL_DOCTOR_TITLE_RE.search(eff_name) or _B2B_PRACTITIONER_NAME_RE.search(name_fold):
            return None
        if re.search(r"\b(nursing\s+(?:home|center)|rehabilitation\s+center|assisted\s+living|\d+\s+(?:west|east)\s+tcv|inpatient\s+ward)\b", name_fold):
            return None
        if _URGENT_CARE_RE.search(name_fold):
            return _make_match(310)
        return _make_match(311)

    # 6. Fitness (`6xx` — refine generic gym if name reveals climbing / yoga / rec pool)
    if prim in {"gym", "fitness_center", "health_club", "rock_climbing_gym", "climbing_gym", "yoga_studio", "pilates_studio", "barre_studio", "swimming_pool", "recreation_center"}:
        if _CLIMBING_RE.search(name_fold) or "climbing" in prim:
            return _make_match(602)
        if _YOGA_PILATES_RE.search(name_fold) or prim in {"yoga_studio", "pilates_studio", "barre_studio"}:
            return _make_match(603)
        if _REC_POOL_RE.search(name_fold) or prim in {"swimming_pool", "recreation_center"}:
            return _make_match(604)
        return _make_match(601, is_generic=not bool(_GYM_BRAND_RE.search(name_fold)))

    # 7. Library campus vs public refinement
    if prim in {"library", "public_library"}:
        if any(w in name_fold for w in ("university", "college", "campus", "undergraduate", "law library", "medical library", "science library", "engineering library", "transportation library", "memorial library", "humanities library", "fine arts library", "architecture library", "music library")):
            return _make_match(502)
        return _make_match(501)

    # 8. Brand-aware overrides for mis-tagged food chains in Overture (e.g., Paris Baguette / 85C tagged `restaurant`/`cafe`)
    all_cats = " ".join(x for x in (prim, bas, *hier) if x)
    is_food_or_bar_ctx = (
        prim in _OVERTURE_EXACT_MAP
        or prim in {"restaurant", "fast_food_restaurant", "american_restaurant", "casual_eatery", "non_alcoholic_beverage_venue", ""}
        or prim.endswith("_restaurant")
        or any(h in {"food_and_drink", "restaurant", "cafe", "casual_eatery", "non_alcoholic_beverage_venue"} for h in (bas, *hier))
    )
    if is_food_or_bar_ctx and prim not in {"bar", "pub", "cocktail_bar", "sports_bar", "dive_bar", "wine_bar", "brewery", "nightclub"}:
        # Let strong bakery/boba/sweet brand names fix Overture `restaurant` / `cafe` mis-tags
        if _BOBA_RE.search(eff_name) or _BOBA_RE.search(name_fold):
            sec = 140 if "coffee" in name_fold else None
            return _make_match(150, secondary_code=sec)
        if _PATISSERIE_RE.search(name_fold):
            return _make_match(161)
        if re.search(r"\b(paris\s+baguette|tous\s+les\s+jours|85\s*°?\s*c|sheng\s+kee)\b", name_fold):
            return _make_match(160, secondary_code=140)

    # 9. O(1) exact map lookup
    if prim in _OVERTURE_EXACT_MAP:
        code, sec = _OVERTURE_EXACT_MAP[prim]
        # Refine generic `cafe` (`142`) or nutrition-club false tea houses (`151`)
        if code == 142 or (code in {150, 151} and re.search(r"\b(nutrition\b|nutrition\s+club|loaded\s+tea|shake\s+bar|herbalife)\b", name_fold)):
            return _classify_food_signal(prim, eff_name, is_meal_hint=False)
        return _make_match(code, secondary_code=sec, is_generic=(code in _GENERIC_REFINABLE_CODES and prim in {"cafe", "gym"}))

    # 10. General / suffix-based food & bar resolution (handles `restaurant`, `fast_food_restaurant`, `*_restaurant`, blank primary + `basic_category`)
    if (
        prim in {"restaurant", "fast_food_restaurant", "american_restaurant", "new_american_restaurant", "casual_eatery", "non_alcoholic_beverage_venue"}
        or prim.endswith("_restaurant")
        or any(
            x in {"restaurant", "casual_eatery", "cafe", "coffee_shop", "fast_food_restaurant", "smoothie_juice_bar", "non_alcoholic_beverage_venue", "food_truck_stand", "food_court", "food_service", "food_and_drink"}
            for x in (bas, *hier)
        )
    ):
        is_ff = prim == "fast_food_restaurant" or bas == "fast_food_restaurant"
        is_meal = prim not in {"cafe", "non_alcoholic_beverage_venue"} and bas not in {"cafe", "coffee_shop", "smoothie_juice_bar", "non_alcoholic_beverage_venue"}
        return _classify_food_signal(all_cats, eff_name, is_meal_hint=is_meal, is_fast_food=is_ff)

    if any(x in {"bar", "lounge", "brewery", "winery", "distillery", "alcoholic_beverage_venue"} for x in (bas, *hier)):
        return _make_match(523)

    return None


def _classify_single_fsq_label(label: str, eff_name: str) -> TaxonomyMatch | None:
    """Classify a single Foursquare hierarchical category label string."""
    # Fold accents while replacing U+FFFD replacement char (e.g. `Caf�` -> `caf`)
    cleaned = label.replace("�", "e")
    low = _ascii_lower(cleaned)
    if not low:
        return None

    parts = [p.strip() for p in low.split(">") if p.strip()]
    leaf = parts[-1] if parts else low
    full = " ".join(parts)
    name_fold = _ascii_lower(eff_name)

    # Allow campus/student health clinics even if labeled Doctor's Office
    if "doctor's office" in full or "doctors office" in full:
        if _CAMPUS_CLINIC_RE.search(name_fold):
            return _make_match(311)
        if _URGENT_CARE_RE.search(name_fold):
            return _make_match(310)
        return None

    # Reject explicit B2B / residential / individual practitioner labels
    if any(
        bad in full
        for bad in (
            "dentist", "orthodontist", "chiropractor",
            "physical therapy", "mental health", "veterinarian", "medical school",
            "law office", "legal service", "real estate", "apartment or condo", "residential building",
            "automotive repair", "car dealer", "parking", "factory", "funeral",
            "spiritual center", "church", "temple", "mosque", "synagogue",
            "primary and secondary school", "high school", "elementary school",
            "college academic building", "college administrative building", "college classroom",
            "college technology building", "government building", "travel agency",
            "psychic and astrologer", "moving target", "conference room", "meeting room",
        )
    ):
        return None

    # Transit (`4xx`)
    if "metro station" in full or "subway" in full:
        return _make_match(401)
    if "light rail" in full or "tram" in full or "streetcar" in full or "cable car" in full:
        return _make_match(402)
    if "train station" in full or "rail station" in full or "commuter rail" in full:
        if _SUBWAY_METRO_RE.search(name_fold):
            return _make_match(401)
        return _make_match(403)
    if "bus station" in full or "bus terminal" in full:
        if re.search(r"\b(bus\s+stop|mta\s+bus|ac\s+transit|mbta\s+bus|cumtd|cta\s+bus|\broute\b|\bline\b|[&@])\b", eff_name, re.I):
            return _make_match(411)
        return _make_match(410)
    if "bus stop" in full or "bus line" in full:
        if _CAMPUS_SHUTTLE_RE.search(name_fold):
            return _make_match(412)
        return _make_match(411)
    if "bike share" in full or "bicycle rental" in full or "bike rental" in full:
        if re.search(r"\b(brompton|bicycle\s+shop|bike\s+shop|retail)\b", name_fold):
            return None
        return _make_match(420)
    if "boat or ferry" in full or "ferry" in full:
        return _make_match(421)

    # Health (`3xx`)
    if "pharmacy" in full or "drugstore" in full:
        return _make_match(301)
    if "urgent care" in full:
        return _make_match(310)
    if "optician" in full or "optical" in full or "eyewear" in full:
        return _make_match(312)
    if "hospital" in full or "medical center" in full or "health clinic" in full:
        if _B2B_PRACTITIONER_NAME_RE.search(name_fold) or _INDIVIDUAL_DOCTOR_TITLE_RE.search(eff_name):
            return None
        if re.search(r"\b(nursing\s+(?:home|center)|rehabilitation\s+center|assisted\s+living|\d+\s+(?:west|east)\s+tcv|inpatient\s+ward)\b", name_fold):
            return None
        return _make_match(311)

    # Grocery (`2xx`)
    if "gas station" in full or "fuel station" in full:
        is_fuel_brand = bool(_FUEL_BRAND_RE.search(name_fold) or _CONVENIENCE_CHAIN_RE.search(name_fold))
        if _AUTO_PARKING_REJECT_RE.search(name_fold) and not is_fuel_brand and not re.search(
            r"\b(gas|gasoline|convenience|mini\s*mart|food\s*mart|grocery|supermarket|bodega)\b", name_fold
        ):
            return None
        return _make_match(222)
    if "convenience store" in full or leaf == "bodega":
        return _classify_grocery_by_name_and_hint(full, eff_name, is_conv_tag=True)
    if any(
        g in full
        for g in (
            "supermarket", "grocery store", "organic grocery", "health food store",
            "farmers market", "farmer's market", "butcher", "fish market", "seafood market",
            "cheese shop", "gourmet shop", "fruit and vegetable",
        )
    ):
        if _SMOOTHIE_RE.search(name_fold) or re.search(r"^\s*pressed\b", name_fold):
            return _make_match(166)
        if re.search(r"^\s*lemonade\b", name_fold):
            return _make_match(101)
        return _classify_grocery_by_name_and_hint(full, eff_name)

    # Campus cafeterias (`129`) & student centers (`512`)
    if "college cafeteria" in full or leaf == "cafeteria":
        return _make_match(129)
    if "college library" in full:
        return _make_match(502)
    if leaf == "library" or "public library" in full:
        if any(w in name_fold for w in ("university", "college", "campus", "undergraduate", "engineering library", "transportation library", "memorial library", "humanities library", "fine arts library", "architecture library", "music library")):
            return _make_match(502)
        return _make_match(501)
    if "bookstore" in full or "book store" in full or "comic book" in full:
        return _make_match(503)

    # Retail sweets (Candy Store & Chocolatier under Retail > Food and Beverage Retail)
    if "candy store" in full or "chocolatier" in full or "chocolate shop" in full:
        return _make_match(168)

    # Dining & Drinking + Street Food Gatherings
    if (
        parts and parts[0] == "dining and drinking"
    ) or "coffee roaster" in full or "street food gathering" in full:
        # Alcoholic bars, pubs, breweries, wineries, distilleries -> `523` (EXCEPT juice bar / salad bar / milk bar!)
        if (
            (" > bar" in f" {low}" or leaf in {"bar", "brewery", "winery", "distillery", "cidery", "meadery", "vineyard", "speakeasy", "pub", "lounge"})
            and "juice bar" not in full
            and "salad" not in full
            and leaf != "gastropub"
        ):
            return _make_match(523)

        is_meal = (
            "restaurant" in full
            or leaf in {"food truck", "food court", "food stand", "breakfast spot", "night market"}
        )
        is_ff = "fast food" in full
        # Strip generic parent labels "dining and drinking" and "cafe, coffee, and tea house"
        # so leaf category ("coffee shop", "cafe", "tea room", "bubble tea shop") cleanly drives classification
        food_parts = [p for p in parts if p not in {"dining and drinking", "cafe, coffee, and tea house"}]
        food_signal = " ".join(food_parts) if food_parts else leaf
        return _classify_food_signal(food_signal, eff_name, is_meal_hint=is_meal, is_fast_food=is_ff)

    # Fitness (`6xx`)
    if "climbing gym" in full or "rock climbing" in full:
        return _make_match(602)
    if "yoga studio" in full or "pilates studio" in full or "barre studio" in full or "cycle studio" in full:
        return _make_match(603)
    if "college rec center" in full or "recreation center" in full or "swimming pool" in full:
        return _make_match(604)
    if (
        leaf in {"gym", "fitness center", "health club", "boxing gym", "martial arts dojo", "crossfit box"}
        or "fitness center" in full
        or ("gym" in full and not any(x in leaf for x in ("dance studio", "ballet", "theater", "theatre", "music")))
    ):
        if any(x in name_fold for x in ("tutu school", "ballet academy", "dance academy", "dance studio")):
            return None
        if re.search(r"\b(?:hotel|inn|suites|marriott|hilton|hampton|hyatt|sheraton)\s+fitness\b", name_fold):
            return None
        if _CLIMBING_RE.search(name_fold):
            return _make_match(602)
        if _YOGA_PILATES_RE.search(name_fold):
            return _make_match(603)
        return _make_match(601, is_generic=not bool(_GYM_BRAND_RE.search(name_fold)))

    # Third Places (`5xx`)
    if "night club" in full or "nightclub" in full or "strip club" in full:
        return _make_match(523)
    if "movie theater" in full or "cinema" in full or "indie movie" in full:
        return _make_match(520)
    if any(x in full for x in ("arcade", "bowling alley", "pool hall", "mini golf", "laser tag", "escape room")):
        return _make_match(521)
    if any(x in full for x in ("music venue", "rock club", "jazz and blues", "concert hall", "performing arts", "comedy club", "theater", "theatre")):
        return _make_match(522)
    if "museum" in full or "art gallery" in full:
        return _make_match(504)
    if leaf in {"park", "dog park", "garden", "botanical garden", "playground"} or " > park" in low:
        return _make_match(510)
    if any(x in full for x in ("trail", "scenic lookout", "harbor or marina", "beach", "waterfront", "pier")):
        return _make_match(511)
    if leaf in {"plaza", "college quad", "student center"}:
        return _make_match(512)

    # Essentials (`7xx`)
    if "laundromat" in full or "laundry" in full or "dry cleaner" in full or "tailor" in full:
        return _make_match(701)
    if "hair salon" in full or "barber" in full:
        return _make_match(702)
    if "post office" in full or "shipping" in full or "print shop" in full:
        return _make_match(703)
    if leaf in {"bank", "atm", "credit union"} or "banking and finance > bank" in full:
        return _make_match(704)
    if any(x in full for x in ("hardware store", "home improvement store", "office supply", "stationery", "bike shop", "bicycle store", "electronics store", "mobile phone", "arts and crafts")):
        return _make_match(705)
    if any(x in full for x in ("department store", "discount store", "big box store", "variety store", "warehouse store")):
        return _make_match(706)

    return None


_FSQ_ID_FALLBACK_MAP: Mapping[str, int] = {
    "4bf58dd8d48988d1e0931735": 140,  # Coffee Shop
    "4bf58dd8d48988d16d941735": 142,  # Cafe
    "52e81612bcbc57f1066b7a0c": 150,  # Bubble Tea Shop
    "4bf58dd8d48988d16a941735": 160,  # Bakery
    "4bf58dd8d48988d1ca941735": 106,  # Pizza Place
    "4bf58dd8d48988d1c4941735": 101,  # Restaurant
    "4bf58dd8d48988d16e941735": 102,  # Fast Food Restaurant
    "4bf58dd8d48988d118951735": 220,  # Grocery Store (defaults to convenience unless supermarket signal)
    "52f2ab2ebcbc57f1066b8b46": 201,  # Supermarket
    "4d954b0ea243a5684a65b473": 220,  # Convenience Store
    "4bf58dd8d48988d113951735": 222,  # Gas Station
    "4bf58dd8d48988d10f951735": 301,  # Pharmacy
    "4bf58dd8d48988d1fd931735": 401,  # Metro Station
    "4bf58dd8d48988d1fe931735": 411,  # Bus Stop
    "4bf58dd8d48988d116941735": 523,  # Bar
    "4bf58dd8d48988d175941735": 601,  # Gym / Fitness Center
    "4bf58dd8d48988d1f6941735": 706,  # Department Store
}


def classify_foursquare(
    category_labels: Sequence[str],
    category_ids: Sequence[str] = (),
    name: str = "",
) -> TaxonomyMatch | None:
    """
    Classify a Foursquare Open Source Places record from its hierarchical `category_labels`
    (and optional `category_ids` + `name`) into a canonical 3-level `TaxonomyMatch`, or `None`.
    """
    eff_name = (name or "").strip()
    name_fold = _ascii_lower(eff_name)

    # 1. Global name-level rejections
    if _SBA_LOAN_NAME_RE.search(eff_name):
        return None
    is_known_club = bool(re.search(r"\b(costco|bj'?s|sam'?s\s+club)\b", name_fold))
    if not is_known_club and _WHOLESALE_MANUFACTURING_RE.search(name_fold):
        return None
    if _NON_RETAIL_NAME_REJECT_RE.search(name_fold):
        if not (re.search(r"\bchurch\s+street\b", name_fold) and re.search(r"\b(cafe|bistro|diner|kitchen|bakery|restaurant)\b", name_fold)):
            return None

    # 2. Prevent primary institutional / B2B categories from leaking via secondary labels
    raw_labels = [str(lb) for lb in (category_labels or ()) if lb]
    primary_lbl = raw_labels[0] if raw_labels else ""
    if primary_lbl and _FSQ_DISQUALIFYING_PRIMARY_RE.search(primary_lbl):
        # Allow campus health clinics or urgent care centers even if labeled Doctor's Office
        if "doctor" in primary_lbl.lower() and (_CAMPUS_CLINIC_RE.search(name_fold) or _URGENT_CARE_RE.search(name_fold)):
            pass
        elif "college cafeteria" not in primary_lbl.lower() and "dining hall" not in name_fold:
            return None

    if eff_name and _B2B_PRACTITIONER_NAME_RE.search(name_fold):
        labels_joined = " ".join(str(x).lower() for x in (category_labels or ()))
        if not any(ok in labels_joined for ok in ("hair salon", "barber", "laundromat", "dry cleaner")):
            return None

    # Check transit labels first before retail brand overrides
    matches: list[TaxonomyMatch] = []
    for lb in raw_labels:
        m = _classify_single_fsq_label(lb, eff_name)
        if m is not None:
            matches.append(m)

    if matches and matches[0].domain == "transit":
        return matches[0]

    brand_override = _check_high_priority_brand_overrides(eff_name)
    if brand_override is not None:
        return brand_override

    # Brand fixes for Paris Baguette / 85C / Boba when tagged with multiple Dining labels
    if matches and any(m.domain == "food" for m in matches):
        if _BOBA_RE.search(eff_name) or _BOBA_RE.search(name_fold):
            sec = 140 if "coffee" in name_fold else None
            return _make_match(150, secondary_code=sec)
        if re.search(r"\b(paris\s+baguette|tous\s+les\s+jours|85\s*°?\s*c|sheng\s+kee)\b", name_fold):
            return _make_match(160, secondary_code=140)

    if matches:
        primary = matches[0]
        # If first label was `bar_pub_nightlife` (`523`) alongside a `food` (`1xx`) label,
        # or another entertainment/campus venue whose name explicitly signals a dining spot,
        # promote the food classification as primary and preserve the venue type as `secondary_code`.
        if primary.domain != "food":
            food_alt = next((m for m in matches[1:] if m.domain == "food"), None)
            if food_alt is not None and (
                primary.code == 523
                or re.search(
                    r"\b(restaurant|cafe|caff[e]|coffee|kitchen|pizzeria|bistro|diner|bakery|dining|food\s+court|grill|eatery)\b",
                    name_fold,
                )
            ):
                return _make_match(food_alt.code, secondary_code=primary.code, is_generic=food_alt.is_generic)

        # Otherwise keep primary and attach the first distinct non-redundant secondary code
        sec_code = primary.secondary_code
        if sec_code is None:
            redundant = _REDUNDANT_SECONDARY_BY_GROUP.get(primary.group_path, frozenset())
            for alt in matches[1:]:
                if alt.code != primary.code and alt.code not in redundant:
                    sec_code = alt.code
                    break
        return _make_match(primary.code, secondary_code=sec_code, is_generic=primary.is_generic)

    # Fallback to `category_ids` ONLY if `category_labels` was truly empty/absent
    if not raw_labels:
        for cid in category_ids or ():
            mapped = _FSQ_ID_FALLBACK_MAP.get(str(cid).strip())
            if mapped is not None:
                if mapped == 222:
                    is_fuel_brand = bool(_FUEL_BRAND_RE.search(name_fold) or _CONVENIENCE_CHAIN_RE.search(name_fold))
                    if _AUTO_PARKING_REJECT_RE.search(name_fold) and not is_fuel_brand:
                        continue
                if mapped in {101, 102, 142}:
                    return _classify_food_signal("", eff_name, is_meal_hint=(mapped in {101, 102}), is_fast_food=(mapped == 102))
                return _make_match(mapped)

    # Last-resort name classification ONLY if a food/dining label root was present (e.g. bare `'Dining and Drinking'`)
    if any("dining and drinking" in _ascii_lower(lb) for lb in raw_labels) and eff_name:
        return _classify_food_signal("dining", eff_name, is_meal_hint=True)

    return None


# ---------------------------------------------------------------------------
# Cluster Taxonomy Resolution & Conflation Compatibility Guards
# ---------------------------------------------------------------------------

def _classify_member_dict(member: Mapping[str, Any]) -> TaxonomyMatch | None:
    """Extract or compute a `TaxonomyMatch` from a cluster member dictionary."""
    existing_match = member.get("taxonomy_match") or member.get("taxonomy")
    if isinstance(existing_match, TaxonomyMatch):
        return existing_match

    for code_key in ("type_code", "t"):
        raw_code = member.get(code_key)
        if isinstance(raw_code, int) and get_type_by_code(raw_code) is not None:
            raw_sec = member.get("secondary_type_code") or member.get("t2")
            sec = int(raw_sec) if isinstance(raw_sec, int) else None
            return _make_match(raw_code, secondary_code=sec, is_generic=bool(member.get("is_generic", False)))

    src = str(member.get("src") or member.get("source") or "osm").lower().strip()
    nm = str(member.get("name") or member.get("brand") or "").strip()

    if src in {"osm", "alltheplaces"}:
        if any(k in member for k in ("amenity", "shop", "railway", "highway", "leisure", "tourism", "healthcare", "primary_tag")):
            m = classify_osm_tags(member, name=nm)
            if m is not None:
                return m
        cat_lbl = str(member.get("cat_label") or "").strip()
        if cat_lbl:
            pseudo_tags: dict[str, str] = {"cuisine": str(member.get("cuisine") or "")}
            if "=" in cat_lbl:
                k, v = cat_lbl.split("=", 1)
                pseudo_tags[k.strip()] = v.strip()
            else:
                pseudo_tags["amenity"] = cat_lbl
            m = classify_osm_tags(pseudo_tags, name=nm)
            if m is not None:
                return m

    elif src == "foursquare":
        labels = member.get("fsq_category_labels") or member.get("categories")
        if not labels and member.get("primary_category"):
            labels = [str(member["primary_category"])]
        elif not labels and member.get("cat_label"):
            labels = [str(member["cat_label"])]
        cids = member.get("fsq_category_ids") or ()
        m = classify_foursquare(labels or (), category_ids=cids, name=nm)
        if m is not None:
            return m

    elif src in {"overture", "gov"}:
        prim = str(member.get("primary_category") or member.get("cat_label") or "").strip()
        bas = str(member.get("basic_category") or "").strip()
        hier = member.get("hierarchy") or ()
        m = classify_overture(prim, hierarchy=hier, name=nm, basic_category=bas)
        if m is not None:
            return m

    # Legacy v2 `cat` fallback (`strict` / `broad` / `bar`)
    legacy_cat = member.get("cat")
    if legacy_cat == "strict":
        return _classify_food_signal(str(member.get("cuisine") or ""), nm, is_meal_hint=True)
    if legacy_cat == "broad":
        return _classify_food_signal(str(member.get("cuisine") or ""), nm, is_meal_hint=False)
    if legacy_cat == "bar":
        return _make_match(523)
    return None


def resolve_cluster_taxonomy(members: Sequence[dict[str, Any]]) -> tuple[int, int | None]:
    """
    Resolve `(primary_type_code, optional_secondary_type_code)` across conflated cluster
    members using source precedence `alltheplaces / osm > foursquare > overture`.

    If the winning highest-precedence source only carries an untyped group catch-all
    (e.g. untagged OSM `amenity=restaurant` -> `101` with `is_generic=True`) while a
    corroborating source in the **same group** carries a specific cuisine (`103..130`),
    the specific subtype within that group is promoted cleanly.
    """
    if not members:
        raise ValueError("resolve_cluster_taxonomy requires at least one cluster member")

    scored: list[tuple[int, int, float, int, TaxonomyMatch]] = []
    for idx, m in enumerate(members):
        match = _classify_member_dict(m)
        if match is None:
            continue
        src = str(m.get("src") or m.get("source") or "").lower().strip()
        prec = TAXONOMY_SOURCE_PRECEDENCE.get(src, 5)
        conf = float(m.get("conf") or m.get("confidence") or match.confidence or 0.9)
        non_gen = 0 if match.is_generic else 1
        # Sort key: source precedence desc, non-generic specificity desc, confidence desc, input order asc
        scored.append((prec, non_gen, conf, -idx, match))

    if not scored:
        raise ValueError("No classifiable taxonomy match found among cluster members")

    scored.sort(reverse=True)
    winner = scored[0][4]
    primary_code = winner.code
    primary_group = winner.group_path

    # Refine untyped group catch-all within the exact same group (e.g. generic OSM `101` -> FSQ/OV `113` ramen)
    # or generic supermarket (201) losing to a specific grocery type (221/210..216/non-generic 220)
    if winner.is_generic and primary_code in _GENERIC_REFINABLE_CODES:
        for _, _, _, _, cand in scored[1:]:
            if not cand.is_generic and cand.code != primary_code:
                if primary_code == 201:
                    if cand.domain == "grocery" and (cand.code != 220 or not cand.is_generic):
                        primary_code = cand.code
                        break
                elif cand.group_path == primary_group:
                    primary_code = cand.code
                    break

    redundant = _REDUNDANT_SECONDARY_BY_GROUP.get(primary_group, frozenset())
    secondary_code: int | None = None

    for _, _, _, _, cand in scored:
        if cand.code != primary_code and cand.code not in redundant and not cand.is_generic:
            secondary_code = cand.code
            break
        if cand.secondary_code is not None and cand.secondary_code != primary_code and cand.secondary_code not in redundant:
            secondary_code = cand.secondary_code
            break

    return primary_code, secondary_code


def _within_domain_subfamily(code: int) -> str:
    """
    Partition intra-domain codes into conflation-compatible subfamilies so distinct
    co-located entities (e.g. `gas_station_mart` vs `supermarket`, `pharmacy` vs `clinic`
    vs `optician`, or strip-mall `bank` vs `laundromat` vs `barber`) never merge.
    """
    domain_code = code // 100
    if domain_code == 1:
        return "food"
    if domain_code == 2:
        # Keep `gas_station_mart` (222) strictly distinct from `supermarket` (201) & `specialty` (210..215)
        if code == 222:
            return "grocery.fuel_or_conv"
        return "grocery.store"
    if domain_code == 3:
        if code == 301:
            return "health.pharmacy"
        if code == 312:
            return "health.optician"
        return "health.care"
    if domain_code == 5:
        if code in {501, 502}:
            return "tp.library"
        if code == 503:
            return "tp.bookstore"
        if code == 504:
            return "tp.museum"
        if 510 <= code <= 519:
            return "tp.outdoors"
        if code == 520:
            return "tp.cinema"
        return "tp.nightlife_social"
    if domain_code == 6:
        return "fitness.gym"
    if domain_code == 7:
        if code in {705, 706}:
            return "essentials.retail"
        return f"essentials.{code}"
    return f"other.{code}"


def are_types_merge_compatible(code_a: int, code_b: int) -> bool:
    """
    Return `True` iff two POI candidate type codes are eligible for fuzzy name, brand,
    phone, or website-domain entity merging in `conflation.py`.

    Key invariants:
      - Always `False` across distinct domains (`1xx` Starbucks, `3xx` CVS, `7xx` Target
        sharing `target.com` or a store switchboard never collapse into one cluster).
      - Always `False` for `transit` (`4xx`) — transit stops/entrances/docks must only
        merge by agency stop ID or `<12m` identical platform, never 230m brand matching.
      - Within `grocery` (`2xx`), keeps `gas_station_mart` (`222`) distinct from
        `supermarket` (`201`) and `grocery.specialty` (`210..215`), while still allowing
        `convenience_store` (`220`) <-> `gas_station_mart` (`222`) and
        `supermarket` (`201`) <-> `grocery.specialty` (`210..215`) / `convenience_store` (`220`).
    """
    reg = _load_registry(DEFAULT_TAXONOMY_PATH)
    ta = reg.by_code.get(int(code_a))
    tb = reg.by_code.get(int(code_b))
    if ta is None or tb is None:
        return False

    # Never merge across distinct top-level domains
    if ta.domain_code != tb.domain_code:
        return False

    # Never run fuzzy brand/name/phone merging on transit stops (`4xx`)
    if ta.domain_code == 4:
        return False

    # Special asymmetric bridge in `grocery`: `convenience_store` (220) & `bodega` (221)
    # can merge with either a mis-tagged neighborhood grocer (`201..215`) OR a fuel mart (`222`),
    # whereas `gas_station_mart` (`222`) and `supermarket`/`specialty` (`201..215`) NEVER merge.
    if ta.domain_code == 2:
        a, b = ta.code, tb.code
        if (a == 222 and b < 220) or (b == 222 and a < 220):
            return False
        return True

    return _within_domain_subfamily(ta.code) == _within_domain_subfamily(tb.code)


def are_transit_stops_mergeable(
    code_a: int,
    code_b: int,
    dist_m: float,
    stop_id_a: str = "",
    stop_id_b: str = "",
    name_a: str = "",
    name_b: str = "",
    raw_tags_a: Mapping[str, Any] | None = None,
    raw_tags_b: Mapping[str, Any] | None = None,
) -> bool:
    """
    Dedicated transit-only deduplication guard (`4xx`): allows merging only when two
    transit nodes share the same transit group (`rail`, `bus`, or `micromobility`) AND
    either share an exact agency `stop_id` within `60m`, lie `<12m` on the same platform,
    represent the same subway entrance complex within `45m`, or represent platform + stop_position
    for the same bus stop within `25m`.
    """
    reg = _load_registry(DEFAULT_TAXONOMY_PATH)
    ta = reg.by_code.get(int(code_a))
    tb = reg.by_code.get(int(code_b))
    if ta is None or tb is None or ta.domain_code != 4 or tb.domain_code != 4:
        return False
    if ta.group != tb.group:
        return False
    sid_a = stop_id_a.strip().lower()
    sid_b = stop_id_b.strip().lower()
    if sid_a and sid_b:
        return sid_a == sid_b and dist_m <= 60.0

    if dist_m < 12.0:
        return True

    # Rail / Subway entrance deduplication within 45m without conflicting stop_id
    if ta.group == "rail":
        na = (name_a or "").strip().lower()
        nb = (name_b or "").strip().lower()
        is_gen_a = not na or bool(re.search(r"^(?:subway\s+station|subway\s+entrance|station|metro\s+station|entrance)$", na))
        is_gen_b = not nb or bool(re.search(r"^(?:subway\s+station|subway\s+entrance|station|metro\s+station|entrance)$", nb))
        if dist_m <= 45.0:
            if is_gen_a or is_gen_b or na == nb or (na in nb or nb in na):
                return True

    # Bus platform + stop_position or identical intersection deduplication within 25m
    if ta.group == "bus":
        na = (name_a or "").strip().lower()
        nb = (name_b or "").strip().lower()
        if dist_m <= 25.0:
            pt_a = raw_tags_a.get("public_transport") if raw_tags_a else None
            pt_b = raw_tags_b.get("public_transport") if raw_tags_b else None
            hw_a = raw_tags_a.get("highway") if raw_tags_a else None
            hw_b = raw_tags_b.get("highway") if raw_tags_b else None
            is_plat_a = pt_a == "platform" or hw_a == "bus_stop"
            is_sp_a = pt_a == "stop_position"
            is_plat_b = pt_b == "platform" or hw_b == "bus_stop"
            is_sp_b = pt_b == "stop_position"
            if (is_plat_a and is_sp_b) or (is_sp_a and is_plat_b):
                return True
            if na and nb and (na == nb or na in nb or nb in na):
                return True

    return False


def ghost_suppression_scope_key(type_code: int) -> str | None:
    """
    Return the same-address former-tenant ghost-suppression scope key for `type_code`,
    or `None` if POIs of this type must never suppress or be suppressed by co-located venues
    (specifically `None` for `health` `3xx` and `transit` `4xx`, and domain-scoped
    strings `'food'`, `'grocery'`, `'third_places'`, `'fitness'`, `'essentials'` otherwise).
    """
    tt = get_type_by_code(type_code)
    if tt is None:
        return None
    return tt.ghost_suppression_scope


@lru_cache(maxsize=256)
def parse_lens_query(lens: str) -> frozenset[int]:
    """
    Compile a dotted taxonomy lens query (`'food'`, `'food.boba'`, `'food.boba.bubble_tea'`),
    legacy v2 alias (`'broad'` -> `'food'`, `'strict'` -> `'food.meals'`), wildcard (`'all'` / `'*'`),
    or comma/`|`-delimited union into an immutable `frozenset[int]` of matching leaf type codes.

    Raises `ValueError` if `lens` is empty or contains an unknown taxonomy path.
    """
    if not isinstance(lens, str) or not lens.strip():
        raise ValueError(f"Taxonomy lens query must be a non-empty string, got {lens!r}")

    reg = _load_registry(DEFAULT_TAXONOMY_PATH)
    norm = lens.strip().lower()

    if "," in norm or "|" in norm:
        tokens = [tok.strip() for tok in re.split(r"[,|]", norm) if tok.strip()]
        if not tokens:
            raise ValueError(f"Empty union taxonomy lens query: {lens!r}")
        acc: set[int] = set()
        for tok in tokens:
            hit = reg.lens_index.get(tok)
            if hit is None:
                raise ValueError(f"Unknown taxonomy lens token {tok!r} in query {lens!r}")
            acc.update(hit)
        return frozenset(acc)

    hit = reg.lens_index.get(norm)
    if hit is None:
        raise ValueError(f"Unknown taxonomy lens query: {lens!r}")
    return hit


def poi_matches_lens(
    primary_code: int,
    lens_codes: frozenset[int],
    secondary_code: int | None = None,
) -> bool:
    """Return `True` if a POI's primary or optional secondary type code is in `lens_codes`."""
    if primary_code in lens_codes:
        return True
    return secondary_code is not None and secondary_code in lens_codes
