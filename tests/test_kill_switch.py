"""Kill switch: block, cancel in-flight work, share state, recover, and audit."""

from __future__ import annotations

import json
import os
import tempfile
import threading
import time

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


def _real_redis():
    """Return a client for database 15, or skip when Redis is not configured."""
    url = os.getenv("REDIS_URL", "").strip()
    if not url:
        pytest.skip("REDIS_URL is not set")
    redis = pytest.importorskip("redis")
    if url.rstrip("/").endswith("/0"):
        url = url.rstrip("/")[:-1] + "15"
    elif url.endswith("/"):
        url = url + "15"
    client = redis.Redis.from_url(
        url,
        decode_responses=True,
        socket_connect_timeout=1,
        socket_timeout=1,
    )
    try:
        client.ping()
    except Exception as exc:
        pytest.skip(f"Redis is not reachable: {exc}")
    return client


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
    monkeypatch.setenv("KILL_SWITCH_RELEASE_TOKEN", "local-recovery-token")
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
    assert engaged.json()["principal"] == "emergency"
    assert "ops" not in json.dumps(engaged.json()["audit"])
    assert "local-prototype-token" not in engaged.text
    assert "local-recovery-token" not in engaged.text

    halted = client.post("/run", json={"query": "Analyze Q1 revenue"})
    assert halted.status_code == 503
    assert client.get("/health").status_code == 200

    status = client.get("/ops/kill-switch", headers=headers)
    assert status.json()["audit"][0]["action"] == "engage"
    still_held = client.post(
        "/ops/kill-switch/release",
        json={"actor": "ops", "reason": "clear"},
        headers=headers,
    )
    assert still_held.status_code == 401
    assert client.get("/ops/kill-switch", headers=headers).json()["engaged"] is True

    released = client.post(
        "/ops/kill-switch/release",
        json={"reason": "clear"},
        headers={
            **headers,
            "X-Release-Authorization": "Bearer local-recovery-token",
        },
    )
    assert released.status_code == 200
    assert released.json()["engaged"] is False
    assert released.json()["principal"] == ""
    assert "local-recovery-token" not in released.text


def test_blank_reason_is_refused():
    with pytest.raises(ValueError):
        get_kill_switch().engage(actor="ops", reason="   ")


def test_release_without_recovery_key_stays_engaged(monkeypatch):
    from api.routes import app

    monkeypatch.setenv("KILL_SWITCH_TOKEN", "local-prototype-token")
    monkeypatch.delenv("KILL_SWITCH_RELEASE_TOKEN", raising=False)
    client = TestClient(app)
    headers = {"Authorization": "Bearer local-prototype-token"}
    engaged = client.post(
        "/ops/kill-switch/engage",
        json={"reason": "halt"},
        headers=headers,
    )
    assert engaged.status_code == 200
    blocked = client.post(
        "/ops/kill-switch/release",
        json={"reason": "clear"},
        headers={
            **headers,
            "X-Release-Authorization": "Bearer local-prototype-token",
        },
    )
    assert blocked.status_code == 503
    assert client.get("/ops/kill-switch", headers=headers).json()["engaged"] is True


def test_client_actor_is_not_the_principal():
    switch = get_kill_switch()
    switch.engage(actor="imposter", reason="halt")
    assert switch.status()["principal"] == "emergency"
    assert "imposter" not in str(switch.status())


def test_new_controller_sees_persisted_engagement():
    from core.kill_switch import KillSwitch, MemoryStore

    store = MemoryStore()
    first = KillSwitch(store)
    first.engage(principal="emergency", reason="halt")
    restarted = KillSwitch(store)
    assert restarted.is_engaged() is True
    assert restarted.status()["audit"][0]["action"] == "engage"
    restarted.release(principal="recovery", reason="clear")
    again = KillSwitch(store)
    assert again.is_engaged() is False
    assert [event["action"] for event in again.status()["audit"]] == [
        "engage",
        "release",
    ]


def test_two_controllers_share_one_store():
    from core.kill_switch import KillSwitch, MemoryStore

    store = MemoryStore()
    first = KillSwitch(store)
    second = KillSwitch(store)
    first.engage(principal="emergency", reason="halt")
    assert second.refuse_if_engaged("worker_dispatch") is True
    assert first.status()["blocked"]["worker_dispatch"] == 1
    assert second.is_engaged() is True


