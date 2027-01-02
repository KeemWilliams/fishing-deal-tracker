"""Which fishing-gear category a product belongs to, from the store's product
type and the product's name.

The store's own product type wins when it names a tackle category; the name
decides when the type is missing or vague. Within one string the LAST match is
the head noun ("Hot Rod Spoon" is a spoon, "Paddle Tail Swimbait" a bait,
"Kayak Paddle" a paddle, "Rod Holder" a holder).

`classify` returns None when nothing is recognised, so the caller can fall back
to what it already knows. A recognised accessory is an explicit "other".
"""

from __future__ import annotations

import re

APPAREL = "apparel"
OTHER = "other"
STORAGE = "tackle_storage"
TOOLS = "tools"
WADERS = "waders"
# Visible categories carved out of "other": the name may claim them where the
# store's type only says "accessories", "bags" or the like.
_FROM_OTHER = (STORAGE, TOOLS, WADERS)

# (category, pattern). On a tie in end position the longer match wins, so
# "jig head" beats "head" and "rod sock" beats "sock".
_RULES: tuple[tuple[str, str], ...] = (
    # Accessories and functional worn gear: not clothing, stays visible.
    (WADERS, r"(?:chest |hip |stocking[- ]?foot )?waders?(?: pants?)?"
             r"|wading (?:boots?|shoes?)|hip boots?"),
    (STORAGE, r"(?:tackle|utility|lure|jig|worm)(?: [\w-]+)? (?:bags?|backpacks?|packs?|totes?)"
              r"|(?:tackle|utility|lure|bait|jig|fly|worm|hook) (?:wallets?|cases?|storage)"
              r"|tackle (?:management )?systems?|box(?:es)?|trays?|binders?|organi[sz]ers?"
              r"|stowaways?"),
    (TOOLS, r"(?:crimping )?pliers|forceps?|(?:hook )?extractors?|tools? combo(?: kit)?|tool kits?|(?:line )?cutters?|nippers?|scissors|crimpers?"
            r"|(?:fish|lip)[- ]?grips?|grippers?|(?:hook )?sharpeners?|hook removers?"
            r"|de[- ]?hookers?|disgorgers?|knot (?:tools?|tyers?|tiers?)|tools?"
            r"|(?:fishing |fish |digital )?scales?"),
    (OTHER, r"wading (?:pants?|belt)|(?:mystery|gift|subscription|battery) box(?:es)?"),
    (OTHER, r"life (?:jackets?|vests?)|pfds?|vests?(?: (?:&|and) packs?)?|gloves?|boots?|shoes?"),
    (OTHER, r"(?:rod|reel) (?:socks?|gloves?|sleeves?|covers?|cases?|racks?|tubes?|grease|oil)"),
    (OTHER, r"holders?|covers?|cases?|bags?|backpacks?|storage|wallets?|kni(?:fe|ves)"
            r"|removers?|grease|lube|mounts?|racks?|carts?|seats?"
            r"|float tubes?|pontoons?|anchors?|crates?|leash(?:es)?|coolers?|tumblers?|mugs?|drinkware|bottles?|decals?"
            r"|stickers?|gift cards?|attractants?|scents?|dyes?|glue|spare spools?"
            r"|towels?|flags?|straps?|accessor(?:y|ies)"),
    # Rod-building parts: "Butt Cap" is not a cap to wear.
    (OTHER, r"(?:butt|end) caps?"),
    (APPAREL, r"(?:t[- ]?)?shirts?|tees?|hoodies?|hoody|sweatshirts?|sweaters?|pullovers?|jerseys?"
              r"|jackets?|parkas?|pants|shorts|skorts?|bibs?|hats?|caps?|beanies?|visors?|socks?|buffs?"
              r"|gaiters?|sunglasses|polarized glasses|apparel|clothing|headwear|rain ?(?:gear|suit)"),
    ("combo", r"(?:rod (?:&|and|/|\+) ?reel )?combos?|rod (?:&|and|/|\+) ?reel"
              r"|rod ?/ ?reel(?: sets?)?"),
    ("kayak", r"kayaks?|canoes?|(?:stand[- ]up )?paddle ?boards?|paddles?(?![- ]?tail)"),
    ("electronics", r"fish[- ]?finders?|depth[- ]?finders?|sonars?|gps|chart ?plotters?"
                    r"|trolling motors?|transducers?|live ?scope|electronics"
                    r"|(?:on[- ]?board |battery )?chargers?|batter(?:y|ies)|power (?:cables?|cords?)"),
    ("net", r"(?:landing |cast )?nets?(?![- ]?bait)"),
    ("terminal", r"(?:offset |treble |circle |weighted )?hooks?|trebles?|weights?|sinkers?"
                 r"|swivels?|(?<!cold )snaps?|jig[- ]?heads?|split rings?|beads?|bobbers?|floats?"
                 r"|terminal(?: tackle)?"),
    ("line", r"(?:fishing |fly |braided )?lines?|braids?|braided|fluorocarbon(?: leaders?)?"
             r"|monofilament|mono|leaders?|tippets?"),
    ("soft_bait", r"soft(?: body| bodied)? ?(?:baits?|plastics?|swim ?baits?|lures?|frogs?|creatures?)"
                  r"|(?:paddle|shad)[- ]?tail(?: swim ?baits?)?|swim ?baits?|worms?|senkos?"
                  r"|stick ?worms?|flukes?(?: / jerk ?baits?)?|grubs?|tubes?|lizards?|frogs?"
                  r"|creature(?: ?baits?)?|creatures (?:&|and) cray ?fish|craws?|craw ?fish"
                  r"|cray ?fish|trailers?|plastics"),
    ("hard_bait", r"hard(?: body| bodied)? ?(?:baits?|swim ?baits?|lures?)|crank ?baits?|cranks?"
                  r"|squarebills?|jerk ?baits?|top ?water(?: (?:baits?|lures?))?|poppers?"
                  r"|spinner ?baits?|spinners?(?! (?:reels?|rods?))|buzz ?baits?|buzz"
                  r"|chatter ?baits?|bladed jigs?|blade ?baits?|spoons?|jigs?|plugs?"
                  r"|walking ?baits?|wake ?baits?|prop ?baits?|minnow lures?|glide ?baits?"
                  r"|(?:jointed|floating|sinking|slow sink) (?:swim ?|wake ?)?baits?"
                  r"|jointed swim ?baits?|wire ?baits?|(?:mid|deep) runners?|lipless|flat[- ]?fall"),
    ("rod", r"(?:fishing |fly |spinning |casting )?rods?"),
    ("reel", r"(?:fishing |fly |spinning |casting )?reels?|baitcasters?"),
)

