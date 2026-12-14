"""Process-local execution halt.

This is not a distributed control plane. State lives in this process.
There is no shared store, no role directory, and no revocation list.
Operators change it through ``api/routes.py`` only when ``KILL_SWITCH_TOKEN``
is set. A missing token refuses control-plane mutations; it does not
silently engage or release the switch.

The SQL pipeline does not use ``route_after_supervisor``. Callers that
actually run code or SQL must call :meth:`KillSwitch.refuse_if_engaged`.
"""

from __future__ import annotations

import threading
from collections import deque
from datetime import datetime, timezone
from typing import Deque, Dict, List, Optional

_AUDIT_LIMIT = 32
_REASON_LIMIT = 200
_ACTOR_LIMIT = 64


def _clip(value: str, limit: int) -> str:
    text = " ".join(str(value).split())
    if not text:
        raise ValueError("actor and reason must be non-empty")
    return text[:limit]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class KillSwitch:
    """Thread-safe halt shared by the team graph and the SQL executor."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._engaged = False
        self._reason = ""
        self._actor = ""
        self._engaged_at: Optional[str] = None
        self._blocked: Dict[str, int] = {}
        self._audit: Deque[dict] = deque(maxlen=_AUDIT_LIMIT)

    def is_engaged(self) -> bool:
        with self._lock:
            return self._engaged

    def engage(self, *, actor: str, reason: str) -> dict:
        """Halt execution. Repeated engage keeps the first reason."""
        who = _clip(actor, _ACTOR_LIMIT)
        why = _clip(reason, _REASON_LIMIT)
        with self._lock:
            if not self._engaged:
                self._engaged = True
                self._actor = who
                self._reason = why
                self._engaged_at = _now()
                self._append_locked(
                    {"action": "engage", "actor": who, "reason": why, "at": self._engaged_at}
                )
            return self._status_locked()

    def release(self, *, actor: str, reason: str) -> dict:
        """Resume execution. A release without a reason is refused."""
        who = _clip(actor, _ACTOR_LIMIT)
        why = _clip(reason, _REASON_LIMIT)
        with self._lock:
            if self._engaged:
                self._engaged = False
                self._append_locked(
                    {"action": "release", "actor": who, "reason": why, "at": _now()}
                )
                self._actor = ""
                self._reason = ""
                self._engaged_at = None
            return self._status_locked()

    def refuse_if_engaged(self, surface: str) -> bool:
        """Return True when ``surface`` must not run. Records one audit row."""
        name = _clip(surface, 40)
        with self._lock:
            if not self._engaged:
                return False
            self._blocked[name] = self._blocked.get(name, 0) + 1
            if (
                self._audit
                and self._audit[-1].get("action") == "blocked"
                and self._audit[-1].get("surface") == name
            ):
                self._audit[-1]["count"] = int(self._audit[-1].get("count", 1)) + 1
            else:
                self._append_locked(
                    {
                        "action": "blocked",
                        "surface": name,
                        "count": 1,
                        "actor": self._actor,
                        "reason": self._reason,
                        "at": _now(),
                    }
                )
            return True

    def status(self) -> dict:
        with self._lock:
            return self._status_locked()

    def reset(self) -> None:
        """Test hook. Not an operator API."""
        with self._lock:
            self._engaged = False
            self._reason = ""
            self._actor = ""
            self._engaged_at = None
            self._blocked = {}
            self._audit.clear()

    def _append_locked(self, event: dict) -> None:
        self._audit.append(event)

    def _status_locked(self) -> dict:
        return {
            "engaged": self._engaged,
            "actor": self._actor,
            "reason": self._reason,
            "engaged_at": self._engaged_at,
            "blocked": dict(self._blocked),
            "audit": list(self._audit),
        }


_SWITCH = KillSwitch()


def get_kill_switch() -> KillSwitch:
    return _SWITCH


def reset_kill_switch() -> None:
    """Clear process-local state between tests."""
    _SWITCH.reset()
