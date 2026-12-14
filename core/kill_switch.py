"""Execution halt for both pipelines.

Default state is process memory: a restart clears it, and other processes do
not see it. Set ``KILL_SWITCH_BACKEND=redis`` to share one store. If that
backend is selected and cannot be read or written, every check fails closed
(treated as engaged). There is no silent fall-back to "not engaged".

This is not an identity provider and not an external evidence system.
``principal`` is the token role (``emergency`` or ``recovery``). A name sent
by the API client is ignored. The store log is append-only. ``release`` does
not delete earlier events. ``KILL_SWITCH_AUDIT_PATH``, when set, also appends
one JSON line per engage, release, cancel, or blocked attempt. Status
responses show at most the latest 100 events.

Each engage increments a persistent ``epoch``. Release clears ``engaged`` and
leaves the epoch in place. In-flight work remembers the epoch it started
with and stops when the stored epoch is newer, even if the switch has already
been released. A Redis pub/sub notice can wake that check sooner. A lost
notice does not drop the revocation: the next read of the epoch still sees it.

A run also keeps one immutable ``run_epoch``, captured when that run starts.
Every later model call checks that same epoch before the provider runs and
again after the response comes back. The ``call_epoch`` taken at the start of
one call only sees a change during that call. ``run_epoch`` still rejects the
next call when an engage and a release both happened between calls.

In-flight SQL is interrupted with ``sqlite3.Connection.interrupt``. That
outcome is ``execution_terminated``. Python work only notices the epoch at a
checkpoint and then discards its result. That outcome is
``cooperative_abort``. The ask itself is ``cancel_requested``. An LLM request
that has already been sent is not aborted; the next model call checks the
switch before it starts.

The audit log is append-only. Each event gets a ``seq`` while the store lock
is held, and ``audit_high_water`` is stored on the state, outside the event
list, so a shortened list is visible. A caller who can rewrite the whole
state can rewrite that counter too. There is no hash chain, no separate
writer permission, and no authenticated external store.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any, Callable, Iterator, Optional, Protocol

logger = logging.getLogger(__name__)

_REASON_LIMIT = 200
_SURFACE_LIMIT = 40
_STATUS_AUDIT_LIMIT = 100
_PRINCIPAL_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
_STATE_KEY = "eda:kill_switch:state"
_AUDIT_KEY = "eda:kill_switch:audit"
_LOCK_KEY = "eda:kill_switch:lock"
# Compare the owner token and delete in one Redis operation. A GET followed
# by DELETE can remove a lock another process acquired after the token expired.
_RELEASE_LOCK_LUA = """
if redis.call('get', KEYS[1]) == ARGV[1] then
    return redis.call('del', KEYS[1])
