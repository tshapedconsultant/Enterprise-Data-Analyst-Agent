"""
End-to-end verification for LangSmith observability.

Runs a few representative queries directly through the multi-agent workflow so
that real traces are produced in the configured LangSmith project. Use this to
confirm the integration works and to generate the runs that the README
screenshots are captured from.

Usage:
    # Ensure your .env has OPENAI_API_KEY and the LANGCHAIN_* variables set,
    # then from the project root:
    python examples/verify_observability.py

Each query exercises a different path through the graph (analysis-only vs.
analysis + recovery strategy), giving a varied set of traces to inspect.
"""

import os
import sys

# Allow running as `python examples/verify_observability.py` from project root.
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from config import LANGCHAIN_PROJECT, validate_api_keys  # noqa: E402
from utils.observability import tracing_enabled  # noqa: E402
from workflow import EnterpriseDataTeam  # noqa: E402

REPRESENTATIVE_QUERIES = [
    "Analyze the profit margins for the last quarter.",
    "What are the revenue trends for Q1 and Q2?",
    "Our sales dropped 15% last month. Analyze and suggest recovery strategies.",
    "Analyze quarterly revenue trends for the past 4 quarters and provide strategic recommendations.",
]


def main() -> int:
    is_valid, missing = validate_api_keys()
    if not is_valid:
        print(f"Missing required API keys: {', '.join(missing)}")
        print("Set them in your .env file before running this script.")
        return 1

    if tracing_enabled():
        print(f"LangSmith tracing ENABLED -> project '{LANGCHAIN_PROJECT}'")
        print("Traces will appear at https://smith.langchain.com\n")
    else:
        print("LangSmith tracing is DISABLED (LANGCHAIN_TRACING_V2 is not 'true').")
        print("The queries will still run, but no traces will be captured.\n")

    team = EnterpriseDataTeam()

    for i, query in enumerate(REPRESENTATIVE_QUERIES, start=1):
        print("=" * 80)
        print(f"[{i}/{len(REPRESENTATIVE_QUERIES)}] {query}")
        print("=" * 80)
        for event in team.run_stream(query):
            etype = event.get("type")
            if etype == "decision":
                print(f"  [Supervisor] -> {event.get('decision')}: {event.get('reasoning')}")
            elif etype == "action":
                output = (event.get("output") or "")[:160]
                print(f"  [{event.get('agent')}] {output}")
            elif etype == "finish":
                print("  Done.\n")
            elif etype == "error":
                print(f"  ERROR: {event.get('error')}\n")

    if tracing_enabled():
        print("All runs complete. Open LangSmith to review and capture screenshots.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
