"""Multi-source POI normalization, taxonomy-aware spatial Union-Find conflation, and ghost filtering."""

from __future__ import annotations

import gc
import math
import re
import unicodedata
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from difflib import SequenceMatcher
from typing import Any

from .constants import MAX_POI_SNAP_M, TAXONOMY_DOMAINS
from .geo import METERS_PER_DEG_LAT, haversine_m
from .graph import FastGraphSnapper
from .taxonomy import (
    TaxonomyMatch,
    TaxonomyType,
    _CONVENIENCE_CHAIN_RE,
    _FUEL_BRAND_RE,
    _PHARMACY_CHAIN_RE,
    _SBA_LOAN_NAME_RE,
    _SPECIALTY_MARKET_RE,
    _SUPERMARKET_CHAIN_RE,
    _WHOLESALE_MANUFACTURING_RE,
    _classify_food_signal,
    all_taxonomy_types,
    are_transit_stops_mergeable,
    are_types_merge_compatible,
    classify_foursquare,
    classify_osm_tags,
    classify_overture,
    code_to_legacy_cat,
    get_type_by_code,
    ghost_suppression_scope_key,
    resolve_cluster_taxonomy,
    has_legal_suffix,
    is_shell_company_name,
)

_TYPE_BY_CODE: dict[int, TaxonomyType] = {tt.code: tt for tt in all_taxonomy_types()}
_COMPAT_TYPE_PAIRS: frozenset[tuple[int, int]] = frozenset(
    (ta.code, tb.code)
    for ta in _TYPE_BY_CODE.values()
    for tb in _TYPE_BY_CODE.values()
    if are_types_merge_compatible(ta.code, tb.code)
)

GENERIC_WORDS = frozenset(
    {
        "the", "and", "of", "at", "in", "by", "on", "to", "for", "a", "an",
        "restaurant", "restaurants", "cafe", "caffe", "coffee", "tea", "shop",
        "house", "kitchen", "bar", "grill", "bistro", "bakery", "bakeshop",
        "pastry", "eatery", "dining", "food", "foods", "express", "company",
        "co", "inc", "llc", "corp", "corporation", "ltd", "berkeley", "millbrae",
        "burlingame", "oakland", "emeryville", "albany", "san", "bruno", "mateo",
        "sf", "ca", "california", "usa", "us", "store", "location", "truck",
    }
)

STREET_SUFFIXES = frozenset(
    {
        "street", "st", "avenue", "ave", "boulevard", "blvd", "road", "rd",
        "drive", "dr", "way", "wy", "lane", "ln", "court", "ct", "place", "pl",
        "square", "sq", "circle", "cir", "terrace", "ter", "highway", "hwy",
        "real", "plaza", "pkwy", "parkway", "alley", "walk",
    }
)

DIR_TOKENS = frozenset({"n", "s", "e", "w", "north", "south", "east", "west"})

AGGREGATOR_DOMAINS = frozenset(
    {
        "doordash.com", "ubereats.com", "grubhub.com", "postmates.com",
        "yelp.com", "facebook.com", "instagram.com", "google.com",
        "linktr.ee", "clover.com", "squareup.com", "square.site",
        "toasttab.com", "chownow.com", "menufy.com", "fantuan.ca",
        "hungrypanda.co", "ezcater.com", "beyondmenu.com", "seamless.com",
    }
)

COMMON_CHAIN_TO_BRAND: dict[str, str] = {
    # Coffee, tea, boba & bakery chains
    "starbucks": "starbucks",
    "dunkin": "dunkin",
    "dunkin donuts": "dunkin",
    "peets": "peets",
    "philz": "philz",
    "blue bottle": "blue bottle",
    "la colombe": "la colombe",
    "la colombe roasters": "la colombe",
    "intelligentsia": "intelligentsia",
    "stumptown": "stumptown",
    "bluestone lane": "bluestone lane",
    "dutch bros": "dutch bros",
    "7 brew": "7 brew",
    "scooters coffee": "scooters coffee",
    "caribou coffee": "caribou coffee",
    "coffee bean and tea leaf": "coffee bean and tea leaf",
    "the coffee bean and tea leaf": "coffee bean and tea leaf",
    "tim hortons": "tim hortons",
    "au bon pain": "au bon pain",
    "pret a manger": "pret a manger",
    "panera": "panera",
    "panera bread": "panera",
    "einstein bros": "einstein bros",
    "einstein bros bagels": "einstein bros",
    "brueggers": "brueggers",
    "brueggers bagels": "brueggers",
    "noahs bagels": "noahs bagels",
    "noahs ny bagels": "noahs bagels",
    "corner bakery": "corner bakery",
    "corner bakery cafe": "corner bakery",
    "tatte": "tatte",
    "tatte and": "tatte",
    "tatte bakery and cafe": "tatte",
    "levain": "levain bakery",
    "levain bakery": "levain bakery",
    "maman": "maman",
    "paris baguette": "paris baguette",
    "tous les jours": "tous les jours",
    "85c": "85c",
    "85 c": "85c",
    "85c bakery cafe": "85c",
    "beard papas": "beard papas",
    "krispy kreme": "krispy kreme",
    "shipley do nuts": "shipley donuts",
    "voodoo doughnut": "voodoo doughnut",
    "parlor doughnuts": "parlor doughnuts",
    "cinnaholic": "cinnaholic",
    "cinnabon": "cinnabon",
    "auntie annes": "auntie annes",
    "wetzels pretzels": "wetzels pretzels",
    "bens soft pretzels": "bens soft pretzels",
    "philly pretzel factory": "philly pretzel factory",
    "insomnia cookies": "insomnia cookies",
    "crumbl": "crumbl",
    "crumbl cookies": "crumbl",
    "milk bar": "milk bar",
    "tiffs treats": "tiffs treats",
    "great american cookies": "great american cookies",
    "nothing bundt cakes": "nothing bundt cakes",
    "kilwins": "kilwins",
    "rocky mountain chocolate factory": "rocky mountain chocolate factory",
    "sugarfina": "sugarfina",
    "edible arrangements": "edible arrangements",
    "le macaron": "le macaron",
    "kung fu": "kung fu tea",
    "kung fu tea": "kung fu tea",
    "gong cha": "gong cha",
    "sharetea": "sharetea",
    "yi fang": "yi fang",
    "tiger sugar": "tiger sugar",
    "moge tee": "moge tee",
    "moge": "moge tee",
    "moge tea": "moge tee",
    "ding tea": "ding tea",
    "happy lemon": "happy lemon",
    "chatime": "chatime",
    "vivi bubble": "vivi bubble tea",
    "vivi bubble tea": "vivi bubble tea",
    "chicha chen": "chicha san chen",
    "chicha san chen": "chicha san chen",
    "taichi bubble": "taichi bubble tea",
    "taichi bubble tea": "taichi bubble tea",
    "whale tea": "the whale tea",
    "the whale tea": "the whale tea",
    "tsaocaa": "tsaocaa",
    "tbaar": "tbaar",
    "quickly": "quickly",
    "lollicup": "lollicup",
    "argo tea": "argo tea",
    "sweetwaters": "sweetwaters",
    "sweetwaters coffee and tea": "sweetwaters",
    "bitty and beaus": "bitty and beaus",
    "haraz": "haraz coffee",
    "poindexter": "poindexter coffee",
    "wfm": "wfm coffee bar",
    "wfm coffee bar": "wfm coffee bar",
    "barnes and noble": "barnes and noble cafe",
    "barnes and noble cafe": "barnes and noble cafe",
    "nespresso": "nespresso",
    "java city": "java city",
    "for five roasters": "for five coffee",
    "for five coffee roasters": "for five coffee",
    # Ice cream, froyo, juice, smoothie & acai bowls
    "baskin robbins": "baskin robbins",
    "cold stone": "cold stone",
    "cold stone creamery": "cold stone",
    "dairy queen": "dairy queen",
    "ben and jerrys": "ben and jerrys",
    "haagen dazs": "haagen dazs",
    "van leeuwen": "van leeuwen",
    "van leeuwen ice cream": "van leeuwen",
    "jenis splendid ice creams": "jenis",
    "salt and straw": "salt and straw",
    "marble slab": "marble slab",
    "marble slab creamery": "marble slab",
    "pinkberry": "pinkberry",
    "red mango": "red mango",
    "menchies": "menchies",
    "yogurtland": "yogurtland",
    "tcby": "tcby",
    "dippin dots": "dippin dots",
    "sub zero nitrogen ice cream": "sub zero ice cream",
    "baked bear": "the baked bear",
    "the baked bear": "the baked bear",
    "surreal creamery": "surreal creamery",
    "mochinut": "mochinut",
    "kong dog": "kong dog",
    "meet fresh": "meet fresh",
    "mango mango dessert": "mango mango",
    "the peach cobbler factory": "peach cobbler factory",
    "peach cobbler factory": "peach cobbler factory",
    "jamba": "jamba",
    "jamba juice": "jamba",
    "tropical smoothie": "tropical smoothie",
    "smoothie king": "smoothie king",
    "juice it up": "juice it up",
    "nekter juice": "nekter",
    "nekter juice bar": "nekter",
    "pressed": "pressed juicery",
    "pressed juicery": "pressed juicery",
    "juice press": "juice press",
    "rush bowls": "rush bowls",
    "playa bowls": "playa bowls",
    "frutta bowls": "frutta bowls",
    "everbowl": "everbowl",
    "nautical bowls": "nautical bowls",
    "oakberry": "oakberry",
    "sunlife organics": "sunlife organics",
    "shake smart": "shake smart",
    "toastique": "toastique",
    "freshii": "freshii",
    "freshens": "freshens",
    # Burgers, chicken, sandwiches, subs, pizza & Mexican QSR
    "subway": "subway",
    "mcdonalds": "mcdonalds",
    "burger king": "burger king",
    "wendys": "wendys",
    "five guys": "five guys",
    "shake shack": "shake shack",
    "in n out": "in n out",
    "habit burger": "habit burger",
    "smashburger": "smashburger",
    "whataburger": "whataburger",
    "culvers": "culvers",
    "freddys frozen custard and steakburgers": "freddys",
    "steak n shake": "steak n shake",
    "checkers": "checkers",
    "rallys": "rallys",
    "fatburger": "fatburger",
    "wayback burgers": "wayback burgers",
    "wahlburgers": "wahlburgers",
    "burgerfi": "burgerfi",
    "jack in the box": "jack in the box",
    "jack box": "jack in the box",
    "carls jr": "carls jr",
    "hardees": "hardees",
    "arbys": "arbys",
    "white castle": "white castle",
    "sonic": "sonic",
    "chick fil": "chick fil a",
    "chick fil a": "chick fil a",
    "kfc": "kfc",
    "popeyes": "popeyes",
    "popeyes louisiana": "popeyes",
    "popeyes louisiana kitchen": "popeyes",
    "raising canes": "raising canes",
    "wingstop": "wingstop",
    "bojangles": "bojangles",
    "zaxbys": "zaxbys",
    "slim chickens": "slim chickens",
    "daves hot chicken": "daves hot chicken",
    "el pollo loco": "el pollo loco",
    "pollo campero": "pollo campero",
    "jollibee": "jollibee",
    "bb q chicken": "bb q chicken",
    "bonchon": "bonchon",
    "buffalo wild wings": "buffalo wild wings",
    "wing zone": "wing zone",
    "atomic wings": "atomic wings",
    "hooters": "hooters",
    "krispy krunchy chicken": "krispy krunchy chicken",
    "champs chicken": "champs chicken",
    "chicken salad chick": "chicken salad chick",
    "dominos": "dominos",
    "dominos pizza": "dominos",
    "pizza hut": "pizza hut",
    "papa johns": "papa johns",
    "papa johns pizza": "papa johns",
    "papa murphys": "papa murphys",
    "papa murphys take n bake pizza": "papa murphys",
    "little caesars": "little caesars",
    "little caesars pizza": "little caesars",
    "blaze pizza": "blaze pizza",
    "mod pizza": "mod pizza",
    "marcos pizza": "marcos pizza",
    "hungry howies": "hungry howies",
    "donatos pizza": "donatos pizza",
    "cicis": "cicis",
    "sbarro": "sbarro",
    "mellow mushroom": "mellow mushroom",
    "uno pizzeria": "uno pizzeria",
    "uno pizzeria and grill": "uno pizzeria",
    "pieology pizzeria": "pieology",
    "round table pizza": "round table pizza",
    "pizza my heart": "pizza my heart",
    "prince street pizza": "prince street pizza",
    "cottage inn pizza": "cottage inn pizza",
    "gumbys pizza": "gumbys pizza",
    "stoners pizza": "stoners pizza",
    "stoners pizza joint": "stoners pizza",
    "d p dough": "dp dough",
    "dp dough": "dp dough",
    "hunt brothers pizza": "hunt brothers pizza",
    "jimmy johns": "jimmy johns",
    "jersey mikes": "jersey mikes",
    "jersey mikes subs": "jersey mikes",
    "firehouse subs": "firehouse subs",
    "potbelly": "potbelly",
    "which wich": "which wich",
    "which wich superior sandwiches": "which wich",
    "quiznos": "quiznos",
    "blimpie": "blimpie",
    "pita pit": "pita pit",
    "the pita pit": "pita pit",
    "capriottis sandwich": "capriottis",
    "capriottis sandwich shop": "capriottis",
    "charleys philly steaks": "charleys",
    "charleys cheesesteaks": "charleys",
    "port subs": "port of subs",
    "port of subs": "port of subs",
    "earl sandwich": "earl of sandwich",
    "earl of sandwich": "earl of sandwich",
    "cheba hut": "cheba hut",
    "cheba hut toasted subs": "cheba hut",
    "daves cosmic subs": "daves cosmic subs",
    "primohoagies": "primohoagies",
    "roly poly": "roly poly",
    "sandellas flatbread": "sandellas",
    "sandellas flatbread cafe": "sandellas",
    "mcalisters deli": "mcalisters deli",
    "jasons deli": "jasons deli",
    "chipotle": "chipotle",
    "chipotle mexican": "chipotle",
    "chipotle mexican grill": "chipotle",
    "taco bell": "taco bell",
    "qdoba": "qdoba",
    "qdoba mexican eats": "qdoba",
    "moes": "moes",
    "moes southwest": "moes",
    "moes southwest grill": "moes",
    "del taco": "del taco",
    "velvet taco": "velvet taco",
    "bartaco": "bartaco",
    "torchys tacos": "torchys",
    "chronic tacos": "chronic tacos",
    "rusty taco": "rusty taco",
    "taco time": "taco time",
    "laredo taco": "laredo taco",
    "laredo taco company": "laredo taco",
    "rubios": "rubios",
    "illegal petes": "illegal petes",
    "salsaritas fresh cantina": "salsaritas",
    "salsaritas fresh mexican": "salsaritas",
    "salsaritas fresh mexican grill": "salsaritas",
    "el jefes taqueria": "el jefes taqueria",
    # Fast-casual salads, bowls, Asian, poke, halal & casual dining
    "sweetgreen": "sweetgreen",
    "cava": "cava",
    "chopt": "chopt",
    "just salad": "just salad",
    "saladworks": "saladworks",
    "salata": "salata",
    "mendocino farms": "mendocino farms",
    "tender greens": "tender greens",
    "flower child": "flower child",
    "dig": "dig",
    "dig inn": "dig",
    "roots natural": "roots natural kitchen",
    "roots natural kitchen": "roots natural kitchen",
    "b good": "b good",
    "cosi": "cosi",
    "newks": "newks eatery",
    "newks eatery": "newks eatery",
    "zoes": "zoes kitchen",
    "zoes kitchen": "zoes kitchen",
    "panda express": "panda express",
    "pei wei": "pei wei",
    "p f changs": "pf changs",
    "sarku japan": "sarku japan",
    "hibachi san": "hibachi san",
    "gyu kaku": "gyu kaku",
    "marugame udon": "marugame udon",
    "bibibop asian": "bibibop",
    "bibibop asian grill": "bibibop",
    "pokeworks": "pokeworks",
    "pokemoto": "pokemoto",
    "poke bros": "poke bros",
    "just poke": "just poke",
    "zenshi": "zenshi",
    "zenshi handcrafted sushi": "zenshi",
    "snowfox": "snowfox",
    "snowfox sushi": "snowfox",
    "bento sushi": "bento sushi",
    "hissho sushi": "hissho sushi",
    "kikka sushi": "kikka sushi",
    "genji": "genji",
    "sushi maki": "sushi maki",
    "tasty pot": "tasty pot",
    "happy lamb hot pot": "happy lamb hot pot",
    "ygf malatang": "ygf malatang",
    "mecha noodle": "mecha noodle bar",
    "mecha noodle bar": "mecha noodle bar",
    "noodles and company": "noodles and company",
    "honeygrow": "honeygrow",
    "wow bao": "wow bao",
    "halal guys": "the halal guys",
    "the halal guys": "the halal guys",
    "halal shack": "the halal shack",
    "the halal shack": "the halal shack",
    "halal munchies": "halal munchies",
    "naf naf": "naf naf grill",
    "naf naf grill": "naf naf grill",
    "mezeh mediterranean": "mezeh",
    "mezeh mediterranean grill": "mezeh",
    "garbanzo mediterranean fresh": "garbanzo",
    "flame broiler": "flame broiler",
    "the flame broiler": "flame broiler",
    "ono hawaiian bbq": "ono hawaiian bbq",
    "golden krust caribbean": "golden krust",
    "golden krust caribbean restaurant": "golden krust",
    "dickeys barbecue pit": "dickeys",
    "moes original bbq": "moes original bbq",
    "man vs fries": "man vs fries",
    "mr fries man": "mr fries man",
    "fat shack": "fat shack",
    "cousins maine lobster": "cousins maine lobster",
    "lukes lobster": "lukes lobster",
    "red lobster": "red lobster",
    "waffle house": "waffle house",
    "ihop": "ihop",
    "dennys": "dennys",
    "first watch": "first watch",
    "snooze": "snooze",
    "another broken egg": "another broken egg",
    "another broken egg cafe": "another broken egg",
    "original pancake": "original pancake house",
    "the original pancake house": "original pancake house",
    "perkins": "perkins",
    "perkins restaurant and bakery": "perkins",
    "le peep": "le peep",
    "village inn": "village inn",
    "friendlys": "friendlys",
    "applebees": "applebees",
    "chilis": "chilis",
    "tgi fridays": "tgi fridays",
    "bennigans": "bennigans",
    "ruby tuesday": "ruby tuesday",
    "olive garden": "olive garden",
    "outback steakhouse": "outback steakhouse",
    "longhorn steakhouse": "longhorn steakhouse",
    "ruths chris steak": "ruths chris",
    "ruths chris steak house": "ruths chris",
    "capital grille": "the capital grille",
    "the capital grille": "the capital grille",
    "stk steakhouse": "stk steakhouse",
    "yard house": "yard house",
    "earls": "earls",
    "boston market": "boston market",
    "melting pot": "the melting pot",
    "the melting pot": "the melting pot",
    "old spaghetti factory": "old spaghetti factory",
    "the old spaghetti factory": "old spaghetti factory",
    "barcelona wine": "barcelona wine bar",
    "barcelona wine bar": "barcelona wine bar",
    "hard rock": "hard rock cafe",
    "hard rock cafe": "hard rock cafe",
    "jack browns beer and burger joint": "jack browns",
    "the counter": "the counter",
    # Convenience / campus / virtual / institutional foodservice chains
    "wawa": "wawa",
    "sheetz": "sheetz",
    "caseys": "caseys",
    "walmart": "walmart bakery",
    "walmart bakery": "walmart bakery",
    "farmers fridge": "farmers fridge",
    "chip city": "chip city",
    "sodexo": "sodexo",
    "aramark": "aramark",
    "chartwells": "chartwells",
    "pardon my cheesesteak": "pardon my cheesesteak",
    "cosmic wings": "cosmic wings",
    "mrbeast burger": "mrbeast burger",
    "pasquallys": "pasquallys",
    "pasquallys pizza": "pasquallys",
    "its just wings": "its just wings",
    # Retail, pharmacy, convenience, and supermarket chains
    "kroger": "kroger",
    "food lion": "food lion",
    "harris teeter": "harris teeter",
    "stop and shop": "stop and shop",
    "stop shop": "stop and shop",
    "costco": "costco",
    "costco wholesale": "costco",
    "walgreens": "walgreens",
    "cvs": "cvs",
    "cvs pharmacy": "cvs",
    "7 eleven": "7 eleven",
    "7 11": "7 eleven",
    "circle k": "circle k",
}

