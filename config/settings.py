"""
Configuration module for Multi-Agent Data Analysis with LangGraph Governance.

This module contains all configuration constants, settings, and environment
variables used throughout the application.

SECURITY NOTE: All API keys are loaded from environment variables and never
hardcoded. Use a .env file for local development (not committed to git).
"""

import os
from typing import Final, Optional

# Try to load environment variables from .env file if python-dotenv is available
try:
    from dotenv import load_dotenv
    load_dotenv()  # Load .env file if it exists
except ImportError:
    # python-dotenv not installed, rely on system environment variables
    pass

# ============================================================================
# AGENT CONFIGURATION
# ============================================================================

# Maximum number of iterations before forcing workflow termination
MAX_ITERATIONS_DEFAULT: Final[int] = 10

# Number of messages to keep in conversation history (prevents token overflow)
MESSAGE_WINDOW: Final[int] = 8

# Valid agent names that can be routed by the supervisor
VALID_AGENTS: Final[set[str]] = {"Data_Analyst", "Business_Strategist", "FINISH"}

# ============================================================================
# LLM CONFIGURATION
# ============================================================================

# Default model to use for all agents
DEFAULT_MODEL: Final[str] = "gpt-4o"

# Temperature setting for LLM (0 = deterministic, higher = more creative)
LLM_TEMPERATURE: Final[float] = 0.0

# ============================================================================
# API CONFIGURATION
# ============================================================================

# API server host
# Use 127.0.0.1 for localhost-only access, or 0.0.0.0 for all interfaces
API_HOST: Final[str] = os.getenv("API_HOST", "127.0.0.1")

# API server port
API_PORT: Final[int] = int(os.getenv("API_PORT", "8000"))

# CORS allowed origins.
# Configurable via the CORS_ORIGINS env var (comma-separated). Defaults to the
# local dev origins the bundled web UI is served from. Avoid "*" in production:
# a wildcard origin cannot be safely combined with credentials.
_cors_env = os.getenv("CORS_ORIGINS", "").strip()
if _cors_env:
    CORS_ORIGINS: Final[list[str]] = [
        origin.strip() for origin in _cors_env.split(",") if origin.strip()
    ]
else:
    CORS_ORIGINS: Final[list[str]] = [
        "http://localhost:8000",
        "http://127.0.0.1:8000",
        "http://localhost:8080",
        "http://127.0.0.1:8080",
    ]

# Optional Bearer token for POST /run and POST /analyze-sql.
# Empty = local demo without auth. Set a long random value for any shared host.
API_TOKEN: Final[str] = os.getenv("API_TOKEN", "").strip()

# Sliding-window rate limit for mutating endpoints (per client IP).
API_RATE_LIMIT_PER_MINUTE: Final[int] = int(os.getenv("API_RATE_LIMIT_PER_MINUTE", "30"))

# Wall-clock budget for sandboxed pandas execution (seconds).
ANALYSIS_TIMEOUT_SECONDS: Final[float] = float(os.getenv("ANALYSIS_TIMEOUT_SECONDS", "5"))

# Only send Access-Control-Allow-Credentials when origins are explicitly listed.
# Browsers reject credentials together with a wildcard origin, and doing so
# would also be a security risk, so this is disabled whenever "*" is present.
CORS_ALLOW_CREDENTIALS: Final[bool] = "*" not in CORS_ORIGINS

# ============================================================================
# SECURITY CONFIGURATION
# ============================================================================
#
# The sandbox uses an *allowlist* (whitelist) strategy rather than a denylist
# (blacklist). A denylist is inherently fragile: every new dangerous module or
# trick (e.g. ``importlib``, ``ctypes``, ``pickle``) has to be remembered and
# added, and anything forgotten is implicitly allowed. With an allowlist, only
# the modules and behaviours we have explicitly vetted are permitted, so an
# unknown construct fails closed (is rejected) instead of slipping through.

# Modules that analysis code is allowed to import. Anything not listed here is
# rejected. Keep this scoped to libraries actually needed for data analysis.
ALLOWED_MODULES: Final[frozenset[str]] = frozenset({
    "pandas",
    "numpy",
    "math",
    "statistics",
    "decimal",
    "fractions",
    "random",
    "datetime",
    "calendar",
    "json",
    "re",
    "collections",
    "itertools",
    "functools",
    "operator",
    "scipy",
    "sklearn",
    "matplotlib",
    "seaborn",
    "plotly",
})

# Only the handful of "dunder" (double-underscore) attributes that enable
# sandbox escapes are blocked. The previous implementation rejected *any* code
# containing the substring ``__``, which also blocked harmless constructs such
# as ``df.__len__()`` or ``if __name__ == "__main__"``. By limiting the block
# to known escape vectors we stop the dangerous reflection tricks (walking the
# class hierarchy to reach ``os``/``subprocess``) without over-blocking.
DANGEROUS_DUNDERS: Final[frozenset[str]] = frozenset({
    "__class__",
    "__base__",
    "__bases__",
    "__mro__",
    "__subclasses__",
    "__subclasshook__",
    "__init_subclass__",
    "__globals__",
    "__builtins__",
    "__import__",
    "__loader__",
    "__spec__",
    "__code__",
    "__closure__",
    "__func__",
    "__self__",
    "__dict__",
    "__getattribute__",
    "__getattr__",
    "__setattr__",
    "__delattr__",
    "__reduce__",
    "__reduce_ex__",
    "__class_getitem__",
})

