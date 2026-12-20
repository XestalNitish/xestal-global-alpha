"""Centralized, fail-safe secret resolver and redaction guard.

Precedence:
  1. `os.environ` (Docker `-e`, `--env-file`, CI, local `.env` loaded via python-dotenv)
  2. `st.secrets` (Streamlit Community Cloud `Settings -> Secrets` / local `.streamlit/secrets.toml`)
  3. `default` (never crashes when `streamlit` or `secrets.toml` is absent)

Security guarantees:
  - `mask_secret_status(keys)` returns ONLY boolean availability and non-sensitive
    source tags (`env` | `streamlit_secrets` | `missing`) — NEVER prefixes, lengths, or values.
  - `redact_sensitive_text()` and `RedactingLogFilter` scrub known secret values,
    auth headers, query tokens, and provider key patterns from logs and UI errors.
"""

from __future__ import annotations

import logging
import os
import re
import threading
from typing import Any, Dict, Iterable, Literal, Optional, Sequence, Tuple

_FILTER_GUARD = threading.local()

SecretSource = Literal["env", "streamlit_secrets", "missing"]

MANAGED_CONFIG_KEYS: Tuple[str, ...] = (
    "APIFY_TOKEN",
    "EXA_API_KEY",
    "APIFY_ACTOR_ID",
    "APIFY_PROXY_GROUP",
    "APIFY_FALLBACK_ACTOR_ID",
    "SEC_USER_AGENT",
    "HF_HOME",
)

SENSITIVE_SECRET_KEYS: Tuple[str, ...] = ("APIFY_TOKEN", "EXA_API_KEY")

# Compiled regex redaction rules for headers, query params, and token formats
_REDACTION_PATTERNS: Tuple[Tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"apify_api_[A-Za-z0-9]{6,}"), "[REDACTED_APIFY_TOKEN]"),
    (re.compile(r"gh[pousr]_[A-Za-z0-9]{10,}"), "[REDACTED_GH_TOKEN]"),
    (re.compile(r"sk-[A-Za-z0-9_\-]{12,}"), "[REDACTED_API_KEY]"),
    (re.compile(r"(?i)(authorization\s*[:=]\s*bearer\s+)[^\s'\",;}\]]+"), r"\1[REDACTED]"),
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]{12,}"), r"\1[REDACTED]"),
    (re.compile(r"(?i)(x-api-key\s*[:=]\s*['\"]?)[^\s'\",;}\]]+"), r"\1[REDACTED]"),
    (
        re.compile(r"(?i)([?&](?:token|api_?key|access_?token|auth|secret)=)[^&\s'\"<>]+"),
        r"\1[REDACTED]",
    ),
    (
        re.compile(r"(?i)((?:api[_-]?key|apify_token|exa_api_key|access[_-]?token|secret|password)\s*[=:]\s*['\"]?)[^\s&'\",;}\]]+"),
        r"\1[REDACTED]",
    ),
)


def _read_streamlit_secret(key: str) -> Optional[str]:
    """Safely attempt reading `key` from `streamlit.secrets` without crashing outside Cloud/UI."""
    try:
        import streamlit as st  # local import keeps CLI/Docker fast when Streamlit unused
    except Exception:
        return None

    try:
        secrets_obj = getattr(st, "secrets", None)
        if secrets_obj is None:
            return None
        if key in secrets_obj:
            val = secrets_obj[key]
            if val is None:
                return None
            s = str(val).strip()
            return s if s else None
    except Exception:
        # Covers StreamlitSecretNotFoundError, FileNotFoundError, missing runtime, etc.
        return None
    return None


def resolve_secret_with_source(key: str, default: str = "") -> Tuple[str, SecretSource]:
    """Resolve config/secret key with precedence: `os.environ` -> `st.secrets` -> `default`."""
    env_raw = os.environ.get(key)
    if env_raw is not None:
        env_val = env_raw.strip()
        if env_val:
            return env_val, "env"

    st_val = _read_streamlit_secret(key)
    if st_val:
        return st_val, "streamlit_secrets"

    return default, "missing"


