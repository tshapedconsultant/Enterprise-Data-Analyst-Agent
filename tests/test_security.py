"""
Unit tests for the security module.

This module tests code validation and security checks to ensure
unsafe code patterns are properly detected and blocked.
"""

import pytest
from tools.security import (
    is_code_safe,
    check_code_safety,
    validate_code_safety,
    SecurityViolationError,
)


class TestCodeSafety:
    """Test suite for code safety validation."""
    
    def test_safe_code_imports_pandas(self, safe_code_samples):
        """Test that safe pandas imports are allowed."""
        code = "import pandas as pd"
        assert is_code_safe(code) is True
    
    def test_safe_code_basic_operations(self, safe_code_samples):
        """Test that basic mathematical operations are safe."""
        code = "x = 5 + 3; y = x * 2"
        assert is_code_safe(code) is True
    
    def test_safe_code_dataframe_operations(self, safe_code_samples):
        """Test that DataFrame operations are safe."""
        code = "df = pd.DataFrame({'a': [1, 2, 3]}); result = df.describe()"
        assert is_code_safe(code) is True
    
    def test_unsafe_code_import_os(self, unsafe_code_samples):
        """Test that os module import is blocked."""
        code = "import os"
        assert is_code_safe(code) is False
    
    def test_unsafe_code_import_sys(self, unsafe_code_samples):
        """Test that sys module import is blocked."""
        code = "import sys"
        assert is_code_safe(code) is False
    
    def test_unsafe_code_import_subprocess(self, unsafe_code_samples):
        """Test that subprocess module import is blocked."""
        code = "import subprocess"
        assert is_code_safe(code) is False
    
    def test_unsafe_code_eval(self, unsafe_code_samples):
        """Test that eval() usage is blocked."""
        code = "eval('malicious_code')"
        assert is_code_safe(code) is False
    
    def test_unsafe_code_exec(self, unsafe_code_samples):
        """Test that exec() usage is blocked."""
        code = "exec('dangerous_code')"
        assert is_code_safe(code) is False
    
    def test_unsafe_code_dunder_methods(self):
        """Test that dangerous dunder attribute access is blocked."""
        code = "obj.__class__"
        assert is_code_safe(code) is False
    
    def test_unsafe_code_open_function(self, unsafe_code_samples):
        """Test that open() function usage is blocked."""
        code = "open('/etc/passwd', 'r')"
        assert is_code_safe(code) is False
    
    def test_invalid_syntax_handled(self):
        """Test that invalid Python syntax is handled gracefully."""
        code = "def invalid syntax here"
        assert is_code_safe(code) is False
    
    def test_empty_code(self):
        """Test that empty code is considered safe."""
        code = ""
        # Empty code should parse but be safe
        assert is_code_safe(code) is True
    
    def test_validate_code_safety_returns_none_for_safe_code(self):
        """Test that validate_code_safety returns None for safe code."""
        code = "import pandas as pd"
        result = validate_code_safety(code)
        assert result is None
    
    def test_validate_code_safety_returns_error_for_unsafe_code(self):
        """Test that validate_code_safety returns error for unsafe code."""
        code = "import os"
        result = validate_code_safety(code)
        assert isinstance(result, SecurityViolationError)
        assert "Security violation" in str(result)
    
    def test_import_from_statement_blocked(self):
        """Test that 'from os import' statements are blocked."""
        code = "from os import system"
        assert is_code_safe(code) is False
    
    def test_nested_import_blocked(self):
        """Test that nested dangerous imports are blocked."""
        code = "from subprocess import call"
        assert is_code_safe(code) is False
    
    def test_multiple_safe_imports(self):
        """Test that multiple safe imports are allowed."""
        code = "import pandas as pd\nimport numpy as np\nimport matplotlib.pyplot as plt"
        assert is_code_safe(code) is True
    
    def test_mixed_safe_and_unsafe_imports(self):
        """Test that mixed imports are blocked if any unsafe."""
        code = "import pandas as pd\nimport os"
        assert is_code_safe(code) is False


class TestAllowlistBehavior:
    """Tests for the allowlist (whitelist) import strategy."""

    @pytest.mark.parametrize("module", [
        "numpy", "math", "statistics", "datetime", "json",
        "re", "collections", "itertools", "functools",
    ])
    def test_allowlisted_modules_permitted(self, module):
        """Modules on the allowlist should be importable."""
        assert is_code_safe(f"import {module}") is True

    @pytest.mark.parametrize("module", [
        "importlib", "ctypes", "pickle", "socket", "requests", "pty",
    ])
    def test_unknown_modules_rejected_by_default(self, module):
        """Modules not on the allowlist must fail closed, even if not in the
        old denylist (this is the key advantage of an allowlist)."""
        assert is_code_safe(f"import {module}") is False

    def test_submodule_of_allowlisted_is_permitted(self):
        """Submodules of an allowlisted package are allowed."""
        assert is_code_safe("import matplotlib.pyplot as plt") is True

    def test_from_import_allowlisted(self):
        """from <allowlisted> import ... is permitted."""
        assert is_code_safe("from collections import Counter") is True

    def test_relative_import_rejected(self):
        """Relative imports cannot be validated and are rejected."""
        assert is_code_safe("from . import secrets") is False


class TestDunderHandling:
    """Tests that dunder blocking is precise, not a blanket substring ban."""

    @pytest.mark.parametrize("code", [
        'if __name__ == "__main__":\n    x = 1',
        "n = len(df.__len__())",
        "items = df.__iter__()",
        "text = obj.__str__()",
        "size = obj.__sizeof__()",
    ])
    def test_benign_dunders_allowed(self, code):
        """Harmless dunder usage should no longer be over-blocked."""
        assert is_code_safe(code) is True

    @pytest.mark.parametrize("code", [
        "obj.__class__",
        "().__class__.__bases__",
        "x.__globals__",
        "obj.__subclasses__()",
        "().__class__.__bases__[0].__subclasses__()",
    ])
    def test_dangerous_dunders_blocked(self, code):
        """Reflection-based escape vectors are still blocked."""
        assert is_code_safe(code) is False

    def test_getattr_reflection_blocked(self):
        """getattr-based reflection is blocked via dangerous builtins."""
        assert is_code_safe("getattr(obj, '__class__')") is False


class TestCheckCodeSafetyReason:
    """Tests for the reason-returning check_code_safety helper."""

    def test_safe_code_returns_no_reason(self):
        ok, reason = check_code_safety("import pandas as pd")
        assert ok is True
        assert reason is None

    def test_unsafe_import_returns_reason(self):
        ok, reason = check_code_safety("import os")
        assert ok is False
        assert reason is not None
        assert "os" in reason

    def test_dangerous_builtin_returns_reason(self):
        ok, reason = check_code_safety("eval('1+1')")
        assert ok is False
        assert "eval" in reason

    def test_syntax_error_returns_reason(self):
        ok, reason = check_code_safety("def invalid syntax here")
        assert ok is False
        assert "syntax" in reason.lower()

