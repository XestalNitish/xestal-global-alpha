"""100% Free zero-key news & regulatory filing ingestion.

Sources verified live in Phase 0:
  - yfinance Ticker.news (dual flat + nested `content` schema)
  - Yahoo Finance RSS (feeds.finance.yahoo.com)
  - Localized Google News RSS (feedparser, exchange/country/language tuned)
  - SEC EDGAR recent 8-K/10-Q/10-K filings for US equities (no key, honest User-Agent)
  - Cointelegraph RSS for crypto assets
  - HKEXnews official regulatory announcements RSS for .HK stocks
"""

from __future__ import annotations

import logging
import re
import time
import urllib.parse
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import feedparser
import httpx
import yfinance as yf

from src.config import CACHE_DIR, DEFAULT_SEC_USER_AGENT, DEFAULT_USER_AGENT
from src.utils import read_json, retry_call, write_json
from src.validator import MarketItem, ResolvedAsset, build_market_item

logger = logging.getLogger(__name__)

_SEC_CIK_CACHE: Optional[Dict[str, str]] = None
_RELEVANT_SEC_FORMS = {"8-K", "10-Q", "10-K", "6-K", "20-F"}


def _news_cache_path(ticker: str) -> Path:
    safe = ticker.replace("^", "IDX_").replace("/", "_")
    return CACHE_DIR / "news_free" / f"{safe}.json"


def _core_company_keyword(asset: ResolvedAsset) -> str:
    """Short clean keyword for localized news search queries."""
    name = asset.asset_name
    name = re.sub(
        r"\b(Inc\.?|Corp\.?|Corporation|Ltd\.?|Limited|PLC|Co\.?|Holdings?|Group|Class [A-Z]|USD)\b",
        "",
        name,
        flags=re.IGNORECASE,
    )
    name = re.sub(r"[^A-Za-z0-9\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af\s\-]", " ", name)
    name = re.sub(r"\s+", " ", name).strip()
    if asset.is_crypto:
        base = asset.ticker.split("-")[0]
        return f"{name} {base}".strip() if name and name.upper() != base else base
    return name or asset.ticker.split(".")[0]


def fetch_yfinance_news(asset: ResolvedAsset) -> List[MarketItem]:
    """Parse yfinance Ticker.news supporting both legacy flat and nested `content` schemas."""
    items: List[MarketItem] = []
    try:
        raw_list = retry_call(lambda: yf.Ticker(asset.ticker).news or [], retries=2, base_delay=0.7)
    except Exception as exc:
        logger.debug("yfinance news unavailable for %s: %s", asset.ticker, exc)
        return items

    for raw in raw_list:
        if not isinstance(raw, dict):
            continue
        content = raw.get("content") if isinstance(raw.get("content"), dict) else {}
        title = content.get("title") or raw.get("title") or ""
        summary = content.get("summary") or content.get("description") or raw.get("summary") or title
        provider = (
            (content.get("provider") or {}).get("displayName")
            if isinstance(content.get("provider"), dict)
            else None
        ) or raw.get("publisher")
        url_obj = content.get("clickThroughUrl") or content.get("canonicalUrl")
        url = (url_obj.get("url") if isinstance(url_obj, dict) else None) or raw.get("link")
        pub_raw = content.get("pubDate") or content.get("displayTime") or raw.get("providerPublishTime")

        mi = build_market_item(
            ticker=asset.ticker,
            source="yfinance_news",
            source_type="news",
            publisher=provider,
            title=str(title),
            text=str(summary),
            url=url,
            published_raw=pub_raw,
        )
        if mi:
            items.append(mi)
    return items


def fetch_yahoo_rss(asset: ResolvedAsset, *, timeout: float = 10.0) -> List[MarketItem]:
    """Fetch Yahoo Finance ticker RSS feed."""
    items: List[MarketItem] = []
    url = (
        f"https://feeds.finance.yahoo.com/rss/2.0/headline"
        f"?s={urllib.parse.quote(asset.ticker)}&region=US&lang=en-US"
    )
    try:
        with httpx.Client(timeout=timeout, follow_redirects=True) as client:
            r = retry_call(
                lambda: client.get(url, headers={"User-Agent": DEFAULT_USER_AGENT}),
                retries=2,
                base_delay=0.6,
            )
            r.raise_for_status()
            feed = feedparser.parse(r.text)
    except Exception as exc:
        logger.debug("Yahoo RSS unavailable for %s: %s", asset.ticker, exc)
        return items

    for entry in feed.entries[:25]:
        mi = build_market_item(
            ticker=asset.ticker,
            source="yahoo_rss",
            source_type="news",
            publisher="Yahoo Finance",
            title=entry.get("title", ""),
            text=entry.get("summary", "") or entry.get("title", ""),
            url=entry.get("link"),
            published_raw=entry.get("published_parsed") or entry.get("published"),
        )
        if mi:
            items.append(mi)
    return items


