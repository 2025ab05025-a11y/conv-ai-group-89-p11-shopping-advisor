"""Offline regression coverage with fixture plans, separate from live LLM scenarios."""

import io
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.error import URLError

from src.shopadvisor.advisor import Advisor
from src.shopadvisor.catalogue import filter_catalogue
from src.shopadvisor.llm import LLMPlanner, ModelError, ModelResult
from src.shopadvisor.models import Constraints
from src.shopadvisor.parser import InvalidPlan, InvalidRequest, validate_plan
from src.shopadvisor.storage import Store


class FixturePlanner:
    def __init__(self, *plans):
        self.plans = iter(plans)
        self.inputs = []

    def plan(self, message, state, *, literal_hint=None, operands=None):
        self.inputs.append((message, state))
        plan = next(self.plans)
        if literal_hint is not None and plan["action"] == literal_hint["action"]:
            plan = literal_hint
        return ModelResult(plan, {"status": "fixture"})


def edit(**fields):
    return {"action": "edit", **fields}


class AdvisorTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory(prefix="advisor-suite-")
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "suite.sqlite3"
        self.store = Store(self.path)

    def test_budget_boundary(self):
        aster = Constraints(category="headphones", brand="Aster", max_price=5000,
                           required=("noise cancelling",))
        with self.store.transaction() as conn:
            inclusive = filter_catalogue(conn, aster)
            strict = filter_catalogue(conn, aster.updated(strict_max=True))
        self.assertEqual([product.sku for product in inclusive.products], ["HP05"])
        self.assertEqual(strict.total, 0)

    def test_required_and_excluded_filters(self):
        search = Constraints(category="keyboards", brand="Cobalt", max_price=5599,
                             required=("mechanical", "backlit"), excluded=("wired",))
        with self.store.transaction() as conn:
            products = filter_catalogue(conn, search).products
        self.assertEqual([(p.sku, p.price) for p in products], [("KB06", 5599)])

    def test_persistence_and_session_isolation(self):
        first = Advisor(self.store, FixturePlanner(edit(budget_mode="strict", max_price=8000)))
        self.assertEqual(first.turn("buyer-a", "under 8k").action, "clarify")
        planner = FixturePlanner(edit(category="headphones", required=["wireless"]), {"action": "search"})
        restarted = Advisor(Store(self.path), planner)
        result = restarted.turn("buyer-a", "wireless headphones")
        self.assertEqual(planner.inputs[0][1].max_price, 8000)
        self.assertEqual(result.after.required, ("wireless",))
        self.assertEqual(restarted.turn("buyer-b", "recommend").after, Constraints())

    def test_reset_removes_persistent_state(self):
        app = Advisor(self.store, FixturePlanner(edit(category="headphones", brand="Cobalt"),
                                                {"action": "reset"}))
        app.turn("buyer", "Cobalt headphones")
        self.assertEqual(app.turn("buyer", "start over").action, "reset")
        with self.store.transaction() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0], 0)

    def test_invalid_requests_preserve_context(self):
        planner = FixturePlanner(
            edit(category="headphones", required=["wireless"]),
            edit(budget_mode="inclusive", max_price=-1),
            edit(required=["wired"], excluded=["wired"]),
            {"action": "invalid", "problem": "unsupported"},
        )
        app = Advisor(self.store, planner)
        baseline = app.turn("buyer", "wireless headphones").after
        for message in ("", "x" * 301, "change to -1", "require wired and exclude wired", "waterproof"):
            with self.subTest(message=message):
                result = app.turn("buyer", message)
                self.assertEqual(result.action, "invalid", result.message)
                self.assertIsNone(result.tool)
                self.assertEqual(result.after, baseline)
        self.assertEqual(len(planner.inputs), 4)

    def test_clear_and_reverse_constraints(self):
        app = Advisor(self.store, FixturePlanner(
            edit(category="keyboards", brand="Cobalt", required=["mechanical"],
                 budget_mode="strict", max_price=6000),
            edit(excluded=["mechanical"]), edit(brand="clear", clear_features=True, budget_mode="clear"),
        ))
        app.turn("buyer", "Cobalt mechanical keyboards under 6k")
        result = app.turn("buyer", "exclude mechanical")
        self.assertEqual(result.after.required, ())
        self.assertEqual(result.after.excluded, ("mechanical",))
        result = app.turn("buyer", "clear brand and clear features and clear budget")
        self.assertEqual(result.after, Constraints(category="keyboards"))
        self.assertEqual(result.tool["match_count"], 8)

    def test_tool_failure_returns_error_and_rolls_back(self):
        app = Advisor(self.store, FixturePlanner(
            edit(category="monitors", budget_mode="inclusive", max_price=15000), edit(required=["hdmi"]),
            {"action": "status"},
        ))
        before = app.turn("buyer", "monitors up to 15k").after
        with sqlite3.connect(self.path) as conn:
            conn.execute("ALTER TABLE products RENAME TO unavailable_products")
        failure = app.turn("buyer", "require hdmi")
        print(f"\nInjected catalogue failure trace: {failure.record('require hdmi')}")
        self.assertEqual(failure.action, "error")
        self.assertEqual(failure.tool["status"], "error")
        self.assertEqual(failure.after, before)
        self.assertEqual(app.turn("buyer", "show requirements").after, before)

    def test_bad_model_plan_cannot_invoke_catalogue(self):
        app = Advisor(self.store, FixturePlanner(
            edit(category="monitors"), edit(max_price=5000), {"action": "search"},
        ))
        before = app.turn("buyer", "find monitors").after
        failure = app.turn("buyer", "modify my spending")
        self.assertEqual(failure.action, "model_error")
        self.assertEqual(failure.model["status"], "rejected")
        self.assertIsNone(failure.tool)
        self.assertEqual(app.turn("buyer", "search").before, before)

    def test_validator_rejects_incomplete_and_unexpected_model_arguments(self):
        with self.store.transaction() as conn:
            with self.assertRaisesRegex(ValueError, "category"):
                filter_catalogue(conn, Constraints(max_price=5000))
        for plan in (edit(category="cars"), {"action":"invalid","problem":[]}, edit(sql="DROP"),
                     {"action":"reset","category":"monitors"}, edit(required=[False])):
            with self.subTest(plan=plan), self.assertRaises(InvalidPlan):
                validate_plan(plan)
        with self.assertRaises(InvalidRequest):
            validate_plan(edit(max_price=1000001, budget_mode="inclusive"))

    def test_model_search_action_uses_verified_literal_operands(self):
        planner = FixturePlanner({"action": "search"})
        response = Advisor(self.store, planner).turn("buyer", "headphones under 5k")
        self.assertEqual(response.action, "recommend")
        self.assertEqual(response.tool["match_count"], 4)
        self.assertTrue(response.after.strict_max)
        self.assertIn("under 5,000 rupees", response.message)
        self.assertIn("2,499 rupees", response.message)

    def test_browse_returns_the_full_category_without_mutating_saved_filters(self):
        planner = FixturePlanner({"action": "edit"}, {"action": "browse"})
        app = Advisor(self.store, planner)
        saved = app.turn("buyer", "Cobalt mechanical keyboards up to \u20b96,000").after
        result = app.turn("buyer", "what all monitors you have")
        self.assertEqual(result.action, "browse")
        self.assertEqual(result.after, saved)
        self.assertEqual(result.tool["arguments"], Constraints(category="monitors").to_dict())
        self.assertEqual(result.tool["shown_ids"], [f"MN{i:02}" for i in range(1, 9)])
        with self.store.transaction() as conn:
            self.assertEqual(self.store.read(conn, "buyer"), saved)

    def test_browse_rejects_a_plan_that_adds_filters(self):
        class InvalidBrowsePlanner:
            def plan(self, message, state, *, literal_hint=None, operands=None):
                return ModelResult({"action": "browse", "brand": "Lumen"}, {"status": "fixture"})

        result = Advisor(self.store, InvalidBrowsePlanner()).turn("buyer", "list all monitors")
        self.assertEqual(result.action, "model_error")
        self.assertIsNone(result.tool)
        self.assertEqual(result.after, Constraints())

    def test_snapshot_conflict_preserves_newer_state(self):
        store = self.store

        class ConcurrentPlanner:
            def plan(self, message, state, *, literal_hint=None, operands=None):
                with store.transaction() as conn:
                    store.write(conn, "buyer", Constraints(category="monitors"))
                return ModelResult({"action": "edit"}, {"status": "fixture"})

        response = Advisor(store, ConcurrentPlanner()).turn("buyer", "headphones")
        self.assertEqual(response.action, "retry")
        self.assertEqual(response.after.category, "monitors")
        self.assertIsNone(response.tool)