_COMPILED = tuple((category, re.compile(rf"\b(?:{pattern})\b")) for category, pattern in _RULES)

# "Crankbait with Mustad Hooks" is a crankbait.
_WITH_CLAUSE_RE = re.compile(r"\b(?:with|w/|includes?|including)(?=\s).*$")
_WADER_RE = re.compile(r"\b(?:waders?|wading (?:boots?|shoes?)|hip boots?)\b")
_WADER_TYPE_RE = re.compile(r"\b(?:waders?|wading)\b")
# A swimbait rigged through the body, not fishing line.
_LINE_THRU_RE = re.compile(r"\bline[- ]?thr(?:u|ough)\b")
# A counted assortment of baits sold in a box: the box does not say which baits.
_BAIT_KIT_RE = re.compile(r"\bbait box kits?\b.*\b\d+ ?(?:pieces?|pcs?)\b")
# Spares and add-ons sold for waders and wading boots; "+ belt" is a bundle.
_WADER_EXTRA_RE = re.compile(
    r"(?<!\+ )(?<!& )(?<!and )\b(?:belts?|staff|repair|patch(?:es)?|hangers?|bags?|laces|cleats"
    r"|studs|insoles|gravel guards?|dryers?|glue|cement|sealant)\b"
)
_WORN_GEAR_RE = re.compile(r"\b(?:wading pants?|life (?:jackets?|vests?)|pfds?)\b")
# Upper-body and head garments stay clothing even when filed under waders.
_UPPER_GARMENT_RE = re.compile(
    r"\b(?:jackets?|shirts?|tees?|hoodies?|hoody|sweatshirts?|hats?|caps?|beanies?|socks?)\b"
)
# Unmistakably garments, whatever product type the store filed them under.
_GARMENT_RE = re.compile(r"\b(?:t[- ]?shirts?|hoodies?|hoody|sweatshirts?|sunglasses|beanies?)\b")
_JIG_HEAD_RE = re.compile(r"\bjig[- ]?heads?\b")
_SOFT_RE = re.compile(r"\b(?:soft|(?:paddle|shad)[- ]?tail)\b")
_HARD_SWIMBAIT_RE = re.compile(r"\b(?:jointed|hard|glide|floating|sinking|slow sink)\b")
_VAGUE_TYPE_RE = re.compile(r"\baccessor(?:y|ies)\b")
# Store product types that hold rod-building parts and supplies. The names say
# "rod" or "reel", but none of these is a finished one, blanks included.
_ROD_PART_TYPE_RE = re.compile(
    r"(?:rod )?(?:guides|blanks)|tip tops|reel seats|grips|winding checks|thread|ferrules"
    r"|inlays|aluminum butts|finish brushes|equipment parts & upgrades"
    r"|books, videos & how-to media"
)
# PowerPro lists its braid under the brand name alone. Only the whole name.
_BRAND_ONLY_LINE_RE = re.compile(r"power ?pro")