end
return 0
"""
_EPOCH_CHANNEL = "eda:kill_switch:epoch"

Mutator = Callable[[dict, list], None]


class KillSwitchEngaged(Exception):
    """Raised when a model call or pipeline stage must not start."""

    def __init__(self, surface: str) -> None:
        self.surface = surface
        super().__init__(f"Kill switch engaged. {surface} refused.")


def find_kill_switch(exc: BaseException) -> Optional[KillSwitchEngaged]:
    """Return a halt error wrapped by the graph runner, if there is one."""
    seen: set[int] = set()
    current: Optional[BaseException] = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, KillSwitchEngaged):
            return current
        nested = getattr(current, "exceptions", None)
        if nested:
            for item in nested:
                found = find_kill_switch(item)
                if found is not None:
                    return found
        current = current.__cause__ or current.__context__
    return None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _clip(value: str, limit: int) -> str:
    text = " ".join(str(value).split())
    if not text:
        raise ValueError("reason must be non-empty")
    return text[:limit]


def _principal(value: str) -> str:
    text = str(value).strip()
    if not _PRINCIPAL_RE.fullmatch(text):
        raise ValueError("principal must be a short role label")
    return text


def _fresh_state() -> dict:
    return {
        "engaged": False,
        "principal": "",
        "reason": "",
        "engaged_at": None,
        "blocked": {},
        "epoch": 0,
        "audit_high_water": 0,
    }


def _copy_state(state: dict) -> dict:
    blocked = state.get("blocked") or {}
    return {
        "engaged": bool(state.get("engaged")),
        "principal": str(state.get("principal") or ""),
        "reason": str(state.get("reason") or ""),
        "engaged_at": state.get("engaged_at"),
        "blocked": {str(key): int(value) for key, value in dict(blocked).items()},
        "epoch": int(state.get("epoch") or 0),
        "audit_high_water": int(state.get("audit_high_water") or 0),
    }


def _stamp_audit(state: dict, events: list) -> None:
    """Assign unique sequence numbers while the caller holds the store lock."""
    high = int(state.get("audit_high_water") or 0)
    for event in events:
        high += 1
        event["seq"] = high
    state["audit_high_water"] = high


_RUN_EPOCH: ContextVar[Optional[int]] = ContextVar("kill_switch_run_epoch", default=None)


def current_run_epoch() -> Optional[int]:
    """Epoch captured for the run on this context, if a run is bound."""
    return _RUN_EPOCH.get()


@contextmanager
def bind_run_epoch() -> Iterator[int]:
    """Capture the epoch for every model call in this run.

    A store that cannot be read binds ``-1``, which fails closed on the next
    check.
    """
    try:
        epoch = int(get_kill_switch()._read_epoch())
    except Exception:
        logger.error("Kill switch epoch unreadable at run start; failing closed")
        epoch = -1
    token = _RUN_EPOCH.set(epoch)
    try:
        yield epoch
    finally:
        _RUN_EPOCH.reset(token)


def _require_epoch(surface: str, call_epoch: int) -> None:
    """Reject a model call whose run epoch or call epoch is no longer current."""
    switch = get_kill_switch()
    bound = _RUN_EPOCH.get()
    if bound is not None and switch.revoked_since(bound):
        raise KillSwitchEngaged(surface)
    if switch.revoked_since(call_epoch):
        raise KillSwitchEngaged(surface)


def call_provider(surface: str, fn: Callable[[], Any]) -> Any:
    """Run ``fn`` only while this run's epoch and this call's epoch stay current.

    The check runs before ``fn`` and again after it returns. A response that
    arrives after the epoch moved is discarded by raising :class:`KillSwitchEngaged`.
    """
    switch = get_kill_switch()
    if switch.refuse_if_engaged(surface):
        raise KillSwitchEngaged(surface)
    try:
        call_epoch = int(switch._read_epoch())
    except Exception:
        logger.error("Kill switch epoch unreadable; failing closed")
        call_epoch = -1
    _require_epoch(surface, call_epoch)
    result = fn()
    _require_epoch(surface, call_epoch)
    return result


def _publish(event: dict) -> None:
    """Structured line for a log collector, plus an optional append-only file."""
    logger.info("kill_switch_audit %s", json.dumps(event, default=str))
    path = os.getenv("KILL_SWITCH_AUDIT_PATH", "").strip()
    if not path:
        return
    try:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(event, default=str) + "\n")
    except OSError as exc:
        logger.error("kill switch audit file failed: %s", type(exc).__name__)


class SwitchStore(Protocol):
    def read_state(self) -> dict: ...
    def read_audit(self) -> list: ...
    def mutate(self, fn: Mutator) -> list: ...


class MemoryStore:
    """Process-local store. Shared only when the same object is injected."""

    def __init__(self, *, notify: bool = True) -> None:
        self._lock = threading.Lock()
        self._listener_lock = threading.Lock()
        self._notify = notify
        self._listeners: list = []
        self._state = _fresh_state()
        self._audit: list[dict] = []

    def subscribe_epochs(self, callback) -> None:
        """Wake ``callback(epoch)`` after a later engage. Not a durability mechanism."""
        if not self._notify:
            return
        with self._listener_lock:
            self._listeners.append(callback)

    def publish_epoch(self, epoch: int) -> None:
        if not self._notify:
            return
        with self._listener_lock:
            listeners = list(self._listeners)
        for callback in listeners:
            try:
                callback(int(epoch))
            except Exception:
                logger.exception("kill switch epoch listener failed")

    def read_state(self) -> dict:
        with self._lock:
            return _copy_state(self._state)

    def read_audit(self) -> list:
        with self._lock:
            return [dict(event) for event in self._audit]

    def mutate(self, fn: Mutator) -> list:
        with self._lock:
            state = _copy_state(self._state)
            events: list[dict] = []
            fn(state, events)
            _stamp_audit(state, events)
            self._state = _copy_state(state)
            self._audit.extend(dict(event) for event in events)
            return [dict(event) for event in events]


class UnavailableStore:
    """Used when a configured shared backend cannot be opened."""

    def read_state(self) -> dict:
        raise ConnectionError("kill switch store unavailable")

    def read_audit(self) -> list:
        raise ConnectionError("kill switch store unavailable")

    def mutate(self, fn: Mutator) -> list:
        raise ConnectionError("kill switch store unavailable")


class RedisSwitchStore:
    """Shared store. A lost connection raises; the switch then fails closed."""

    def __init__(self, client: Any) -> None:
        self._client = client

    def read_state(self) -> dict:
        raw = self._client.get(_STATE_KEY)
        if not raw:
            return _fresh_state()
        return _copy_state(json.loads(raw))

    def read_audit(self) -> list:
        raw = self._client.lrange(_AUDIT_KEY, 0, -1)
        return [json.loads(item) for item in raw]

    def mutate(self, fn: Mutator) -> list:
        token = uuid.uuid4().hex
        acquired = False
        for _ in range(50):
            if self._client.set(_LOCK_KEY, token, nx=True, px=2000):
                acquired = True
                break
            time.sleep(0.01)
        if not acquired:
            raise ConnectionError("kill switch store lock unavailable")
        try:
            state = self.read_state()
            events: list[dict] = []
            fn(state, events)
            _stamp_audit(state, events)
            pipe = self._client.pipeline()
            pipe.set(_STATE_KEY, json.dumps(_copy_state(state)))
            for event in events:
                pipe.rpush(_AUDIT_KEY, json.dumps(event, default=str))
            pipe.execute()
            return events
        finally:
            self._release_lock(token)

    def _release_lock(self, token: str) -> None:
        """Delete the lock only when ``token`` is still the owner.

        A failed script does not fall back to DELETE: the lock expires on its
        own rather than removing a token this process no longer owns.
        """
        try:
            self._client.eval(_RELEASE_LOCK_LUA, 1, _LOCK_KEY, token)
        except Exception:
            logger.error("kill switch lock release failed; leaving it to expire")

    def publish_epoch(self, epoch: int) -> None:
        """Best-effort wake-up. A missed publish still leaves the epoch in the state key."""
        publish = getattr(self._client, "publish", None)
        if publish is None:
            return
        try:
            publish(_EPOCH_CHANNEL, str(int(epoch)))
        except Exception:
            logger.error("kill switch epoch publish failed")

    def subscribe_epochs(self, callback) -> None:
        if not hasattr(self._client, "pubsub"):
            return

        def _listen() -> None:
            try:
                pubsub = self._client.pubsub(ignore_subscribe_messages=True)
                pubsub.subscribe(_EPOCH_CHANNEL)
                while True:
                    message = pubsub.get_message(timeout=1.0)
                    if not message or message.get("type") != "message":
                        continue
                    try:
                        callback(int(message["data"]))
                    except (TypeError, ValueError):
                        continue
            except Exception:
                logger.error("kill switch epoch subscription stopped")

        threading.Thread(target=_listen, name="kill-switch-epoch", daemon=True).start()


class SqlSlot:
    """One running read-only connection in this process."""

    def __init__(self, connection: Any, epoch: int) -> None:
        self.connection = connection
        self.epoch = int(epoch)
        self.cancelled = threading.Event()

    def interrupt(self) -> None:
        self.cancelled.set()
        try:
            self.connection.interrupt()
        except Exception:
            logger.exception("SQL interrupt failed")


class Operation:
    """Cooperative cancel flag for in-process Python work."""

    def __init__(self, event: threading.Event, switch: "KillSwitch", epoch: int) -> None:
        self._event = event
        self._switch = switch
        self.epoch = int(epoch)

    @property
    def cancelled(self) -> bool:
        if self._event.is_set():
            return True
        return self._switch.revoked_since(self.epoch)


class _OperationContext:
    def __init__(self, switch: "KillSwitch") -> None:
        self._switch = switch
        self._event = threading.Event()
        self._epoch = 0

    def __enter__(self) -> Operation:
        try:
            self._epoch = self._switch._read_epoch()
        except Exception:
            self._epoch = -1
        if self._epoch < 0 or self._switch.revoked_since(self._epoch):
            self._event.set()
        with self._switch._local:
            self._switch._ops.append((self._event, self._epoch))
        return Operation(self._event, self._switch, self._epoch)

    def __exit__(self, exc_type, exc, tb) -> None:
        with self._switch._local:
            self._switch._ops = [
                item for item in self._switch._ops if item[0] is not self._event
            ]


def store_from_environment() -> SwitchStore:
    """Build the store named by the environment.

    ``memory`` (the default) is local. ``redis`` is shared and fail-closed:
    a missing URL, a failed import, or a failed ping does not fall back to a
    disengaged memory switch.
    """
    backend = os.getenv("KILL_SWITCH_BACKEND", "memory").strip().lower()
    if backend in ("", "memory"):
        return MemoryStore()
    if backend != "redis":
        logger.error("Unknown KILL_SWITCH_BACKEND; failing closed")
        return UnavailableStore()
    url = os.getenv("KILL_SWITCH_REDIS_URL", "").strip() or os.getenv("REDIS_URL", "").strip()
    if not url:
        logger.error("KILL_SWITCH_BACKEND=redis but no URL; failing closed")
        return UnavailableStore()
    try:
        import redis

        client = redis.Redis.from_url(
            url,
            decode_responses=True,
            socket_connect_timeout=1,
            socket_timeout=1,
        )
        client.ping()
        return RedisSwitchStore(client)
    except Exception as exc:
        logger.error("Kill switch Redis unavailable (%s); failing closed", type(exc).__name__)
        return UnavailableStore()


class KillSwitch:
    """Halt shared by the team graph, the Python tool, and the SQL executor."""

    def __init__(self, store: Optional[SwitchStore] = None) -> None:
        self._store = store if store is not None else MemoryStore()
        self._local = threading.Lock()
        self._sql: list[SqlSlot] = []
        self._ops: list[tuple[threading.Event, int]] = []
        self._requested: set[tuple[int, str]] = set()
        subscribe = getattr(self._store, "subscribe_epochs", None)
        if subscribe:
            subscribe(self._on_remote_epoch)

    def is_engaged(self) -> bool:
        try:
            return bool(self._store.read_state().get("engaged"))
        except Exception:
            logger.error("Kill switch store unreadable; failing closed")
            return True

    def engage(self, *, reason: str, principal: str = "emergency", actor: str = "") -> dict:
        """Halt execution. Repeated engage keeps the first reason.

        ``actor`` is accepted and discarded. It is not an authenticated identity.
        """
        if actor:
            logger.debug("Ignoring client-supplied kill switch actor label")
        who = _principal(principal)
        why = _clip(reason, _REASON_LIMIT)

        def _fn(state: dict, events: list) -> None:
            if state.get("engaged"):
                return
            state["epoch"] = int(state.get("epoch") or 0) + 1
            state["engaged"] = True
            state["principal"] = who
            state["reason"] = why
            state["engaged_at"] = _now()
            events.append(
                {
                    "action": "engage",
                    "principal": who,
                    "reason": why,
                    "epoch": state["epoch"],
                    "at": state["engaged_at"],
                }
            )

        try:
            events = self._write(_fn)
        except RuntimeError:
            self._signal_local(2**31)
            raise
        for event in events:
            _publish(event)
        epoch = self._epoch_from_events(events)
        if epoch is None:
            try:
                epoch = self._read_epoch()
            except Exception:
                epoch = None
        if epoch is not None:
            self._signal_local(epoch)
            self._notify_epoch(epoch)
        return self.status()

    def release(self, *, reason: str, principal: str = "recovery", actor: str = "") -> dict:
        """Resume execution. Does not delete the audit log.

        The HTTP route requires a second token before it calls this. The
        in-process method itself does not see the tokens.
        """
        if actor:
            logger.debug("Ignoring client-supplied kill switch actor label")
        who = _principal(principal)
        why = _clip(reason, _REASON_LIMIT)

        def _fn(state: dict, events: list) -> None:
            if not state.get("engaged"):
                return
            state["engaged"] = False
            state["principal"] = ""
            state["reason"] = ""
            state["engaged_at"] = None
            events.append(
                {"action": "release", "principal": who, "reason": why, "at": _now()}
            )

        events = self._write(_fn)
        for event in events:
            _publish(event)
        return self.status()

    def refuse_if_engaged(self, surface: str) -> bool:
        """Return True when ``surface`` must not run."""
        name = _clip(surface, _SURFACE_LIMIT)
        try:
            state = self._store.read_state()
        except Exception:
            logger.error("Kill switch store unreadable; failing closed")
            return True
        if not state.get("engaged"):
            return False

        def _fn(current: dict, events: list) -> None:
            if not current.get("engaged"):
                return
            blocked = dict(current.get("blocked") or {})
            blocked[name] = int(blocked.get(name, 0)) + 1
            current["blocked"] = blocked
            events.append(
                {
                    "action": "blocked",
                    "surface": name,
                    "count": blocked[name],
                    "principal": current.get("principal") or "",
                    "epoch": int(current.get("epoch") or 0),
                    "at": _now(),
                }
            )

        try:
            events = self._store.mutate(_fn)
        except Exception:
            logger.error("Kill switch store update failed; failing closed")
            return True
        for event in events:
            _publish(event)
        return True

    def refuse_or_raise(self, surface: str) -> None:
        if self.refuse_if_engaged(surface):
            raise KillSwitchEngaged(surface)

    def revoked_since(self, epoch: int) -> bool:
        """True when ``epoch`` is older than the stored generation, or the store is down.

        A release does not make this false again. Only a slot that started at
        the current epoch is clear to continue.
        """
        try:
            state = self._store.read_state()
        except Exception:
            logger.error("Kill switch store unreadable; failing closed")
            return True
        if state.get("engaged"):
            return True
        return int(state.get("epoch") or 0) > int(epoch)

    def operation(self) -> _OperationContext:
        """Register cooperative Python work cancelled by a newer epoch."""
        return _OperationContext(self)

    def register_sql(self, connection: Any) -> SqlSlot:
        """Track a connection so a newer epoch can interrupt it."""
        try:
            epoch = self._read_epoch()
        except Exception:
            epoch = -1
        slot = SqlSlot(connection, epoch)
        with self._local:
            self._sql.append(slot)
        if epoch < 0 or self.revoked_since(epoch):
            self.request_cancel(max(epoch, 0), "sql_execute")
            slot.interrupt()
        return slot

    def unregister_sql(self, slot: SqlSlot) -> None:
        with self._local:
            try:
                self._sql.remove(slot)
            except ValueError:
                pass

    def active_sql_count(self) -> int:
        with self._local:
            return len(self._sql)

    def status(self) -> dict:
        try:
            state = _copy_state(self._store.read_state())
            audit = list(self._store.read_audit())
        except Exception:
            logger.error("Kill switch store unreadable; failing closed")
            return {
                "engaged": True,
                "principal": "fail-closed",
                "reason": "control store unavailable",
                "engaged_at": None,
                "blocked": {},
                "epoch": None,
                "audit_high_water": None,
                "audit": [],
                "audit_retained": 0,
                "store_ok": False,
            }
        return {
            "engaged": state["engaged"],
            "principal": state["principal"],
            "reason": state["reason"],
            "engaged_at": state["engaged_at"],
            "blocked": state["blocked"],
            "epoch": state["epoch"],
            "audit_high_water": state["audit_high_water"],
            "audit": audit[-_STATUS_AUDIT_LIMIT:],
            "audit_retained": len(audit),
            "store_ok": True,
        }

    def _write(self, fn: Mutator) -> list:
        try:
            return self._store.mutate(fn)
        except Exception as exc:
            logger.error("Kill switch store write failed: %s", type(exc).__name__)
            raise RuntimeError("Kill switch store unavailable.") from exc

    def request_cancel(self, epoch: int, surface: str) -> None:
        """Record that this process asked ``surface`` to stop for ``epoch``.

        One row per process, epoch, and surface. This is the ask, not proof
        that the work stopped.
        """
        key = (int(epoch), surface)
        with self._local:
            if key in self._requested:
                return
            self._requested.add(key)
        self._append_outcome("cancel_requested", surface, int(epoch))

    def record_cooperative_abort(self, surface: str, epoch: int) -> None:
        """The body finished, or reached a checkpoint, and its result was discarded."""
        self._append_outcome("cooperative_abort", surface, int(epoch))

    def record_execution_terminated(self, surface: str, epoch: int) -> None:
        """SQLite stopped the running statement after ``interrupt()``."""
        self._append_outcome("execution_terminated", surface, int(epoch))

    def _read_epoch(self) -> int:
        return int(self._store.read_state().get("epoch") or 0)

    def _epoch_from_events(self, events: list) -> Optional[int]:
        for event in events:
            if event.get("action") == "engage" and "epoch" in event:
                return int(event["epoch"])
        return None

    def _notify_epoch(self, epoch: int) -> None:
        publish = getattr(self._store, "publish_epoch", None)
        if publish is None:
            return
        try:
            publish(int(epoch))
        except Exception:
            logger.error("kill switch epoch notification failed")

    def _on_remote_epoch(self, epoch: int) -> None:
        try:
            self._signal_local(int(epoch))
        except Exception:
            logger.exception("kill switch epoch signal failed")

    def _signal_local(self, epoch: int) -> None:
        with self._local:
            slots = [slot for slot in self._sql if slot.epoch < epoch]
            ops = [item for item in self._ops if item[1] < epoch]
        sql_hit = False
        for slot in slots:
            slot.interrupt()
            sql_hit = True
        python_hit = False
        for event, _seen in ops:
            event.set()
            python_hit = True
        if sql_hit:
            self.request_cancel(epoch, "sql_execute")
        if python_hit:
            self.request_cancel(epoch, "python_tool")

    def _append_outcome(self, action: str, surface: str, epoch: int) -> None:
        record = {
            "action": action,
            "surface": _clip(surface, _SURFACE_LIMIT),
            "epoch": int(epoch),
            "at": _now(),
        }

        def _fn(state: dict, events: list) -> None:
            events.append(record)

        try:
            written = self._store.mutate(_fn)
        except Exception:
            logger.error("Could not persist kill switch outcome")
            return
        for event in written:
            _publish(event)


_SWITCH: Optional[KillSwitch] = None
_INIT = threading.Lock()


def get_kill_switch() -> KillSwitch:
    global _SWITCH
    if _SWITCH is None:
        with _INIT:
            if _SWITCH is None:
                _SWITCH = KillSwitch(store_from_environment())
    return _SWITCH


def reset_kill_switch(store: Optional[SwitchStore] = None) -> KillSwitch:
    """Replace the process switch. Tests use this to isolate state."""
    global _SWITCH
    with _INIT:
        _SWITCH = KillSwitch(store if store is not None else MemoryStore())
        return _SWITCH