def test_redis_store_is_shared_across_controllers():
    from core.kill_switch import KillSwitch, RedisSwitchStore

    class _Pipe:
        def __init__(self, client):
            self.client = client
            self.ops = []

        def set(self, key, value):
            self.ops.append(("set", key, value))

        def rpush(self, key, value):
            self.ops.append(("rpush", key, value))

        def execute(self):
            for op in self.ops:
                if op[0] == "set":
                    self.client.set(op[1], op[2])
                else:
                    self.client.rpush(op[1], op[2])

    class _Redis:
        def __init__(self):
            self.kv = {}
            self.lists = {}
            self._lock = threading.RLock()

        def get(self, key):
            with self._lock:
                return self.kv.get(key)

        def set(self, key, value, nx=False, px=None):
            with self._lock:
                if nx and key in self.kv:
                    return False
                self.kv[key] = value
                return True

        def delete(self, key):
            with self._lock:
                self.kv.pop(key, None)

        def eval(self, script, numkeys, key, token):
            with self._lock:
                if self.kv.get(key) == token:
                    self.kv.pop(key, None)
                    return 1
                return 0

        def rpush(self, key, value):
            with self._lock:
                self.lists.setdefault(key, []).append(value)

        def lrange(self, key, start, end):
            with self._lock:
                rows = self.lists.get(key, [])
                if end == -1:
                    end = len(rows) - 1
                return rows[start : end + 1]

        def pipeline(self):
            return _Pipe(self)

    client = _Redis()
    store = RedisSwitchStore(client)
    first = KillSwitch(store)
    second = KillSwitch(store)
    first.engage(principal="emergency", reason="halt")
    assert second.is_engaged() is True
    second.release(principal="recovery", reason="clear")
    assert first.is_engaged() is False
    assert [event["action"] for event in first.status()["audit"]] == [
        "engage",
        "release",
    ]
    assert [event["seq"] for event in first.status()["audit"]] == [1, 2]
    assert first.status()["audit_high_water"] == 2
    from core.kill_switch import _LOCK_KEY

    assert _LOCK_KEY not in client.kv


def _locking_redis():
    """In-memory Redis double whose lock release is compare-and-delete."""

    class _Pipe:
        def __init__(self, client):
            self.client = client
            self.ops = []

        def set(self, key, value):
            self.ops.append(("set", key, value))

        def rpush(self, key, value):
            self.ops.append(("rpush", key, value))

        def execute(self):
            for op in self.ops:
                if op[0] == "set":
                    self.client.set(op[1], op[2])
                else:
                    self.client.rpush(op[1], op[2])

    class _Redis:
        def __init__(self):
            self.kv = {}
            self.lists = {}
            self._lock = threading.RLock()

        def get(self, key):
            with self._lock:
                return self.kv.get(key)

        def set(self, key, value, nx=False, px=None):
            with self._lock:
                if nx and key in self.kv:
                    return False
                self.kv[key] = value
                return True

        def eval(self, script, numkeys, key, token):
            with self._lock:
                if self.kv.get(key) == token:
                    self.kv.pop(key, None)
                    return 1
                return 0

        def rpush(self, key, value):
            with self._lock:
                self.lists.setdefault(key, []).append(value)

        def lrange(self, key, start, end):
            with self._lock:
                rows = self.lists.get(key, [])
                if end == -1:
                    end = len(rows) - 1
                return list(rows[start : end + 1])

        def pipeline(self):
            return _Pipe(self)

    return _Redis()


def test_redis_release_does_not_delete_another_owners_lock():
    from core.kill_switch import RedisSwitchStore, _LOCK_KEY

    client = _locking_redis()
    store = RedisSwitchStore(client)
    client.kv[_LOCK_KEY] = "owner-b"
    store._release_lock("owner-a")
    assert client.kv[_LOCK_KEY] == "owner-b"
    store._release_lock("owner-b")
    assert _LOCK_KEY not in client.kv


