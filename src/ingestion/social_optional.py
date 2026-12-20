"""Optional plug-in ingestion hooks: custom Apify Actor, cheerio-scraper fallback, and Exa.ai.

CRITICAL GUARANTEES:
  - Core pipeline works 100% FREE with zero keys.
  - Missing keys or disabled flags skip gracefully with clear status metadata.
  - NEVER logs or prints real tokens.
  - Exa.ai date-only / midnight timestamps always receive conservative +24h shift.
  - Tags `source_tier` honestly: "Social+News" only if verified social items were ingested.
"""

from __future__ import annotations

import logging
import urllib.parse
from typing import Dict, List, Tuple

import httpx

from src.config import CACHE_DIR, Settings
from src.secrets_helper import redact_sensitive_text
from src.utils import parse_compact_count, read_json, retry_call, write_json
from src.validator import MarketItem, ResolvedAsset, build_market_item

logger = logging.getLogger(__name__)


def _apify_actor_slug_for_api(actor_id: str) -> str:
    """Apify REST API uses `username~actor-name` for slugged actor IDs."""
    return actor_id.strip().replace("/", "~")


def fetch_custom_apify_actor(
    assets: List[ResolvedAsset],
    settings: Settings,
    *,
    timeout: float = 120.0,
) -> Tuple[List[MarketItem], str]:
    """Run user's deployed custom Apify Actor synchronously and return dataset items."""
    if not settings.apify_token:
        return [], "skipped_no_token"
    actor_id = settings.apify_actor_id
    if not actor_id:
        return [], "skipped_no_actor_id"

    api_actor = _apify_actor_slug_for_api(actor_id)
    url = f"https://api.apify.com/v2/acts/{api_actor}/run-sync-get-dataset-items"
    payload = {
        "tickers": [a.ticker for a in assets],
        "enableStocktwits": True,
        "enableTelegram": True,
        "telegramChannels": ["cointelegraph", "WatcherGuru"],
        "enableNaverNews": True,
        "enableAastocks": True,
        "enableDaumProbe": True,
        "maxItemsPerSource": 25,
        "useProxy": settings.apify_proxy_group != "NONE",
        "proxyGroup": settings.apify_proxy_group,
    }
    headers = {
        "Authorization": f"Bearer {settings.apify_token}",
        "Content-Type": "application/json",
    }

    try:
        with httpx.Client(timeout=timeout, follow_redirects=True) as client:
            r = retry_call(
                lambda: client.post(url, headers=headers, json=payload),
                retries=2,
                base_delay=2.0,
            )
            r.raise_for_status()
            rows = r.json()
    except Exception as exc:
        resp = getattr(exc, "response", None)
        code = getattr(resp, "status_code", None)
        logger.warning("Custom Apify Actor call failed: %s (status=%s)", type(exc).__name__, code)
        return [], f"error:{type(exc).__name__}" + (f"_{code}" if code else "")

    if not isinstance(rows, list):
        return [], "invalid_response_format"

    cache_file = CACHE_DIR / "apify" / "cumulative_items.json"
    cached_rows: Dict[str, dict] = {}
    if cache_file.exists():
        try:
            for c_row in read_json(cache_file):
                if isinstance(c_row, dict) and c_row.get("item_id"):
                    cached_rows[str(c_row["item_id"])] = c_row
        except Exception:
            pass

    fresh_count = 0
    for row in rows:
        if not isinstance(row, dict):
            continue
        rid = str(row.get("item_id") or "")
        if rid:
            cached_rows[rid] = row
            fresh_count += 1

    # Persist bounded cumulative archive so KV-deduped delta runs never drop prior Apify history
    all_rows = list(cached_rows.values())[-5000:]
    if fresh_count > 0:
        write_json(cache_file, all_rows)

    requested_tickers = {a.ticker.upper() for a in assets}
    items: List[MarketItem] = []
    for row in all_rows:
        tk = str(row.get("ticker") or "").upper()
        if tk not in requested_tickers:
            continue
        src = str(row.get("source") or "apify_actor")
        stype = str(row.get("source_type") or "news")
        if stype not in ("news", "filing", "social"):
            stype = "news"
        mi = build_market_item(
            ticker=tk,
            source=src,
            source_type=stype,  # type: ignore[arg-type]
            publisher=row.get("publisher"),
            title=str(row.get("title") or ""),
            text=str(row.get("text") or row.get("title") or ""),
            url=row.get("url"),
            published_raw=row.get("published_utc"),
            treat_midnight_as_date_only=True,
            language_hint=row.get("language_hint"),
            author_handle=row.get("author_handle"),
            likes=parse_compact_count(row.get("likes")),
            reposts=parse_compact_count(row.get("reposts")),
            views=parse_compact_count(row.get("views")),
            comments=parse_compact_count(row.get("comments")),
            author_followers=parse_compact_count(row.get("author_followers")),
            crowd_sentiment=row.get("crowd_sentiment"),
        )
        if mi:
            items.append(mi)
    return items, f"ok:delta={fresh_count},total={len(items)}"


