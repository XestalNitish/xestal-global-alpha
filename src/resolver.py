"""Global Symbol Resolver: Yahoo symbols or plain company names -> canonical metadata."""

from __future__ import annotations

import re
import urllib.parse
from typing import Dict, List, Optional, Tuple

import httpx

from src.config import (
    CRYPTO_META,
    DEFAULT_US_META,
    DEFAULT_USER_AGENT,
    EXCHANGE_BY_SUFFIX,
    EXCHANGE_DISPLAY_OVERRIDES,
)
from src.utils import retry_call
from src.validator import ResolvedAsset

_HK_TICKER_RE = re.compile(r"^(\d{1,5})\.HK$", re.IGNORECASE)
_CRYPTO_PAIR_RE = re.compile(r"^[A-Z0-9]{2,10}-(USD|EUR|GBP|JPY|INR|USDT|USDC)$", re.IGNORECASE)
_DIRECT_SYMBOL_RE = re.compile(r"^[A-Za-z0-9^][A-Za-z0-9.\-]{0,14}$")
_KNOWN_SUFFIXES = tuple(sorted(EXCHANGE_BY_SUFFIX.keys(), key=len, reverse=True))
_PREFERRED_QUOTE_TYPES = ("EQUITY", "ETF", "CRYPTOCURRENCY", "INDEX", "MUTUALFUND")

_BENCHMARK_BY_EXCHANGE: Dict[str, str] = {
    meta["exchange"]: meta["benchmark_index"] for meta in EXCHANGE_BY_SUFFIX.values()
}
_BENCHMARK_BY_EXCHANGE.update(
    {
        "NMS": "^GSPC",
        "NGM": "^GSPC",
        "NCM": "^GSPC",
        "NYQ": "^GSPC",
        "PCX": "^GSPC",
        "ASE": "^GSPC",
        "BTS": "^GSPC",
        "CCC": "BTC-USD",
        "JPX": "^N225",
    }
)


def normalize_ticker_syntax(raw: str) -> str:
    """Normalize Yahoo Finance syntax without destroying KR .KS/.KQ or US tickers.

    HK rules (Yahoo Finance convention):
      - 700.HK   -> 0700.HK
      - 00700.HK -> 0700.HK
      - 9988.HK  -> 9988.HK
      - 09988.HK -> 9988.HK
      - 0005.HK  -> 0005.HK
      - 12345.HK -> 12345.HK (keep 5 digits if non-zero leading digit)
    """
    s = raw.strip().upper()
    m_hk = _HK_TICKER_RE.match(s)
    if m_hk:
        digits = m_hk.group(1).lstrip("0") or "0"
        padded = digits.zfill(4) if len(digits) <= 4 else digits
        return f"{padded}.HK"
    return s


def _suffix_for_symbol(ticker: str) -> Optional[str]:
    tu = ticker.upper()
    for sfx in _KNOWN_SUFFIXES:
        if tu.endswith(sfx):
            return sfx
    return None


def _base_meta_for_symbol(ticker: str, quote_type: str = "EQUITY") -> Dict[str, str]:
    tu = ticker.upper()
    if quote_type.upper() == "CRYPTOCURRENCY" or _CRYPTO_PAIR_RE.match(tu):
        meta = dict(CRYPTO_META)
        # For BTC-USD itself, benchmark against S&P 500 (^GSPC) rather than self
        if tu.startswith("BTC-"):
            meta["benchmark_index"] = "^GSPC"
        return meta
    sfx = _suffix_for_symbol(tu)
    if sfx and sfx in EXCHANGE_BY_SUFFIX:
        return dict(EXCHANGE_BY_SUFFIX[sfx])
    return dict(DEFAULT_US_META)


def _looks_like_explicit_symbol(raw: str) -> bool:
    s = raw.strip()
    if not s or " " in s:
        return False
    if _HK_TICKER_RE.match(s) or _CRYPTO_PAIR_RE.match(s):
        return True
    if _suffix_for_symbol(s.upper()):
        return True
    # Pure uppercase short ticker like AAPL, NVDA, QQQ, SPY, BRK-B
    if s == s.upper() and _DIRECT_SYMBOL_RE.match(s) and len(s) <= 8:
        return True
    return False