COMMON_CHAINS = frozenset(COMMON_CHAIN_TO_BRAND.keys())

# Unambiguous trademark stems matched on whole-word prefixes (longest first)
CHAIN_BRAND_PREFIXES: tuple[tuple[str, str], ...] = tuple(
    sorted(
        {
            "kroger": "kroger",
            "food lion": "food lion",
            "harris teeter": "harris teeter",
            "stop and shop": "stop and shop",
            "stop shop": "stop and shop",
            "costco": "costco",
            "costco wholesale": "costco",
            "walgreens": "walgreens",
            "cvs": "cvs",
            "cvs pharmacy": "cvs",
            "7 eleven": "7 eleven",
            "7 11": "7 eleven",
            "circle k": "circle k",
            "starbucks": "starbucks",
            "dunkin": "dunkin",
            "mcdonalds": "mcdonalds",
            "chipotle": "chipotle",
            "chick fil a": "chick fil a",
            "wendys": "wendys",
            "taco bell": "taco bell",
            "panda express": "panda express",
            "burger king": "burger king",
            "dominos": "dominos",
            "pizza hut": "pizza hut",
            "papa johns": "papa johns",
            "papa murphys": "papa murphys",
            "little caesars": "little caesars",
            "blaze pizza": "blaze pizza",
            "mod pizza": "mod pizza",
            "marcos pizza": "marcos pizza",
            "hungry howies": "hungry howies",
            "donatos pizza": "donatos pizza",
            "sbarro": "sbarro",
            "mellow mushroom": "mellow mushroom",
            "uno pizzeria": "uno pizzeria",
            "pieology": "pieology",
            "round table pizza": "round table pizza",
            "pizza my heart": "pizza my heart",
            "prince street pizza": "prince street pizza",
            "cottage inn pizza": "cottage inn pizza",
            "gumbys pizza": "gumbys pizza",
            "stoners pizza": "stoners pizza",
            "d p dough": "dp dough",
            "dp dough": "dp dough",
            "hunt brothers pizza": "hunt brothers pizza",
            "jimmy johns": "jimmy johns",
            "jersey mikes": "jersey mikes",
            "firehouse subs": "firehouse subs",
            "potbelly": "potbelly",
            "which wich": "which wich",
            "quiznos": "quiznos",
            "blimpie": "blimpie",
            "pita pit": "pita pit",
            "the pita pit": "pita pit",
            "capriottis": "capriottis",
            "charleys philly": "charleys",
            "charleys cheesesteaks": "charleys",
            "port of subs": "port of subs",
            "earl of sandwich": "earl of sandwich",
            "cheba hut": "cheba hut",
            "daves cosmic subs": "daves cosmic subs",
            "primohoagies": "primohoagies",
            "mcalisters deli": "mcalisters deli",
            "jasons deli": "jasons deli",
            "shake shack": "shake shack",
            "sweetgreen": "sweetgreen",
            "five guys": "five guys",
            "in n out": "in n out",
            "habit burger": "habit burger",
            "smashburger": "smashburger",
            "whataburger": "whataburger",
            "culvers": "culvers",
            "freddys frozen custard": "freddys",
            "steak n shake": "steak n shake",
            "fatburger": "fatburger",
            "wayback burgers": "wayback burgers",
            "wahlburgers": "wahlburgers",
            "burgerfi": "burgerfi",
            "jack in the box": "jack in the box",
            "carls jr": "carls jr",
            "hardees": "hardees",
            "arbys": "arbys",
            "popeyes": "popeyes",
            "raising canes": "raising canes",
            "wingstop": "wingstop",
            "bojangles": "bojangles",
            "zaxbys": "zaxbys",
            "slim chickens": "slim chickens",
            "daves hot chicken": "daves hot chicken",
            "el pollo loco": "el pollo loco",
            "pollo campero": "pollo campero",
            "jollibee": "jollibee",
            "bb q chicken": "bb q chicken",
            "bonchon": "bonchon",
            "buffalo wild wings": "buffalo wild wings",
            "krispy krunchy chicken": "krispy krunchy chicken",
            "chicken salad chick": "chicken salad chick",
            "qdoba": "qdoba",
            "moes southwest": "moes",
            "moes original bbq": "moes original bbq",
            "del taco": "del taco",
            "velvet taco": "velvet taco",
            "chronic tacos": "chronic tacos",
            "rusty taco": "rusty taco",
            "laredo taco": "laredo taco",
            "illegal petes": "illegal petes",
            "salsaritas": "salsaritas",
            "el jefes taqueria": "el jefes taqueria",
            "peets": "peets",
            "philz": "philz",
            "blue bottle": "blue bottle",
            "la colombe": "la colombe",
            "bluestone lane": "bluestone lane",
            "dutch bros": "dutch bros",
            "7 brew": "7 brew",
            "caribou coffee": "caribou coffee",
            "coffee bean and tea leaf": "coffee bean and tea leaf",
            "the coffee bean": "coffee bean and tea leaf",
            "tim hortons": "tim hortons",
            "au bon pain": "au bon pain",
            "pret a manger": "pret a manger",
            "panera": "panera",
            "einstein bros": "einstein bros",
            "brueggers": "brueggers",
            "corner bakery": "corner bakery",
            "tatte bakery": "tatte",
            "levain bakery": "levain bakery",
            "paris baguette": "paris baguette",
            "tous les jours": "tous les jours",
            "85c": "85c",
            "beard papas": "beard papas",
            "krispy kreme": "krispy kreme",
            "shipley do nuts": "shipley donuts",
            "voodoo doughnut": "voodoo doughnut",
            "parlor doughnuts": "parlor doughnuts",
            "cinnaholic": "cinnaholic",
            "cinnabon": "cinnabon",
            "auntie annes": "auntie annes",
            "wetzels pretzels": "wetzels pretzels",
            "bens soft pretzels": "bens soft pretzels",
            "philly pretzel factory": "philly pretzel factory",
            "insomnia cookies": "insomnia cookies",
            "crumbl": "crumbl",
            "tiffs treats": "tiffs treats",
            "great american cookies": "great american cookies",
            "nothing bundt cakes": "nothing bundt cakes",
            "rocky mountain chocolate": "rocky mountain chocolate factory",
            "kung fu tea": "kung fu tea",
            "gong cha": "gong cha",
            "sharetea": "sharetea",
            "yi fang": "yi fang",
            "tiger sugar": "tiger sugar",
            "moge tee": "moge tee",
            "moge tea": "moge tee",
            "ding tea": "ding tea",
            "happy lemon": "happy lemon",
            "chatime": "chatime",
            "vivi bubble tea": "vivi bubble tea",
            "chicha san chen": "chicha san chen",
            "taichi bubble tea": "taichi bubble tea",
            "the whale tea": "the whale tea",
            "tsaocaa": "tsaocaa",
            "argo tea": "argo tea",
            "sweetwaters coffee": "sweetwaters",
            "bitty and beaus": "bitty and beaus",
            "haraz coffee": "haraz coffee",
            "poindexter coffee": "poindexter coffee",
            "wfm coffee": "wfm coffee bar",
            "barnes and noble cafe": "barnes and noble cafe",
            "baskin robbins": "baskin robbins",
            "cold stone": "cold stone",
            "dairy queen": "dairy queen",
            "ben and jerrys": "ben and jerrys",
            "haagen dazs": "haagen dazs",
            "van leeuwen": "van leeuwen",
            "jenis splendid": "jenis",
            "salt and straw": "salt and straw",
            "marble slab": "marble slab",
            "pinkberry": "pinkberry",
            "dippin dots": "dippin dots",
            "sub zero nitrogen": "sub zero ice cream",
            "the baked bear": "the baked bear",
            "mochinut": "mochinut",
            "meet fresh": "meet fresh",
            "mango mango": "mango mango",
            "jamba": "jamba",
            "tropical smoothie": "tropical smoothie",
            "smoothie king": "smoothie king",
            "juice it up": "juice it up",
            "nekter juice": "nekter",
            "pressed juicery": "pressed juicery",
            "rush bowls": "rush bowls",
            "playa bowls": "playa bowls",
            "frutta bowls": "frutta bowls",
            "everbowl": "everbowl",
            "nautical bowls": "nautical bowls",
            "oakberry": "oakberry",
            "sunlife organics": "sunlife organics",
            "shake smart": "shake smart",
            "toastique": "toastique",
            "freshii": "freshii",
            "freshens": "freshens",
            "pokeworks": "pokeworks",
            "pokemoto": "pokemoto",
            "poke bros": "poke bros",
            "just poke": "just poke",
            "zenshi": "zenshi",
            "snowfox": "snowfox",
            "bento sushi": "bento sushi",
            "hissho sushi": "hissho sushi",
            "kikka sushi": "kikka sushi",
            "sarku japan": "sarku japan",
            "gyu kaku": "gyu kaku",
            "marugame udon": "marugame udon",
            "bibibop": "bibibop",
            "pei wei": "pei wei",
            "p f changs": "pf changs",
            "tasty pot": "tasty pot",
            "happy lamb hot pot": "happy lamb hot pot",
            "ygf malatang": "ygf malatang",
            "mecha noodle": "mecha noodle bar",
            "noodles and company": "noodles and company",
            "honeygrow": "honeygrow",
            "wow bao": "wow bao",
            "the halal guys": "the halal guys",
            "halal guys": "the halal guys",
            "the halal shack": "the halal shack",
            "halal shack": "the halal shack",
            "naf naf": "naf naf grill",
            "mezeh": "mezeh",
            "garbanzo mediterranean": "garbanzo",
            "the flame broiler": "flame broiler",
            "ono hawaiian": "ono hawaiian bbq",
            "golden krust": "golden krust",
            "dickeys barbecue": "dickeys",
            "man vs fries": "man vs fries",
            "mr fries man": "mr fries man",
            "fat shack": "fat shack",
            "cousins maine lobster": "cousins maine lobster",
            "lukes lobster": "lukes lobster",
            "red lobster": "red lobster",
            "waffle house": "waffle house",
            "ihop": "ihop",
            "dennys": "dennys",
            "first watch": "first watch",
            "another broken egg": "another broken egg",
            "the original pancake house": "original pancake house",
            "original pancake house": "original pancake house",
            "perkins restaurant": "perkins",
            "applebees": "applebees",
            "chilis": "chilis",
            "tgi fridays": "tgi fridays",
            "olive garden": "olive garden",
            "outback steakhouse": "outback steakhouse",
            "longhorn steakhouse": "longhorn steakhouse",
            "ruths chris": "ruths chris",
            "the capital grille": "the capital grille",
            "stk steakhouse": "stk steakhouse",
            "yard house": "yard house",
            "the melting pot": "the melting pot",
            "the old spaghetti factory": "old spaghetti factory",
            "barcelona wine bar": "barcelona wine bar",
            "hard rock cafe": "hard rock cafe",
            "newks eatery": "newks eatery",
            "zoes kitchen": "zoes kitchen",
            "wawa": "wawa",
            "sheetz": "sheetz",
            "farmers fridge": "farmers fridge",
            "sodexo": "sodexo",
            "aramark": "aramark",
            "chartwells": "chartwells",
            "pardon my cheesesteak": "pardon my cheesesteak",
            "cosmic wings": "cosmic wings",
            "mrbeast burger": "mrbeast burger",
            "pasquallys": "pasquallys",
            "its just wings": "its just wings",
        }.items(),
        key=lambda kv: (-len(kv[0]), kv[0]),
    )
)

