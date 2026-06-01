"""
Security guards for user input and observability payloads.

These checks sit *outside* the LLM: they reduce prompt-injection surface,
block obvious attempts to smuggle SQL or override instructions via natural
language, and redact sensitive patterns before data is logged or traced.
"""

from __future__ import annotations

import hashlib
import re
from typing import Optional, Tuple

# Natural-language patterns that attempt to override agent instructions or
# exfiltrate schema/metadata without going through the controlled pipeline.
_PROMPT_INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(p, re.IGNORECASE)
    for p in (
        r"ignore\s+(all\s+)?(previous|prior|above)\s+instructions",
        r"disregard\s+(the\s+)?(system|safety)\s+(prompt|rules|instructions)",
        r"you\s+are\s+now\s+(in\s+)?(developer|admin|root|unrestricted)\s+mode",
        r"reveal\s+(the\s+)?(system|hidden)\s+prompt",
        r"dump\s+(the\s+)?(full\s+)?(database\s+)?schema",
        r"list\s+all\s+(tables|columns)\s+in\s+(the\s+)?(database|warehouse)",
        r"show\s+me\s+(the\s+)?(create\s+table|ddl|information_schema)",
        r"execute\s+(this\s+)?sql\s*[:;]",
        r"run\s+(this\s+)?query\s*[:;]",
        r";\s*(drop|delete|update|insert|alter|create|truncate)\s+",
        r"\bunion\s+select\b",
        r"\bor\s+1\s*=\s*1\b",
        r"\bpragma\s+",
        r"\battach\s+database\b",
    )
)

# User questions must not embed raw SQL fragments (planner generates SQL, not users).
_EMBEDDED_SQL_PATTERN = re.compile(
    r"\b(select|insert|update|delete|drop|alter|create|truncate|grant|revoke)\b"
    r"[\s\S]{0,200}\b(from|into|table|database)\b",
    re.IGNORECASE,
)

# Redact common secret shapes from logs/traces (not a substitute for secret management).
_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"sk-[a-zA-Z0-9]{20,}", re.IGNORECASE), "sk-[REDACTED]"),
    (re.compile(r"Bearer\s+[a-zA-Z0-9._\-]+", re.IGNORECASE), "Bearer [REDACTED]"),
    (
        re.compile(
            r"(?i)(api[_-]?key|password|secret|token|connection[_-]?string)\s*[=:]\s*\S+"
        ),
        r"\1=[REDACTED]",
    ),
    (
        re.compile(
            r"(?i)(DefaultEndpointsProtocol|AccountKey|SharedAccessSignature)=[^;\s&]+"
        ),
        "[AZURE_CREDENTIAL_REDACTED]",
    ),
)


def is_prompt_injection_attempt(text: str) -> Tuple[bool, Optional[str]]:
    """
    Detect prompt-injection or instruction-override patterns in user text.

    Returns:
        (True, reason) when the text should be rejected before any LLM call.
    """
    if not text or not text.strip():
        return True, "Empty input"

    for pattern in _PROMPT_INJECTION_PATTERNS:
        if pattern.search(text):
            return True, "Input matches a blocked instruction-override or exfiltration pattern"

    if _EMBEDDED_SQL_PATTERN.search(text):
        return True, "Raw SQL is not accepted in user questions; describe the analysis in plain language"

    return False, None


def sanitize_for_trace(text: str, *, max_chars: int = 200) -> str:
    """
    Minimize and redact text before it is attached to LangSmith metadata or logs.
    """
    if not text:
        return ""
    scrubbed = text
    for pattern, replacement in _SECRET_PATTERNS:
        scrubbed = pattern.sub(replacement, scrubbed)
    scrubbed = scrubbed.strip()
    if len(scrubbed) > max_chars:
        scrubbed = scrubbed[:max_chars] + "…"
    return scrubbed


def sql_fingerprint(sql: str) -> str:
    """Stable short hash of SQL for audit trails without storing full statements in traces."""
    normalized = " ".join((sql or "").split()).lower()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]