def yahoo_search_lookup(query: str, *, timeout: float = 10.0) -> List[Dict]:
    """Query Yahoo Finance v1 search API for plain names or metadata enrichment."""
    url = "https://query2.finance.yahoo.com/v1/finance/search"
    params = {"q": query, "quotesCount": 6, "newsCount": 0}
    headers = {"User-Agent": DEFAULT_USER_AGENT, "Accept": "application/json"}

    def _do() -> List[Dict]:
        with httpx.Client(timeout=timeout, follow_redirects=True) as client:
            r = client.get(url, params=params, headers=headers)
            r.raise_for_status()
            return r.json().get("quotes", [])

    try:
        return retry_call(_do, retries=2, base_delay=0.5)
    except Exception:
        return []


def _fetch_chart_meta(symbol: str, *, timeout: float = 10.0) -> Dict:
    """Lightweight chart v8 metadata fetch (currency, exchangeName, timezone, shortName)."""
    encoded = urllib.parse.quote(symbol, safe="")
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{encoded}"
    params = {"range": "5d", "interval": "1d"}
    headers = {"User-Agent": DEFAULT_USER_AGENT, "Accept": "application/json"}

    def _do() -> Dict:
        with httpx.Client(timeout=timeout, follow_redirects=True) as client:
            r = client.get(url, params=params, headers=headers)
            r.raise_for_status()
            results = r.json().get("chart", {}).get("result") or []
            return results[0].get("meta", {}) if results else {}

    try:
        return retry_call(_do, retries=2, base_delay=0.5)
    except Exception:
        return {}


def _pick_best_quote(quotes: List[Dict], raw_input: str) -> Tuple[Optional[Dict], str]:
    """Choose best candidate quote with transparent ambiguity note."""
    if not quotes:
        return None, "no_search_match"

    raw_up = raw_input.strip().upper()
    norm_up = normalize_ticker_syntax(raw_input)
    # Exact symbol match first
    for q in quotes:
        sym = str(q.get("symbol") or "").upper()
        if sym in (raw_up, norm_up):
            return q, "exact_symbol_match"

    filtered = [q for q in quotes if str(q.get("quoteType") or "").upper() in _PREFERRED_QUOTE_TYPES]
    pool = filtered or quotes
    # Sort by preferred asset type then Yahoo relevance score
    def _rank(q: Dict) -> Tuple[int, float]:
        qt = str(q.get("quoteType") or "").upper()
        type_rank = _PREFERRED_QUOTE_TYPES.index(qt) if qt in _PREFERRED_QUOTE_TYPES else 99
        return (type_rank, -float(q.get("score") or 0.0))

    pool_sorted = sorted(pool, key=_rank)
    best = pool_sorted[0]
    if len(pool_sorted) > 1:
        alts = ", ".join(str(q.get("symbol")) for q in pool_sorted[1:4] if q.get("symbol"))
        return best, f"search_top_match (alternatives: {alts})"
    return best, "search_unique_match"


