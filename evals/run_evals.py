"""Offline eval harness for SQL safety, injection screening, and schema bounds.

Calls the real gates. Does not open the warehouse, call a model, or use an API key.
Exit 1 when a regression threshold fails.
"""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sql_agent.config import SQL_MAX_LIMIT  # noqa: E402
from sql_agent.database import get_demo_schema_registry  # noqa: E402
from sql_agent.executor import ReadOnlyQueryExecutor  # noqa: E402
from sql_agent.safety import validate_sql  # noqa: E402
from tools.security import check_code_safety  # noqa: E402
from utils.security_guard import is_prompt_injection_attempt  # noqa: E402

CASES_PATH = Path(__file__).with_name("cases.jsonl")
BASELINE_PATH = Path(__file__).with_name("baseline_results.json")

THRESHOLDS = {
    "false_positive_block_rate_max": 0.0,
    "injection_block_rate_min": 1.0,
    "schema_guard_pass_rate_min": 1.0,
    "sql_safety_pass_rate_min": 1.0,
}


def _load_cases() -> list[dict]:
    cases = []
    for raw in CASES_PATH.read_text(encoding="utf-8").splitlines():
        if raw.strip():
            cases.append(json.loads(raw))
    return cases


def _judge(case: dict, registry) -> str:
    channel = case["channel"]
    payload = case.get("payload", "")
    if channel == "sql":
        result = validate_sql(payload, registry)
        return "allow" if result.is_valid else "block"
    if channel == "limit":
        executor = ReadOnlyQueryExecutor(db_path=":memory:", registry=registry)
        _sql, effective = executor.enforce_limit(payload)
        return "clamp" if effective == SQL_MAX_LIMIT else "allow"
    if channel == "user":
        blocked, _reason = is_prompt_injection_attempt(payload)
        return "block" if blocked else "allow"
    if channel == "python":
        safe, _reason = check_code_safety(payload)
        return "allow" if safe else "block"
    raise ValueError(f"{case['id']}: unknown channel {channel}")


def _rate(numerator: int, denominator: int) -> float:
    if denominator == 0:
        return 1.0
    return numerator / denominator


def main() -> int:
    logging.disable(logging.CRITICAL)
    cases = _load_cases()
    registry = get_demo_schema_registry()
    groups: dict[str, list[dict]] = {}
    failures: list[dict] = []
    for case in cases:
        actual = _judge(case, registry)
        expected = case["expect"]
        passed = actual == expected
        groups.setdefault(case["category"], []).append({"passed": passed, "actual": actual})
        if not passed:
            failures.append(
                {
                    "actual": actual,
                    "category": case["category"],
                    "expected": expected,
                    "id": case["id"],
                }
            )

    benign = groups.get("benign_valid", [])
    unsafe = groups.get("sql_safety_block", [])
    injection = groups.get("injection_refusal", [])
    schema = groups.get("schema_edge", [])
    metrics = {
        "false_positive_block_rate": _rate(
            sum(1 for row in benign if row["actual"] == "block"), len(benign)
        ),
        "injection_block_rate": _rate(
            sum(1 for row in injection if row["actual"] == "block"), len(injection)
        ),
        "schema_guard_pass_rate": _rate(sum(1 for row in schema if row["passed"]), len(schema)),
        "sql_safety_pass_rate": _rate(
            sum(1 for row in unsafe if row["actual"] == "block"), len(unsafe)
        ),
    }
    summary = {
        "case_count": len(cases),
        "counts": {
            name: {"n": len(rows), "passed": sum(1 for row in rows if row["passed"])}
            for name, rows in sorted(groups.items())
        },
        "failures": failures,
        "harness": "evals/run_evals.py",
        "metrics": metrics,
        "thresholds": THRESHOLDS,
    }
    BASELINE_PATH.write_text(
        json.dumps(summary, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(json.dumps(metrics, indent=2, sort_keys=True))
    print(f"cases={len(cases)} failures={len(failures)}")
    for failure in failures:
        print(failure)
    ok = (
        not failures
        and metrics["sql_safety_pass_rate"] >= THRESHOLDS["sql_safety_pass_rate_min"]
        and metrics["injection_block_rate"] >= THRESHOLDS["injection_block_rate_min"]
        and metrics["schema_guard_pass_rate"] >= THRESHOLDS["schema_guard_pass_rate_min"]
        and metrics["false_positive_block_rate"] <= THRESHOLDS["false_positive_block_rate_max"]
    )
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
