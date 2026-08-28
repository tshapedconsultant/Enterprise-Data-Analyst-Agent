"""Tests for the restricted pandas sandbox."""

from tools.analysis_tools import execute_python_analysis
from tools.security import is_code_safe


def _run(code: str, query: str = "") -> str:
    return execute_python_analysis.invoke({"code": code, "user_query": query})


def test_arithmetic_is_actually_executed():
    result = _run("result = 40 + 2")
    assert "ANALYSIS:" in result
    assert "42" in result


def test_unsafe_import_still_blocked():
    result = _run("import os")
    assert "ERROR: Security violation" in result


def test_read_csv_blocked_by_ast():
    assert is_code_safe("df = pd.read_csv('secret.csv')") is False
    result = _run("df = pd.read_csv('secret.csv')")
    assert "ERROR: Security violation" in result


def test_trivial_code_summarizes_workbook():
    result = _run("pass", "overview")
    assert "ANALYSIS:" in result
    assert "DATA:" in result
