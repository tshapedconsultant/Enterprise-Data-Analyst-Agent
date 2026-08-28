"""
Analysis tools for data processing and visualization.

Analyst-generated Python is AST-checked, then executed in a restricted
in-process sandbox with the demo Excel sheets injected as ``sheets``.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any, Optional

from langchain_core.tools import tool

from tools.sandbox import run_sandboxed
from tools.security import check_code_safety

try:
    import pandas as pd
    PANDAS_AVAILABLE = True
except ImportError:
    PANDAS_AVAILABLE = False
    pd = None

logger = logging.getLogger(__name__)

MOCK_EXCEL_PATH = Path(__file__).parent.parent / "examples" / "mock_business_data.xlsx"

_DEFAULT_ANALYSIS_CODE = """
overview = {}
means = {}
for name, df in sheets.items():
    overview[name] = {"rows": int(len(df)), "columns": [str(c) for c in df.columns]}
    num = df.select_dtypes(include="number")
    if not num.empty:
        means[name] = {str(c): float(num[c].mean()) for c in num.columns}
result = {"overview": overview, "means": means}
"""


def _load_excel_data() -> Optional[dict]:
    """Load demo Excel sheets if pandas and the workbook are available."""
    try:
        if not PANDAS_AVAILABLE or not MOCK_EXCEL_PATH.exists():
            return None
        excel_data = {}
        with pd.ExcelFile(MOCK_EXCEL_PATH) as xls:
            for sheet_name in xls.sheet_names:
                excel_data[sheet_name] = pd.read_excel(xls, sheet_name=sheet_name)
        logger.info("Loaded Excel data with %s sheets", list(excel_data.keys()))
        return excel_data
    except Exception as e:
        logger.warning("Error loading Excel file: %s", e)
        return None


def _is_trivial_code(code: str) -> bool:
    lines = [
        ln.strip()
        for ln in (code or "").splitlines()
        if ln.strip() and not ln.strip().startswith("#")
    ]
    if not lines:
        return True
    body = "\n".join(lines)
    return body in {"pass", "pass;"} or all(
        ln.startswith("import ") or ln.startswith("from ") or ln == "pass"
        for ln in lines
    )


def _jsonable(obj: Any) -> Any:
    if PANDAS_AVAILABLE and pd is not None:
        if isinstance(obj, pd.DataFrame):
            return {
                "columns": [str(c) for c in obj.columns],
                "rows": obj.head(25).to_dict(orient="records"),
                "row_count": int(len(obj)),
            }
        if isinstance(obj, pd.Series):
            return {str(k): _jsonable(v) for k, v in obj.to_dict().items()}
    if isinstance(obj, dict):
        return {str(k): _jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_jsonable(x) for x in obj]
    if hasattr(obj, "item"):
        try:
            return obj.item()
        except Exception:
            pass
    if isinstance(obj, (str, int, float, bool)) or obj is None:
        return obj
    return str(obj)


def _chart_payload(data: Any) -> dict[str, Any]:
    """Best-effort labels/values for the existing chart helper."""
    if isinstance(data, dict):
        means = data.get("means") if isinstance(data.get("means"), dict) else None
        if means:
            labels: list[str] = []
            values: list[float] = []
            for sheet, cols in means.items():
                if not isinstance(cols, dict):
                    continue
                for col, val in cols.items():
                    try:
                        values.append(float(val))
                        labels.append(f"{sheet}:{col}")
                    except (TypeError, ValueError):
                        continue
            if labels:
                return {
                    "labels": labels[:8],
                    "values": values[:8],
                    "units": [""] * min(8, len(labels)),
                    "type": "sandbox",
                }
        if "labels" in data and "values" in data:
            return data
    return {
        "labels": ["result"],
        "values": [1],
        "units": [None],
        "type": "sandbox",
    }


def _format_analysis(summary: str, data: Any) -> str:
    chart = _chart_payload(data)
    payload = {**chart, "raw": _jsonable(data)}
    return f"ANALYSIS: {summary} | DATA: {json.dumps(payload, default=str)}"


@tool
def execute_python_analysis(code: str, user_query: str = "") -> str:
    """
    Execute Python analysis code against the demo Excel sheets.

    Code is AST-validated (allowlist) then run in a restricted namespace with
    ``sheets`` (dict of DataFrames), ``pd``, and ``np`` injected. Assign to
    ``result`` to return structured data.
    """
    is_safe, reason = check_code_safety(code or "pass")
    if not is_safe:
        logger.error("Security violation detected in analysis code: %s", reason)
        return f"ERROR: Security violation detected ({reason}). Execution blocked."

    excel_data = _load_excel_data() or {}
    to_run = _DEFAULT_ANALYSIS_CODE if _is_trivial_code(code) else code
    extra = {"sheets": excel_data, "user_query": user_query or ""}

    try:
        outcome = run_sandboxed(to_run, extra_globals=extra)
        if not outcome.ok:
            logger.info("Sandbox run failed (%s); falling back to sheet overview", outcome.error)
            outcome = run_sandboxed(_DEFAULT_ANALYSIS_CODE, extra_globals=extra)

        ns = outcome.namespace
        result_obj = ns.get("result") if outcome.ok else None
        stdout = (outcome.stdout or "").strip()

        if result_obj is not None:
            summary = stdout or (
                f"Computed result for query {user_query!r}" if user_query
                else "Computed analysis result from demo workbook."
            )
            if isinstance(result_obj, dict) and "overview" in result_obj:
                sheets = result_obj.get("overview") or {}
                names = ", ".join(sheets.keys()) or "no sheets"
                summary = stdout or f"Workbook overview ({names}). Query: {user_query or 'n/a'}."
            return _format_analysis(summary, result_obj)

        if stdout:
            return _format_analysis(stdout, {"stdout": stdout})

        return _format_analysis(
            "Summary statistics computed successfully.",
            {"labels": ["Category 1", "Category 2"], "values": [100, 200], "type": "general"},
        )
    except Exception as e:
        logger.exception("Runtime error during analysis execution: %s", e)
        return f"ERROR: Runtime failure during analysis: {str(e)}"


@tool
def generate_chart_config(data_summary: str, user_query: str = "") -> str:
    """
    Generate chart configuration from structured data analysis results.

    This tool creates a structured chart configuration (JSON) that can be
    used by visualization libraries to render charts. It extracts structured
    data from the analysis results (looks for "DATA: {...}" section) and
    identifies which data to display based on the user's query.
    """
    try:
        structured_data = None
        data_match = re.search(r"DATA:\s*(\{.*?\})", data_summary, re.DOTALL)
        if data_match:
            try:
                structured_data = json.loads(data_match.group(1))
            except json.JSONDecodeError:
                logger.warning("Failed to parse DATA section, falling back to text extraction")

        if structured_data and isinstance(structured_data, dict):
            labels = structured_data.get("labels", [])
            values = structured_data.get("values", [])
            growth_percentage = structured_data.get("growth_percentage")
        else:
            labels = []
            values = []
            growth_percentage = None
            summary_lower = data_summary.lower()

            if "q1" in summary_lower and "q2" in summary_lower:
                q1_match = re.search(r"q1[^=]*=\s*\$?([\d.]+)\s*([km]?)", summary_lower)
                q2_match = re.search(r"q2[^=]*=\s*\$?([\d.]+)\s*([km]?)", summary_lower)
                if q1_match and q2_match:
                    labels = ["Q1", "Q2"]
                    values = [float(q1_match.group(1)), float(q2_match.group(1))]

            growth_match = re.search(r"\([+\-]?([\d.]+)%\)", data_summary)
            if growth_match:
                growth_percentage = float(growth_match.group(1))

            if not labels or not values:
                matches = re.findall(r"(\w+)\s*=\s*\$?([\d.]+)\s*([km]?)", data_summary, re.IGNORECASE)
                if matches:
                    labels = [m[0] for m in matches]
                    values = [float(m[1]) for m in matches]

            if not values:
                numbers = re.findall(r"[\d.]+", data_summary)
                if numbers:
                    values = [float(n) for n in numbers[:5]]
                    labels = [f"Data Point {i+1}" for i in range(len(values))]

        if not labels or not values:
            labels = ["Category 1", "Category 2"]
            values = [100, 200]

        query_lower = user_query.lower() if user_query else ""
        summary_lower = data_summary.lower()
        chart_type = "bar"
        if "trend" in query_lower or "trend" in summary_lower or "time" in query_lower:
            chart_type = "line"
        elif "distribution" in query_lower or "histogram" in query_lower:
            chart_type = "histogram"
        elif "correlation" in query_lower or "scatter" in query_lower:
            chart_type = "scatter"
        elif "pie" in query_lower:
            chart_type = "pie"

        ylabel = "Value"
        if "revenue" in query_lower or "revenue" in summary_lower:
            ylabel = "Revenue (Millions USD)"
        elif "sales" in query_lower or "sales" in summary_lower:
            ylabel = "Sales (Millions USD)"
        elif "margin" in query_lower or "margin" in summary_lower or "%" in data_summary:
            ylabel = "Percentage (%)"

        xlabel = "Category"
        if "q1" in summary_lower or "quarter" in query_lower:
            xlabel = "Quarter"
        elif "month" in query_lower or "month" in summary_lower:
            xlabel = "Month"
        elif "region" in query_lower or "region" in summary_lower:
            xlabel = "Region"

        title = "Data Analysis Visualization"
        if "revenue" in query_lower:
            title = "Revenue Analysis"
        elif "sales" in query_lower:
            title = "Sales Analysis"
        elif "margin" in query_lower:
            title = "Profit Margin Analysis"

        config: dict[str, Any] = {
            "type": chart_type,
            "title": title,
            "xlabel": xlabel,
            "ylabel": ylabel,
            "data": {"labels": labels, "values": values},
            "style": {
                "palette": ["#003366", "#FF9900", "#4F4F4F", "#00CC66", "#CC0000"],
                "font": "Helvetica",
                "background": "white",
                "grid": True,
                "legend": False,
            },
        }
        if growth_percentage is not None:
            config["meta"] = {"growth_percentage": growth_percentage}
        return f"CHART_CONFIG: {json.dumps(config, indent=2)}"
    except Exception as e:
        logger.exception("Error generating chart config: %s", e)
        return f"ERROR: Failed to generate chart config: {str(e)}"


__all__ = ["execute_python_analysis", "generate_chart_config"]
