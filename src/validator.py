"""Pydantic v2 schemas enforcing strict UTC timestamps, clean text, and honest nullable engagement."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Literal, Optional, Sequence, Tuple

from pydantic import BaseModel, ConfigDict, Field, field_validator

from src.utils import (
    clean_text,
    ensure_utc,
    is_spam_or_flood,
    normalize_title_key,
    stable_id,
    strip_news_source_suffix,
)


class ResolvedAsset(BaseModel):
    """Canonical metadata for a resolved global stock, ETF, or crypto pair."""

    model_config = ConfigDict(extra="ignore")

    raw_input: str
    ticker: str
    asset_name: str
    exchange: str
    exchange_label: str
    country: str
    currency: str
    timezone: str
    benchmark_index: str
    quote_type: str = "EQUITY"
    is_crypto: bool = False
    gn_hl: str = "en-US"
    gn_gl: str = "US"
    gn_ceid: str = "US:en"
    gn_local_hl: Optional[str] = None
    gn_local_gl: Optional[str] = None
    gn_local_ceid: Optional[str] = None
    resolution_note: str = "direct"


class MarketItem(BaseModel):
    """Single validated news, regulatory filing, or social message.

    Engagement fields MUST remain None when the upstream source does not natively expose them.
    """

    model_config = ConfigDict(extra="ignore")

    item_id: str
    ticker: str
    source: str
    source_type: Literal["news", "filing", "social"]
    publisher: Optional[str] = None
    title: str
    text: str
    url: Optional[str] = None
    published_utc: datetime
    timestamp_precision: Literal[
        "exact",
        "date_only_shifted_24h",
        "midnight_shifted_24h",
    ] = "exact"
    language_hint: Optional[str] = None
    author_handle: Optional[str] = None

    # Strictly nullable native engagement fields (ZERO fabrication)
    likes: Optional[int] = Field(default=None, ge=0)
    reposts: Optional[int] = Field(default=None, ge=0)
    views: Optional[int] = Field(default=None, ge=0)
    comments: Optional[int] = Field(default=None, ge=0)
    author_followers: Optional[int] = Field(default=None, ge=0)
    crowd_sentiment: Optional[Literal["bullish", "bearish", "neutral"]] = None

    @field_validator("ticker")
    @classmethod
    def _upper_ticker(cls, v: str) -> str:
        s = v.strip().upper()
        if not s:
            raise ValueError("ticker cannot be empty")
        return s

    @field_validator("title")
    @classmethod
    def _clean_title(cls, v: str) -> str:
        return clean_text(v)[:400]

    @field_validator("text")
    @classmethod
    def _clean_body(cls, v: str) -> str:
        return clean_text(v)[:2000]

    @field_validator("published_utc", mode="before")
    @classmethod
    def _force_utc(cls, v: Any) -> datetime:
        if isinstance(v, datetime):
            if v.tzinfo is None:
                return v.replace(tzinfo=timezone.utc)
            return v.astimezone(timezone.utc)
        dt, _ = ensure_utc(v)
        if dt is None:
            raise ValueError(f"Unparseable published_utc timestamp: {v!r}")
        return dt

    @field_validator("url")
    @classmethod
    def _sanitize_url(cls, v: Optional[str]) -> Optional[str]:
        if not v:
            return None
        u = v.strip()
        if u.startswith(("http://", "https://")):
            return u
        return None


def build_market_item(
    *,
    ticker: str,
    source: str,
    source_type: Literal["news", "filing", "social"],
    title: str,
    text: Optional[str] = None,
    published_raw: Any,
    source_tz: Optional[str] = None,
    treat_midnight_as_date_only: bool = False,
    publisher: Optional[str] = None,
    url: Optional[str] = None,
    language_hint: Optional[str] = None,
    author_handle: Optional[str] = None,
    likes: Optional[int] = None,
    reposts: Optional[int] = None,
    views: Optional[int] = None,
    comments: Optional[int] = None,
    author_followers: Optional[int] = None,
    crowd_sentiment: Optional[str] = None,
    strip_source_from_title: bool = False,
) -> Optional[MarketItem]:
    """Safely construct a validated MarketItem applying UTC + conservative +24h shift."""
    dt_utc, precision = ensure_utc(
        published_raw,
        source_tz=source_tz,
        date_only_shift_hours=24,
        treat_midnight_as_date_only=treat_midnight_as_date_only,
    )
    if dt_utc is None or precision == "invalid":
        return None

    t_clean = strip_news_source_suffix(title, publisher) if strip_source_from_title else clean_text(title)
    b_clean = clean_text(text) if text else t_clean
    if not t_clean and b_clean:
        t_clean = b_clean[:180]
    if not t_clean:
        return None

    norm_crowd: Optional[Literal["bullish", "bearish", "neutral"]] = None
    if crowd_sentiment:
        cs = str(crowd_sentiment).strip().lower()
        if cs in ("bullish", "positive", "buy"):
            norm_crowd = "bullish"
        elif cs in ("bearish", "negative", "sell"):
            norm_crowd = "bearish"
        elif cs == "neutral":
            norm_crowd = "neutral"

    iid = stable_id(ticker, source, url or "", normalize_title_key(t_clean), dt_utc.strftime("%Y%m%d%H"))
    return MarketItem(
        item_id=iid,
        ticker=ticker,
        source=source,
        source_type=source_type,
        publisher=clean_text(publisher) or None if publisher else None,
        title=t_clean,
        text=b_clean,
        url=url,
        published_utc=dt_utc,
        timestamp_precision=precision,  # type: ignore[arg-type]
        language_hint=language_hint,
        author_handle=clean_text(author_handle) or None if author_handle else None,
        likes=likes,
        reposts=reposts,
        views=views,
        comments=comments,
        author_followers=author_followers,
        crowd_sentiment=norm_crowd,
    )


def validate_and_deduplicate_items(
    raw_items: Sequence[MarketItem | Dict[str, Any]],
    *,
    max_per_author_per_day: int = 5,
    drop_future_grace_minutes: int = 120,
) -> Tuple[List[MarketItem], Dict[str, int]]:
    """Validate via Pydantic v2, filter spam/flood/future glitches, and deduplicate."""
    now_cutoff = datetime.now(timezone.utc).timestamp() + drop_future_grace_minutes * 60
    stats = {
        "raw_count": len(raw_items),
        "valid_count": 0,
        "dropped_invalid": 0,
        "dropped_spam": 0,
        "dropped_future": 0,
        "dropped_dupes": 0,
        "dropped_author_flood": 0,
    }
    seen_ids: set[str] = set()
    seen_urls: set[str] = set()
    seen_titles: set[Tuple[str, str]] = set()
    author_day_counts: Dict[Tuple[str, str, str], int] = {}
    cleaned: List[MarketItem] = []

    for entry in raw_items:
        try:
            item = entry if isinstance(entry, MarketItem) else MarketItem.model_validate(entry)
        except Exception:
            stats["dropped_invalid"] += 1
            continue

        if item.published_utc.timestamp() > now_cutoff:
            stats["dropped_future"] += 1
            continue

        if item.source_type != "filing" and is_spam_or_flood(f"{item.title} {item.text}"):
            stats["dropped_spam"] += 1
            continue

        tkey = normalize_title_key(item.title)
        title_dedup = (item.ticker, tkey)
        url_key = f"{item.ticker}|{item.url}" if item.url else ""

        if item.item_id in seen_ids or (url_key and url_key in seen_urls) or (tkey and title_dedup in seen_titles):
            stats["dropped_dupes"] += 1
            continue

        if item.source_type == "social" and item.author_handle:
            day_str = item.published_utc.strftime("%Y-%m-%d")
            ak = (item.ticker, item.author_handle.lower(), day_str)
            cnt = author_day_counts.get(ak, 0)
            if cnt >= max_per_author_per_day:
                stats["dropped_author_flood"] += 1
                continue
            author_day_counts[ak] = cnt + 1

        seen_ids.add(item.item_id)
        if url_key:
            seen_urls.add(url_key)
        if tkey:
            seen_titles.add(title_dedup)
        cleaned.append(item)

    cleaned.sort(key=lambda x: x.published_utc)
    stats["valid_count"] = len(cleaned)
    return cleaned, stats
