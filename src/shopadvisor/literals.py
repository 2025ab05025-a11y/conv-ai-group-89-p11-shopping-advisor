"""Find exact constraint evidence before applying an LLM decision."""

import re
import unicodedata
from decimal import Decimal

from .models import BRANDS, MAX_BUDGET
from .parser import ParsedTurn, PROBLEMS

COMMANDS = {
    "help": {"help", "what can you do", "show examples"},
    "status": {"show requirements", "show constraints", "my requirements", "what do you remember"},
    "reset": {"start over", "reset", "reset session", "clear all"},
}
CATEGORY_ALIASES = {
    "headphones": r"headphones?|headsets?",
    "keyboards": r"keyboards?",
    "monitors": r"monitors?|displays?",
}
INVENTORY_QUERY = (
    r"(?:please )?(?:(?:what|which) (?:all )?(?:the )?{category} "
    r"(?:(?:do )?you (?:have|carry|stock)|(?:are )?available)"
    r"|(?:list|show(?: me)?) all (?:the )?{category})(?: please)?"
)
FEATURE_ALIASES = {
    "wireless": r"wireless",
    "wired": r"wired",
    "noise cancelling": r"(?:active\s+)?noise[ -]cancell?ing|anc",
    "microphone": r"microphones?|mics?",
    "mechanical": r"mechanical",
    "backlit": r"backlit|backlighting",
    "usb-c": r"usb[ -]?c",
    "hdmi": r"hdmi",
    "24-inch": r"24[ -]?(?:inch(?:es)?|\u2033)",
    "27-inch": r"27[ -]?(?:inch(?:es)?|\u2033)",
    "144hz": r"144[ -]?hz",
}
BUDGET = re.compile(
    r"(?<!\w)(?P<op>no more than|less than|below|under|up to|at most|maximum budget|max budget|"
    r"budget(?:\s+(?:to|of|is))?|maximum|max|<=|≤|<|\u20b9|inr\s+|rs\.?\s*)"
    r"\s*(?:(?:\u20b9|inr\s+|rs\.?\s*)\s*)?"
    r"(?P<number>-?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)"
    r"\s*(?P<scale>k)?(?:\s*(?:inr|rupees?))?(?![\w.,]|[ -]\d)"
)
CLEAR = {
    "budget": r"clear budget|remove (?:the )?budget|any budget|no budget limit",
    "brand": r"clear brand|remove (?:the )?brand|any brand|no brand preference",
    "features": r"clear features|remove (?:the )?features|any features|no feature preferences?",
}
NEGATIVE = r"exclude|without|avoid|no|not"
FILLER = frozenset(
    "a an and also add am are at by can change could find for from get give i is it looking "
    "me my need now only one options please recommend recommendations require results "
    "search set shop shopping show some switch that the them to update want we what with would".split()
)
SEARCH_REQUEST = re.compile(r"^(?:please )?(?:search|find options|recommend|recommendations|"
                            r"show(?: me)? (?:options|results)|try again)(?: please)?$")


def _pattern(aliases: str) -> str:
    return rf"(?<![\w-])(?:{aliases})(?![\w-])"


def extract(message: str, *, allow_remainder: bool = False) -> ParsedTurn:
    if not isinstance(message, str) or not message.strip():
        raise ValueError("Enter a shopping request or type “help”.")
    if len(message) > 300:
        raise ValueError("Use up to 300 characters per turn.")
    text = unicodedata.normalize("NFKC", message).lower().replace("’", "'").replace("−", "-")
    text = " ".join(text.strip().rstrip(".!?").split())
    for action, options in COMMANDS.items():
        if text in options:
            return ParsedTurn(action)
    if SEARCH_REQUEST.fullmatch(text):
        return ParsedTurn("search")
    for category, aliases in CATEGORY_ALIASES.items():
        if re.fullmatch(INVENTORY_QUERY.format(category=f"(?:{aliases})"), text):
            return ParsedTurn("browse", {"category": category})

    if re.search(r"\bor\b|/|\b(?:either|between|at least|except)\b|(?<!no )\bmore than\b", text):
        raise BlockedLiteral("ambiguous")
    if re.search(r"\b(?:waterproof|water[- ]resistant|water resistance)\b", text):
        raise BlockedLiteral("unsupported")
    if re.search(r"[\$€£]|\b(?:usd|eur|gbp|dollars?|euros?)\b", text):
        raise BlockedLiteral("currency")

    text = re.sub(r"\bdon't (?:want|need)\b", "without", text)
    updates = {}
    clears = {}
    for field_name, aliases in CLEAR.items():
        text, count = re.subn(_pattern(aliases), " ", text)
        clears[field_name] = bool(count)
    if clears["budget"]:
        updates.update(max_price=None, strict_max=False)
    if clears["brand"]:
        updates["brand"] = None

    budgets = list(BUDGET.finditer(text))
    if len(budgets) > 1 or (budgets and clears["budget"]):
        raise BlockedLiteral("ambiguous")
    if budgets:
        budget = budgets[0]
        value = Decimal(budget["number"].replace(",", "")) * (1000 if budget["scale"] else 1)
        if value != value.to_integral_value() or not 1 <= value <= MAX_BUDGET:
            raise BlockedLiteral("budget")
        updates.update(
            max_price=int(value),
            strict_max=budget["op"] in {"under", "below", "less than", "<"},
        )
        text = BUDGET.sub(" ", text)

    categories = []
    for category, aliases in CATEGORY_ALIASES.items():
        text, count = re.subn(_pattern(aliases), " ", text)
        if count:
            categories.append(category)
    if len(categories) > 1:
        raise BlockedLiteral("ambiguous")
    if categories:
        updates["category"] = categories[0]

    brands = []
    for brand in BRANDS:
        text, count = re.subn(_pattern(brand.lower()), " ", text)
        if count:
            brands.append(brand)
    if len(brands) > 1 or (brands and clears["brand"]):
        raise BlockedLiteral("ambiguous")
    if brands:
        updates["brand"] = brands[0]

    feature_aliases = "|".join(FEATURE_ALIASES.values())
    implicit_negation = rf"\b(?:{NEGATIVE})\s+(?:{feature_aliases})\s*(?:,|\band\b)\s*(?:{feature_aliases})\b"
    if re.search(implicit_negation, text):
        raise ValueError("Repeat “exclude” before each unwanted feature.")
    features = []
    for feature, aliases in FEATURE_ALIASES.items():
        pattern = _pattern(rf"(?:(?P<neg>{NEGATIVE})\s+)?(?:{aliases})")
        for match in re.finditer(pattern, text):
            features.append((feature, bool(match["neg"])))
        text = re.sub(pattern, " ", text)
    if not updates and not features and not clears["features"]:
        raise ValueError("I could not read a supported shopping constraint. Type “help” for examples.")
    residue = re.sub(r"[,!?.;]", " ", text).split()
    if not allow_remainder and any(word not in FILLER for word in residue):
        raise ValueError("I could not apply the whole request. Type “help” for supported wording.")
    return ParsedTurn("edit", updates, tuple(features), clears["features"])