def fetch_google_news_rss(
    asset: ResolvedAsset,
    *,
    max_items_per_query: int = 25,
    timeout: float = 12.0,
) -> List[MarketItem]:
    """Fetch localized Google News RSS feeds using feedparser."""
    kw = _core_company_keyword(asset)
    short_sym = asset.ticker.split(".")[0]
    if asset.is_crypto:
        queries = [(f"{kw} crypto", asset.gn_hl, asset.gn_gl, asset.gn_ceid)]
    elif asset.country == "India":
        queries = [(f"{kw} {short_sym} NSE stock", asset.gn_hl, asset.gn_gl, asset.gn_ceid)]
    elif asset.country == "Hong Kong":
        queries = [(f"{kw} {short_sym} HK stock", asset.gn_hl, asset.gn_gl, asset.gn_ceid)]
        if asset.gn_local_hl and asset.gn_local_gl and asset.gn_local_ceid:
            queries.append((f"{short_sym} 股價 OR {kw}", asset.gn_local_hl, asset.gn_local_gl, asset.gn_local_ceid))
    elif asset.country == "South Korea":
        queries = [(f"{kw} {short_sym} stock", asset.gn_hl, asset.gn_gl, asset.gn_ceid)]
        if asset.gn_local_hl and asset.gn_local_gl and asset.gn_local_ceid:
            queries.append((f"{short_sym} 주가 OR {kw}", asset.gn_local_hl, asset.gn_local_gl, asset.gn_local_ceid))
    else:
        queries = [(f"{short_sym} {kw} stock" if kw.upper() != short_sym else f"{short_sym} stock", asset.gn_hl, asset.gn_gl, asset.gn_ceid)]

    items: List[MarketItem] = []
    with httpx.Client(timeout=timeout, follow_redirects=True) as client:
        for q, hl, gl, ceid in queries:
            rss_url = (
                "https://news.google.com/rss/search?"
                + urllib.parse.urlencode({"q": q, "hl": hl, "gl": gl, "ceid": ceid})
            )
            try:
                time.sleep(0.9)
                r = retry_call(
                    lambda u=rss_url: client.get(u, headers={"User-Agent": DEFAULT_USER_AGENT}),
                    retries=2,
                    base_delay=1.2,
                )
                r.raise_for_status()
                feed = feedparser.parse(r.text)
            except Exception as exc:
                logger.debug("Google News RSS failed for %s (%s): %s", asset.ticker, q, exc)
                continue

            lang_hint = hl.split("-")[0].lower()
            for entry in feed.entries[:max_items_per_query]:
                src_obj = entry.get("source")
                publisher = src_obj.get("title") if isinstance(src_obj, dict) else None
                raw_title = entry.get("title", "")
                raw_summary = entry.get("summary", "") or raw_title
                mi = build_market_item(
                    ticker=asset.ticker,
                    source="google_news_rss",
                    source_type="news",
                    publisher=publisher or "Google News",
                    title=raw_title,
                    # Google News RSS descriptions duplicate the title + publisher; use clean title alone
                    text=raw_title,
                    url=entry.get("link"),
                    published_raw=entry.get("published_parsed") or entry.get("published"),
                    language_hint=lang_hint,
                    strip_source_from_title=True,
                )
                if mi:
                    items.append(mi)
    return items