def resolve_symbol(raw_input: str, *, offline: bool = False) -> ResolvedAsset:
    """Resolve a ticker or plain company name into a canonical ResolvedAsset.

    When `offline=True` (used by `--mode cached` and unit tests), resolves strictly
    from deterministic suffix rules with zero network calls.
    """
    cleaned = raw_input.strip()
    if not cleaned:
        raise ValueError("Empty ticker or company name")

    explicit = _looks_like_explicit_symbol(cleaned)
    norm_sym = normalize_ticker_syntax(cleaned) if explicit else cleaned.upper()
    resolution_note = "normalized_direct" if explicit else "plain_name_lookup"

    search_hit: Optional[Dict] = None
    if not offline:
        query_term = norm_sym if explicit else cleaned
        quotes = yahoo_search_lookup(query_term)
        search_hit, note = _pick_best_quote(quotes, cleaned)
        if search_hit and search_hit.get("symbol"):
            hit_sym = normalize_ticker_syntax(str(search_hit["symbol"]))
            if not explicit:
                norm_sym = hit_sym
                resolution_note = note
            elif note != "exact_symbol_match" and "." not in norm_sym and "-" not in norm_sym and not norm_sym.startswith("^"):
                # Allow all-caps plain company names like "RELIANCE" or "INFOSYS" to resolve cleanly
                norm_sym = hit_sym
                resolution_note = f"fallback_{note}"
            else:
                resolution_note = "direct_enriched"

    quote_type = str((search_hit or {}).get("quoteType") or "").upper()
    if not quote_type:
        quote_type = "CRYPTOCURRENCY" if _CRYPTO_PAIR_RE.match(norm_sym) else "EQUITY"

    base = _base_meta_for_symbol(norm_sym, quote_type=quote_type)
    chart_meta: Dict = {}
    if not offline:
        chart_meta = _fetch_chart_meta(norm_sym)

    exchange = str(
        chart_meta.get("exchangeName")
        or (search_hit or {}).get("exchange")
        or base["exchange"]
    ).upper()
    raw_currency = str(chart_meta.get("currency") or base["currency"]).strip()
    # Preserve UK pence ('GBp' / 'GBX') honestly instead of mislabeling 100x pence values as GBP!
    currency = "GBp" if raw_currency in ("GBp", "GBX", "GBx") else raw_currency.upper()
    tz_name = str(chart_meta.get("exchangeTimezoneName") or base["timezone"])

    # Prefer suffix-derived exchange metadata when Yahoo returns generic codes
    sfx = _suffix_for_symbol(norm_sym)
    is_crypto = quote_type == "CRYPTOCURRENCY" or bool(_CRYPTO_PAIR_RE.match(norm_sym))
    if is_crypto:
        exchange = "CCC"
        exchange_label = CRYPTO_META["exchange_label"]
        country = "Global"
        benchmark = "^GSPC" if norm_sym.startswith("BTC-") else "BTC-USD"
    elif sfx and sfx in EXCHANGE_BY_SUFFIX:
        exchange_label = EXCHANGE_BY_SUFFIX[sfx]["exchange_label"]
        country = EXCHANGE_BY_SUFFIX[sfx]["country"]
        benchmark = EXCHANGE_BY_SUFFIX[sfx]["benchmark_index"]
    else:
        exchange_label = EXCHANGE_DISPLAY_OVERRIDES.get(exchange, base["exchange_label"])
        country = base["country"]
        benchmark = _BENCHMARK_BY_EXCHANGE.get(exchange, base["benchmark_index"])

    asset_name = str(
        (search_hit or {}).get("longname")
        or (search_hit or {}).get("shortname")
        or chart_meta.get("longName")
        or chart_meta.get("shortName")
        or norm_sym
    ).strip()

    return ResolvedAsset(
        raw_input=cleaned,
        ticker=norm_sym,
        asset_name=asset_name,
        exchange=exchange,
        exchange_label=exchange_label,
        country=country,
        currency=currency,
        timezone=tz_name,
        benchmark_index=benchmark,
        quote_type=quote_type,
        is_crypto=is_crypto,
        gn_hl=base.get("gn_hl", "en-US"),
        gn_gl=base.get("gn_gl", "US"),
        gn_ceid=base.get("gn_ceid", "US:en"),
        gn_local_hl=base.get("gn_local_hl"),
        gn_local_gl=base.get("gn_local_gl"),
        gn_local_ceid=base.get("gn_local_ceid"),
        resolution_note=resolution_note,
    )


def resolve_many(raw_inputs: List[str], *, offline: bool = False) -> List[ResolvedAsset]:
    """Resolve and deduplicate a list of tickers/names preserving order."""
    seen: set[str] = set()
    resolved: List[ResolvedAsset] = []
    for raw in raw_inputs:
        if not raw.strip():
            continue
        asset = resolve_symbol(raw, offline=offline)
        if asset.ticker not in seen:
            seen.add(asset.ticker)
            resolved.append(asset)
    return resolved