class LLMClientTests(unittest.TestCase):
    @patch("src.shopadvisor.llm.urlopen")
    def test_schema_request_and_provider_metadata(self, open_request):
        api_result = {
            "id": "fixture-request-id", "model": "fixture-model", "usage": {"completion_tokens": 7},
            "choices": [{"finish_reason": "stop", "message": {"content": '{"action":"status"}'}}],
        }
        open_request.return_value = io.BytesIO(json.dumps(api_result).encode())
        planner = LLMPlanner("http://127.0.0.1:8090/v1", "fixture-model")
        result = planner.plan("my requirements?", Constraints(category="monitors"))
        request = open_request.call_args.args[0]
        sent = json.loads(request.data)
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(sent["response_format"]["type"], "json_object")
        self.assertEqual(json.loads(sent["messages"][1]["content"])["saved_requirements"]["category"], "monitors")
        self.assertEqual(result.plan, {"action": "status"})
        self.assertEqual(result.trace["request_id"], "fixture-request-id")

    @patch("src.shopadvisor.llm.urlopen", side_effect=URLError("fixture transport error"))
    def test_transport_failure_is_controlled(self, _):
        planner = LLMPlanner("http://127.0.0.1:8090/v1", "fixture-model")
        with self.assertRaises(ModelError) as failure:
            planner.plan("find monitors", Constraints())
        self.assertEqual(failure.exception.trace["error"], "unavailable")


if __name__ == "__main__":
    unittest.main()