def _load_sec_ticker_map(user_agent: str) -> Dict[str, str]:
    global _SEC_CIK_CACHE
    if _SEC_CIK_CACHE is not None:
        return _SEC_CIK_CACHE

    cache_file = CACHE_DIR / "sec_company_tickers.json"
    try:
        if cache_file.exists():
            data = read_json(cache_file)
        else:
            with httpx.Client(timeout=12.0, follow_redirects=True) as client:
                r = retry_call(
                    lambda: client.get(
                        "https://www.sec.gov/files/company_tickers.json",
                        headers={"User-Agent": user_agent, "Accept": "application/json"},
                    ),
                    retries=2,
                    base_delay=0.8,
                )
                r.raise_for_status()
                data = r.json()
                write_json(cache_file, data)
        mapping: Dict[str, str] = {}
        for row in data.values():
            sym = str(row.get("ticker") or "").upper()
            cik = str(row.get("cik_str") or "").zfill(10)
            if sym and cik.isdigit():
                mapping[sym] = cik
        _SEC_CIK_CACHE = mapping
        return mapping
    except Exception as exc:
        logger.debug("SEC CIK map fetch skipped: %s", exc)
        _SEC_CIK_CACHE = {}
        return {}


def fetch_sec_edgar_filings(
    asset: ResolvedAsset,
    *,
    user_agent: str = DEFAULT_SEC_USER_AGENT,
    max_filings: int = 8,
) -> List[MarketItem]:
    """Optional zero-key US regulatory filings hook (8-K, 10-Q, 10-K, 6-K, 20-F)."""
    if asset.country != "United States" or asset.is_crypto or asset.quote_type != "EQUITY":
        return []

    cik_map = _load_sec_ticker_map(user_agent)
    cik = cik_map.get(asset.ticker.upper())
    if not cik:
        return []

    url = f"https://data.sec.gov/submissions/CIK{cik}.json"
    try:
        with httpx.Client(timeout=12.0, follow_redirects=True) as client:
            r = retry_call(
                lambda: client.get(url, headers={"User-Agent": user_agent, "Accept": "application/json"}),
                retries=2,
                base_delay=0.8,
            )
            r.raise_for_status()
            recent = r.json().get("filings", {}).get("recent", {})
    except Exception as exc:
        logger.debug("SEC EDGAR submissions failed for %s: %s", asset.ticker, exc)
        return []

    forms = recent.get("form") or []
    filing_dates = recent.get("filingDate") or []
    accept_dts = recent.get("acceptanceDateTime") or []
    accessions = recent.get("accessionNumber") or []
    docs = recent.get("primaryDocument") or []
    descs = recent.get("primaryDocDescription") or []

    items: List[MarketItem] = []
    cik_int = str(int(cik))
    for i, form in enumerate(forms):
        if form not in _RELEVANT_SEC_FORMS:
            continue
        acc = accessions[i] if i < len(accessions) else ""
        doc = docs[i] if i < len(docs) else ""
        desc = descs[i] if i < len(descs) else ""
        # Prefer exact UTC acceptanceDateTime; fallback to date-only filingDate (+24h shift applied!)
        pub_raw = accept_dts[i] if (i < len(accept_dts) and accept_dts[i]) else (filing_dates[i] if i < len(filing_dates) else None)
        acc_clean = acc.replace("-", "")
        filing_url = (
            f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{acc_clean}/{doc}"
            if (acc_clean and doc)
            else None
        )
        title = f"{asset.ticker} SEC Form {form} filing" + (f" ({desc})" if desc else "")
        mi = build_market_item(
            ticker=asset.ticker,
            source="sec_edgar",
            source_type="filing",
            publisher="SEC EDGAR",
            title=title,
            text=f"{asset.asset_name} submitted regulatory filing Form {form}. {desc}".strip(),
            url=filing_url,
            published_raw=pub_raw,
            language_hint="en",
        )
        if mi:
            items.append(mi)
        if len(items) >= max_filings:
            break
    return items


def fetch_cointelegraph_rss(assets: List[ResolvedAsset], *, timeout: float = 10.0) -> List[MarketItem]:
    """Match Cointelegraph RSS headlines to requested crypto assets (1 single HTTP request)."""
    crypto_assets = [a for a in assets if a.is_crypto]
    if not crypto_assets:
        return []

    try:
        with httpx.Client(timeout=timeout, follow_redirects=True) as client:
            r = retry_call(
                lambda: client.get("https://cointelegraph.com/rss", headers={"User-Agent": DEFAULT_USER_AGENT}),
                retries=2,
                base_delay=0.7,
            )
            r.raise_for_status()
            feed = feedparser.parse(r.text)
    except Exception as exc:
        logger.debug("Cointelegraph RSS unavailable: %s", exc)
        return []

    items: List[MarketItem] = []
    for entry in feed.entries[:40]:
        title = entry.get("title", "")
        summary = entry.get("summary", "") or title
        haystack = f"{title} {summary}".upper()
        for asset in crypto_assets:
            base = asset.ticker.split("-")[0].upper()
            cname = asset.asset_name.replace(" USD", "").strip().upper()
            if re.search(rf"\b{re.escape(base)}\b", haystack) or (len(cname) >= 4 and cname in haystack):
                mi = build_market_item(
                    ticker=asset.ticker,
                    source="cointelegraph_rss",
                    source_type="news",
                    publisher="Cointelegraph",
                    title=title,
                    text=summary,
                    url=entry.get("link"),
                    published_raw=entry.get("published_parsed") or entry.get("published"),
                    language_hint="en",
                )
                if mi:
                    items.append(mi)
    return items


