"""Process-local kill switch: block, isolate, recover, and audit."""

from __future__ import annotations

import os
import tempfile
import threading

import pytest
from fastapi.testclient import TestClient

from sql_agent.database import build_demo_database

from core.confidence_gates import passes_execution_gate
from core.decision_engine import route_after_supervisor
from core.kill_switch import get_kill_switch, reset_kill_switch
from core.state import create_initial_state
from sql_agent.executor import QueryExecutionError, ReadOnlyQueryExecutor
from tools.analysis_tools import execute_python_analysis


@pytest.fixture
def db_path():
    path = os.path.join(tempfile.gettempdir(), "kill_switch_warehouse.db")
    build_demo_database(path, force=True)
    yield path
    if os.path.exists(path):
        os.remove(path)


@pytest.fixture(autouse=True)
def _clear_switch():
    reset_kill_switch()
    yield
    reset_kill_switch()


def _trusted() -> dict:
    state = create_initial_state("Analyze revenue by region")
    state["next_agent"] = "Data_Analyst"
    state["confidence_score"] = 0.9
    return state


def test_engaged_switch_blocks_dispatch_tool_and_sql(db_path):
    switch = get_kill_switch()
    switch.engage(actor="ops", reason="halt both pipelines")
    state = _trusted()

    assert passes_execution_gate(state) is False
    assert route_after_supervisor(state) == "FINISH"
    assert state["confidence_score"] == 0.9

    tool_result = execute_python_analysis.invoke(
        {"code": "df.describe()", "user_query": "revenue"}
    )
    assert tool_result.startswith("ERROR: Kill switch engaged")

    executor = ReadOnlyQueryExecutor(db_path)
    with pytest.raises(QueryExecutionError, match="Kill switch engaged"):
        executor.execute("SELECT region_name FROM regions")

    blocked = switch.status()["blocked"]
    assert blocked["worker_dispatch"] >= 1
    assert blocked["python_tool"] == 1
    assert blocked["sql_execute"] == 1
    blob = str(switch.status()["audit"])
    assert "SELECT region_name" not in blob


def test_release_restores_dispatch_and_sql(db_path):
    switch = get_kill_switch()
    switch.engage(actor="ops", reason="halt")
    switch.release(actor="ops", reason="incident closed")
    state = _trusted()
    assert passes_execution_gate(state) is True
    assert route_after_supervisor(state) == "Data_Analyst"
    result = ReadOnlyQueryExecutor(db_path).execute(
        "SELECT region_name FROM regions ORDER BY region_id"
    )
    assert result.row_count == 4
    actions = [event["action"] for event in switch.status()["audit"]]
    assert actions[:2] == ["engage", "release"]


def test_concurrent_callers_see_one_engaged_switch(db_path):
    switch = get_kill_switch()
    switch.engage(actor="ops", reason="halt")
    errors: list[str] = []
    barrier = threading.Barrier(2)

    def _sql() -> None:
        barrier.wait()
        try:
            ReadOnlyQueryExecutor(db_path).execute("SELECT 1")
        except QueryExecutionError as exc:
            errors.append(str(exc))

    threads = [threading.Thread(target=_sql), threading.Thread(target=_sql)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == [
        "Kill switch engaged. SQL execution refused.",
        "Kill switch engaged. SQL execution refused.",
    ]
    assert switch.status()["blocked"]["sql_execute"] == 2


def test_control_api_requires_token_and_does_not_echo_it(monkeypatch):
    from api.routes import app

    client = TestClient(app)
    body = {"actor": "ops", "reason": "halt"}
    assert client.post("/ops/kill-switch/engage", json=body).status_code == 503

    monkeypatch.setenv("KILL_SWITCH_TOKEN", "local-prototype-token")
    denied = client.post(
        "/ops/kill-switch/engage",
        json=body,
        headers={"Authorization": "Bearer wrong"},
    )
    assert denied.status_code == 401

    headers = {"Authorization": "Bearer local-prototype-token"}
    engaged = client.post("/ops/kill-switch/engage", json=body, headers=headers)
    assert engaged.status_code == 200
    assert engaged.json()["engaged"] is True
    assert "local-prototype-token" not in engaged.text

    halted = client.post("/run", json={"query": "Analyze Q1 revenue"})
    assert halted.status_code == 503

    status = client.get("/ops/kill-switch", headers=headers)
    assert status.json()["audit"][0]["action"] == "engage"
    released = client.post(
        "/ops/kill-switch/release",
        json={"actor": "ops", "reason": "clear"},
        headers=headers,
    )
    assert released.json()["engaged"] is False


def test_blank_reason_is_refused():
    with pytest.raises(ValueError):
        get_kill_switch().engage(actor="ops", reason="   ")
