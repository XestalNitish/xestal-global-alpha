"""Utility helpers: strict UTC normalization (+24h rule), retries, text cleanup, spam guard."""

from __future__ import annotations

import calendar
import hashlib
import html
import json
import os
import random
import re
import time
import uuid
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple, TypeVar
from zoneinfo import ZoneInfo

T = TypeVar("T")

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
_CASHTAG_RE = re.compile(r"\$[A-Za-z][A-Za-z0-9._]{0,9}")
_REPEAT_CHAR_RE = re.compile(r"(.)\1{6,}")
_DATE_ONLY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_NAVER_COMPACT_RE = re.compile(r"^\d{12}$")
_YMD_HM_RE = re.compile(r"^(\d{4})[-/](\d{2})[-/](\d{2})\s+(\d{2}):(\d{2})(?::(\d{2}))?$")
_COMPACT_NUM_RE = re.compile(r"^\s*([\d.,]+)\s*([KMBkmb]?)\s*$")
_URL_RE = re.compile(r"https?://\S+|www\.\S+", re.IGNORECASE)

_SPAM_PATTERNS = re.compile(
    r"(?:join (?:our|my) (?:telegram|discord|whatsapp)|"
    r"guaranteed (?:profit|returns?|gains?)|"
    r"100x gem|free crypto signals?|airdrop claim|"
    r"dm me for signals|pump and dump|promo code|"
    r"referral link|whatsapp\s*\+?\d{7,})",
    re.IGNORECASE,
)


def stable_id(*parts: str, length: int = 20) -> str:
    """Create a deterministic short SHA-256 ID from string parts."""
    payload = "|".join(str(p or "").strip().lower() for p in parts)
    return hashlib.sha256(payload.encode("utf-8", errors="ignore")).hexdigest()[:length]


def clean_text(raw: Optional[str]) -> str:
    """Decode HTML entities, strip tags, and collapse whitespace."""
    if not raw:
        return ""
    txt = html.unescape(str(raw))
    txt = _TAG_RE.sub(" ", txt)
    txt = html.unescape(txt)  # handle double-escaped entities like &amp;lt;
    txt = _WS_RE.sub(" ", txt).strip()
    return txt


def strip_news_source_suffix(title: str, publisher: Optional[str] = None) -> str:
    """Remove trailing ' - Publisher' boilerplate added by Google News RSS titles."""
    cleaned = clean_text(title)
    if not cleaned:
        return ""
    if publisher:
        pub = clean_text(publisher)
        for sep in (" - ", " | ", " — ", " – "):
            suffix = f"{sep}{pub}"
            if cleaned.endswith(suffix) and len(cleaned) > len(suffix) + 8:
                return cleaned[: -len(suffix)].strip()
    # Generic fallback for trailing short publisher tags
    parts = re.split(r"\s+-\s+", cleaned)
    if len(parts) >= 2 and 2 <= len(parts[-1]) <= 40 and len(" - ".join(parts[:-1])) >= 12:
        return " - ".join(parts[:-1]).strip()
    return cleaned


def normalize_title_key(title: str) -> str:
    """Normalized key for near-duplicate headline collapsing."""
    t = strip_news_source_suffix(title).lower()
    t = re.sub(r"[^\w\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af\u0900-\u097f]+", " ", t)
    return _WS_RE.sub(" ", t).strip()[:160]


def is_spam_or_flood(text: str) -> bool:
    """Lightweight deterministic spam / pump / boilerplate filter."""
    if not text:
        return True
    stripped = text.strip()
    if len(stripped) < 8:
        return True
    # Pure URLs or tiny text left after removing URLs
    without_urls = _URL_RE.sub("", stripped).strip()
    if len(without_urls) < 8:
        return True
    if _SPAM_PATTERNS.search(stripped):
        return True
    if len(_CASHTAG_RE.findall(stripped)) >= 6:
        return True
    if _REPEAT_CHAR_RE.search(stripped):
        return True
    return False