BROAD_KEYWORDS = re.compile(
    r"\b(coffee|cafe|caff[eè]|espresso|roaster|starbucks|peet'?s|philz|blue bottle|"
    r"boba|bubble tea|milk tea|fruit tea|yi fang|sharetea|heytea|chicha|gong cha|"
    r"happy lemon|tp tea|tiger sugar|tiger tea|t4\b|tea hut|asha tea|feng cha|"
    r"bakery|bakeshop|patisserie|tous les jours|85c|85°c|sheng kee|paris baguette|"
    r"crumbl|bundt|cookie|cookies|donut|donuts|doughnut|cupcake|ice cream|gelato|"
    r"frozen yogurt|froyo|yogurt park|uji time|menchie|baskin|juicery|smoothie|"
    r"jamba|bambu|see'?s candies|chocolat|confection|custard)\b",
    re.I,
)

NON_FOOD_CORP_RE = re.compile(
    r"\b(psychotherapy|counseling|dental|dentist|orthodont|chiropract|law office|"
    r"attorney|realty|real estate|insurance|accounting|tax service|auto repair|"
    r"barber|hair salon|nail salon|dry clean|laundromat|all in bits|construction|"
    r"plumbing|consulting|investments|holdings|management llc|properties llc|"
    r"sba small 7a)\b",
    re.I,
)

DINING_HALL_RE = re.compile(
    r"\b(dining hall|dining commons|dining center|resident dining|residential dining|"
    r"campus dining|student dining|commons dining|sodexo|aramark|chartwells)\b",
    re.I,
)

VIRTUAL_OR_VANDAL_REST_RE = re.compile(
    r"(\bsba small 7a\b|\bbarnyard college\b|"
    r"\bpardon my cheesesteak\b|\bcosmic wings\b|\bmrbeast burger\b|\bpasqually['’`]?s\b|"
    r"\bit['’`]?s just wings\b|\bthrilled cheese\b|\bsuper mega dilla\b|\btender shack\b|"
    r"\bhootie['’`]?s burger bar\b|\bconviction chicken\b|\bneighborhood wings\b)",
    re.I,
)

AIRSIDE_OR_STADIUM_REST_RE = re.compile(
    r"(\blogan (?:international )?airport\b|\bjfk intl airport\b|"
    r"\bjohn f kennedy international airport\b|\bnewark liberty international airport\b|"
    r"\bharry reid international airport\b|\b(?:1701|2077) airport (?:blvd|boulevard)\b|"
    r"\bden concourse [a-c]\b|\blax,?\s*1 world way\b|"
    r"\bterminal [1-9a-e],?\s*(?:sp |near |near at )?gate\b|"
    r"\bgate [a-f]\d+\s*post security\b|\bterminal [a-e]\s*post security\b|"
    r"\bfenway park\b|\bwrigley field\b|\byankee stadium\b|\bmercedes-benz stadium\b|"
    r"\bmadison square garden\b|\btd garden\b|\bben hill griffin stadium\b|"
    r"\bnear section \d+\b)",
    re.I,
)

_BARE_AIRPORT_TERMINAL_ADDR_RE = re.compile(
    r"^(?:terminal [a-e1-9]|5757 wayne newton\b)",
    re.I,
)

_ZERO_WIDTH_RE = re.compile(r"[​‌‍‎‏﻿]+")
_DBA_PREFIX_RE = re.compile(r"^.*?\b(?:d\.?\s*b\.?\s*a|d/b/a)\.?(?=\s|:|-|$)\s*[:\-]?\s*", re.I)

SOURCE_RANK = {"alltheplaces": 5, "osm": 4, "overture": 3, "foursquare": 2, "gov": 1}

# Overture `upstream_datasets` that are business-registry filings (legal entities at an address), not storefront listings.
REGISTRY_UPSTREAM_DATASETS = frozenset({"BrightQuery"})


def _has_contact(value: Any) -> bool:
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, tuple, set)):
        return any(_has_contact(v) for v in value)
    return bool(value)


def is_unlisted_registry_record(
    name: str,
    upstreams: Iterable[str] | None,
    websites: Any = None,
    phones: Any = None,
) -> bool:
    """
    True for a legal-entity-named record sourced ONLY from a business registry (e.g. Overture's BrightQuery)
    that also has no website and no phone: an unrecognizable pin or a duplicate of a properly named storefront.
    A registry record that lists a website or phone is a real, contactable business and stays.
    """
    ups = set(upstreams or ())
    if not ups or not ups <= REGISTRY_UPSTREAM_DATASETS:
        return False
    return has_legal_suffix(name) and not _has_contact(websites) and not _has_contact(phones)



def repair_mojibake(s: str) -> str:
    """
    Repair UTF-8 strings that were double-encoded through Latin-1 (e.g. `'CafÃ©'` -> `'Café'`,
    `'Daveâ\\x80\\x99s'` -> `'Dave’s'`, `'Tea-DÅ\\x8d'` -> `'Tea-Dō'`, `'aÃ§aÃ\\xad'` -> `'açaí'`),
    including NEL (`0x85`) whitespace-collapsed CJK sequences, while never altering valid Latin-1
    or Unicode text (`'Café'`, `'BRÛ artisan coffee works'`, `'CAFFÈ del CORSO'`, `'×'`, `'—'`).
    Also strips invisible zero-width and bidi format marks.
    """
    if not s or s.isascii():
        return s or ""
    out = s
    if all(ord(ch) <= 255 for ch in out) and any(ord(ch) >= 128 for ch in out):
        raw_bytes = out.encode("latin-1")
        decoded: str | None = None
        try:
            cand = raw_bytes.decode("utf-8")
            if cand != out and not any(0x0250 <= ord(c) <= 0x02AF for c in cand):
                decoded = cand
        except UnicodeDecodeError:
            # Handle `.split()` collapsing U+0085 (NEL) continuation byte to ASCII space inside 3/4-byte UTF-8
            if any(0x80 <= b <= 0x9F for b in raw_bytes):
                repaired = bytearray()
                for idx, byte in enumerate(raw_bytes):
                    if (
                        byte == 0x20
                        and idx > 0
                        and 0xE0 <= raw_bytes[idx - 1] <= 0xF4
                        and idx + 1 < len(raw_bytes)
                        and 0x80 <= raw_bytes[idx + 1] <= 0xBF
                    ):
                        repaired.append(0x85)
                    else:
                        repaired.append(byte)
                try:
                    cand = bytes(repaired).decode("utf-8")
                    if cand != out:
                        decoded = cand
                except UnicodeDecodeError:
                    pass
        if decoded is not None:
            out = decoded
    elif "â€" in out or "Ã" in out:
        try:
            cand = out.encode("cp1252").decode("utf-8")
            if cand != out and not any(0x0250 <= ord(c) <= 0x02AF for c in cand):
                out = cand
        except (UnicodeEncodeError, UnicodeDecodeError):
            pass

    if _ZERO_WIDTH_RE.search(out):
        had_leading_space = out[:1] == " "
        had_trailing_space = out[-1:] == " "
        out = _ZERO_WIDTH_RE.sub("", out)
        if not had_leading_space:
            out = out.lstrip(" ")
        if not had_trailing_space:
            out = out.rstrip(" ")
    # C1 control characters left after the repair are stray bytes, never text (`'Big "H"\x9d BBQ'`).
    return re.sub(r"[\x80-\x9f]", "", out)


def ascii_fold(s: str) -> str:
    """Fold accented Latin characters to plain ASCII."""
    if not s:
        return ""
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii")


def has_cjk(s: str) -> bool:
    """Return True if `s` contains CJK Unified Ideographs."""
    return any("一" <= ch <= "鿿" for ch in (s or ""))


def clean_dba_name(raw: str) -> str:
    """
    Repair mojibake and strip corporate legal prefixes preceding `DBA` / `D.B.A.` / `d/b/a`, e.g.:
    `'Roma Ventures Llc Dba Caffe Roma' -> 'Caffe Roma'`.
    """
    if not raw:
        return ""
    repaired = repair_mojibake(raw).strip()
    if not repaired:
        return ""
    cleaned = _DBA_PREFIX_RE.sub("", repaired).strip()
    return cleaned or repaired


_NORM_NAME_CACHE: dict[str, tuple[str, str, frozenset[str]]] = {}
_NORM_ADDR_CACHE: dict[str, tuple[str, str]] = {}


def normalize_name(raw: str) -> tuple[str, str, set[str]]:
    """
    Return `(full_norm, core_norm, core_tokens)` for a venue name.
    Strips DBA prefixes, store numbers (`#123`), punctuation, and generic dining stopwords.
    """
    if not raw:
        return "", "", set()
    cached = _NORM_NAME_CACHE.get(raw)
    if cached is not None:
        return cached[0], cached[1], set(cached[2])
    cleaned = clean_dba_name(raw)
    cjk_present = has_cjk(cleaned)
    s = ascii_fold(cleaned).lower()
    s = re.sub(r"#\s*\d+", " ", s)
    s = re.sub(r"['’`]", "", s)
    s = re.sub(r"&", " and ", s)
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    tokens = [t for t in s.split() if t]
    core_tokens = [t for t in tokens if t not in GENERIC_WORDS]
    if not core_tokens and not cjk_present:
        core_tokens = [
            t for t in tokens if t not in {"the", "and", "inc", "llc", "berkeley", "millbrae"}
        ]
    full_norm = " ".join(tokens)
    core_norm = " ".join(core_tokens)
    core_set = frozenset(core_tokens)
    if len(_NORM_NAME_CACHE) < 150000:
        _NORM_NAME_CACHE[raw] = (full_norm, core_norm, core_set)
    return full_norm, core_norm, set(core_set)


def normalize_address(addr: str | None) -> tuple[str, str]:
    """
    Canonicalize a street address into `(house_num, street_root)`,
    e.g. `'1435 N El Camino Real, Ste B'` -> `('1435', 'el camino')`.
    """
    if not addr:
        return "", ""
    cached = _NORM_ADDR_CACHE.get(addr)
    if cached is not None:
        return cached
    s = ascii_fold(addr).lower()
    s = s.split(",")[0]
    s = re.sub(r"\b(ste|suite|unit|apt|bldg|fl|floor|rm|room|spc|space)\b.*$", "", s)
    s = re.sub(r"#.*$", "", s)
    s = re.sub(r"^\s*(\d+)\s*-\s*([a-z])\b", r"\1\2", s)
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    toks = s.split()
    if not toks:
        return "", ""
    m = re.match(r"^(\d+)[a-z]?$", toks[0])
    if not m:
        return "", ""
    hnum = m.group(1)
    rest = toks[1:]
    while rest and rest[0] in DIR_TOKENS:
        rest = rest[1:]
    while rest and rest[-1] in DIR_TOKENS:
        rest = rest[:-1]
    while len(rest) > 1 and rest[-1] in STREET_SUFFIXES:
        if rest[-1] == "real" and len(rest) >= 2 and rest[-2] == "camino":
            rest = rest[:-1]
            break
        rest = rest[:-1]
    street_root = " ".join(rest[:2]) if rest else ""
    res = (hnum, street_root)
    if len(_NORM_ADDR_CACHE) < 150000:
        _NORM_ADDR_CACHE[addr] = res
    return res


