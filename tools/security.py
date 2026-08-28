"""
Security module for code validation and safety checks.

This module statically validates Python code (via AST parsing) before it is
executed by the analysis sandbox.

Design: ALLOWLIST over DENYLIST
-------------------------------
Older versions used a denylist (a set of "forbidden" modules plus a blanket
``"__" in code`` check). That approach has two weaknesses:

1. It fails *open*: any dangerous module or trick that was not explicitly listed
   (``importlib``, ``ctypes``, ``pickle``, ``pty`` ...) was silently allowed.
2. The ``"__" in code`` check fails *too closed*: it rejected perfectly safe
   code such as ``df.__len__()`` or ``if __name__ == "__main__"``.

This module instead:

* Allows imports only for modules on an explicit allowlist
  (:data:`config.ALLOWED_MODULES`) so unknown modules are rejected by default.
* Blocks only the specific "dunder" attributes used for sandbox escapes
  (:data:`config.DANGEROUS_DUNDERS`) instead of every double underscore.
* Blocks builtins that enable code execution / reflection / file access
  (:data:`config.DANGEROUS_BUILTINS`).
"""

import ast
import logging
from typing import Optional

from config import (
    ALLOWED_MODULES,
    DANGEROUS_BUILTINS,
    DANGEROUS_DUNDERS,
    DANGEROUS_IO_ATTRS,
)

logger = logging.getLogger(__name__)


class SecurityViolationError(Exception):
    """Raised when code security validation fails."""
    pass


class _SecurityVisitor(ast.NodeVisitor):
    """AST visitor that records the first security violation it encounters.

    Walking the tree with a visitor (instead of a flat ``ast.walk`` loop) lets
    us inspect each node type with the right rules and stop at the first
    problem with a precise, human-readable reason.
    """

    def __init__(self) -> None:
        self.reason: Optional[str] = None

    @property
    def is_safe(self) -> bool:
        return self.reason is None

    def _fail(self, reason: str) -> None:
        # Keep only the first violation so the reported reason is the most
        # specific/earliest one.
        if self.reason is None:
            self.reason = reason

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            top_level = alias.name.split(".")[0]
            if top_level not in ALLOWED_MODULES:
                self._fail(
                    f"Import of '{alias.name}' is not allowed "
                    f"(module '{top_level}' is not on the allowlist)"
                )
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        # Relative imports (``from . import x``) have no top-level module name
        # to validate, so reject them outright.
        if node.level and node.level > 0:
            self._fail("Relative imports are not allowed")
        elif not node.module:
            self._fail("Import statement could not be validated")
        else:
            top_level = node.module.split(".")[0]
            if top_level not in ALLOWED_MODULES:
                self._fail(
                    f"Import from '{node.module}' is not allowed "
                    f"(module '{top_level}' is not on the allowlist)"
                )
            for alias in node.names:
                if alias.name in DANGEROUS_IO_ATTRS:
                    self._fail(
                        f"Import of '{alias.name}' from '{node.module}' is not allowed"
                    )
        self.generic_visit(node)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        # Block only the specific dunder attributes used for sandbox escapes,
        # e.g. obj.__class__.__bases__[0].__subclasses__().
        if node.attr in DANGEROUS_DUNDERS:
            self._fail(f"Access to dangerous attribute '{node.attr}' is not allowed")
        elif node.attr in DANGEROUS_IO_ATTRS:
            self._fail(
                f"File/network I/O via '{node.attr}' is not allowed; "
                "use the injected in-memory sheets"
            )
        self.generic_visit(node)

    def visit_Name(self, node: ast.Name) -> None:
        # Catches dangerous builtins used as plain names, e.g. eval(...),
        # exec(...), __import__('os'), getattr(obj, name).
        if node.id in DANGEROUS_BUILTINS:
            self._fail(f"Use of '{node.id}' is not allowed")
        self.generic_visit(node)


def check_code_safety(code: str) -> tuple[bool, Optional[str]]:
    """
    Statically analyse Python code and report whether it is safe to execute.

    Args:
        code: Python code string to validate.

    Returns:
        Tuple ``(is_safe, reason)``:
        - ``is_safe``: ``True`` when no violation was found.
        - ``reason``: ``None`` when safe, otherwise a human-readable
          explanation of the first violation found.

    Example:
        >>> check_code_safety("import pandas as pd")
        (True, None)
        >>> ok, reason = check_code_safety("import os")
        >>> ok
        False
    """
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        logger.warning(f"Code syntax error: {e}")
        return False, f"Invalid Python syntax: {e}"
    except Exception as e:
        logger.error(f"Unexpected error parsing code: {e}")
        return False, "Could not parse code"

    visitor = _SecurityVisitor()
    visitor.visit(tree)

    if not visitor.is_safe:
        logger.warning(f"Code rejected by security check: {visitor.reason}")
        return False, visitor.reason

    return True, None


def is_code_safe(code: str) -> bool:
    """
    Perform static analysis on Python code to detect unsafe patterns.

    This is a thin boolean wrapper around :func:`check_code_safety` and is kept
    for backward compatibility.

    Args:
        code: Python code string to validate.

    Returns:
        ``True`` if code appears safe, ``False`` otherwise.

    Example:
        >>> is_code_safe("import pandas as pd")
        True
        >>> is_code_safe("import os; os.system('rm -rf /')")
        False
    """
    safe, _ = check_code_safety(code)
    return safe


def validate_code_safety(code: str) -> Optional[SecurityViolationError]:
    """
    Validate code safety and return an error if unsafe, None if safe.

    Args:
        code: Python code string to validate.

    Returns:
        ``SecurityViolationError`` (including the specific reason) if code is
        unsafe, ``None`` otherwise.
    """
    safe, reason = check_code_safety(code)
    if not safe:
        return SecurityViolationError(
            f"Security violation detected: {reason}. Execution blocked."
        )
    return None
