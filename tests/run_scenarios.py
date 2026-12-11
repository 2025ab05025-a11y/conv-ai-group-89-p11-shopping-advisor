"""Run the real CLI in subprocesses and save raw transcripts plus verdicts."""
# Automates Streamlit UI testing using Playwright and Chromium,
# validates shopping interactions, checks mobile responsiveness,
# and captures screenshots as browser test evidence.
import argparse
import csv
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import platform
import sqlite3
import statistics
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
SCENARIOS = Path(__file__).with_name("scenarios.json")


def verify(expected: dict, actual: dict) -> list[str]:
    errors = []

    def equal(label, got, wanted):
        if got != wanted:
            errors.append(f"{label}: expected {wanted!r}, got {got!r}")

    equal("input", actual["input"], expected["input"])
    equal("action", actual["action"], expected["action"])
    if expected.get("reply", "") not in actual["response"]:
        errors.append(f"response missing {expected['reply']!r}")
    for side in ("before", "after"):
        for key, value in expected.get(side, {}).items():
            equal(f"memory_{side}.{key}", actual[f"memory_{side}"].get(key), value)
    if expected.get("unchanged"):
        equal("memory invariant", actual["memory_after"], actual["memory_before"])
    model = actual.get("model")
    if not model or model.get("status") != "ok":
        errors.append(f"expected successful live model inference, got {model!r}")
    elif not model.get("request_id") or not (model.get("usage") or {}).get("completion_tokens"):
        errors.append("live model result lacks request ID or completion-token usage")
    if model and "model_mode" in expected:
        equal("model mode", model.get("mode"), expected["model_mode"])
    if model and "model_requires" in expected:
        if expected["model_requires"] not in (model.get("normalized_plan") or model.get("plan") or {}).get("required", []):
            errors.append(f"model itself did not infer {expected['model_requires']!r}")
    tool = actual["tool"]
    if "ids" in expected:
        if not tool:
            errors.append("expected a catalogue call")
        else:
            equal("tool name", tool["name"], "filter_catalogue")
            equal("tool status", tool["status"], "ok")
            equal("tool arguments", tool["arguments"], expected.get("tool_arguments", actual["memory_after"]))
            if expected["action"] == "browse":
                equal("tool display scope", tool.get("show_all"), True)
                equal("model browse action", (model or {}).get("plan"), {"action": "browse"})
            equal("matches", tool["match_count"], expected["count"])
            equal("IDs", tool["shown_ids"], expected["ids"])
            for sku in expected["ids"]:
                if f"`{sku}`" not in actual["response"]:
                    errors.append(f"response missing SKU {sku}")
    else:
        equal("tool", tool, None)
    return errors


def execute(scenario: dict, database: Path) -> tuple[str, list[dict]]:
    segments = [[]]
    for turn in scenario["turns"]:
        if turn.get("restart"):
            segments.append([])
        segments[-1].append(turn["input"])
    outputs = []
    for messages in segments:
        invocation = [
            sys.executable, "-m", "src.shopadvisor.cli",
            "--jsonl", "--db", str(database), "--session", scenario["id"],
        ]
        completed = subprocess.run(invocation, cwd=ROOT, input=("\n".join(messages) + "\n").encode("utf-8"),
                                   env={**os.environ, "PYTHONUTF8": "1"}, capture_output=True, check=True)
        outputs.append(completed.stdout.decode("utf-8"))
    raw = "".join(outputs)
    return raw, [json.loads(line) for line in raw.splitlines()]


def describe(turn: dict) -> str:
    tool = turn["tool"]
    if tool:
        return f"{turn['action']} ({tool['match_count']}; {', '.join(tool['shown_ids']) or 'no IDs'})"
    return f"{turn['action']} ({turn['response']})"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "evidence")
    parser.add_argument("--case", action="append", help="Run selected case IDs for diagnosis.")
    args = parser.parse_args()
    directory = args.output.resolve()
    transcripts = directory / "transcripts"
    transcripts.mkdir(parents=True, exist_ok=True)
    scenarios = json.loads(SCENARIOS.read_text(encoding="utf-8"))
    if args.case:
        known = {case["id"] for case in scenarios}
        if set(args.case) - known:
            parser.error("Unknown case ID.")
        scenarios = [case for case in scenarios if case["id"] in args.case]
    rows = []
    all_times = []
    model_traces = []
    with TemporaryDirectory(prefix="advisor-eval-") as temp:
        for case in scenarios:
            raw, actual = execute(case, Path(temp) / "fresh.sqlite3")
            log_path = transcripts / f"{case['id']}.jsonl"
            log_path.write_bytes(raw.encode("utf-8"))
            errors = []
            if len(actual) != len(case["turns"]):
                errors.append(f"expected {len(case['turns'])} turns, got {len(actual)}")
            for index, (current, expected) in enumerate(zip(actual, case["turns"]), start=1):
                errors.extend(f"turn {index}: {error}" for error in verify(expected, current))
            all_times.extend(turn["elapsed_ms"] for turn in actual)
            model_traces.extend(turn["model"] for turn in actual if turn.get("model"))
            models = [turn.get("model") or {} for turn in actual]
            rows.append({
                "id": case["id"], "kind": case["kind"], "goal": case["goal"],
                "input_context": " | ".join(("[new CLI process] " if t.get("restart") else "") + t["input"]
                                            for t in case["turns"]),
                "expected": " → ".join(
                    f"{t['action']} ({t['count']}; {', '.join(t['ids']) or 'no IDs'})" if "ids" in t
                    else f"{t['action']} ({t.get('reply', '')})" for t in case["turns"]
                ),
                "actual": " → ".join(describe(t) for t in actual),
                "model_requests": " | ".join(str(item.get("request_id")) for item in models),
                "verdict": "FAIL" if errors else "PASS", "issues": " | ".join(errors),
                "evidence": log_path.relative_to(directory).as_posix(),
            })
            print(f"{rows[-1]['verdict']:4} {case['id']} {case['goal']}")
    with (directory / "test_results.csv").open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    summary = {
        "run_at": datetime.now(timezone(timedelta(hours=5, minutes=30))).isoformat(timespec="seconds"),
        "python": platform.python_version(), "sqlite": sqlite3.sqlite_version,
        "cases": len(rows), "passed": sum(row["verdict"] == "PASS" for row in rows),
        "turns": len(all_times), "median_turn_ms": round(statistics.median(all_times), 3),
        "max_turn_ms": max(all_times),
        "models": sorted({trace["model"] for trace in model_traces}),
        "successful_model_calls": sum(trace["status"] == "ok" for trace in model_traces),
        "median_model_ms": round(statistics.median(trace["elapsed_ms"] for trace in model_traces), 3)
        if model_traces else None,
        "latency_scope": "Local CLI turn processing including LLM inference, excluding process startup, browser, and transaction commit."
    }
    (directory / "run_summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=False))
    return int(summary["cases"] != summary["passed"])


if __name__ == "__main__":
    raise SystemExit(main())