def get_secret(key: str, default: str = "") -> str:
    """Return secret/config value cleanly with `os.environ` -> `st.secrets` -> `default` precedence."""
    val, _ = resolve_secret_with_source(key, default=default)
    return val


def has_secret(key: str) -> bool:
    """Return True iff `key` resolves to a non-empty value from env or Streamlit secrets."""
    _, src = resolve_secret_with_source(key, default="")
    return src != "missing"


def mask_secret_status(
    keys: Sequence[str] = ("APIFY_TOKEN", "EXA_API_KEY", "APIFY_ACTOR_ID"),
) -> Dict[str, Dict[str, Any]]:
    """Return ONLY boolean availability and source tag — NEVER values, prefixes, or lengths."""
    status: Dict[str, Dict[str, Any]] = {}
    for k in keys:
        _, src = resolve_secret_with_source(k, default="")
        status[k] = {"available": src != "missing", "source": src}
    return status


def redact_sensitive_text(
    text: Any,
    extra_secrets: Iterable[Optional[str]] = (),
    *,
    include_streamlit_secrets: bool = True,
) -> str:
    """Scrub explicit secret values, currently loaded sensitive env/secret keys, and token patterns."""
    if text is None:
        return ""
    out = str(text)
    if not out:
        return ""

    # Gather explicit ephemeral/BYOK values + active sensitive keys from env/st.secrets
    candidates: list[str] = []
    for s in extra_secrets:
        if s and len(str(s)) >= 6:
            candidates.append(str(s))
    for k in SENSITIVE_SECRET_KEYS:
        if include_streamlit_secrets:
            val, src = resolve_secret_with_source(k, default="")
            if src != "missing" and len(val) >= 6:
                candidates.append(val)
        else:
            env_val = (os.environ.get(k) or "").strip()
            if len(env_val) >= 6:
                candidates.append(env_val)

    # Replace longer values first to prevent partial remnants
    for secret_val in sorted(set(candidates), key=len, reverse=True):
        out = out.replace(secret_val, "[REDACTED]")

    for pattern, replacement in _REDACTION_PATTERNS:
        out = pattern.sub(replacement, out)
    return out


class RedactingLogFilter(logging.Filter):
    """Logging filter that scrubs sensitive tokens from formatted log messages."""

    def __init__(self, extra_secrets: Iterable[Optional[str]] = ()) -> None:
        super().__init__()
        self._extra = tuple(s for s in extra_secrets if s and len(str(s)) >= 6)

    def filter(self, record: logging.LogRecord) -> bool:
        if getattr(_FILTER_GUARD, "active", False):
            return True
        _FILTER_GUARD.active = True
        try:
            rendered = record.getMessage()
            # Avoid reading st.secrets inside logging handler to prevent recursion/warnings;
            # Streamlit tokens are passed explicitly via extra_secrets when installing the filter.
            scrubbed = redact_sensitive_text(rendered, self._extra, include_streamlit_secrets=False)
            if scrubbed != rendered:
                record.msg = scrubbed
                record.args = ()
        except Exception:
            pass
        finally:
            _FILTER_GUARD.active = False
        return True


def install_log_redaction_filter(extra_secrets: Iterable[Optional[str]] = ()) -> None:
    """Attach a redacting filter idempotently to the root logger and its handlers."""
    root = logging.getLogger()
    # Keep a single up-to-date RedactingLogFilter per logger/handler
    root.filters = [f for f in root.filters if not isinstance(f, RedactingLogFilter)]
    filt = RedactingLogFilter(extra_secrets=extra_secrets)
    root.addFilter(filt)
    for handler in root.handlers:
        handler.filters = [f for f in handler.filters if not isinstance(f, RedactingLogFilter)]
        handler.addFilter(filt)
