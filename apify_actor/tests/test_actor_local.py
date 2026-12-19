"""Local 0-credit fixture tests for the custom Apify Actor scrapers & KV dedup state."""

from __future__ import annotations

import httpx

try:
    from apify_actor.src.scrapers import (
        apply_incremental_dedup,
        classify_http_error,
        parse_aastocks_html,
        parse_compact_views,
        parse_naver_news_payload,
        parse_stocktwits_payload,
        parse_telegram_channel_html,
        to_stocktwits_symbol,
    )
except ModuleNotFoundError:
    from src.scrapers import (
        apply_incremental_dedup,
        classify_http_error,
        parse_aastocks_html,
        parse_compact_views,
        parse_naver_news_payload,
        parse_stocktwits_payload,
        parse_telegram_channel_html,
        to_stocktwits_symbol,
    )


def test_stocktwits_symbol_mapping():
    assert to_stocktwits_symbol("AAPL") == "AAPL"
    assert to_stocktwits_symbol("BTC-USD") == "BTC.X"
    assert to_stocktwits_symbol("RELIANCE.NS") is None
    assert to_stocktwits_symbol("0700.HK") is None


def test_stocktwits_payload_keeps_unavailable_engagement_null():
    payload = {
        "messages": [
            {
                "id": 9001,
                "body": "$AAPL breaking out above key resistance!",
                "created_at": "2026-12-19T16:48:21Z",
                "user": {"username": "quantdev", "followers": 1983},
                "likes": {"total": 4},
                "entities": {"sentiment": {"basic": "Bullish"}},
            },
            {
                "id": 9002,
                "body": "$AAPL no likes or sentiment tag here.",
                "created_at": "2026-12-19T16:50:00Z",
                "user": {"username": "quietuser", "followers": 12},
                "entities": {"sentiment": None},
            },
        ]
    }
    rows = parse_stocktwits_payload("AAPL", payload)
    assert len(rows) == 2
    assert rows[0]["likes"] == 4
    assert rows[0]["author_followers"] == 1983
    assert rows[0]["crowd_sentiment"] == "bullish"
    assert rows[0]["reposts"] is None
    assert rows[0]["views"] is None
    assert rows[0]["comments"] is None
    assert rows[1]["likes"] is None
    assert rows[1]["crowd_sentiment"] is None


def test_telegram_html_parses_views_and_matches_ticker():
    sample_html = """
    <div class="tgme_widget_message_wrap">
      <div class="tgme_widget_message_text">Bitcoin BTC ETF inflows accelerate strongly today.</div>
      <span class="tgme_widget_message_views">3.23K</span>
      <a class="tgme_widget_message_date" href="https://t.me/cointelegraph/123">
        <time datetime="2026-12-19T15:17:16+00:00">15:17</time>
      </a>
    </div>
    """
    rows = parse_telegram_channel_html("cointelegraph", sample_html, ["BTC-USD", "AAPL"])
    assert len(rows) == 1
    assert rows[0]["ticker"] == "BTC-USD"
    assert rows[0]["views"] == 3230
    assert rows[0]["likes"] is None
    assert rows[0]["reposts"] is None
    assert parse_compact_views("1.5M") == 1_500_000


def test_naver_kst_converts_to_utc():
    payload = [
        {
            "total": 1,
            "items": [
                {
                    "id": "6290000563451",
                    "officeId": "629",
                    "articleId": "0000563451",
                    "officeName": "더팩트",
                    "datetime": "202612200003",  # KST (UTC+9) -> 2026-12-19T15:03:00Z
                    "title": "삼성전자 내년 사업 점검",
                    "body": "삼성전자 글로벌전략회의 시작",
                }
            ],
        }
    ]
    rows = parse_naver_news_payload("005930.KS", payload)
    assert len(rows) == 1
    assert rows[0]["published_utc"] == "2026-12-19T15:03:00Z"
    assert rows[0]["language_hint"] == "ko"
    assert rows[0]["likes"] is None


def test_aastocks_hkt_converts_to_utc():
    sample_html = """
    <div>
      <div class="newshead4">
        <a href="/en/stocks/analysis/stock-aafn-con/00700/AAFN/NOW.1560440/hk-stock-news">Tencent AI revenue jumps in latest quarter</a>
      </div>
      <div class="newstime4">
        <script>document.write(ConvertToLocalTime({dt:'2026/12/20 01:01'}));</script>
      </div>
      <div>Recommend 19 Positive 31 Negative 12 Tencent posted strong growth.</div>
    </div>
    """
    rows = parse_aastocks_html("0700.HK", sample_html, lang="en")
    assert len(rows) == 1
    # 01:01 HKT (UTC+8) -> 17:01 UTC previous day
    assert rows[0]["published_utc"] == "2026-12-19T17:01:00Z"
    assert rows[0]["source"] == "aastocks_en"
    assert rows[0]["likes"] == 19
    assert rows[0]["crowd_sentiment"] == "bullish"
    assert rows[0]["reposts"] is None
    assert rows[0]["views"] is None


def test_incremental_kv_dedup():
    items = [{"item_id": "a"}, {"item_id": "b"}, {"item_id": "c"}]
    fresh, state = apply_incremental_dedup(items, ["a", "z"], max_seen_state=10)
    assert [i["item_id"] for i in fresh] == ["b", "c"]
    assert state == ["a", "z", "b", "c"]


def test_error_classification():
    req = httpx.Request("GET", "https://example.com")
    r429 = httpx.Response(429, request=req)
    assert classify_http_error(httpx.HTTPStatusError("rate", request=req, response=r429)) == "RATE_LIMIT_429"
    r403 = httpx.Response(403, request=req)
    assert classify_http_error(httpx.HTTPStatusError("blocked", request=req, response=r403)) == "BLOCKED_403"