def fetch_hkex_rss(assets: List[ResolvedAsset], *, timeout: float = 12.0) -> List[MarketItem]:
    """Match HKEXnews official regulatory announcements RSS to requested .HK equities."""
    hk_assets = [a for a in assets if a.ticker.endswith(".HK")]
    if not hk_assets:
        return []

    url = "https://www.hkex.com.hk/Services/RSS-Feeds/regulatory-announcements?sc_lang=en"
    try:
        with httpx.Client(timeout=timeout, follow_redirects=True) as client:
            r = retry_call(
                lambda: client.get(url, headers={"User-Agent": DEFAULT_USER_AGENT}),
                retries=2,
                base_delay=0.8,
            )
            r.raise_for_status()
            feed = feedparser.parse(r.text)
    except Exception as exc:
        logger.debug("HKEX RSS unavailable: %s", exc)
        return []

    items: List[MarketItem] = []
    for entry in feed.entries[:60]:
        title = entry.get("title", "")
        summary = entry.get("summary", "") or title
        haystack = f"{title} {summary}".upper()
        for asset in hk_assets:
            code5 = asset.ticker.replace(".HK", "").zfill(5)
            code4 = asset.ticker.replace(".HK", "").zfill(4)
            cname = _core_company_keyword(asset).upper()
            if code5 in haystack or f"({code4})" in haystack or (len(cname) >= 5 and cname in haystack):
                mi = build_market_item(
                    ticker=asset.ticker,
                    source="hkex_rss",
                    source_type="filing",
                    publisher="HKEXnews",
                    title=title,
                    text=summary,
                    url=entry.get("link"),
                    published_raw=entry.get("published_parsed") or entry.get("published"),
                    language_hint="en",
                )
                if mi:
                    items.append(mi)
    return items


def collect_free_news(
    assets: List[ResolvedAsset],
    *,
    mode: str = "live",
    sec_user_agent: str = DEFAULT_SEC_USER_AGENT,
) -> Tuple[List[MarketItem], Dict[str, int]]:
    """Collect all zero-key news & regulatory filings for a list of resolved assets."""
    all_items: List[MarketItem] = []
    source_counts: Dict[str, int] = {}

    if mode == "cached":
        for asset in assets:
            cp = _news_cache_path(asset.ticker)
            if cp.exists():
                for row in read_json(cp):
                    try:
                        mi = MarketItem.model_validate(row)
                        all_items.append(mi)
                        source_counts[mi.source] = source_counts.get(mi.source, 0) + 1
                    except Exception:
                        continue
        return all_items, source_counts

    shared_crypto = fetch_cointelegraph_rss(assets)
    shared_hkex = fetch_hkex_rss(assets)
    by_ticker: Dict[str, List[MarketItem]] = {a.ticker: [] for a in assets}

    for mi in shared_crypto + shared_hkex:
        by_ticker.setdefault(mi.ticker, []).append(mi)

    for asset in assets:
        fetched: List[MarketItem] = []
        fetched.extend(fetch_yfinance_news(asset))
        fetched.extend(fetch_yahoo_rss(asset))
        fetched.extend(fetch_google_news_rss(asset))
        fetched.extend(fetch_sec_edgar_filings(asset, user_agent=sec_user_agent))
        by_ticker.setdefault(asset.ticker, []).extend(fetched)

        # Save per-ticker cache only when items were actually fetched (avoid wiping good cache on transient errors)
        if by_ticker[asset.ticker]:
            cp = _news_cache_path(asset.ticker)
            write_json(cp, [m.model_dump(mode="json") for m in by_ticker[asset.ticker]])

    for items in by_ticker.values():
        for mi in items:
            all_items.append(mi)
            source_counts[mi.source] = source_counts.get(mi.source, 0) + 1

    return all_items, source_counts