def _head_category(text: str) -> str | None:
    best: tuple[int, int, str] | None = None
    for category, pattern in _COMPILED:
        for match in pattern.finditer(text):
            key = (match.end(), match.end() - match.start(), category)
            if best is None or key[:2] > best[:2]:
                best = key
    return best[2] if best else None


def classify(name: str | None, product_type: str | None = None) -> str | None:
    """A `products.category` value, or None when nothing is recognised."""
    title = " ".join((name or "").lower().split())
    title = _LINE_THRU_RE.sub("", _WITH_CLAUSE_RE.sub("", title)).strip()
    kind = " ".join((product_type or "").lower().split())

    by_name = None if _BAIT_KIT_RE.search(title) else _head_category(title)
    # "Gator Waders Swamp Jacket" is a jacket; waders themselves are not clothing.
    if by_name != APPAREL:
        extra = _WADER_EXTRA_RE.search(title)
        if (extra and _WADER_TYPE_RE.search(f"{kind} {title}")
                and not _WADER_RE.search(title, extra.end())):
            return OTHER
        if _WORN_GEAR_RE.search(title):
            return OTHER
        # "Chest Waders - Frog Camo" is still a pair of waders.
        if by_name not in (OTHER, STORAGE, TOOLS) and _WADER_RE.search(title):
            return WADERS
    if by_name == APPAREL and _GARMENT_RE.search(title):
        return APPAREL
    if _ROD_PART_TYPE_RE.fullmatch(kind):
        # "Grips" also holds fish grips, which are tools.
        return by_name if by_name in (STORAGE, TOOLS) else OTHER
    if _VAGUE_TYPE_RE.search(kind):
        # "Rod Accessories", "Accessories": only clothing, storage, tools and
        # waders are pulled out of it.
        return by_name if by_name in (APPAREL, *_FROM_OTHER) else OTHER
    by_type = _head_category(kind)

    if by_type is None:
        if _BRAND_ONLY_LINE_RE.fullmatch(" ".join((name or "").lower().split())):
            return "line"
        return by_name
    if by_type == OTHER and by_name in _FROM_OTHER:
        return by_name
    if by_type == WADERS and by_name == APPAREL and _UPPER_GARMENT_RE.search(title):
        return APPAREL
    if by_type in ("hard_bait", "soft_bait"):
        if _JIG_HEAD_RE.search(title):
            return "terminal"
        if re.search(r"\bswim ?baits?\b", kind):
            # "Swimbaits" holds both; the type alone only settles it when it says so.
            if _HARD_SWIMBAIT_RE.search(f"{kind} {title}"):
                return "hard_bait"
            return "soft_bait" if _SOFT_RE.search(f"{kind} {title}") or by_name is None else by_name
    # A scale or a spare spool filed with the hooks or reels is not one of them.
    if by_type in ("rod", "reel", "terminal") and by_name in (OTHER, *_FROM_OTHER):
        return by_name
    if by_type == "line" and by_name in (STORAGE, TOOLS):
        return by_name
    if by_type in ("rod", "reel") and by_name == "combo":
        return by_name
    return by_type