# Pandas / IO attributes that would let analysis code leave the in-memory sheets.
DANGEROUS_IO_ATTRS: Final[frozenset[str]] = frozenset({
    "read_csv",
    "read_fwf",
    "read_table",
    "read_json",
    "read_html",
    "read_xml",
    "read_excel",
    "read_hdf",
    "read_feather",
    "read_parquet",
    "read_orc",
    "read_sas",
    "read_spss",
    "read_sql",
    "read_sql_query",
    "read_sql_table",
    "read_gbq",
    "read_stata",
    "read_clipboard",
    "read_pickle",
    "to_csv",
    "to_pickle",
    "to_hdf",
    "to_sql",
    "to_gbq",
    "to_clipboard",
    "to_excel",
    "to_json",
    "to_html",
    "to_feather",
    "to_parquet",
})

# Builtin functions that allow arbitrary code execution, dynamic imports, file
# access or attribute reflection. These are blocked regardless of imports.
DANGEROUS_BUILTINS: Final[frozenset[str]] = frozenset({
    "eval",
    "exec",
    "compile",
    "open",
    "input",
    "__import__",
    "globals",
    "locals",
    "vars",
    "getattr",
    "setattr",
    "delattr",
    "memoryview",
    "breakpoint",
    "exit",
    "quit",
})

# Retained for backward compatibility. The allowlist above is now the primary
# control; this denylist is no longer required for the sandbox to be safe but
# is kept so existing imports of ``FORBIDDEN_MODULES`` keep working.
FORBIDDEN_MODULES: Final[set[str]] = {
    "os",
    "sys",
    "subprocess",
    "shutil",
    "socket",
    "eval",
    "exec",
    "compile",
    "open"
}

# ============================================================================
# API KEYS (SECURE - FROM ENVIRONMENT VARIABLES ONLY)
# ============================================================================

# OpenAI API key - REQUIRED for LLM functionality
# Set via environment variable: OPENAI_API_KEY
OPENAI_API_KEY: Final[Optional[str]] = os.getenv("OPENAI_API_KEY")

# Anthropic API key - Optional, for Claude models
# Set via environment variable: ANTHROPIC_API_KEY
ANTHROPIC_API_KEY: Final[Optional[str]] = os.getenv("ANTHROPIC_API_KEY")

# Google API key - Optional, for Gemini models
# Set via environment variable: GOOGLE_API_KEY
GOOGLE_API_KEY: Final[Optional[str]] = os.getenv("GOOGLE_API_KEY")


# ============================================================================
# API KEY VALIDATION
# ============================================================================

def validate_api_keys() -> tuple[bool, list[str]]:
    """
    Validate that required API keys are set.
    
    Returns:
        Tuple of (is_valid, missing_keys)
        - is_valid: True if all required keys are present
        - missing_keys: List of missing required key names
    """
    missing = []
    
    # OpenAI is required for default model
    if not OPENAI_API_KEY or OPENAI_API_KEY.strip().lower().startswith("your-"):
        missing.append("OPENAI_API_KEY")
    
    return len(missing) == 0, missing


# ============================================================================
# OBSERVABILITY (LANGSMITH)
# ============================================================================
#
# LangSmith tracing is auto-instrumented by LangChain/LangGraph: when the
# LANGCHAIN_TRACING_V2 environment variable is "true", every chain, agent, and
# tool call in a run is captured automatically. No code changes are required to
# turn it on - it is purely additive and driven by environment variables, so it
# is safe to leave disabled (the default) in environments without a key.
#
# ``load_dotenv()`` runs at the top of this module, so the LANGCHAIN_* variables
# are present in ``os.environ`` before any LangGraph workflow executes.

# Semantic version of the agent system, surfaced as audit metadata on traces.
AGENT_VERSION: Final[str] = os.getenv("AGENT_VERSION", "1.0.0")

# LangSmith project that traces are grouped under in the dashboard.
LANGCHAIN_PROJECT: Final[str] = os.getenv(
    "LANGCHAIN_PROJECT", "enterprise-data-analyst-agent"
)

# True when LangSmith tracing is enabled via environment configuration.
LANGSMITH_TRACING_ENABLED: Final[bool] = os.getenv(
    "LANGCHAIN_TRACING_V2", ""
).strip().lower() in {"true", "1", "yes"}

# ============================================================================
# LOGGING CONFIGURATION
# ============================================================================

# Logging level (DEBUG, INFO, WARNING, ERROR, CRITICAL)
LOG_LEVEL: Final[str] = os.getenv("LOG_LEVEL", "INFO")

