"""Typed constraints shared by dialogue, memory and the catalogue tool."""

from dataclasses import asdict, dataclass, replace

CATEGORIES = {
    "headphones": frozenset({"wireless", "wired", "noise cancelling", "microphone"}),
    "keyboards": frozenset({"wireless", "wired", "mechanical", "backlit"}),
    "monitors": frozenset({"usb-c", "hdmi", "24-inch", "27-inch", "144hz"}),
}
BRANDS = ("Aster", "Cobalt", "Juniper", "Lumen", "Nimble", "Tern")
MAX_BUDGET = 1_000_000
BUDGET_ERROR = f"Enter a budget from 1 to {MAX_BUDGET:,} in whole rupees."


def format_price(amount: int) -> str:
    unit = "rupee" if amount == 1 else "rupees"
    return f"{amount:,} {unit}"


@dataclass(frozen=True)
class Constraints:
    category: str | None = None
    max_price: int | None = None
    strict_max: bool = False
    brand: str | None = None
    required: tuple[str, ...] = ()
    excluded: tuple[str, ...] = ()

    def updated(self, **updates) -> "Constraints":
        candidate = replace(self, **updates)
        candidate.validate()
        return candidate

    def validate(self, *, ready: bool = False) -> None:
        if self.category is not None and self.category not in CATEGORIES:
            raise ValueError("Choose headphones, keyboards, or monitors.")
        if ready and self.category is None:
            raise ValueError("A category is required to search.")
        if self.max_price is not None:
            if type(self.max_price) is not int or not 1 <= self.max_price <= MAX_BUDGET:
                raise ValueError(BUDGET_ERROR)
        if type(self.strict_max) is not bool or (self.strict_max and self.max_price is None):
            raise ValueError("A strict maximum requires a budget.")
        if self.brand is not None and self.brand not in BRANDS:
            raise ValueError("That brand is outside this catalogue.")
        allowed = CATEGORIES.get(self.category, frozenset())
        if not set(self.required + self.excluded) <= allowed:
            if self.category is None:
                raise ValueError("Please name a category before adding features.")
            features = ", ".join(sorted(allowed))
            raise ValueError(f"For {self.category}, use these features: {features}.")
        conflict = sorted(set(self.required) & set(self.excluded))
        if conflict:
            raise ValueError(f"Choose either require or exclude for {', '.join(conflict)}.")

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "Constraints":
        state = cls(**{**data, "required": tuple(data["required"]), "excluded": tuple(data["excluded"])})
        state.validate()
        return state

    def summary(self) -> str:
        budget = "any budget"
        if self.max_price is not None:
            relation = "under" if self.strict_max else "up to"
            budget = f"{relation} {format_price(self.max_price)}"
        parts = [self.category or "category pending", budget]
        if self.brand:
            parts.append(self.brand)
        if self.required:
            parts.append("requires " + ", ".join(self.required))
        if self.excluded:
            parts.append("excludes " + ", ".join(self.excluded))
        return " · ".join(parts)