def normalize_phone(phone: Any) -> str:
    """Normalize US phone strings/lists to a 10-digit string, or `''` if invalid."""
    if not phone:
        return ""
    if isinstance(phone, (list, tuple)):
        phone = phone[0] if phone else ""
    digits = re.sub(r"\D+", "", str(phone))
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    return digits if len(digits) == 10 else ""


def normalize_domain(website: Any) -> str:
    """
    Extract lowercase domain from URL/list while excluding delivery, social,
    and POS ordering aggregators (`doordash.com`, `toasttab.com`, `yelp.com`, etc.).
    """
    if not website:
        return ""
    if isinstance(website, (list, tuple)):
        website = website[0] if website else ""
    s = str(website).lower().strip()
    s = re.sub(r"^https?://", "", s)
    s = re.sub(r"^www\.", "", s)
    dom = s.split("/")[0].split("?")[0].split(":")[0]
    if not dom or "." not in dom or dom in AGGREGATOR_DOMAINS:
        return ""
    parts = dom.split(".")
    if len(parts) >= 2:
        base = ".".join(parts[-2:])
        if base in AGGREGATOR_DOMAINS:
            return ""
    return dom


def harmonize_category(
    name: str,
    is_strict: bool,
    is_broad: bool,
    is_bar_only: bool,
    cat_hint: str = "",
) -> str:
    """Classify a venue into `'strict'` (meal restaurant), `'broad'` (cafe/bakery/sweet), or `'bar'`."""
    if is_bar_only and not is_broad and not is_strict:
        return "bar"
    combined = f"{name} {cat_hint}"
    if BROAD_KEYWORDS.search(combined):
        low = name.lower()
        if any(
            x in low
            for x in (
                "neal's coffee shop",
                "peters cafe",
                "peter's cafe",
                "hong kong style",
                "milli cafe",
                "venus restaurant",
            )
        ):
            return "strict"
        if any(
            x in cat_hint.lower()
            for x in (
                "diner",
                "breakfast_and_brunch",
                "american_restaurant",
                "chinese_restaurant",
                "vietnamese_restaurant",
            )
        ):
            if not any(
                b in low
                for b in (
                    "starbucks",
                    "peet",
                    "boba",
                    "tea",
                    "bakery",
                    "donut",
                    "crumbl",
                    "yogurt",
                    "gelato",
                    "ice cream",
                    "tous les jours",
                    "85c",
                    "sheng kee",
                )
            ):
                return "strict"
        return "broad"
    if is_strict:
        return "strict"
    if is_broad:
        return "broad"
    return "bar"


def _build_chain_prefix_index() -> dict[str, tuple[tuple[str, str, str], ...]]:
    by_tok: dict[str, list[tuple[str, str, str]]] = defaultdict(list)
    for pfx, brand in CHAIN_BRAND_PREFIXES:
        first_tok = pfx.split(" ", 1)[0]
        if first_tok:
            by_tok[first_tok].append((pfx, pfx + " ", brand))
    return {k: tuple(v) for k, v in by_tok.items()}


_CHAIN_PREFIXES_BY_FIRST_TOKEN = _build_chain_prefix_index()


def _match_chain_brand(fn: str, cn: str) -> str | None:
    """Return canonical chain brand key in O(1) expected time if `(fn, cn)` matches a chain."""
    if cn in COMMON_CHAIN_TO_BRAND:
        return COMMON_CHAIN_TO_BRAND[cn]
    if fn in COMMON_CHAIN_TO_BRAND:
        return COMMON_CHAIN_TO_BRAND[fn]

    if fn:
        ft_fn = fn.split(" ", 1)[0]
        cands = _CHAIN_PREFIXES_BY_FIRST_TOKEN.get(ft_fn)
        if cands:
            for pfx, pfx_sp, brand in cands:
                if fn == pfx or fn.startswith(pfx_sp):
                    return brand

    if cn and cn != fn:
        ft_cn = cn.split(" ", 1)[0]
        cands = _CHAIN_PREFIXES_BY_FIRST_TOKEN.get(ft_cn)
        if cands:
            for pfx, pfx_sp, brand in cands:
                if cn == pfx or cn.startswith(pfx_sp):
                    return brand

    return None


def chain_brand_key(
    name: str,
    core_norm: str | None = None,
    full_norm: str | None = None,
) -> str:
    """Return canonical brand identifier for grouping multiple storefronts of the same chain."""
    if core_norm is None or full_norm is None:
        fn, cn, _ = normalize_name(name)
    else:
        fn, cn = full_norm, core_norm
    matched = _match_chain_brand(fn, cn)
    if matched is not None:
        return matched
    # Also check taxonomy patterns for canonical brand key
    if _PHARMACY_CHAIN_RE.search(name) or (fn and _PHARMACY_CHAIN_RE.search(fn)):
        m = _PHARMACY_CHAIN_RE.search(name) or _PHARMACY_CHAIN_RE.search(fn)
        if m:
            tok = m.group(0).lower()
            if "cvs" in tok:
                return "cvs"
            if "walgreens" in tok:
                return "walgreens"
            if "rite aid" in tok:
                return "rite aid"
    if _SUPERMARKET_CHAIN_RE.search(name) or (fn and _SUPERMARKET_CHAIN_RE.search(fn)):
        m = _SUPERMARKET_CHAIN_RE.search(name) or _SUPERMARKET_CHAIN_RE.search(fn)
        if m:
            tok = m.group(0).lower()
            if "kroger" in tok:
                return "kroger"
            if "food lion" in tok:
                return "food lion"
            if "harris teeter" in tok:
                return "harris teeter"
            if "stop" in tok:
                return "stop and shop"
            if "costco" in tok:
                return "costco"
    if _CONVENIENCE_CHAIN_RE.search(name) or (fn and _CONVENIENCE_CHAIN_RE.search(fn)):
        m = _CONVENIENCE_CHAIN_RE.search(name) or _CONVENIENCE_CHAIN_RE.search(fn)
        if m:
            tok = m.group(0).lower()
            if "7" in tok:
                return "7 eleven"
            if "circle k" in tok:
                return "circle k"
    return cn or fn or name.strip().lower()


def is_chain_venue(
    name: str,
    sources: Iterable[str] = (),
    core_norm: str | None = None,
    full_norm: str | None = None,
) -> bool:
    """Return True if a venue is verified by AllThePlaces or matches a national/multi-campus chain."""
    if "alltheplaces" in sources:
        return True
    if core_norm is None or full_norm is None:
        fn, cn, _ = normalize_name(name)
    else:
        fn, cn = full_norm, core_norm
    if _match_chain_brand(fn, cn) is not None:
        return True
    for pat in (_SUPERMARKET_CHAIN_RE, _CONVENIENCE_CHAIN_RE, _FUEL_BRAND_RE, _PHARMACY_CHAIN_RE):
        if pat.search(name) or (fn and pat.search(fn)) or (cn and pat.search(cn)):
            return True
    return False


def is_dining_hall(name: str) -> bool:
    """Return True if `name` represents a university dining hall / resident dining commons."""
    if not name:
        return False
    return bool(DINING_HALL_RE.search(name))


def is_restricted_poi(name: str, addr: str = "") -> bool:
    """
    Return True if a POI is behind airside airport security, inside a ticketed stadium concourse,
    a virtual delivery-only ghost brand, OSM vandalism (`Barnyard College`), or a non-food SBA record.
    """
    nm = name or ""
    ad = (addr or "").strip()
    if VIRTUAL_OR_VANDAL_REST_RE.search(nm):
        return True
    if ad and _BARE_AIRPORT_TERMINAL_ADDR_RE.search(ad):
        return True
    combined = f"{nm} | {ad}" if ad else nm
    return bool(AIRSIDE_OR_STADIUM_REST_RE.search(combined))


def _extract_stop_id(
    stop_id: str = "",
    raw_tags: Mapping[str, Any] | None = None,
    rec: Mapping[str, Any] | None = None,
) -> str:
    if stop_id and str(stop_id).strip():
        return str(stop_id).strip()
    for bag in (raw_tags, rec):
        if bag:
            for key in ("stop_id", "gtfs:stop_id", "ref"):
                val = bag.get(key)
                if val is not None and str(val).strip():
                    return str(val).strip()
    return ""


def _augment_osm_primary_tag(tags: Mapping[str, Any]) -> Mapping[str, Any]:
    ptag = tags.get("primary_tag")
    if ptag and "=" in str(ptag):
        k, v = str(ptag).split("=", 1)
        ks = k.strip()
        if ks and ks not in tags:
            return {**tags, ks: v.strip()}
    return tags


def _classify_source_signal(
    src_norm: str,
    nm: str,
    clean_cat_label: str,
    clean_cuisine: str,
    raw_tags: Mapping[str, Any] | None,
    fsq_category_labels: Sequence[str] | None,
    fsq_category_ids: Sequence[str] | None,
    overture_hierarchy: Sequence[str] | None,
    basic_category: str,
) -> TaxonomyMatch | None:
    if src_norm in {"osm", "alltheplaces"}:
        if raw_tags:
            m = classify_osm_tags(_augment_osm_primary_tag(raw_tags), name=nm)
            if m is not None:
                return m
        if clean_cat_label and clean_cat_label.lower() != "chain":
            pseudo: dict[str, str] = {}
            if clean_cuisine:
                pseudo["cuisine"] = clean_cuisine
            if "=" in clean_cat_label:
                k, v = clean_cat_label.split("=", 1)
                pseudo[k.strip()] = v.strip()
                m = classify_osm_tags(pseudo, name=nm)
                if m is not None:
                    return m
            else:
                m = classify_osm_tags({**pseudo, "amenity": clean_cat_label}, name=nm)
                if m is not None:
                    return m
                m = classify_osm_tags({**pseudo, "shop": clean_cat_label}, name=nm)
                if m is not None:
                    return m
        return classify_osm_tags({}, name=nm)

    if src_norm == "foursquare":
        labels: Sequence[str] = fsq_category_labels or ([clean_cat_label] if clean_cat_label else ())
        cids: Sequence[str] = fsq_category_ids or ()
        m = classify_foursquare(labels, category_ids=cids, name=nm)
        if m is not None:
            return m
        if clean_cat_label:
            m = classify_overture(
                clean_cat_label,
                hierarchy=overture_hierarchy or (),
                name=nm,
                basic_category=basic_category,
            )
            if m is not None:
                return m
        return None

    return classify_overture(
        clean_cat_label,
        hierarchy=overture_hierarchy or (),
        name=nm,
        basic_category=basic_category,
    )


def _extract_web_domain_from_mapping(rec: Mapping[str, Any]) -> str:
    if "web_domain" in rec and rec["web_domain"]:
        return normalize_domain(rec["web_domain"])
    raw_dom = rec.get("domain")
    if raw_dom and raw_dom not in TAXONOMY_DOMAINS:
        if isinstance(raw_dom, (list, tuple)) or (isinstance(raw_dom, str) and "." in raw_dom):
            wd = normalize_domain(raw_dom)
            if wd:
                return wd
    if "website" in rec and rec["website"]:
        return normalize_domain(rec["website"])
    if "websites" in rec and rec["websites"]:
        return normalize_domain(rec["websites"])
    return ""


