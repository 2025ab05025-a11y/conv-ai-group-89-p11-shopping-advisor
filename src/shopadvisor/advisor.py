"""Goal-directed turn loop and controlled catalogue-grounded responses."""

from dataclasses import dataclass
import re
import sqlite3
from time import perf_counter

from .catalogue import SearchResult, filter_catalogue
from .llm import LLMPlanner, ModelError
from .literals import candidate, corroborate
from .models import Constraints, format_price
from .parser import (HELP, PROBLEMS, InvalidPlan, ParsedTurn, normalize,
                     normalize_semantic_plan, validate_plan)
from .storage import Store

WELCOME = (
    "What are you shopping for? Tell me a category and any requirements. "
    "For example, “headphones under 5,000 rupees”."
)


@dataclass(frozen=True)
class Response:
    action: str
    message: str
    before: Constraints | None
    after: Constraints | None
    tool: dict | None
    model: dict | None
    elapsed_ms: float

    def record(self, message: str) -> dict:
        return {
            "input": message,
            "action": self.action,
            "response": self.message,
            "memory_before": self.before.to_dict() if self.before is not None else None,
            "memory_after": self.after.to_dict() if self.after is not None else None,
            "tool": self.tool,
            "model": self.model,
            "elapsed_ms": self.elapsed_ms,
        }


def apply_edit(state: Constraints, turn: ParsedTurn) -> Constraints:
    updates = turn.updates.copy()
    changed_category = state.category is not None and updates.get("category", state.category) != state.category
    if changed_category:
        updates.setdefault("brand", None)
    required = set() if changed_category or turn.clear_features else set(state.required)
    excluded = set() if changed_category or turn.clear_features else set(state.excluded)
    turn_required = {feature for feature, negative in turn.features if not negative}
    turn_excluded = {feature for feature, negative in turn.features if negative}
    if turn_required & turn_excluded:
        raise ValueError("A feature cannot be required and excluded in the same turn.")
    required = (required - turn_excluded) | turn_required
    excluded = (excluded - turn_required) | turn_excluded
    return state.updated(**updates, required=tuple(sorted(required)), excluded=tuple(sorted(excluded)))


def render_search(state: Constraints, result: SearchResult) -> str:
    if not result.products:
        suggestions = []
        if state.max_price is not None:
            suggestions.append("raise your budget")
        if state.brand:
            suggestions.append("clear the brand")
        if state.required or state.excluded:
            suggestions.append("clear features")
        advice = " You can " + " or ".join(suggestions) + "." if suggestions else ""
        return f"No catalogue matches for {state.summary()}.{advice}"
    title = "match" if result.total == 1 else "matches"
    message = [
        f"**{result.total} {title}** for {state.summary()}.",
        f"Showing {len(result.products)} by ascending price.",
    ]
    for product in result.products:
        features = ", ".join(product.features)
        message.append(
            f"- **{product.name}** · {format_price(product.price)} · {features} · `{product.sku}`"
        )
    return "\n\n".join(message[:2]) + "\n\n" + "\n".join(message[2:])


class Advisor:
    def __init__(self, store: Store, planner: LLMPlanner | None = None):
        self.store = store
        self.planner = planner if planner is not None else LLMPlanner.from_env()

    def turn(self, session_id: str, message: str) -> Response:
        start = perf_counter()
        before = None
        tool = None
        model = None

        def done(action: str, reply: str, after: Constraints | None) -> Response:
            return Response(action, reply, before, after, tool, model, round((perf_counter() - start) * 1000, 3))

        if not isinstance(session_id, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", session_id):
            return done("invalid", "Use a session identifier of 1 to 80 letters, digits, hyphens or underscores.", None)
        try:
            with self.store.transaction() as conn:
                before = self.store.read(conn, session_id)
            try:
                normalized = normalize(message)
                hint, exact, operands = candidate(normalized)
                proposed = self.planner.plan(normalized, before, literal_hint=hint, operands=operands)
                model = proposed.trace
                if hint is not None:
                    if hint["action"] == "invalid":
                        raise ValueError(PROBLEMS[hint["problem"]])
                    equivalent_search = (
                        hint["action"] == "edit" and proposed.plan == {"action": "search"}
                        or hint["action"] == "search" and proposed.plan == {"action": "edit"}
                    )
                    if (proposed.plan != hint and not equivalent_search) or exact is None:
                        raise InvalidPlan("model action disagrees with literal request")
                    turn = exact
                else:
                    candidate_plan = normalize_semantic_plan(proposed.plan)
                    if candidate_plan != proposed.plan:
                        model["normalized_plan"] = candidate_plan
                    turn = corroborate(validate_plan(candidate_plan), operands, normalized)
                    if turn.action == "edit" and not (turn.updates or turn.features or turn.clear_features):
                        raise InvalidPlan("no model edit is supported by the wording")
                after = apply_edit(before, turn) if turn.action == "edit" else before
            except ModelError as exc:
                model = exc.trace
                return done("model_error", "The language model is temporarily unavailable. Check the configured model server and retry.", before)
            except InvalidPlan:
                model = {**model, "status": "rejected", "error": "invalid_plan"}
                return done("model_error", "The language model could not interpret that request safely. Please rephrase it and retry.", before)
            except ValueError as exc:
                return done("invalid", str(exc), before)
            with self.store.transaction() as conn:
                current = self.store.read(conn, session_id)
                if current != before:
                    return done("retry", "The requirements changed during this request. Please send it again.", current)
                if turn.action == "help":
                    return done("help", HELP, before)
                if turn.action == "status":
                    return done("status", f"Current requirements: {before.summary()}.", before)
                if turn.action == "reset":
                    after = Constraints()
                    self.store.write(conn, session_id, after)
                    return done("reset", f"Requirements cleared. {WELCOME}", after)
                browsing = turn.action == "browse"
                search_state = Constraints(category=turn.updates["category"]) if browsing else after
                if search_state.category is None:
                    if after != before:
                        self.store.write(conn, session_id, after)
                    return done(
                        "clarify",
                        f"Current requirements: {after.summary()}. "
                        "Which category would you like: headphones, keyboards, or monitors?",
                        after,
                    )
                tool = {"name": "filter_catalogue", "arguments": search_state.to_dict(), "status": "error"}
                if browsing:
                    tool["show_all"] = True
                result = filter_catalogue(conn, search_state, show_all=browsing)
                reply = render_search(search_state, result)
                if after != before:
                    self.store.write(conn, session_id, after)
                tool.update(status="ok", match_count=result.total,
                            shown_ids=[product.sku for product in result.products])
                action = "browse" if browsing else "recommend"
                return done(action if result.total else "no_match", reply, after)
        except (sqlite3.Error, RuntimeError, ValueError):
            if tool is not None:
                tool = {field: value for field, value in tool.items() if field not in {"match_count", "shown_ids"}}
                tool["status"] = "error"
            return done("error", "The catalogue or session store is temporarily unavailable. Please retry.", before)
