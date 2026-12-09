"""Line-coverage gates for the deterministic controls.

The 85% figure is the control surface: SQL safety and execution, both
decision engines, the AST allowlist, the security guard, and workflow
routing. LLM worker bodies and chart helpers are printed and are not part
of that percentage.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

GENERAL_MIN = 85.0
CRITICAL = {
    "sql_agent/safety.py": 90.0,
    "sql_agent/executor.py": 90.0,
    "sql_agent/decision_engine.py": 90.0,
    "core/decision_engine.py": 90.0,
    "core/confidence_gates.py": 90.0,
    "tools/security.py": 90.0,
}


def _norm(name: str) -> str:
    return name.replace("\\", "/")


def _in_general(name: str) -> bool:
    if name.endswith("sql_agent/agents.py"):
        return False
    rooted = f"/{name}"
    return any(
        token in rooted
        for token in (
            "/sql_agent/",
            "/core/",
            "/tools/security.py",
            "/utils/security_guard.py",
            "/utils/query_validator.py",
            "/workflow/team.py",
        )
    )


def main() -> int:
    report = json.loads(Path("coverage.json").read_text(encoding="utf-8"))
    files = {_norm(name): info for name, info in report["files"].items()}
    failed = False
    statements = 0
    missing = 0
    print("measured control files:")
    for name in sorted(files):
        if not _in_general(name):
            continue
        summary = files[name]["summary"]
        statements += int(summary["num_statements"])
        missing += int(summary["missing_lines"])
        print(f"  {name}: {float(summary['percent_covered']):.2f}%")
    if statements == 0:
        print("no control files in the coverage report")
        return 1
    general = 100.0 * (statements - missing) / statements
    print(f"control-surface line coverage: {general:.2f}% (minimum {GENERAL_MIN:.0f}%)")
    if general + 1e-9 < GENERAL_MIN:
        failed = True
    for suffix, minimum in CRITICAL.items():
        matches = [info for name, info in files.items() if name.endswith(suffix)]
        if len(matches) != 1:
            print(f"missing coverage entry for {suffix}")
            failed = True
            continue
        percent = float(matches[0]["summary"]["percent_covered"])
        status = "ok" if percent + 1e-9 >= minimum else "below minimum"
        print(f"{suffix}: {percent:.2f}% (minimum {minimum:.0f}%) {status}")
        if status != "ok":
            failed = True
    print("printed, not in the 85% gate:")
    for name in sorted(files):
        if _in_general(name):
            continue
        percent = float(files[name]["summary"]["percent_covered"])
        print(f"  {name}: {percent:.2f}%")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