def prepare_candidate(
    src: str,
    rec_id: str,
    name: str,
    lat: float,
    lon: float,
    addr: str = "",
    city: str = "",
    is_strict: bool = True,
    is_broad: bool = True,
    is_bar: bool = False,
    cat_label: str = "",
    cuisine: str = "",
    phone: Any = "",
    website: Any = "",
    conf: float = 0.9,
    verified_open: bool = True,
    *,
    type_code: int | None = None,
    secondary_type_code: int | None = None,
    taxonomy_match: TaxonomyMatch | None = None,
    raw_tags: Mapping[str, Any] | None = None,
    fsq_category_labels: Sequence[str] | None = None,
    fsq_category_ids: Sequence[str] | None = None,
    overture_hierarchy: Sequence[str] | None = None,
    basic_category: str = "",
    stop_id: str = "",
) -> dict[str, Any] | None:
    """Build a normalized candidate POI dictionary, or `None` if `name` is blank."""
    nm = clean_dba_name(name)
    if not nm:
        return None
    clean_addr = repair_mojibake(addr or "").strip()
    clean_city = repair_mojibake(city or "").strip()
    clean_cat_label = repair_mojibake(cat_label or "").strip()
    clean_cuisine = repair_mojibake(cuisine or "").strip()
    fn, cn, ctoks = normalize_name(nm)
    hnum, sroot = normalize_address(clean_addr)

    legacy_bar_input = bool(
        is_bar
        and not is_strict
        and not is_broad
        and taxonomy_match is None
        and type_code is None
        and raw_tags is None
        and fsq_category_labels is None
        and overture_hierarchy is None
        and not basic_category
    )

    tmatch_obj: TaxonomyMatch | None = None
    is_legacy_bar_only = False
    legacy_cat_fallback: str | None = None

    if taxonomy_match is not None:
        tc = int(taxonomy_match.code)
        sec_raw = int(secondary_type_code) if secondary_type_code is not None else taxonomy_match.secondary_code
        sec_tc = (
            sec_raw
            if (sec_raw is not None and sec_raw != tc and (sec_raw in _TYPE_BY_CODE or get_type_by_code(sec_raw) is not None))
            else None
        )
        dom = taxonomy_match.domain
        is_gen = bool(taxonomy_match.is_generic)
        if sec_tc == taxonomy_match.secondary_code:
            tmatch_obj = taxonomy_match
    elif type_code is not None:
        tt = _TYPE_BY_CODE.get(int(type_code)) or get_type_by_code(int(type_code))
        if tt is None:
            raise ValueError(f"Unknown taxonomy type_code: {type_code!r}")
        tc = tt.code
        sec_raw = int(secondary_type_code) if secondary_type_code is not None else None
        sec_tc = (
            sec_raw
            if (sec_raw is not None and sec_raw != tc and (sec_raw in _TYPE_BY_CODE or get_type_by_code(sec_raw) is not None))
            else None
        )
        dom = tt.domain
        is_gen = False
    else:
        m = _classify_source_signal(
            src_norm=src.lower().strip(),
            nm=nm,
            clean_cat_label=clean_cat_label,
            clean_cuisine=clean_cuisine,
            raw_tags=raw_tags,
            fsq_category_labels=fsq_category_labels,
            fsq_category_ids=fsq_category_ids,
            overture_hierarchy=overture_hierarchy,
            basic_category=basic_category,
        )
        legacy_cat_fallback = harmonize_category(
            nm, is_strict, is_broad, is_bar, f"{clean_cat_label} {clean_cuisine}"
        )
        if m is not None:
            tc = m.code
            sec_raw = int(secondary_type_code) if secondary_type_code is not None else m.secondary_code
            sec_tc = (
                sec_raw
                if (sec_raw is not None and sec_raw != tc and (sec_raw in _TYPE_BY_CODE or get_type_by_code(sec_raw) is not None))
                else None
            )
            dom = m.domain
            is_gen = m.is_generic
            if sec_tc == m.secondary_code:
                tmatch_obj = m
            is_legacy_bar_only = bool(legacy_bar_input and tc == 523)
        elif legacy_cat_fallback == "bar":
            tc = 523
            sec_tc = None
            dom = "third_places"
            is_gen = False
            is_legacy_bar_only = bool(legacy_bar_input or (is_bar and not is_strict and not is_broad))
        elif legacy_cat_fallback in {"strict", "broad"} and (is_strict or is_broad):
            fm = _classify_food_signal(
                f"{clean_cat_label} {clean_cuisine}".strip(),
                nm,
                is_meal_hint=(legacy_cat_fallback == "strict"),
            )
            tc = fm.code
            sec_raw = int(secondary_type_code) if secondary_type_code is not None else fm.secondary_code
            sec_tc = (
                sec_raw
                if (sec_raw is not None and sec_raw != tc and (sec_raw in _TYPE_BY_CODE or get_type_by_code(sec_raw) is not None))
                else None
            )
            dom = fm.domain
            is_gen = fm.is_generic
            if sec_tc == fm.secondary_code:
                tmatch_obj = fm
        else:
            return None

    if dom == "food":
        cat = code_to_legacy_cat(tc) or (
            legacy_cat_fallback
            or harmonize_category(nm, is_strict, is_broad, is_bar, f"{clean_cat_label} {clean_cuisine}")
        )
    elif is_legacy_bar_only:
        cat = "bar"
    else:
        cat = "broad"

    eff_stop_id = _extract_stop_id(stop_id, raw_tags)
    cand: dict[str, Any] = {
        "src": src,
        "id": rec_id,
        "name": nm,
        "lat": float(lat),
        "lon": float(lon),
        "addr": clean_addr,
        "city": clean_city,
        "cat": cat,
        "cat_label": clean_cat_label,
        "cuisine": clean_cuisine,
        "phone": normalize_phone(phone),
        "web_domain": normalize_domain(website),
        "domain": dom,
        "type_code": tc,
        "secondary_type_code": sec_tc,
        "is_generic_type": is_gen,
        "is_generic": is_gen,
        "stop_id": eff_stop_id,
        "conf": float(conf),
        "verified_open": bool(verified_open),
        "full_norm": fn,
        "core_norm": cn,
        "core_tokens": ctoks,
        "core_chars": frozenset(cn),
        "hnum": hnum,
        "sroot": sroot,
        "cjk": has_cjk(nm),
    }
    if tmatch_obj is not None:
        cand["taxonomy_match"] = tmatch_obj
    if is_legacy_bar_only:
        cand["_legacy_bar_only"] = True
    return cand


_RAW_TAG_CLASSIFIER_KEYS = (
    "amenity",
    "shop",
    "railway",
    "highway",
    "leisure",
    "tourism",
    "healthcare",
    "public_transport",
    "station",
    "sport",
    "craft",
    "natural",
    "place",
    "primary_tag",
)
_BENCHMARK_NON_FAST_KEYS = frozenset(
    {
        "type_code",
        "t",
        "taxonomy_match",
        "taxonomy",
        "raw_tags",
        "amenity",
        "shop",
        "railway",
        "highway",
        "leisure",
        "healthcare",
        "primary_category",
        "fsq_category_labels",
    }
)


def _ensure_normalized(rec: dict[str, Any]) -> dict[str, Any]:
    """Ensure precomputed normalization & taxonomy keys exist on `rec` (for ad-hoc test/caller dicts)."""
    if (
        "core_norm" in rec
        and "type_code" in rec
        and "web_domain" in rec
        and "core_chars" in rec
        and "hnum" in rec
        and "cjk" in rec
    ):
        return rec

    if (
        "core_norm" in rec
        and "hnum" in rec
        and "cjk" in rec
        and _BENCHMARK_NON_FAST_KEYS.isdisjoint(rec)
    ):
        out = dict(rec)
        if "core_chars" not in out:
            out["core_chars"] = frozenset(out["core_norm"])
        raw_dom = out.get("domain", "")
        if "web_domain" in out:
            web_dom = normalize_domain(out["web_domain"])
        elif isinstance(raw_dom, str) and "." in raw_dom and raw_dom not in TAXONOMY_DOMAINS:
            web_dom = normalize_domain(raw_dom)
        elif "website" in out:
            web_dom = normalize_domain(out.get("website"))
        else:
            web_dom = ""
        cat_val = out.get("cat", "strict")
        tc = 101 if cat_val == "strict" else (142 if cat_val == "broad" else 523)
        out["web_domain"] = web_dom
        out["type_code"] = tc
        out["secondary_type_code"] = None
        out["domain"] = "food" if tc < 200 else "third_places"
        out["is_generic"] = True
        out["is_generic_type"] = True
        out["stop_id"] = str(out.get("stop_id") or "")
        if tc == 523 and cat_val == "bar":
            out["_legacy_bar_only"] = True
        return out

    raw_name = rec.get("name") or rec.get("brand") or ""
    nm = clean_dba_name(str(raw_name))
    clean_addr = repair_mojibake(str(rec.get("addr") or rec.get("address") or "")).strip()
    clean_city = repair_mojibake(str(rec.get("city") or "")).strip()
    clean_cat_label = repair_mojibake(
        str(rec.get("cat_label") or rec.get("primary_category") or rec.get("primary_tag") or "")
    ).strip()
    clean_cuisine = repair_mojibake(str(rec.get("cuisine") or "")).strip()
    fn, cn, ctoks = normalize_name(nm)
    hnum, sroot = normalize_address(clean_addr)
    web_dom = _extract_web_domain_from_mapping(rec)

    raw_tags_in = rec.get("raw_tags")
    if not isinstance(raw_tags_in, Mapping):
        raw_tags_in = rec if any(k in rec for k in _RAW_TAG_CLASSIFIER_KEYS) else None
    eff_stop_id = _extract_stop_id(str(rec.get("stop_id") or ""), raw_tags_in, rec)

    src_val = str(rec.get("src") or rec.get("source") or "osm")
    existing_match = rec.get("taxonomy_match") or rec.get("taxonomy")
    raw_tc = rec.get("type_code") if rec.get("type_code") is not None else rec.get("t")
    raw_sec = rec.get("secondary_type_code") if rec.get("secondary_type_code") is not None else rec.get("t2")

    tmatch_obj: TaxonomyMatch | None = None
    is_legacy_bar_only = bool(rec.get("_legacy_bar_only", False))

    if isinstance(existing_match, TaxonomyMatch):
        tc = existing_match.code
        sec_int = int(raw_sec) if isinstance(raw_sec, int) else existing_match.secondary_code
        sec_tc = sec_int if (sec_int is not None and sec_int != tc and sec_int in _TYPE_BY_CODE) else None
        dom = existing_match.domain
        is_gen = bool(existing_match.is_generic)
        if sec_tc == existing_match.secondary_code:
            tmatch_obj = existing_match
    elif isinstance(raw_tc, int) and not isinstance(raw_tc, bool) and (raw_tc in _TYPE_BY_CODE or get_type_by_code(raw_tc) is not None):
        tt = _TYPE_BY_CODE.get(raw_tc) or get_type_by_code(raw_tc)
        assert tt is not None
        tc = tt.code
        sec_int = int(raw_sec) if (isinstance(raw_sec, int) and not isinstance(raw_sec, bool)) else None
        sec_tc = sec_int if (sec_int is not None and sec_int != tc and (sec_int in _TYPE_BY_CODE or get_type_by_code(sec_int) is not None)) else None
        dom = tt.domain
        is_gen = bool(rec.get("is_generic", rec.get("is_generic_type", False)))
    else:
        m = _classify_source_signal(
            src_norm=src_val.lower().strip(),
            nm=nm,
            clean_cat_label=clean_cat_label,
            clean_cuisine=clean_cuisine,
            raw_tags=raw_tags_in,
            fsq_category_labels=rec.get("fsq_category_labels") or rec.get("categories"),
            fsq_category_ids=rec.get("fsq_category_ids"),
            overture_hierarchy=rec.get("overture_hierarchy") or rec.get("hierarchy"),
            basic_category=str(rec.get("basic_category") or ""),
        )
        legacy_cat_hint = rec.get("cat") or harmonize_category(
            nm,
            bool(rec.get("is_strict", True)),
            bool(rec.get("is_broad", True)),
            bool(rec.get("is_bar", False)),
            f"{clean_cat_label} {clean_cuisine}",
        )
        if m is not None:
            tc = m.code
            sec_int = int(raw_sec) if (isinstance(raw_sec, int) and not isinstance(raw_sec, bool)) else m.secondary_code
            sec_tc = sec_int if (sec_int is not None and sec_int != tc and sec_int in _TYPE_BY_CODE) else None
            dom = m.domain
            is_gen = m.is_generic
            if sec_tc == m.secondary_code:
                tmatch_obj = m
            if tc == 523 and (rec.get("cat") == "bar" or (rec.get("is_bar") and not rec.get("is_strict", True) and not rec.get("is_broad", True) and raw_tags_in is None)):
                is_legacy_bar_only = True
        elif legacy_cat_hint == "bar":
            tc = 523
            sec_tc = None
            dom = "third_places"
            is_gen = False
            is_legacy_bar_only = True
        else:
            fm = _classify_food_signal(
                f"{clean_cat_label} {clean_cuisine}".strip(),
                nm,
                is_meal_hint=(legacy_cat_hint == "strict"),
            )
            tc = fm.code
            sec_int = int(raw_sec) if (isinstance(raw_sec, int) and not isinstance(raw_sec, bool)) else fm.secondary_code
            sec_tc = sec_int if (sec_int is not None and sec_int != tc and sec_int in _TYPE_BY_CODE) else None
            dom = fm.domain
            is_gen = fm.is_generic
            if sec_tc == fm.secondary_code:
                tmatch_obj = fm

    if dom == "food":
        cat = code_to_legacy_cat(tc) or str(rec.get("cat") or "broad")
    elif is_legacy_bar_only:
        cat = "bar"
    else:
        cat = "broad"

    out = dict(rec)
    out["src"] = src_val
    out.setdefault("id", "")
    out["name"] = nm
    out["lat"] = float(rec["lat"])
    out["lon"] = float(rec["lon"])
    out["addr"] = clean_addr
    out["city"] = clean_city
    out["cat"] = cat
    out["cat_label"] = clean_cat_label
    out["cuisine"] = clean_cuisine
    out["phone"] = normalize_phone(rec.get("phone") if "phone" in rec else rec.get("phones", ""))
    out["web_domain"] = web_dom
    out["domain"] = dom
    out["type_code"] = tc
    out["secondary_type_code"] = sec_tc
    out["is_generic"] = is_gen
    out["is_generic_type"] = is_gen
    out["stop_id"] = eff_stop_id
    if tmatch_obj is not None:
        out["taxonomy_match"] = tmatch_obj
    if is_legacy_bar_only:
        out["_legacy_bar_only"] = True
    out.setdefault("conf", 0.9)
    out.setdefault("verified_open", True)
    out["full_norm"] = fn
    out["core_norm"] = cn
    out["core_tokens"] = ctoks
    out["core_chars"] = frozenset(cn)
    out["hnum"] = hnum
    out["sroot"] = sroot
    out["cjk"] = has_cjk(nm)
    return out


def _seq_ratio_at_least(
    ca: str,
    cb: str,
    sa: frozenset[str],
    sb: frozenset[str],
    thresh: float,
) -> bool:
    """Lossless O(1)-prefiltered check for `SequenceMatcher(None, ca, cb).ratio() >= thresh`."""
    if ca == cb:
        return True
    tot_len = len(ca) + len(cb)
    if 2.0 * min(len(ca), len(cb)) < thresh * tot_len - 1e-9:
        return False
    # Exact multiset bound: (la + lb) - 2*M >= |sa ^ sb|
    if len(sa ^ sb) > (1.0 - thresh) * tot_len + 1e-9:
        return False
    sm = SequenceMatcher(None, ca, cb)
    return sm.quick_ratio() >= thresh and sm.ratio() >= thresh