class BlockedLiteral(ValueError):
    def __init__(self, problem: str):
        super().__init__(PROBLEMS[problem])
        self.problem = problem


def candidate(message: str) -> tuple[dict | None, ParsedTurn | None, ParsedTurn | None]:
    """Return a complete action hint or explicit operand hints for an open paraphrase."""
    try:
        exact = extract(message)
    except BlockedLiteral as exc:
        return {"action": "invalid", "problem": exc.problem}, None, None
    except ValueError:
        try:
            return None, None, extract(message, allow_remainder=True)
        except ValueError:
            return None, None, None
    required = {feature for feature, negative in exact.features if not negative}
    excluded = {feature for feature, negative in exact.features if negative}
    if required & excluded:
        return {"action": "invalid", "problem": "conflict"}, None, None
    return {"action": exact.action}, exact, None


def operand_hints(turn: ParsedTurn | None) -> dict:
    if turn is None:
        return {}
    hints = turn.updates.copy()
    if turn.features:
        hints["required"] = [feature for feature, negative in turn.features if not negative]
        hints["excluded"] = [feature for feature, negative in turn.features if negative]
    if turn.clear_features:
        hints["clear_features"] = True
    return hints


SEMANTIC_FEATURE_CUES = {
    "backlit": r"illuminat(?:ed|ion)|light(?:s|ed)? up|lit (?:keys|keyboard)",
    "wireless": r"cordless|without (?:a )?(?:wire|cable|cord)|bluetooth",
    "wired": r"cabled|with (?:a )?(?:wire|cable|cord)",
    "usb-c": r"reversible usb(?: connector)?|type[ -]c",
    "24-inch": r"twenty[ -]four inches?",
    "27-inch": r"twenty[ -]seven inches?",
}


def corroborate(turn: ParsedTurn, literal: ParsedTurn | None, message: str) -> ParsedTurn:
    """Keep explicit operands and reject feature additions without wording support."""
    if turn.action != "edit":
        return turn
    literal = literal or ParsedTurn("edit")
    text = message.lower()
    named = {feature for feature, _ in literal.features}
    negative = re.search(r"\b(?:exclude|without|avoid|don't|not|no)(?! more than)\b", text)
    features = []
    for feature, excluded in turn.features:
        if feature in named or (excluded and not negative):
            continue
        cues = FEATURE_ALIASES[feature]
        if feature in SEMANTIC_FEATURE_CUES:
            cues += "|" + SEMANTIC_FEATURE_CUES[feature]
        if re.search(_pattern(cues), text):
            features.append((feature, excluded))
    updates = turn.updates.copy()
    brand = updates.get("brand")
    if "brand" not in literal.updates and "brand" in updates:
        cue = brand.lower() if brand else CLEAR["brand"]
        if not re.search(_pattern(cue), text):
            updates.pop("brand")
    mentions_money = re.search(
        r"\u20b9|\b(?:budget|rupees?|inr|price|spend|afford|cost|under|below|at most|up to|no more than)\b", text
    )
    if "max_price" not in literal.updates and not mentions_money:
        updates.pop("max_price", None)
        updates.pop("strict_max", None)
    if "category" not in literal.updates and "category" in updates:
        category = updates["category"]
        cues = CATEGORY_ALIASES[category] + (r"|screens?" if category == "monitors" else "")
        if not re.search(_pattern(cues), text):
            updates.pop("category")
    updates.update(literal.updates)
    return ParsedTurn(turn.action, updates, tuple(features) + literal.features,
                      literal.clear_features or (turn.clear_features and "feature" in text))