def parse_compact_count(raw: Any) -> Optional[int]:
    """Parse native counts like 3230, '3.23K', '1.4M' into int; return None when unavailable."""
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        if raw < 0:
            return None
        return int(round(raw))
    m = _COMPACT_NUM_RE.match(str(raw))
    if not m:
        return None
    num = float(m.group(1).replace(",", ""))
    mult = {"": 1, "K": 1_000, "M": 1_000_000, "B": 1_000_000_000}.get(m.group(2).upper(), 1)
    return int(round(num * mult))


def ensure_utc(
    value: Any,
    *,
    source_tz: Optional[str] = None,
    date_only_shift_hours: int = 24,
    treat_midnight_as_date_only: bool = False,
) -> Tuple[Optional[datetime], str]:
    """Parse diverse timestamp formats strictly to timezone-aware UTC.

    Anti-leakage rule:
      - Pure date-only values ('YYYY-MM-DD') are conservatively shifted forward by
        `date_only_shift_hours` (default +24h) so same-day information cannot leak
        into historical bars published earlier that day.
      - Optional `treat_midnight_as_date_only=True` applies the same +24h shift
        for midnight placeholders like Exa's 'YYYY-MM-DDT00:00:00.000Z'.

    Returns:
      (datetime_utc_or_None, precision_tag)
      precision_tag in {'exact', 'date_only_shifted_24h', 'midnight_shifted_24h', 'invalid'}
    """
    if value is None:
        return None, "invalid"

    tz = ZoneInfo(source_tz) if source_tz else timezone.utc

    # feedparser time.struct_time
    if isinstance(value, time.struct_time):
        ts = calendar.timegm(value)
        dt = datetime.fromtimestamp(ts, tz=timezone.utc)
        if treat_midnight_as_date_only and dt.hour == 0 and dt.minute == 0 and dt.second == 0:
            return dt + timedelta(hours=date_only_shift_hours), "midnight_shifted_24h"
        return dt, "exact"

    # Unix epoch int/float (seconds or milliseconds)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if value <= 0:
            return None, "invalid"
        sec = value / 1000.0 if value > 1e11 else float(value)
        return datetime.fromtimestamp(sec, tz=timezone.utc), "exact"

    # datetime object
    if isinstance(value, datetime):
        dt = value.replace(tzinfo=tz) if value.tzinfo is None else value
        dt_utc = dt.astimezone(timezone.utc)
        if treat_midnight_as_date_only and dt_utc.hour == 0 and dt_utc.minute == 0 and dt_utc.second == 0:
            return dt_utc + timedelta(hours=date_only_shift_hours), "midnight_shifted_24h"
        return dt_utc, "exact"

    s = str(value).strip()
    if not s:
        return None, "invalid"

    # Date-only YYYY-MM-DD
    if _DATE_ONLY_RE.match(s):
        dt = datetime.strptime(s, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        return dt + timedelta(hours=date_only_shift_hours), "date_only_shifted_24h"

    # Compact Naver KST timestamp: YYYYMMDDHHMM
    if _NAVER_COMPACT_RE.match(s):
        local_tz = ZoneInfo(source_tz or "Asia/Seoul")
        dt = datetime.strptime(s, "%Y%m%d%H%M").replace(tzinfo=local_tz)
        return dt.astimezone(timezone.utc), "exact"

    # Regional YYYY-MM-DD HH:MM[:SS] or YYYY/MM/DD HH:MM[:SS] (e.g. AAStocks HKT)
    m = _YMD_HM_RE.match(s)
    if m:
        yr, mo, dy, hr, mi, sc = (
            int(m.group(1)),
            int(m.group(2)),
            int(m.group(3)),
            int(m.group(4)),
            int(m.group(5)),
            int(m.group(6) or 0),
        )
        dt = datetime(yr, mo, dy, hr, mi, sc, tzinfo=tz)
        return dt.astimezone(timezone.utc), "exact"

    # ISO-8601 (handles 'Z', '+00:00', fractional seconds)
    try:
        iso_s = s[:-1] + "+00:00" if s.endswith("Z") else s
        dt = datetime.fromisoformat(iso_s)
        dt = dt.replace(tzinfo=tz) if dt.tzinfo is None else dt
        dt_utc = dt.astimezone(timezone.utc)
        if treat_midnight_as_date_only and dt_utc.hour == 0 and dt_utc.minute == 0 and dt_utc.second == 0:
            return dt_utc + timedelta(hours=date_only_shift_hours), "midnight_shifted_24h"
        return dt_utc, "exact"
    except ValueError:
        pass

    # RFC-2822 (RSS pubDate)
    try:
        dt = parsedate_to_datetime(s)
        dt = dt.replace(tzinfo=tz) if dt.tzinfo is None else dt
        dt_utc = dt.astimezone(timezone.utc)
        if treat_midnight_as_date_only and dt_utc.hour == 0 and dt_utc.minute == 0 and dt_utc.second == 0:
            return dt_utc + timedelta(hours=date_only_shift_hours), "midnight_shifted_24h"
        return dt_utc, "exact"
    except Exception:
        return None, "invalid"


def retry_call(
    fn: Callable[[], T],
    *,
    retries: int = 3,
    base_delay: float = 0.8,
    max_delay: float = 10.0,
    non_retryable_statuses: Tuple[int, ...] = (400, 401, 403, 404),
) -> T:
    """Execute `fn` with exponential backoff + jitter, respecting non-retryable HTTP errors."""
    last_exc: Optional[BaseException] = None
    for attempt in range(retries + 1):
        try:
            return fn()
        except Exception as exc:
            last_exc = exc
            resp = getattr(exc, "response", None)
            status = getattr(resp, "status_code", None)
            if status in non_retryable_statuses:
                raise
            if attempt >= retries:
                raise
            delay = min(max_delay, base_delay * (2 ** attempt)) * random.uniform(0.75, 1.25)
            time.sleep(delay)
    raise last_exc  # pragma: no cover


def make_run_slug(tickers: list[str], interval: str, horizon: int) -> str:
    """Generate a unique, collision-proof, filesystem-safe run slug."""
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%SZ")
    joined = "_".join(re.sub(r"[^A-Za-z0-9]+", "", t.upper())[:8] for t in tickers[:4])
    if len(tickers) > 4:
        joined += f"_plus{len(tickers) - 4}"
    nonce = uuid.uuid4().hex[:4]
    return f"{ts}_{interval}_h{horizon}_{joined or 'run'}_{nonce}"


def sanitize_http_url(raw: Optional[str]) -> Optional[str]:
    """Allow strictly http:// or https:// URLs (blocks javascript:/data: XSS vectors)."""
    if not raw:
        return None
    u = str(raw).strip()
    if u.lower().startswith(("http://", "https://")):
        return u
    return None


def redact_secrets(text: str, secrets: tuple[Optional[str], ...] = ()) -> str:
    """Scrub known secret tokens and common API key patterns from logs/errors."""
    if not text:
        return ""
    out = str(text)
    for sec in secrets:
        if sec and len(sec) >= 6:
            out = out.replace(sec, "[REDACTED]")
    out = re.sub(r"apify_api_[A-Za-z0-9]{8,}", "[REDACTED_APIFY_TOKEN]", out)
    out = re.sub(r"gh[pousr]_[A-Za-z0-9]{12,}", "[REDACTED_GH_TOKEN]", out)
    out = re.sub(r"Bearer\s+[A-Za-z0-9._\-]{16,}", "Bearer [REDACTED]", out, flags=re.IGNORECASE)
    return out


def safe_mask_secret(value: Optional[str]) -> str:
    """Mask any secret token safely for logs."""
    return "<configured>" if value else "<unset>"


def write_json(path: Path, payload: Any) -> None:
    """Atomically write JSON so concurrent UI readers never observe partial files."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex[:6]}.tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    os.replace(tmp, path)


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))