def _records_match_norm(ra: dict[str, Any], rb: dict[str, Any], dist: float) -> bool:
    """Fast core matcher on already-normalized records given precomputed `dist` in meters."""
    if dist > 230.0:
        return False

    tca = ra.get("type_code")
    tcb = rb.get("type_code")
    if isinstance(tca, int) and isinstance(tcb, int) and not isinstance(tca, bool) and not isinstance(tcb, bool):
        if 400 <= tca < 500 or 400 <= tcb < 500:
            if 400 <= tca < 500 and 400 <= tcb < 500:
                return are_transit_stops_mergeable(
                    tca,
                    tcb,
                    dist,
                    str(ra.get("stop_id") or ""),
                    str(rb.get("stop_id") or ""),
                    name_a=str(ra.get("name") or ""),
                    name_b=str(rb.get("name") or ""),
                    raw_tags_a=ra.get("raw_tags"),
                    raw_tags_b=rb.get("raw_tags"),
                )
            return False
        if (tca, tcb) not in _COMPAT_TYPE_PAIRS:
            return False

    ca, cb = ra["core_norm"], rb["core_norm"]
    fa, fb = ra["full_norm"], rb["full_norm"]
    ahnum, bhnum = ra["hnum"], rb["hnum"]
    same_addr = bool(ahnum and ra["sroot"] and ahnum == bhnum and ra["sroot"] == rb["sroot"])
    diff_hnum = bool(ahnum and bhnum and ahnum != bhnum)

    # 0. Unaddressed duplicate pin / mobile food truck within 230m of identical core brand
    if not diff_hnum and (not ahnum or not bhnum) and ca and cb and min(len(ca), len(cb)) >= 5:
        if ca == cb or ca in cb or cb in ca:
            return True

    if dist > 130.0:
        return False

    # 1. Exact phone or non-aggregator website domain match
    if ra["phone"] and ra["phone"] == rb["phone"]:
        return True
    wda = ra.get("web_domain", "")
    if wda and wda == rb.get("web_domain", "") and dist <= 95.0:
        if (ra["core_tokens"] & rb["core_tokens"]) or _seq_ratio_at_least(
            ca, cb, ra["core_chars"], rb["core_chars"], 0.65
        ):
            return True

    # 2. Exact core or full normalized name match within 105m (unless distinct street numbers >45m apart)
    if ca and cb and ca == cb and (dist <= 105.0 or same_addr):
        if not (diff_hnum and dist > 45.0):
            return True
    if fa and fb and fa == fb and (dist <= 105.0 or same_addr):
        if not (diff_hnum and dist > 45.0):
            return True

    # 3. Substring containment on non-trivial core names within 85m
    if ca and cb and min(len(ca), len(cb)) >= 4 and (ca in cb or cb in ca):
        if (dist <= 85.0 and not (diff_hnum and dist > 35.0)) or same_addr:
            return True

    # 4. Token Jaccard / SequenceMatcher within 75-95m
    if dist <= 95.0:
        ta, tb = ra["core_tokens"], rb["core_tokens"]
        if dist <= 85.0 and ta and tb:
            inter = ta & tb
            if inter:
                n_inter = len(inter)
                if n_inter / len(ta | tb) >= 0.66:
                    return True
                if dist <= 65.0 and min(len(ta), len(tb)) == 1 and len(next(iter(inter))) >= 5:
                    return True

        if ca and cb:
            sa, sb = ra["core_chars"], rb["core_chars"]
            if dist <= 80.0 and _seq_ratio_at_least(ca, cb, sa, sb, 0.84):
                return True
            if same_addr and _seq_ratio_at_least(ca, cb, sa, sb, 0.62):
                return True

    # 5. Bilingual CJK <-> English at exact same street address within 35m
    if same_addr and dist <= 35.0 and (ra["cjk"] != rb["cjk"]) and (not ca or not cb):
        if ra.get("domain") == rb.get("domain") and (
            ra.get("domain") != "food" or ra["cat"] == rb["cat"]
        ):
            return True

    return False


