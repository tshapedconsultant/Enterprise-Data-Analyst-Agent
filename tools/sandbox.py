"""
Restricted in-process execution for analyst-generated pandas code.

AST validation in ``tools.security`` is the first gate. This module is the
runtime gate: allowlisted modules are preloaded, builtins are a subset, and
execution is time-bounded. It is not a separate OS sandbox (no seccomp /
container); treat it as a demo-grade jail for trusted-local analysis code.
"""

from __future__ import annotations

import builtins
import importlib
import io
import logging
import threading
from contextlib import redirect_stdout
from typing import Any, Optional

from config import ALLOWED_MODULES, ANALYSIS_TIMEOUT_SECONDS

logger = logging.getLogger(__name__)

_SAFE_BUILTIN_NAMES = frozenset({
    "abs", "all", "any", "bool", "bytes", "callable", "chr", "complex",
    "dict", "divmod", "enumerate", "filter", "float", "format", "frozenset",
    "hash", "hex", "int", "isinstance", "issubclass", "iter", "len", "list",
    "map", "max", "min", "next", "oct", "ord", "pow", "print", "range",
    "repr", "reversed", "round", "set", "slice", "sorted", "str", "sum",
    "tuple", "zip", "True", "False", "None", "Exception", "ValueError",
    "TypeError", "KeyError", "IndexError", "ZeroDivisionError", "ArithmeticError",
})


class SandboxTimeoutError(TimeoutError):
    """Raised when analysis code exceeds ANALYSIS_TIMEOUT_SECONDS."""


class SandboxResult:
    def __init__(
        self,
        *,
        ok: bool,
        stdout: str = "",
        namespace: Optional[dict[str, Any]] = None,
        error: Optional[str] = None,
    ):
        self.ok = ok
        self.stdout = stdout
        self.namespace = namespace or {}
        self.error = error


def _preload_modules() -> dict[str, Any]:
    loaded: dict[str, Any] = {}
    for name in ALLOWED_MODULES:
        try:
            loaded[name] = importlib.import_module(name)
        except Exception:
            continue
    return loaded


def _safe_import(preloaded: dict[str, Any]):
    def _import(name, globals=None, locals=None, fromlist=(), level=0):
        if level and level > 0:
            raise ImportError("Relative imports are not allowed")
        top = name.split(".")[0]
        if top not in ALLOWED_MODULES:
            raise ImportError(f"Import of '{name}' is not allowed")
        if top not in preloaded:
            raise ImportError(f"Module '{top}' is not loaded in the sandbox")
        module = preloaded[top]
        if fromlist:
            return importlib.import_module(name) if name in preloaded else module
        return module

    return _import


def run_sandboxed(
    code: str,
    *,
    extra_globals: Optional[dict[str, Any]] = None,
    timeout_seconds: float = ANALYSIS_TIMEOUT_SECONDS,
) -> SandboxResult:
    """
    Execute ``code`` with a restricted builtin set and preloaded allowlisted modules.

    ``extra_globals`` typically injects ``sheets`` (Excel DataFrames).
    """
    preloaded = _preload_modules()
    allowed_builtins = {
        name: getattr(builtins, name)
        for name in _SAFE_BUILTIN_NAMES
        if hasattr(builtins, name)
    }
    allowed_builtins["__import__"] = _safe_import(preloaded)

    ns: dict[str, Any] = {"__builtins__": allowed_builtins}
    if "pandas" in preloaded:
        ns["pd"] = preloaded["pandas"]
    if "numpy" in preloaded:
        ns["np"] = preloaded["numpy"]
    if extra_globals:
        ns.update(extra_globals)

    box: dict[str, Any] = {}

    def _target() -> None:
        buf = io.StringIO()
        try:
            compiled = compile(code, "<analysis>", "exec")
            with redirect_stdout(buf):
                exec(compiled, ns, ns)  # noqa: S102 — intentional, post AST + restricted builtins
            box["ok"] = True
            box["stdout"] = buf.getvalue()
            box["ns"] = ns
        except Exception as exc:
            box["ok"] = False
            box["error"] = f"{type(exc).__name__}: {exc}"
            box["stdout"] = buf.getvalue()

    thread = threading.Thread(target=_target, daemon=True)
    thread.start()
    thread.join(timeout_seconds)
    if thread.is_alive():
        logger.warning("Sandbox execution timed out after %ss", timeout_seconds)
        return SandboxResult(
            ok=False,
            error=f"Analysis exceeded the {timeout_seconds:.0f}s timeout",
        )
    if not box.get("ok"):
        return SandboxResult(
            ok=False,
            stdout=box.get("stdout", ""),
            error=box.get("error", "Unknown sandbox failure"),
        )
    return SandboxResult(ok=True, stdout=box.get("stdout", ""), namespace=box.get("ns", ns))
