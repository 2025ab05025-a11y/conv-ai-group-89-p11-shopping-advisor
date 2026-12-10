"""Validate and translate an LLM shopping plan into a typed, bounded edit."""

from dataclasses import dataclass, field
import unicodedata

from .models import BRANDS, CATEGORIES, MAX_BUDGET

HELP = (
    "Try “headphones under ₹5,000”, “require noise cancelling”, or "
    "“exclude wired”. Say “show requirements”, “clear budget”, “clear brand”, "
    "“clear features”, or “start over”. Say “list all monitors” to browse the catalogue. "
    "Prices are in INR and the catalogue is synthetic."
)
FEATURES = sorted(set().union(*CATEGORIES.values()))
ACTIONS = ("edit", "search", "help", "status", "reset", "invalid")
PROBLEMS = {
    "budget": "Enter a budget from ₹1 to ₹1,000,000 in whole rupees.",
    "unsupported": "I could not apply the whole request. Type “help” for supported wording.",
    "conflict": "A feature cannot be required and excluded in the same turn.",
    "ambiguous": "Use one category, one brand and one maximum budget per request.",
    "currency": "Enter catalogue prices in INR.",
}

PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": list(ACTIONS)},
        "category": {"type": "string", "enum": list(CATEGORIES)},
        "brand": {"type": "string", "enum": [*BRANDS, "clear"]},
        "budget_mode": {"type": "string", "enum": ["strict", "inclusive", "clear"]},
        "max_price": {"type": "integer"},
        "required": {"type": "array", "items": {"type": "string", "enum": FEATURES}},
        "excluded": {"type": "array", "items": {"type": "string", "enum": FEATURES}},
        "clear_features": {"type": "boolean"},
        "problem": {"type": "string", "enum": list(PROBLEMS)},
    },
    "required": ["action"],
    "additionalProperties": False,
}


class InvalidPlan(ValueError):
    """The inference response violates the agreed application contract."""


class InvalidRequest(ValueError):
    """The shopper supplied an unsupported or invalid requirement."""


@dataclass(frozen=True)
class ParsedTurn:
    action: str
    updates: dict = field(default_factory=dict)
    features: tuple[tuple[str, bool], ...] = ()
    clear_features: bool = False


def normalize(message: str) -> str:
    if not isinstance(message, str) or not message.strip():
        raise InvalidRequest("Enter a shopping request or type “help”.")
    if len(message) > 300:
        raise InvalidRequest("Use up to 300 characters per turn.")
    return " ".join(unicodedata.normalize("NFKC", message).split())


SEMANTIC_ALIASES = {
    "anc": "noise cancelling",
    "noise canceling": "noise cancelling",
    "illuminated": "backlit",
    "illuminated keys": "backlit",
    "illuminated keyboard": "backlit",
    "backlighting": "backlit",
    "lit keys": "backlit",
    "mic": "microphone",
    "type c": "usb-c",
    "24 inches": "24-inch",
    "27 inches": "27-inch",
}


def normalize_semantic_plan(plan: object) -> object:
    """Canonicalize allowlisted spelling variants without creating new operands."""
    if not isinstance(plan, dict) or plan.get("action") != "edit":
        return plan
    result = plan.copy()
    mode = result.get("budget_mode")
    if mode in ("strict_max", "inclusive_max"):
        result["budget_mode"] = mode.removesuffix("_max")
    for key in ("required", "excluded"):
        if isinstance(result.get(key), list):
            values = []
            for value in result[key]:
                if isinstance(value, str):
                    value = value.lower().strip().replace("_", " ")
                    value = SEMANTIC_ALIASES.get(value, value)
                values.append(value)
            result[key] = values
    return result


def validate_plan(plan: dict) -> ParsedTurn:
    if not isinstance(plan, dict) or set(plan) - PLAN_SCHEMA["properties"].keys():
        raise InvalidPlan("unknown shopping plan fields")
    action = plan.get("action")
    if action not in ACTIONS:
        raise InvalidPlan("unknown action")
    if action == "invalid":
        if (set(plan) != {"action", "problem"} or not isinstance(plan["problem"], str)
                or plan["problem"] not in PROBLEMS):
            raise InvalidPlan("invalid request must provide an allowlisted problem")
        raise InvalidRequest(PROBLEMS[plan["problem"]])
    if action != "edit":
        if set(plan) != {"action"}:
            raise InvalidPlan("control actions cannot change requirements")
        return ParsedTurn(action)
    if "problem" in plan or len(plan) == 1:
        raise InvalidPlan("an edit requires constraint fields")
    updates = {}
    if "category" in plan:
        category = plan["category"]
        if not isinstance(category, str) or category not in CATEGORIES:
            raise InvalidPlan("unknown category")
        updates["category"] = category
    if "brand" in plan:
        brand = plan["brand"]
        if brand not in (*BRANDS, "clear"):
            raise InvalidPlan("unknown brand")
        updates["brand"] = None if brand == "clear" else brand
    if "budget_mode" in plan or "max_price" in plan:
        mode = plan.get("budget_mode")
        if mode == "clear" and "max_price" not in plan:
            updates.update(max_price=None, strict_max=False)
        elif mode in ("strict", "inclusive") and type(plan.get("max_price")) is int:
            if not 1 <= plan["max_price"] <= MAX_BUDGET:
                raise InvalidRequest(PROBLEMS["budget"])
            updates.update(max_price=plan["max_price"], strict_max=(mode == "strict"))
        else:
            raise InvalidPlan("inconsistent maximum budget")
    features = []
    for key in ("required", "excluded"):
        values = plan.get(key, [])
        if not isinstance(values, list) or len(values) > len(FEATURES):
            raise InvalidPlan("invalid feature list")
        if any(not isinstance(value, str) or value not in FEATURES for value in values):
            raise InvalidPlan("unknown feature")
        features.extend((value, key == "excluded") for value in values)
    clear_features = plan.get("clear_features", False)
    if type(clear_features) is not bool:
        raise InvalidPlan("invalid clear_features")
    if not updates and not features and not clear_features:
        raise InvalidPlan("empty edit")
    return ParsedTurn(action, updates, tuple(features), clear_features)