def fetch_apify_cheerio_fallback(
    assets: List[ResolvedAsset],
    settings: Settings,
    *,
    timeout: float = 90.0,
) -> Tuple[List[MarketItem], str]:
    """Optional fallback using `apify/cheerio-scraper` when custom APIFY_ACTOR_ID is unset."""
    if not settings.apify_token:
        return [], "skipped_no_token"
    api_actor = _apify_actor_slug_for_api(settings.apify_fallback_actor_id)
    url = f"https://api.apify.com/v2/acts/{api_actor}/run-sync-get-dataset-items"
    # Keep cheerio fallback strictly minimal & public-feed oriented (Google News RSS XML)
    start_urls = [
        {
            "url": (
                "https://news.google.com/rss/search?"
                + urllib.parse.urlencode({"q": f"{a.ticker} stock", "hl": a.gn_hl, "gl": a.gn_gl, "ceid": a.gn_ceid})
            ),
            "userData": {"ticker": a.ticker},
        }
        for a in assets
    ]
    page_function = """
    async function pageFunction(context) {
        const { $, request } = context;
        const ticker = request.userData.ticker;
        const out = [];
        $('item').slice(0, 10).each((_, el) => {
            out.push({
                ticker,
                title: $(el).find('title').text().trim(),
                url: $(el).find('link').text().trim(),
                published_utc: $(el).find('pubDate').text().trim(),
                publisher: $(el).find('source').text().trim() || 'Google News'
            });
        });
        return out;
    }
    """
    payload = {
        "startUrls": start_urls,
        "pageFunction": page_function,
        "maxRequestsPerCrawl": len(start_urls),
    }
    headers = {
        "Authorization": f"Bearer {settings.apify_token}",
        "Content-Type": "application/json",
    }
    try:
        with httpx.Client(timeout=timeout, follow_redirects=True) as client:
            r = retry_call(
                lambda: client.post(url, headers=headers, json=payload),
                retries=1,
                base_delay=2.0,
            )
            r.raise_for_status()
            rows = r.json()
    except Exception as exc:
        resp = getattr(exc, "response", None)
        code = getattr(resp, "status_code", None)
        safe_exc = redact_sensitive_text(exc, (settings.apify_token, settings.exa_api_key))
        logger.warning("Apify cheerio fallback failed (status=%s): %s", code, safe_exc)
        return [], f"error:{type(exc).__name__}" + (f"_{code}" if code else "")

    items: List[MarketItem] = []
    if isinstance(rows, list):
        for row in rows:
            if not isinstance(row, dict):
                continue
            mi = build_market_item(
                ticker=str(row.get("ticker") or ""),
                source="apify_cheerio",
                source_type="news",
                publisher=row.get("publisher"),
                title=str(row.get("title") or ""),
                text=str(row.get("title") or ""),
                url=row.get("url"),
                published_raw=row.get("published_utc"),
                strip_source_from_title=True,
            )
            if mi:
                items.append(mi)
    return items, f"ok:{len(items)}"


