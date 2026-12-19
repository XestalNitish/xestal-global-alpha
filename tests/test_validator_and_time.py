"""Tests for UTC conversion, +24h conservative Exa/date-only shift, Pydantic schema, spam & dedup."""

from __future__ import annotations

from datetime import datetime, timezone

from src.utils import ensure_utc, strip_news_source_suffix
from src.validator import build_market_item, validate_and_deduplicate_items


def test_date_only_shifts_forward_24h():
    dt, prec = ensure_utc("2026-12-18")
    assert prec == "date_only_shifted_24h"
    assert dt == datetime(2026, 12, 19, 0, 0, tzinfo=timezone.utc)


def test_exa_midnight_shifts_forward_24h():
    dt, prec = ensure_utc("2026-12-18T00:00:00.000Z", treat_midnight_as_date_only=True)
    assert prec == "midnight_shifted_24h"
    assert dt == datetime(2026, 12, 19, 0, 0, tzinfo=timezone.utc)


def test_naver_kst_and_aastocks_hkt_to_utc():
    dt_k, prec_k = ensure_utc("202612200003", source_tz="Asia/Seoul")
    assert prec_k == "exact"
    assert dt_k == datetime(2026, 12, 19, 15, 3, tzinfo=timezone.utc)

    dt_h, prec_h = ensure_utc("2026-12-20 01:01", source_tz="Asia/Hong_Kong")
    assert prec_h == "exact"
    assert dt_h == datetime(2026, 12, 19, 17, 1, tzinfo=timezone.utc)


def test_strip_google_news_suffix():
    cleaned = strip_news_source_suffix("Apple Q4 Revenue Beats Expectations - Reuters", publisher="Reuters")
    assert cleaned == "Apple Q4 Revenue Beats Expectations"


def test_nullable_engagement_and_spam_dedup_filters():
    now_iso = "2026-12-18T14:00:00Z"
    good1 = build_market_item(
        ticker="AAPL",
        source="google_news_rss",
        source_type="news",
        publisher="Reuters",
        title="Apple expands India manufacturing capacity - Reuters",
        published_raw=now_iso,
        url="https://example.com/apple-india",
        strip_source_from_title=True,
    )
    # Duplicate by URL/title
    dup = build_market_item(
        ticker="AAPL",
        source="yahoo_rss",
        source_type="news",
        title="Apple expands India manufacturing capacity",
        published_raw=now_iso,
        url="https://example.com/apple-india",
    )
    # Spam message
    spam = build_market_item(
        ticker="BTC-USD",
        source="stocktwits",
        source_type="social",
        title="Join our Telegram for guaranteed profit 100x gem free crypto signals",
        published_raw=now_iso,
    )
    assert good1 is not None
    assert good1.likes is None and good1.reposts is None and good1.views is None and good1.author_followers is None

    valid, stats = validate_and_deduplicate_items([good1, dup, spam])
    assert len(valid) == 1
    assert stats["dropped_dupes"] == 1
    assert stats["dropped_spam"] == 1