def records_match(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """
    Determine whether two POI records represent the same physical venue across
    coordinate proximity, street address, phone/domain, name similarity, and bilingual CJK rules.
    """
    ra = _ensure_normalized(a)
    rb = _ensure_normalized(b)
    dist = haversine_m(ra["lat"], ra["lon"], rb["lat"], rb["lon"])
    return _records_match_norm(ra, rb, dist)


_ASCII_CHAR_BIT: dict[str, int] = {chr(i): (1 << i) for i in range(128)}


def resolve_entities(
    candidates: Sequence[dict[str, Any]],
    suppress_ghosts: bool = True,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """
    Resolve multi-source candidate POIs into deduplicated physical venues using a
    spatial-grid Union-Find with lossless $O(1)$ metric & taxonomy pre-filters,
    followed by domain-scoped former-tenant ghost suppression (preserving 5+ stall food courts).
    """
    if len(candidates) == 0:
        return [], {
            "raw_candidates": 0,
            "merged_clusters": 0,
            "former_tenant_ghosts_suppressed": 0,
            "kept_clusters": 0,
        }
    pause_gc = len(candidates) >= 2000 and gc.isenabled()
    if pause_gc:
        gc.disable()
    try:
        return _resolve_entities_core(candidates, suppress_ghosts=suppress_ghosts)
    finally:
        if pause_gc:
            gc.enable()


def _resolve_entities_core(
    candidates: Sequence[dict[str, Any]],
    suppress_ghosts: bool = True,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    active = [_ensure_normalized(r) for r in candidates]
    n = len(active)

    parent = list(range(n))

    def _union_if_match(i: int, j: int, d2: float) -> None:
        ri = i
        while parent[ri] != ri:
            parent[ri] = parent[parent[ri]]
            ri = parent[ri]
        rj = j
        while parent[rj] != rj:
            parent[rj] = parent[parent[rj]]
            rj = parent[rj]
        if ri != rj and _records_match_norm(active[i], active[j], math.sqrt(d2)):
            if ri < rj:
                parent[rj] = ri
            else:
                parent[ri] = rj

    # Precompute local equirectangular metric & 86m x 86m spatial cells at site's mean latitude.
    # All fuzzy/Jaccard/substring/transit rules require dist <= 85.0m (< 86.0m -> 3x3 neighborhood),
    # while >85m rules (exact core/full name, phone, web_domain, same_addr, unaddressed brand) are O(1) indexed.
    mean_lat = active[n // 2]["lat"]
    cos_lat = max(0.2, abs(math.cos(math.radians(mean_lat))))
    deg_lat_m = 111195.08
    deg_lon_m = deg_lat_m * cos_lat
    inv_cell_lat = deg_lat_m / 86.0
    inv_cell_lon = deg_lon_m / 86.0

    # Parallel arrays for fast C-indexed inner-loop pre-filtering
    lats = [r["lat"] for r in active]
    lons = [r["lon"] for r in active]
    hnums = [r["hnum"] for r in active]
    sroots = [r["sroot"] for r in active]
    cores = [r["core_norm"] for r in active]
    clens = [len(c) for c in cores]
    fulls = [r["full_norm"] for r in active]
    ctoks = [r["core_tokens"] for r in active]
    cchars = [r["core_chars"] for r in active]
    phones = [r["phone"] for r in active]
    webs = [r["web_domain"] for r in active]
    tcodes = [r["type_code"] for r in active]

    mask_cache: dict[str, int] = {"": 0}
    get_cbit = _ASCII_CHAR_BIT.get
    cmasks: list[int] = []
    for c_str in cores:
        cm = mask_cache.get(c_str)
        if cm is None:
            cm = 0
            for ch in c_str:
                b = get_cbit(ch)
                if b is None:
                    cm = -1
                    break
                cm |= b
            mask_cache[c_str] = cm
        cmasks.append(cm)

    grid: dict[tuple[int, int], list[int]] = defaultdict(list)
    unaddr_grid: dict[tuple[int, int], list[int]] = defaultdict(list)
    by_core: dict[str, list[int]] = defaultdict(list)
    by_phone: dict[str, list[int]] = defaultdict(list)
    by_web: dict[str, list[int]] = defaultdict(list)
    by_addr_key: dict[tuple[str, str], list[int]] = defaultdict(list)
    has_diff_full_core = False

    for i in range(n):
        cell_key = (int(lons[i] * inv_cell_lon // 1), int(lats[i] * inv_cell_lat // 1))
        grid[cell_key].append(i)
        tc = tcodes[i]
        if not (400 <= tc < 500):
            c_str = cores[i]
            if c_str:
                by_core[c_str].append(i)
                if not hnums[i] and clens[i] >= 5:
                    unaddr_grid[cell_key].append(i)
            if fulls[i] != c_str:
                has_diff_full_core = True
            if phones[i]:
                by_phone[phones[i]].append(i)
            if webs[i]:
                by_web[webs[i]].append(i)
            if hnums[i] and sroots[i]:
                by_addr_key[(hnums[i], sroots[i])].append(i)

    by_full: dict[str, list[int]] = defaultdict(list)
    if has_diff_full_core:
        for i in range(n):
            if not (400 <= tcodes[i] < 500) and fulls[i]:
                by_full[fulls[i]].append(i)

    compat_pairs = _COMPAT_TYPE_PAIRS

    def _merge_exact_buckets(buckets: Iterable[list[int]], max_dist_m: float) -> None:
        max_d2 = max_dist_m * max_dist_m + 0.01
        for grp in buckets:
            m_g = len(grp)
            if m_g < 2:
                continue
            if m_g == 2:
                i, j = grp[0], grp[1]
                if parent[i] == parent[j]:
                    continue
                tca, tcb = tcodes[i], tcodes[j]
                if tca != tcb and (tca, tcb) not in compat_pairs:
                    continue
                dx_m = (lats[i] - lats[j]) * deg_lat_m
                if dx_m > max_dist_m or dx_m < -max_dist_m:
                    continue
                dy_m = (lons[i] - lons[j]) * deg_lon_m
                if dy_m > max_dist_m or dy_m < -max_dist_m:
                    continue
                d2 = dx_m * dx_m + dy_m * dy_m
                if d2 <= max_d2:
                    _union_if_match(i, j, d2)
                continue

            is_sorted = m_g > 16
            ordered = sorted(grp, key=lats.__getitem__) if is_sorted else grp
            for p_idx in range(m_g):
                i = ordered[p_idx]
                alat, alon, tca = lats[i], lons[i], tcodes[i]
                for q_idx in range(p_idx + 1, m_g):
                    j = ordered[q_idx]
                    if parent[i] == parent[j]:
                        continue
                    dx_m = (lats[j] - alat) * deg_lat_m
                    if is_sorted and dx_m > max_dist_m:
                        break
                    if dx_m > max_dist_m or dx_m < -max_dist_m:
                        continue
                    dy_m = (alon - lons[j]) * deg_lon_m
                    if dy_m > max_dist_m or dy_m < -max_dist_m:
                        continue
                    tcb = tcodes[j]
                    if tca != tcb and (tca, tcb) not in compat_pairs:
                        continue
                    d2 = dx_m * dx_m + dy_m * dy_m
                    if d2 <= max_d2:
                        _union_if_match(i, j, d2)

    # 1. O(N) exact-key bucket pre-passes (handles all >85m matches and pre-unions exact matches)
    _merge_exact_buckets(by_core.values(), 230.0)
    _merge_exact_buckets(by_full.values(), 130.0)
    _merge_exact_buckets(by_phone.values(), 130.0)
    _merge_exact_buckets(by_web.values(), 95.0)
    _merge_exact_buckets(by_addr_key.values(), 130.0)

    adj_offsets = ((0, 1), (1, -1), (1, 0), (1, 1))

    # 2. 3x3 spatial neighborhood pass (86m cells -> covers 100% of pairs within <=85m, including transit <=60m)
    for (gx, gy), idxs in grid.items():
        adj = list(idxs)
        for dx, dy in adj_offsets:
            cell = grid.get((gx + dx, gy + dy))
            if cell:
                adj.extend(cell)

        m_cell = len(idxs)
        m_adj = len(adj)
        for p_idx in range(m_cell):
            i = idxs[p_idx]
            alat, alon = lats[i], lons[i]
            tca = tcodes[i]
            a_is_transit = 400 <= tca < 500
            acore = cores[i]
            la = clens[i]
            atoks = ctoks[i]
            achars = cchars[i]
            amask = cmasks[i]

            for q_idx in range(p_idx + 1, m_adj):
                j = adj[q_idx]
                if parent[i] == parent[j]:
                    continue
                tcb = tcodes[j]
                if a_is_transit or (400 <= tcb < 500):
                    if not (a_is_transit and 400 <= tcb < 500):
                        continue
                    dx_m = (alat - lats[j]) * deg_lat_m
                    if dx_m > 60.0 or dx_m < -60.0:
                        continue
                    dy_m = (alon - lons[j]) * deg_lon_m
                    if dy_m > 60.0 or dy_m < -60.0:
                        continue
                    d2 = dx_m * dx_m + dy_m * dy_m
                    if d2 <= 3600.01:
                        _union_if_match(i, j, d2)
                    continue

                if tca != tcb and (tca, tcb) not in compat_pairs:
                    continue

                dx_m = (alat - lats[j]) * deg_lat_m
                if dx_m > 85.0 or dx_m < -85.0:
                    continue
                dy_m = (alon - lons[j]) * deg_lon_m
                if dy_m > 85.0 or dy_m < -85.0:
                    continue
                d2 = dx_m * dx_m + dy_m * dy_m
                if d2 > 7225.01:
                    continue

                bcore = cores[j]
                lb = clens[j]
                if not la or not lb:
                    continue
                acore_nsp = acore.replace(" ", "")
                bcore_nsp = bcore.replace(" ", "")
                nsp_match = (
                    min(len(acore_nsp), len(bcore_nsp)) >= 4
                    and (acore_nsp == bcore_nsp or acore_nsp in bcore_nsp or bcore_nsp in acore_nsp)
                )
                if acore != bcore and (acore not in bcore and bcore not in acore) and not nsp_match and atoks.isdisjoint(ctoks[j]):
                    if d2 > 6400.01:
                        continue
                    tot = la + lb
                    if 2.0 * (la if la < lb else lb) < 0.84 * tot - 1e-9:
                        continue
                    bmask = cmasks[j]
                    if amask >= 0 and bmask >= 0:
                        if (amask ^ bmask).bit_count() > 0.16 * tot + 1e-9:
                            continue
                    elif len(achars ^ cchars[j]) > 0.16 * tot + 1e-9:
                        continue

                _union_if_match(i, j, d2)

    # 3. Unaddressed duplicate pin / mobile truck substring pass up to 230m (when unaddressed pins exist)
    if unaddr_grid:
        far_unaddr_offsets = tuple(
            (dx, dy)
            for dx in range(0, 4)
            for dy in range(-3, 4)
            if dx > 0 or dy > 0
        )
        for (gx, gy), idxs in grid.items():
            far_unaddr: list[int] = []
            far_all: list[int] | None = None
            for dx, dy in far_unaddr_offsets:
                uc = unaddr_grid.get((gx + dx, gy + dy))
                if uc:
                    far_unaddr.extend(uc)

            for p_idx, i in enumerate(idxs):
                la = clens[i]
                if la < 5:
                    continue
                tca = tcodes[i]
                if 400 <= tca < 500:
                    continue
                acore = cores[i]
                ahnum = hnums[i]
                alat, alon = lats[i], lons[i]

                # Same-cell >85m..230m unaddressed check
                for q_idx in range(p_idx + 1, len(idxs)):
                    j = idxs[q_idx]
                    if parent[i] == parent[j] or (ahnum and hnums[j]) or clens[j] < 5:
                        continue
                    tcb = tcodes[j]
                    if (400 <= tcb < 500) or (tca != tcb and (tca, tcb) not in compat_pairs):
                        continue
                    bcore = cores[j]
                    if acore in bcore or bcore in acore:
                        dx_m = (alat - lats[j]) * deg_lat_m
                        dy_m = (alon - lons[j]) * deg_lon_m
                        d2 = dx_m * dx_m + dy_m * dy_m
                        if d2 <= 52900.0:
                            _union_if_match(i, j, d2)

                if not ahnum:
                    if far_all is None:
                        far_all = []
                        for dx, dy in far_unaddr_offsets:
                            fc = grid.get((gx + dx, gy + dy))
                            if fc:
                                far_all.extend(fc)
                    targets = far_all
                else:
                    targets = far_unaddr
                if not targets:
                    continue

                for j in targets:
                    if parent[i] == parent[j] or clens[j] < 5:
                        continue
                    tcb = tcodes[j]
                    if (400 <= tcb < 500) or (tca != tcb and (tca, tcb) not in compat_pairs):
                        continue
                    bcore = cores[j]
                    if acore not in bcore and bcore not in acore:
                        continue
                    dx_m = (alat - lats[j]) * deg_lat_m
                    if dx_m > 230.0 or dx_m < -230.0:
                        continue
                    dy_m = (alon - lons[j]) * deg_lon_m
                    if dy_m > 230.0 or dy_m < -230.0:
                        continue
                    d2 = dx_m * dx_m + dy_m * dy_m
                    if d2 <= 52900.0:
                        _union_if_match(i, j, d2)

    groups: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for i, r in enumerate(active):
        x = i
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        groups[x].append(r)

    raw_clusters: list[dict[str, Any]] = []
    src_rank = SOURCE_RANK
    type_by_code = _TYPE_BY_CODE

    for members in groups.values():
        m0 = members[0]
        tc0 = m0["type_code"]
        uniform_simple = m0["secondary_type_code"] is None
        all_legacy_bar = True

        src_set: set[str] = set()
        best_c = -1
        sum_lat = 0.0
        sum_lon = 0.0
        cnt_c = 0

        best_nm = m0
        best_nm_key = (-1, -1, -1.0)
        best_ad = m0
        best_ad_key = (-1, -1)

        first_tag = ""
        first_cuisine = ""
        first_hnum = ""
        first_sroot = ""

        for m in members:
            if not m.get("_legacy_bar_only"):
                all_legacy_bar = False
            if uniform_simple and (m["type_code"] != tc0 or m["secondary_type_code"] is not None):
                uniform_simple = False

            s = m["src"]
            src_set.add(s)
            rk = src_rank.get(s, 0)
            if rk > best_c:
                best_c = rk
                sum_lat = m["lat"]
                sum_lon = m["lon"]
                cnt_c = 1
            elif rk == best_c:
                sum_lat += m["lat"]
                sum_lon += m["lon"]
                cnt_c += 1

            mnm = m["name"]
            is_generic_nm = bool(re.search(r"^(?:subway\s+station|subway\s+entrance|bus\s+stop|station|transit\s+stop)$", mnm, re.I))
            nm_key = (
                0 if is_generic_nm else (0 if (mnm.isupper() and len(mnm) > 5) else 1),
                rk,
                m["conf"],
            )
            if nm_key > best_nm_key:
                best_nm_key = nm_key
                best_nm = m

            ad_key = (1 if m["addr"] else 0, rk)
            if ad_key > best_ad_key:
                best_ad_key = ad_key
                best_ad = m

            if not first_tag and m["cat_label"]:
                first_tag = m["cat_label"].replace("_", " ")
            if not first_cuisine and m["cuisine"]:
                first_cuisine = m["cuisine"]
            if not first_hnum and m["hnum"]:
                first_hnum = m["hnum"]
            if not first_sroot and m["sroot"]:
                first_sroot = m["sroot"]

        if all_legacy_bar:
            continue

        if uniform_simple:
            t_primary, t_secondary = tc0, None
        else:
            t_primary, t_secondary = resolve_cluster_taxonomy(members)

        tt = type_by_code.get(t_primary) or get_type_by_code(t_primary)
        assert tt is not None
        dom = tt.domain
        cat = (tt.legacy_cat or "broad") if dom == "food" else "broad"

        src_set: set[str] = set()
        best_c = -1
        sum_lat = 0.0
        sum_lon = 0.0
        cnt_c = 0

        best_nm = m0
        best_nm_key = (-1, -1, -1.0)
        best_ad = m0
        best_ad_key = (-1, -1)

        first_tag = ""
        first_cuisine = ""
        first_hnum = ""
        first_sroot = ""

        for m in members:
            s = m["src"]
            src_set.add(s)
            rk = src_rank.get(s, 0)
            if rk > best_c:
                best_c = rk
                sum_lat = m["lat"]
                sum_lon = m["lon"]
                cnt_c = 1
            elif rk == best_c:
                sum_lat += m["lat"]
                sum_lon += m["lon"]
                cnt_c += 1

            mnm = m["name"]
            is_generic_nm = bool(re.search(r"^(?:subway\s+station|subway\s+entrance|bus\s+stop|station|transit\s+stop)$", mnm, re.I))
            nm_key = (
                0 if is_generic_nm else (0 if (mnm.isupper() and len(mnm) > 5) else 1),
                rk,
                m["conf"],
            )
            if nm_key > best_nm_key:
                best_nm_key = nm_key
                best_nm = m

            ad_key = (1 if m["addr"] else 0, rk)
            if ad_key > best_ad_key:
                best_ad_key = ad_key
                best_ad = m

            if not first_tag and m["cat_label"]:
                first_tag = m["cat_label"].replace("_", " ")
            if not first_cuisine and m["cuisine"]:
                first_cuisine = m["cuisine"]
            if not first_hnum and m["hnum"]:
                first_hnum = m["hnum"]
            if not first_sroot and m["sroot"]:
                first_sroot = m["sroot"]

        sources = sorted(src_set)
        lat = sum_lat / cnt_c
        lon = sum_lon / cnt_c

        is_chain = is_chain_venue(
            best_nm["name"],
            sources=sources,
            core_norm=best_nm["core_norm"],
            full_norm=best_nm["full_norm"],
        )
        cluster_dict: dict[str, Any] = {
            "name": best_nm["name"],
            "lat": round(lat, 5),
            "lon": round(lon, 5),
            "addr": best_ad["addr"],
            "city": best_ad["city"],
            "cat": cat,
            "domain": dom,
            "t": t_primary,
            "tag": first_tag,
            "cuisine": first_cuisine,
            "src": sources,
            "n_src": len(sources),
            "chain": 1 if is_chain else 0,
            "hnum": first_hnum,
            "sroot": first_sroot,
        }
        if t_secondary is not None:
            cluster_dict["t2"] = t_secondary
        raw_clusters.append(cluster_dict)

    suppressed: set[int] = set()
    if suppress_ghosts:
        first_addr: dict[tuple[str, str, str], int] = {}
        multi_addr: dict[tuple[str, str, str], list[int]] = {}
        type_map = _TYPE_BY_CODE
        for idx, c in enumerate(raw_clusters):
            if c["hnum"] and c["sroot"]:
                tc_val = c["t"]
                tt_c = type_map.get(tc_val)
                scope_key = tt_c.ghost_suppression_scope if tt_c is not None else ghost_suppression_scope_key(tc_val)
                if scope_key is not None:
                    akey = (c["hnum"], c["sroot"], scope_key)
                    prev_idx = first_addr.get(akey)
                    if prev_idx is None:
                        first_addr[akey] = idx
                    else:
                        bucket = multi_addr.get(akey)
                        if bucket is None:
                            multi_addr[akey] = [prev_idx, idx]
                        else:
                            bucket.append(idx)

        for idxs in multi_addr.values():
            # >4 clusters in the same domain scope at the same street number = multi-stall food court / plaza (keep all!)
            if len(idxs) < 2 or len(idxs) > 4:
                continue
            strong = [
                i
                for i in idxs
                if raw_clusters[i]["n_src"] >= 2 or "alltheplaces" in raw_clusters[i]["src"]
            ]
            if not strong:
                continue
            for i in idxs:
                if (
                    i not in strong
                    and raw_clusters[i]["n_src"] == 1
                    and "osm" not in raw_clusters[i]["src"]
                ):
                    if any(
                        haversine_m(
                            raw_clusters[i]["lat"],
                            raw_clusters[i]["lon"],
                            raw_clusters[s]["lat"],
                            raw_clusters[s]["lon"],
                        )
                        <= 35.0
                        for s in strong
                    ):
                        suppressed.add(i)

    kept = [c for idx, c in enumerate(raw_clusters) if idx not in suppressed]
    stats = {
        "raw_candidates": n,
        "merged_clusters": len(raw_clusters),
        "former_tenant_ghosts_suppressed": len(suppressed),
        "kept_clusters": len(kept),
    }
    return kept, stats


def _build_snapped_poi_dict(
    poi_id: str,
    c: dict[str, Any],
    snapper: FastGraphSnapper,
    *,
    max_snap_m: float | None = MAX_POI_SNAP_M,
) -> dict[str, Any] | None:
    eidx, frac, sd = snapper.snap(c["lat"], c["lon"])
    if max_snap_m is not None and sd > max_snap_m:
        return None
    rec: dict[str, Any] = {
        "id": poi_id,
        "name": c["name"],
        "lat": c["lat"],
        "lon": c["lon"],
        "cat": c["cat"],
        "domain": c["domain"],
        "t": c["t"],
        "tag": c["tag"],
        "src": c["src"],
        "e": eidx,
        "f": frac,
        "sd": sd,
    }
    if c.get("t2") is not None:
        rec["t2"] = c["t2"]
    if c["addr"]:
        rec["addr"] = c["addr"]
    if c["cuisine"]:
        rec["cuisine"] = c["cuisine"]
    if c["chain"]:
        rec["ch"] = 1
    if is_restricted_poi(c["name"], c["addr"]):
        rec["rest"] = 1
    elif c["domain"] == "food" and is_dining_hall(c["name"]):
        rec["dining"] = 1
    return rec


def conflate_campus_pois(
    site_id: str,
    center_lat: float,
    center_lon: float,
    radius_m: float,
    osm_list: Sequence[dict[str, Any]],
    ov_list: Sequence[dict[str, Any]],
    fsq_list: Sequence[dict[str, Any]],
    atp_list: Sequence[dict[str, Any]],
    snapper: FastGraphSnapper,
    gov_list: Sequence[dict[str, Any]] | None = None,
    *,
    max_snap_m: float | None = MAX_POI_SNAP_M,
) -> list[dict[str, Any]]:
    """
    Filter, normalize, entity-resolve, ghost-suppress, and snap all multi-source
    food & drink POIs within `radius_m + 100m` of a campus onto `snapper`.
    """
    candidates: list[dict[str, Any]] = []
    max_r = radius_m + 100.0

    def push(rec: dict[str, Any] | None) -> None:
        if rec is None:
            return
        if haversine_m(center_lat, center_lon, rec["lat"], rec["lon"]) > max_r:
            return
        candidates.append(rec)

    for r in osm_list:
        addr = r.get("addr") or f"{r.get('housenumber', '')} {r.get('street', '')}".strip()
        raw_tags = r if any(k in r for k in _RAW_TAG_CLASSIFIER_KEYS) else None
        push(
            prepare_candidate(
                src="osm",
                rec_id=f"osm:{r.get('osm_id', '')}",
                name=r.get("name", ""),
                lat=r["lat"],
                lon=r["lon"],
                addr=addr,
                city=r.get("city", ""),
                is_strict=bool(r.get("is_strict")),
                is_broad=bool(r.get("is_broad", True)),
                is_bar=bool(r.get("is_bar_only", False)),
                cat_label=r.get("primary_tag", ""),
                cuisine=r.get("cuisine", ""),
                conf=0.95,
                verified_open=True,
                raw_tags=raw_tags if not r.get("is_bar_only") else None,
            )
        )

    for r in ov_list:
        nm = (r.get("name") or "").strip()
        is_top_dog = "top dog" in nm.lower()
        if (r.get("is_non_restaurant_food") and not is_top_dog) or r.get("operating_status") == "permanently_closed":
            continue
        conf = float(r.get("confidence") or 0.0)
        op = r.get("operating_status")
        if not (conf >= 0.85 or (conf >= 0.75 and op == "open")):
            continue
        if NON_FOOD_CORP_RE.search(nm):
            continue
        if is_unlisted_registry_record(
            nm, r.get("upstream_datasets"), r.get("websites") or r.get("website"), r.get("phones") or r.get("phone")
        ):
            continue
        push(
            prepare_candidate(
                src="overture",
                rec_id=f"ov:{r.get('id', '')}",
                name=nm,
                lat=r["lat"],
                lon=r["lon"],
                addr=r.get("address") or "",
                city=r.get("city") or "",
                is_strict=True if is_top_dog else bool(r.get("is_strict")),
                is_broad=True if is_top_dog else bool(r.get("is_broad")),
                is_bar=bool(r.get("is_bar_only")),
                cat_label=r.get("primary_category") or r.get("basic_category") or "",
                phone=r.get("phones"),
                website=r.get("websites"),
                conf=conf,
                verified_open=(op == "open" or bool(r.get("has_overture_signals"))),
                type_code=107 if (is_top_dog and r.get("is_non_restaurant_food")) else None,
                basic_category=str(r.get("basic_category") or "") if not r.get("is_bar_only") else "",
            )
        )

    for r in fsq_list:
        if not r.get("is_recommended_active", True):
            continue
        nm = (r.get("name") or "").strip()
        if NON_FOOD_CORP_RE.search(nm):
            continue
        push(
            prepare_candidate(
                src="foursquare",
                rec_id=f"fsq:{r.get('fsq_place_id') or r.get('id', '')}",
                name=nm,
                lat=r["lat"],
                lon=r["lon"],
                addr=r.get("address") or "",
                city=r.get("city") or r.get("locality") or "",
                is_strict=bool(r.get("is_strict")),
                is_broad=bool(r.get("is_broad")),
                is_bar=bool(r.get("is_bar_only")),
                cat_label=r.get("primary_category") or "",
                phone=r.get("tel"),
                website=r.get("website"),
                conf=float(r.get("freshness_weight") or 0.85),
                verified_open=(r.get("staleness_tier") == "high_confidence"),
                fsq_category_labels=(r.get("fsq_category_labels") or r.get("categories")) if not r.get("is_bar_only") else None,
                fsq_category_ids=r.get("fsq_category_ids"),
            )
        )

    for r in atp_list:
        raw_tags = r if any(k in r for k in _RAW_TAG_CLASSIFIER_KEYS) else None
        push(
            prepare_candidate(
                src="alltheplaces",
                rec_id=f"atp:{r.get('id', '')}",
                name=r.get("name") or r.get("brand") or "",
                lat=r["lat"],
                lon=r["lon"],
                addr=r.get("address") or "",
                city=r.get("city") or "",
                is_strict=bool(r.get("is_strict")),
                is_broad=bool(r.get("is_broad")),
                is_bar=bool(r.get("is_bar_only")),
                cat_label=r.get("amenity") or r.get("shop") or "chain",
                cuisine=r.get("cuisine") or "",
                phone=r.get("phone"),
                website=r.get("website"),
                conf=0.99,
                verified_open=True,
                raw_tags=raw_tags if not r.get("is_bar_only") else None,
            )
        )

    if gov_list:
        for r in gov_list:
            if r.get("is_historical_pre2022"):
                continue
            nm = (r.get("name") or "").strip()
            if NON_FOOD_CORP_RE.search(nm):
                continue
            push(
                prepare_candidate(
                    src="gov",
                    rec_id=str(r.get("id", "")),
                    name=nm,
                    lat=r["lat"],
                    lon=r["lon"],
                    addr=r.get("address") or "",
                    city=r.get("city") or "",
                    is_strict=bool(r.get("is_strict")),
                    is_broad=bool(r.get("is_broad")),
                    is_bar=bool(r.get("is_bar_only")),
                    cat_label=r.get("primary_category") or "",
                    conf=0.92,
                    verified_open=True,
                )
            )

    kept_clusters, _ = resolve_entities(candidates, suppress_ghosts=True)
    food_clusters = [c for c in kept_clusters if c["domain"] == "food"]

    final_pois: list[dict[str, Any]] = []
    for c in food_clusters:
        p = _build_snapped_poi_dict(
            f"{site_id[:4]}_{len(final_pois)}",
            c,
            snapper,
            max_snap_m=max_snap_m,
        )
        if p is not None:
            final_pois.append(p)
    final_pois.sort(key=lambda p: haversine_m(center_lat, center_lon, p["lat"], p["lon"]))
    return final_pois


def conflate_multi_domain_pois(
    site_id: str,
    center_lat: float,
    center_lon: float,
    radius_m: float,
    osm_list: Sequence[dict[str, Any]],
    ov_list: Sequence[dict[str, Any]],
    fsq_list: Sequence[dict[str, Any]],
    atp_list: Sequence[dict[str, Any]],
    snapper: FastGraphSnapper,
    gov_list: Sequence[dict[str, Any]] | None = None,
    *,
    domains: Sequence[str] = TAXONOMY_DOMAINS,
    max_snap_m: float | None = MAX_POI_SNAP_M,
) -> dict[str, list[dict[str, Any]]]:
    """
    Filter, classify across all 7 walkability domains, entity-resolve with taxonomy
    & transit guards, apply domain-scoped ghost suppression, and snap POIs onto `snapper`,
    returning a dictionary keyed by each domain in `domains`.
    """
    candidates: list[dict[str, Any]] = []
    max_r = radius_m + 100.0

    def push(rec: dict[str, Any] | None) -> None:
        if rec is not None:
            candidates.append(rec)

    for r in osm_list:
        lat, lon = float(r["lat"]), float(r["lon"])
        if haversine_m(center_lat, center_lon, lat, lon) > max_r:
            continue
        tags_for_osm = _augment_osm_primary_tag(r)
        raw_nm = str(r.get("name") or r.get("brand") or "").strip()
        m = classify_osm_tags(tags_for_osm, name=raw_nm)
        if m is None or is_shell_company_name(raw_nm, m.domain):
            continue
        stop_id = _extract_stop_id("", tags_for_osm)
        nm = raw_nm
        if not nm and m.domain == "transit":
            op_str = str(r.get("operator") or r.get("network") or "").strip()
            ref_str = str(r.get("ref") or r.get("stop_id") or r.get("gtfs:stop_id") or "").strip()
            if op_str and ref_str:
                nm = f"{op_str} {ref_str}"
        if not nm:
            continue
        addr = r.get("addr") or r.get("address") or f"{r.get('housenumber', '')} {r.get('street', '')}".strip()
        cat_lbl = str(
            r.get("primary_tag")
            or r.get("amenity")
            or r.get("shop")
            or r.get("railway")
            or r.get("highway")
            or r.get("leisure")
            or r.get("tourism")
            or r.get("healthcare")
            or m.path.split(".")[-1]
        )
        push(
            prepare_candidate(
                src="osm",
                rec_id=f"osm:{r.get('osm_id') or r.get('id', '')}",
                name=nm,
                lat=lat,
                lon=lon,
                addr=addr,
                city=r.get("city", ""),
                is_strict=(m.legacy_cat == "strict"),
                is_broad=(m.legacy_cat is not None),
                is_bar=(m.code == 523),
                cat_label=cat_lbl,
                cuisine=r.get("cuisine", ""),
                phone=r.get("phone") or r.get("contact:phone"),
                website=r.get("website") or r.get("contact:website"),
                conf=0.95,
                verified_open=True,
                taxonomy_match=m,
                raw_tags=tags_for_osm,
                stop_id=stop_id,
            )
        )

    for r in ov_list:
        if r.get("operating_status") == "permanently_closed":
            continue
        nm = (r.get("name") or "").strip()
        if not nm:
            continue
        conf = float(r["confidence"]) if ("confidence" in r and r["confidence"] is not None) else 0.90
        op = r.get("operating_status")
        if not (conf >= 0.85 or (conf >= 0.75 and op == "open")):
            continue
        if _SBA_LOAN_NAME_RE.search(nm):
            continue
        lat, lon = float(r["lat"]), float(r["lon"])
        if haversine_m(center_lat, center_lon, lat, lon) > max_r:
            continue
        prim_cat = str(r.get("primary_category") or "")
        bas_cat = str(r.get("basic_category") or "")
        hier = r.get("hierarchy") or r.get("overture_hierarchy") or ()
        m = classify_overture(prim_cat, hierarchy=hier, name=nm, basic_category=bas_cat)
        if m is None and "top dog" in nm.lower():
            m = _classify_food_signal("hot_dog", nm, is_meal_hint=True)
        if m is None or is_shell_company_name(nm, m.domain):
            continue
        if m.domain != "transit" and is_unlisted_registry_record(
            nm,
            r.get("upstream_datasets"),
            r.get("websites") if "websites" in r else r.get("website"),
            r.get("phones") if "phones" in r else r.get("phone"),
        ):
            continue
        push(
            prepare_candidate(
                src="overture",
                rec_id=f"ov:{r.get('id', '')}",
                name=nm,
                lat=lat,
                lon=lon,
                addr=r.get("address") or r.get("addr") or "",
                city=r.get("city") or "",
                is_strict=(m.legacy_cat == "strict"),
                is_broad=(m.legacy_cat is not None),
                is_bar=(m.code == 523),
                cat_label=prim_cat or bas_cat or m.path.split(".")[-1],
                phone=r.get("phones") if "phones" in r else r.get("phone"),
                website=r.get("websites") if "websites" in r else r.get("website"),
                conf=conf,
                verified_open=(op == "open" or bool(r.get("has_overture_signals"))),
                taxonomy_match=m,
                overture_hierarchy=hier,
                basic_category=bas_cat,
                stop_id=str(r.get("stop_id") or ""),
            )
        )

    for r in fsq_list:
        if not r.get("is_recommended_active", True) or r.get("date_closed"):
            continue
        nm = (r.get("name") or "").strip()
        if not nm or _SBA_LOAN_NAME_RE.search(nm):
            continue
        lat, lon = float(r["lat"]), float(r["lon"])
        if haversine_m(center_lat, center_lon, lat, lon) > max_r:
            continue
        labels = r.get("fsq_category_labels") or r.get("categories") or (
            [str(r["primary_category"])] if r.get("primary_category") else ()
        )
        cids = r.get("fsq_category_ids") or ()
        m = classify_foursquare(labels, category_ids=cids, name=nm)
        if m is None and r.get("primary_category"):
            m = classify_overture(str(r["primary_category"]), (), name=nm)
        if m is None or is_shell_company_name(nm, m.domain):
            continue
        cat_lbl = str(
            r.get("primary_category")
            or (labels[0].split(">")[-1].strip() if labels else "")
            or m.path.split(".")[-1]
        )
        push(
            prepare_candidate(
                src="foursquare",
                rec_id=f"fsq:{r.get('fsq_place_id') or r.get('id', '')}",
                name=nm,
                lat=lat,
                lon=lon,
                addr=r.get("address") or r.get("addr") or "",
                city=r.get("city") or r.get("locality") or "",
                is_strict=(m.legacy_cat == "strict"),
                is_broad=(m.legacy_cat is not None),
                is_bar=(m.code == 523),
                cat_label=cat_lbl,
                phone=r.get("tel") if "tel" in r else r.get("phone"),
                website=r.get("website"),
                conf=float(r.get("freshness_weight") or 0.85),
                verified_open=(r.get("staleness_tier") == "high_confidence"),
                taxonomy_match=m,
                fsq_category_labels=labels,
                fsq_category_ids=cids,
                stop_id=str(r.get("stop_id") or ""),
            )
        )

    for r in atp_list:
        lat, lon = float(r["lat"]), float(r["lon"])
        if haversine_m(center_lat, center_lon, lat, lon) > max_r:
            continue
        tags_for_atp = _augment_osm_primary_tag(r)
        raw_nm = str(r.get("name") or r.get("brand") or "").strip()
        m = classify_osm_tags(tags_for_atp, name=raw_nm)
        if m is None or is_shell_company_name(raw_nm, m.domain):
            continue
        stop_id = _extract_stop_id("", tags_for_atp)
        nm = raw_nm
        if not nm and m.domain == "transit":
            op_str = str(r.get("operator") or r.get("network") or "").strip()
            ref_str = str(r.get("ref") or r.get("stop_id") or r.get("gtfs:stop_id") or "").strip()
            if op_str and ref_str:
                nm = f"{op_str} {ref_str}"
        if not nm:
            continue
        cat_lbl = str(
            r.get("amenity")
            or r.get("shop")
            or r.get("railway")
            or r.get("highway")
            or r.get("leisure")
            or r.get("healthcare")
            or m.path.split(".")[-1]
        )
        push(
            prepare_candidate(
                src="alltheplaces",
                rec_id=f"atp:{r.get('id', '')}",
                name=nm,
                lat=lat,
                lon=lon,
                addr=r.get("address") or r.get("addr") or "",
                city=r.get("city") or "",
                is_strict=(m.legacy_cat == "strict"),
                is_broad=(m.legacy_cat is not None),
                is_bar=(m.code == 523),
                cat_label=cat_lbl,
                cuisine=r.get("cuisine") or "",
                phone=r.get("phone"),
                website=r.get("website"),
                conf=0.99,
                verified_open=True,
                taxonomy_match=m,
                raw_tags=tags_for_atp,
                stop_id=stop_id,
            )
        )

    if gov_list:
        for r in gov_list:
            if r.get("is_historical_pre2022"):
                continue
            nm = (r.get("name") or "").strip()
            if not nm:
                continue
            lat, lon = float(r["lat"]), float(r["lon"])
            if haversine_m(center_lat, center_lon, lat, lon) > max_r:
                continue
            prim_cat = str(r.get("primary_category") or "")
            bas_cat = str(r.get("basic_category") or "")
            hier = r.get("hierarchy") or ()
            m = classify_overture(prim_cat, hierarchy=hier, name=nm, basic_category=bas_cat)
            if m is None and (r.get("is_strict") or r.get("is_broad")):
                m = _classify_food_signal(prim_cat, nm, is_meal_hint=bool(r.get("is_strict")))
            if m is None or is_shell_company_name(nm, m.domain):
                continue
            push(
                prepare_candidate(
                    src="gov",
                    rec_id=str(r.get("id", "")),
                    name=nm,
                    lat=lat,
                    lon=lon,
                    addr=r.get("address") or r.get("addr") or "",
                    city=r.get("city") or "",
                    is_strict=(m.legacy_cat == "strict"),
                    is_broad=(m.legacy_cat is not None),
                    is_bar=(m.code == 523),
                    cat_label=prim_cat or m.path.split(".")[-1],
                    conf=0.92,
                    verified_open=True,
                    taxonomy_match=m,
                    overture_hierarchy=hier,
                    basic_category=bas_cat,
                    stop_id=str(r.get("stop_id") or ""),
                )
            )

    kept_clusters, _ = resolve_entities(candidates, suppress_ghosts=True)

    grouped_clusters: dict[str, list[dict[str, Any]]] = {dom: [] for dom in domains}
    for c in kept_clusters:
        dom = c["domain"]
        if dom in grouped_clusters:
            grouped_clusters[dom].append(c)

    out_by_domain: dict[str, list[dict[str, Any]]] = {}
    site_prefix = site_id[:4]
    for dom in domains:
        dom_clusters = grouped_clusters[dom]
        dom_clusters.sort(key=lambda p: haversine_m(center_lat, center_lon, p["lat"], p["lon"]))
        id_prefix = f"{site_prefix}_" if dom == "food" else f"{site_prefix}_{dom[:3]}_"
        snapped_dom_pois: list[dict[str, Any]] = []
        for c in dom_clusters:
            p = _build_snapped_poi_dict(
                f"{id_prefix}{len(snapped_dom_pois)}",
                c,
                snapper,
                max_snap_m=max_snap_m,
            )
            if p is not None:
                snapped_dom_pois.append(p)
        out_by_domain[dom] = snapped_dom_pois

    return out_by_domain
