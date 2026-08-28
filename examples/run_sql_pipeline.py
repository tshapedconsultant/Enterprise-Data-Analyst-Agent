"""
Run the enterprise SQL analytics pipeline from the command line.

Plans -> generates -> validates -> executes -> synthesizes an answer for a
natural-language question against the bundled read-only demo warehouse
(regions -> customers -> orders -> order_items -> products), printing the
per-stage audit trail and the final insight.

Usage (from project root, with OPENAI_API_KEY set in your environment/.env):
    python examples/run_sql_pipeline.py "Which region generated the highest completed revenue?"
"""

import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from config import validate_api_keys  # noqa: E402
from sql_agent import get_pipeline  # noqa: E402

DEFAULT_QUESTION = "Which region generated the highest completed revenue?"


def main() -> int:
    question = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_QUESTION

    is_valid, missing = validate_api_keys()
    if not is_valid:
        print(f"Missing required API keys: {', '.join(missing)}")
        print("Set them in your .env before running this script.")
        return 1

    pipeline = get_pipeline()
    print(f"Question: {question}\n" + "=" * 80)

    state = pipeline.run(question)

    print("Pipeline trail:")
    for step in state.get("history", []):
        print(f"  - {step}")

    sql = state.get("sql")
    if sql:
        print("\nSQL executed:\n" + sql)

    result = state.get("result")
    if result:
        print(f"\nRows returned: {result.get('row_count')} "
              f"(in {result.get('elapsed_ms')} ms)")

    print("\n" + "=" * 80)
    print(f"[{state.get('status', 'unknown').upper()}] insight:\n{state.get('insight')}")
    return 0 if state.get("status") == "success" else 1


if __name__ == "__main__":
    sys.exit(main())