def fetch_exa_news(
    assets: List[ResolvedAsset],
    settings: Settings,
    *,
    num_results: int = 10,
    timeout: float = 20.0,
) -> Tuple[List[MarketItem], str]:
    """Optional Exa.ai neural news search hook.

    Applies mandatory conservative +24h shift when Exa returns date-only or midnight timestamps!
    """
    if not settings.exa_api_key:
        return [], "skipped_no_key"

    headers = {
        "x-api-key": settings.exa_api_key,
        "Content-Type": "application/json",
    }
    items: List[MarketItem] = []
    with httpx.Client(timeout=timeout, follow_redirects=True) as client:
        for asset in assets:
            query = f"{asset.asset_name} {asset.ticker} stock news earnings" if not asset.is_crypto else f"{asset.asset_name} crypto market news"
            payload = {
                "query": query,
                "numResults": num_results,
                "useAutoprompt": True,
                "type": "neural",
                "contents": {"text": {"maxCharacters": 500}},
            }
            try:
                r = retry_call(
                    lambda p=payload: client.post("https://api.exa.ai/search", headers=headers, json=p),
                    retries=2,
                    base_delay=1.0,
                )
                r.raise_for_status()
                results = r.json().get("results") or []
            except Exception as exc:
                resp = getattr(exc, "response", None)
                code = getattr(resp, "status_code", None)
                safe_exc = redact_sensitive_text(exc, (settings.apify_token, settings.exa_api_key))
                logger.warning("Exa.ai query failed for %s (status=%s): %s", asset.ticker, code, safe_exc)
                continue

            for res in results:
                pub = res.get("publishedDate")
                if not pub:
                    continue
                mi = build_market_item(
                    ticker=asset.ticker,
                    source="exa",
                    source_type="news",
                    publisher="Exa.ai",
                    title=str(res.get("title") or ""),
                    text=str(res.get("text") or res.get("title") or ""),
                    url=res.get("url"),
                    published_raw=pub,
                    # CRITICAL anti-leakage guard for Exa date-only / midnight timestamps
                    treat_midnight_as_date_only=True,
                )
                if mi:
                    items.append(mi)
    return items, f"ok:{len(items)}"


def _load_cached_apify_items(assets: List[ResolvedAsset]) -> Tuple[List[MarketItem], str]:
    cache_file = CACHE_DIR / "apify" / "cumulative_items.json"
    if not cache_file.exists():
        return [], "cached_empty"
    try:
        all_rows = read_json(cache_file)
    except Exception:
        return [], "cached_read_error"
    requested_tickers = {a.ticker.upper() for a in assets}
    items: List[MarketItem] = []
    for row in all_rows:
        if not isinstance(row, dict):
            continue
        tk = str(row.get("ticker") or "").upper()
        if tk not in requested_tickers:
            continue
        src = str(row.get("source") or "apify_actor")
        stype = str(row.get("source_type") or "news")
        if stype not in ("news", "filing", "social"):
            stype = "news"
        mi = build_market_item(
            ticker=tk,
            source=src,
            source_type=stype,  # type: ignore[arg-type]
            publisher=row.get("publisher"),
            title=str(row.get("title") or ""),
            text=str(row.get("text") or row.get("title") or ""),
            url=row.get("url"),
            published_raw=row.get("published_utc"),
            treat_midnight_as_date_only=True,
            language_hint=row.get("language_hint"),
            author_handle=row.get("author_handle"),
            likes=parse_compact_count(row.get("likes")),
            reposts=parse_compact_count(row.get("reposts")),
            views=parse_compact_count(row.get("views")),
            comments=parse_compact_count(row.get("comments")),
            author_followers=parse_compact_count(row.get("author_followers")),
            crowd_sentiment=row.get("crowd_sentiment"),
        )
        if mi:
            items.append(mi)
    return items, f"cached:{len(items)}"


def collect_optional_sources(
    assets: List[ResolvedAsset],
    settings: Settings,
    *,
    mode: str = "live",
    use_apify: bool = False,
    use_exa: bool = False,
) -> Tuple[List[MarketItem], Dict[str, str]]:
    """Run requested optional plug-ins cleanly; obey mode='cached' (0 network calls / 0 credits)."""
    items: List[MarketItem] = []
    status: Dict[str, str] = {}

    if use_apify:
        if mode == "cached":
            got, st = _load_cached_apify_items(assets)
            items.extend(got)
            status["apify_cache"] = st
        elif not settings.apify_token:
            status["apify"] = "skipped_missing_APIFY_TOKEN"
        elif settings.apify_actor_id:
            got, st = fetch_custom_apify_actor(assets, settings)
            items.extend(got)
            status["apify_custom_actor"] = st
        else:
            got, st = fetch_apify_cheerio_fallback(assets, settings)
            items.extend(got)
            status["apify_cheerio_fallback"] = st
    else:
        status["apify"] = "disabled"

    if use_exa:
        if mode == "cached":
            status["exa"] = "skipped_cached_mode"
        elif not settings.exa_api_key:
            status["exa"] = "skipped_missing_EXA_API_KEY"
        else:
            got, st = fetch_exa_news(assets, settings)
            items.extend(got)
            status["exa"] = st
    else:
        status["exa"] = "disabled"

    return items, status


def determine_source_tier(items: List[MarketItem]) -> str:
    """Honest labeling: 'Social+News' only when verified social messages exist."""
    if any(m.source_type == "social" for m in items):
        return "Social+News"
    return "Free News-Only"