def test_concurrent_audit_sequences_are_unique_and_ordered():
    from core.kill_switch import KillSwitch, MemoryStore

    switch = KillSwitch(MemoryStore(notify=False))
    threads = [
        threading.Thread(target=switch.record_cooperative_abort, args=("python_tool", 0))
        for _ in range(32)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(2)
    audit = switch.status()["audit"]
    seqs = [event["seq"] for event in audit]
    assert seqs == list(range(1, 33))
    assert len(set(seqs)) == 32
    assert switch.status()["audit_high_water"] == 32


def test_concurrent_redis_audit_sequences_are_unique_and_ordered():
    from core.kill_switch import KillSwitch, RedisSwitchStore

    switch = KillSwitch(RedisSwitchStore(_locking_redis()))
    threads = [
        threading.Thread(target=switch.record_cooperative_abort, args=("sql_execute", 1))
        for _ in range(24)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(2)
    seqs = [event["seq"] for event in switch.status()["audit"]]
    assert seqs == list(range(1, 25))
    assert switch.status()["audit_high_water"] == 24


def test_unreadable_store_fails_closed(db_path):
    from core.kill_switch import UnavailableStore

    reset_kill_switch(UnavailableStore())
    switch = get_kill_switch()
    assert switch.is_engaged() is True
    assert switch.status()["store_ok"] is False
    assert passes_execution_gate(_trusted()) is False
    with pytest.raises(QueryExecutionError, match="Kill switch engaged"):
        ReadOnlyQueryExecutor(db_path).execute("SELECT 1")
    with pytest.raises(RuntimeError):
        switch.engage(principal="emergency", reason="halt")


def test_audit_file_appends_and_release_does_not_truncate(tmp_path, monkeypatch):
    path = tmp_path / "kill-switch.log"
    monkeypatch.setenv("KILL_SWITCH_AUDIT_PATH", str(path))
    switch = get_kill_switch()
    switch.engage(principal="emergency", reason="halt")
    switch.release(principal="recovery", reason="clear")
    actions = [json.loads(line)["action"] for line in path.read_text(encoding="utf-8").splitlines()]
    assert actions == ["engage", "release"]


def test_engage_cancels_registered_python_operation():
    switch = get_kill_switch()
    saw = threading.Event()
    done: list[str] = []

    def work() -> None:
        with switch.operation() as op:
            saw.set()
            while not op.cancelled:
                time.sleep(0.01)
            done.append("cancelled")

    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    assert saw.wait(1)
    switch.engage(principal="emergency", reason="stop python")
    thread.join(1)
    assert done == ["cancelled"]
    assert not thread.is_alive()


def test_python_tool_checkpoint_cancels_an_active_call(monkeypatch):
    started = threading.Event()

    def slow(code, user_query=""):
        started.set()
        while not get_kill_switch().is_engaged():
            time.sleep(0.01)
        return "ANALYSIS: should not be returned"

    monkeypatch.setattr("tools.analysis_tools._execute_python_analysis_impl", slow)
    holder: list[str] = []

    def run() -> None:
        holder.append(
            execute_python_analysis.invoke(
                {"code": "df.describe()", "user_query": "revenue"}
            )
        )

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    assert started.wait(1)
    get_kill_switch().engage(principal="emergency", reason="stop tool")
    thread.join(2)
    assert holder
    assert holder[0].startswith("ERROR: Kill switch epoch advanced. Python result discarded.")


def _slow_sql() -> str:
    return (
        "WITH RECURSIVE c(x) AS ("
        "SELECT 1 UNION ALL SELECT x + 1 FROM c LIMIT 8000000"
        ") SELECT SUM(x) FROM c"
    )


def _run_slow_sql(db_path, errors: list[str]) -> threading.Thread:
    def run() -> None:
        try:
            ReadOnlyQueryExecutor(db_path, timeout_seconds=20).execute(_slow_sql())
        except QueryExecutionError as exc:
            errors.append(str(exc))

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    deadline = time.time() + 5
    while time.time() < deadline and get_kill_switch().active_sql_count() == 0:
        time.sleep(0.01)
    return thread


def test_engage_interrupts_active_sql(db_path):
    errors: list[str] = []
    thread = _run_slow_sql(db_path, errors)
    assert get_kill_switch().active_sql_count() >= 1
    get_kill_switch().engage(principal="emergency", reason="stop query")
    thread.join(8)
    assert not thread.is_alive()
    assert errors and "epoch advanced" in errors[0]
    assert "WITH RECURSIVE" not in str(get_kill_switch().status()["audit"])


def test_other_controller_engage_interrupts_active_sql(db_path):
    from core.kill_switch import KillSwitch, MemoryStore

    store = MemoryStore()
    reset_kill_switch(store)
    other = KillSwitch(store)
    errors: list[str] = []
    thread = _run_slow_sql(db_path, errors)
    assert get_kill_switch().active_sql_count() >= 1
    other.engage(principal="emergency", reason="stop from other process")
    thread.join(8)
    assert not thread.is_alive()
    assert errors and "epoch advanced" in errors[0]


def test_analyze_sql_halts_before_the_pipeline(monkeypatch):
    from api.routes import app

    monkeypatch.setenv("KILL_SWITCH_TOKEN", "local-prototype-token")
    get_kill_switch().engage(principal="emergency", reason="halt")
    client = TestClient(app)
    response = client.post(
        "/analyze-sql",
        json={"question": "How many regions are there?"},
    )
    assert response.status_code == 503
    assert client.get("/health").status_code == 200


def test_pipeline_run_stops_before_the_planner(db_path):
    from sql_agent.cache import InMemoryCache
    from sql_agent.pipeline import SQLAnalyticsPipeline

    class Planner:
        def __init__(self):
            self.calls = 0

        def plan(self, question, schema_text):
            self.calls += 1
            raise AssertionError("planner must not run")

    class Generator:
        def generate(self, **kwargs):
            raise AssertionError("generator must not run")

    class Synthesizer:
        def synthesize(self, *args, **kwargs):
            raise AssertionError("synthesizer must not run")

    planner = Planner()
    pipe = SQLAnalyticsPipeline(
        db_path=db_path,
        planner=planner,
        generator=Generator(),
        synthesizer=Synthesizer(),
        cache=InMemoryCache(),
    )
    get_kill_switch().engage(principal="emergency", reason="halt")
    state = pipe.run("List regions")
    assert state["status"] == "failed"
    assert state["history"] == ["kill_switch: sql_pipeline"]
    assert planner.calls == 0


def test_pipeline_stops_before_the_next_model_call(db_path):
    from sql_agent.cache import InMemoryCache
    from sql_agent.pipeline import SQLAnalyticsPipeline
    from sql_agent.state import QueryPlan

    class Planner:
        def __init__(self):
            self.calls = 0

        def plan(self, question, schema_text):
            self.calls += 1
            get_kill_switch().engage(principal="emergency", reason="mid-run")
            return QueryPlan(tables=["regions"], metrics=["count"], reasoning="x")

    class Generator:
        def __init__(self):
            self.calls = 0

        def generate(self, question, schema_text, plan, feedback=None, previous_sql=None):
            self.calls += 1
            raise AssertionError("generator must not run")

    class Synthesizer:
        def synthesize(self, *args, **kwargs):
            raise AssertionError("synthesizer must not run")

    planner = Planner()
    generator = Generator()
    pipe = SQLAnalyticsPipeline(
        db_path=db_path,
        planner=planner,
        generator=generator,
        synthesizer=Synthesizer(),
        cache=InMemoryCache(),
    )
    state = pipe.run("List regions")
    assert planner.calls == 1
    assert generator.calls == 0
    assert state["status"] == "failed"
    assert state["history"] == ["kill_switch: sql_planner"]


def test_epoch_survives_release_and_still_revokes_older_work():
    from core.kill_switch import KillSwitch, MemoryStore

    store = MemoryStore(notify=False)
    watcher = KillSwitch(store)
    other = KillSwitch(store)
    other.engage(principal="emergency", reason="halt")
    other.release(principal="recovery", reason="clear")
    assert other.is_engaged() is False
    assert watcher.status()["epoch"] == 1
    assert watcher.revoked_since(0) is True
    assert watcher.revoked_since(1) is False
    other.engage(principal="emergency", reason="again")
    assert watcher.status()["epoch"] == 2
    assert watcher.is_engaged() is True


def test_release_before_poll_still_stops_in_flight_sql(db_path):
    from core.kill_switch import KillSwitch, MemoryStore

    store = MemoryStore(notify=False)
    reset_kill_switch(store)
    other = KillSwitch(store)
    errors: list[str] = []
    thread = _run_slow_sql(db_path, errors)
    assert get_kill_switch().active_sql_count() >= 1
    other.engage(principal="emergency", reason="halt")
    other.release(principal="recovery", reason="clear")
    assert get_kill_switch().is_engaged() is False
    assert get_kill_switch().revoked_since(0) is True
    thread.join(8)
    assert not thread.is_alive()
    assert errors and "epoch advanced" in errors[0]
    actions = [event["action"] for event in get_kill_switch().status()["audit"]]
    assert "engage" in actions
    assert "release" in actions
    assert "cancel_requested" in actions
    assert "WITH RECURSIVE" not in str(get_kill_switch().status()["audit"])


def test_python_discard_is_cooperative_abort(monkeypatch):
    started = threading.Event()

    def slow(code, user_query=""):
        started.set()
        while get_kill_switch().status()["epoch"] == 0:
            time.sleep(0.01)
        return "ANALYSIS: should not be returned"

    monkeypatch.setattr("tools.analysis_tools._execute_python_analysis_impl", slow)
    holder: list[str] = []

    def run() -> None:
        holder.append(
            execute_python_analysis.invoke(
                {"code": "df.describe()", "user_query": "revenue"}
            )
        )

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    assert started.wait(1)
    get_kill_switch().engage(principal="emergency", reason="halt")
    get_kill_switch().release(principal="recovery", reason="clear")
    thread.join(2)
    assert holder
    assert holder[0].startswith(
        "ERROR: Kill switch epoch advanced. Python result discarded."
    )
    actions = [event["action"] for event in get_kill_switch().status()["audit"]]
    assert "cooperative_abort" in actions
    assert "execution_terminated" not in actions
    assert get_kill_switch().is_engaged() is False


def test_worker_does_not_start_a_model_call_when_engaged():
    from agents.worker import WorkerAgent
    from langchain_core.messages import AIMessage

    calls = {"n": 0}

    class Chain:
        def invoke(self, payload):
            calls["n"] += 1
            return AIMessage(content="ANALYSIS: ok")

    worker = WorkerAgent.__new__(WorkerAgent)
    worker.name = "Data_Analyst"
    worker.chain = Chain()
    worker.tools = []
    get_kill_switch().engage(principal="emergency", reason="halt")
    result = worker.invoke({"messages": []})
    assert calls["n"] == 0
    assert result[0].additional_kwargs["kill_switch"] is True


def test_worker_skips_the_follow_up_model_call_after_engage():
    from agents.worker import WorkerAgent
    from langchain_core.messages import AIMessage, HumanMessage

    calls = {"n": 0}

    class Chain:
        def invoke(self, payload):
            calls["n"] += 1
            get_kill_switch().engage(principal="emergency", reason="mid")
            return AIMessage(content="no tool call")

    worker = WorkerAgent.__new__(WorkerAgent)
    worker.name = "Data_Analyst"
    worker.chain = Chain()
    worker.tools = [execute_python_analysis]
    result = worker.invoke(
        {"messages": [HumanMessage(content="revenue by region")]}
    )
    assert calls["n"] == 1
    assert result[-1].additional_kwargs["kill_switch"] is True


def test_call_epoch_discards_the_response_when_the_epoch_moves_during_the_call():
    from core.kill_switch import KillSwitchEngaged, call_provider

    def provider():
        get_kill_switch().engage(principal="emergency", reason="during")
        get_kill_switch().release(principal="recovery", reason="clear")
        return "model answer"

    with pytest.raises(KillSwitchEngaged):
        call_provider("worker_llm", provider)


def test_run_epoch_blocks_a_later_call_after_engage_and_release():
    from core.kill_switch import KillSwitchEngaged, bind_run_epoch, call_provider

    calls = {"n": 0}

    def provider():
        calls["n"] += 1
        return "model answer"

    with bind_run_epoch():
        assert call_provider("sql_planner", provider) == "model answer"
        get_kill_switch().engage(principal="emergency", reason="between")
        get_kill_switch().release(principal="recovery", reason="clear")
        assert get_kill_switch().is_engaged() is False
        with pytest.raises(KillSwitchEngaged):
            call_provider("sql_generator", provider)
    assert calls["n"] == 1


def test_run_epoch_stops_the_generator_after_the_planner(db_path):
    from sql_agent.cache import InMemoryCache
    from sql_agent.pipeline import SQLAnalyticsPipeline
    from sql_agent.state import QueryPlan

    class Planner:
        def __init__(self):
            self.calls = 0

        def plan(self, question, schema_text):
            self.calls += 1
            get_kill_switch().engage(principal="emergency", reason="between stages")
            get_kill_switch().release(principal="recovery", reason="clear")
            return QueryPlan(tables=["regions"], metrics=["count"], reasoning="x")

    class Generator:
        def __init__(self):
            self.calls = 0

        def generate(self, question, schema_text, plan, feedback=None, previous_sql=None):
            self.calls += 1
            raise AssertionError("generator must not run")

    class Synthesizer:
        def synthesize(self, *args, **kwargs):
            raise AssertionError("synthesizer must not run")

    planner = Planner()
    generator = Generator()
    pipe = SQLAnalyticsPipeline(
        db_path=db_path,
        planner=planner,
        generator=generator,
        synthesizer=Synthesizer(),
        cache=InMemoryCache(),
    )
    state = pipe.run("List regions")
    assert planner.calls == 1
    assert generator.calls == 0
    assert state["status"] == "failed"
    assert state["history"] == ["kill_switch: sql_planner"]


def test_run_stream_keeps_run_epoch_after_engage_and_release(monkeypatch):
    """Engage and release between streamed steps of a full /run.

    The analyst finishes, the switch is engaged and released while LangGraph
    streaming is suspended, and the next model call still sees the epoch
    captured at the start of that run.
    """
    import json

    from langchain_core.messages import AIMessage

    from api.routes import app
    from core.kill_switch import call_provider, current_run_epoch

    from workflow.team import EnterpriseDataTeam

    monkeypatch.setenv("OPENAI_API_KEY", "ci-placeholder-not-a-credential")
    seen = []
    provider_calls = []
    suspended = []

    def invoke(self, state):
        seen.append((self.name, current_run_epoch()))
        if self.name == "Data_Analyst":
            text = call_provider("worker_llm", lambda: "ANALYSIS: revenue is 120")
            provider_calls.append("analyst")
            return [AIMessage(content=text)]

        provider_calls.append("strategist")

        def _strategy():
            provider_calls.append("strategist-provider")
            return "STRATEGY: should not be produced"

        return [AIMessage(content=call_provider("worker_llm", _strategy))]

    original_steps = EnterpriseDataTeam._stream_steps

    def stream_steps(self, state, run_config):
        released = False
        for event in original_steps(self, state, run_config):
            yield event
            if (
                not released
                and event.get("type") == "action"
                and event.get("agent") == "Data_Analyst"
            ):
                suspended.append(current_run_epoch())
                get_kill_switch().engage(principal="emergency", reason="between stages")
                get_kill_switch().release(principal="recovery", reason="clear")
                released = True

    monkeypatch.setattr("agents.worker.WorkerAgent.invoke", invoke)
    monkeypatch.setattr(EnterpriseDataTeam, "_stream_steps", stream_steps)
    client = TestClient(app)
    events = []
    with client.stream(
        "POST",
        "/run",
        json={"query": "Analyze revenue by region"},
    ) as response:
        assert response.status_code == 200
        for line in response.iter_lines():
            if not line:
                continue
            events.append(json.loads(line))

    assert get_kill_switch().is_engaged() is False
    assert suspended == [0]
    assert ("Data_Analyst", 0) in seen
    assert ("Business_Strategist", 0) in seen
    assert provider_calls == ["analyst", "strategist"]
    outputs = " ".join(str(event.get("output", "")) for event in events)
    assert "ANALYSIS: revenue is 120" in outputs
    assert "STRATEGY: should not be produced" not in outputs
    assert not any(event.get("type") == "error" for event in events)


def test_release_lock_lua_against_real_redis():
    """The unlock script deletes the lock only when the owner token still matches."""
    import uuid

    from core.kill_switch import RedisSwitchStore, _RELEASE_LOCK_LUA

    client = _real_redis()
    key = "eda:test:lock:" + uuid.uuid4().hex
    try:
        client.set(key, "owner-a")
        assert client.eval(_RELEASE_LOCK_LUA, 1, key, "owner-b") == 0
        assert client.get(key) == "owner-a"
        assert client.eval(_RELEASE_LOCK_LUA, 1, key, "owner-a") == 1
        assert client.get(key) is None

        store = RedisSwitchStore(client)
        client.set("eda:kill_switch:lock", "owner-b")
        store._release_lock("owner-a")
        assert client.get("eda:kill_switch:lock") == "owner-b"
        store._release_lock("owner-b")
        assert client.get("eda:kill_switch:lock") is None
    finally:
        client.delete(
            key,
            "eda:kill_switch:lock",
            "eda:kill_switch:state",
            "eda:kill_switch:audit",
        )
