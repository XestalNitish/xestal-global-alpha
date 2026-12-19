"""Pure, testable multi-market scrapers & retry classifier for the custom Apify Actor.

Every emitted dict conforms directly to `src.validator.MarketItem`.
Unavailable engagement fields remain strictly None (never fabricated).
"""

from __future__ import annotations

import hashlib
import html
import random
import re
import socket
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

import feedparser
import httpx
from bs4 import BeautifulSoup

UA_DESKTOP = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)
UA_MOBILE = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
)

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
_COMPACT_RE = re.compile(r"^\s*([\d.,]+)\s*([KMBkmb]?)\s*$")
_DATE_RE = re.compile(r"(\d{4}[-/]\d{2}[-/]\d{2}\s+\d{2}:\d{2})")
_AA_SCRIPT_DT_RE = re.compile(r"ConvertToLocalTime\(\{\s*dt\s*:\s*'(\d{4}[/-]\d{2}[/-]\d{2}\s+\d{2}:\d{2})'\s*\}\)")
_AA_VOTE_EN_RE = re.compile(r"Recommend\s+(\d+)\s+Positive\s+(\d+)\s+Negative\s+(\d+)", re.IGNORECASE)
_AA_VOTE_TC_RE = re.compile(r"推薦\s+(\d+)\s+利好\s+(\d+)\s+利淡\s+(\d+)")
_CRYPTO_RE = re.compile(r"^([A-Z0-9]{2,10})-(USD|EUR|GBP|USDT|USDC)$", re.IGNORECASE)


def _clean(raw: Optional[str]) -> str:
    if not raw:
        return ""
    s = html.unescape(str(raw))
    s = _TAG_RE.sub(" ", s)
    s = html.unescape(s)
    return _WS_RE.sub(" ", s).strip()


def _stable_id(*parts: str) -> str:
    payload = "|".join(str(p or "").strip().lower() for p in parts)
    return hashlib.sha256(payload.encode("utf-8", errors="ignore")).hexdigest()[:20]


def parse_compact_views(raw: Optional[str]) -> Optional[int]:
    if not raw:
        return None
    m = _COMPACT_RE.match(str(raw))
    if not m:
        return None
    num = float(m.group(1).replace(",", ""))
    mult = {"": 1, "K": 1_000, "M": 1_000_000, "B": 1_000_000_000}.get(m.group(2).upper(), 1)
    return int(round(num * mult))


def classify_http_error(exc: BaseException) -> str:
    """Classify fetch failures honestly for observability & retry policy."""
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        if code == 429:
            return "RATE_LIMIT_429"
        if code == 403:
            return "BLOCKED_403"
        if code == 404:
            return "NOT_FOUND_404"
        if code >= 500:
            return f"SERVER_{code}"
        return f"HTTP_{code}"
    if isinstance(exc, httpx.TimeoutException):
        return "TIMEOUT"
    if isinstance(exc, (socket.gaierror, httpx.ConnectError)):
        return "CONNECT_OR_DNS_FAIL"
    return f"ERR_{type(exc).__name__}"


def fetch_with_retry(
    client: httpx.Client,
    url: str,
    *,
    headers: Optional[Dict[str, str]] = None,
    retries: int = 3,
    base_delay: float = 0.8,
) -> Tuple[Optional[httpx.Response], Optional[str]]:
    """GET with exponential backoff + jitter; skips retries on 403/404."""
    last_code: Optional[str] = None
    for attempt in range(retries + 1):
        try:
            r = client.get(url, headers=headers or {"User-Agent": UA_DESKTOP})
            if r.status_code in (403, 404):
                return None, f"{'BLOCKED' if r.status_code == 403 else 'NOT_FOUND'}_{r.status_code}"
            if r.status_code in (429, 500, 502, 503, 504):
                last_code = "RATE_LIMIT_429" if r.status_code == 429 else f"SERVER_{r.status_code}"
                if attempt >= retries:
                    return None, last_code
                retry_after = r.headers.get("Retry-After")
                wait = float(retry_after) if (retry_after and retry_after.isdigit()) else base_delay * (2 ** attempt)
                time.sleep(min(wait, 12.0) * random.uniform(0.8, 1.25))
                continue
            r.raise_for_status()
            return r, None
        except Exception as exc:
            last_code = classify_http_error(exc)
            if last_code in ("BLOCKED_403", "NOT_FOUND_404") or attempt >= retries:
                return None, last_code
            time.sleep(min(base_delay * (2 ** attempt), 10.0) * random.uniform(0.8, 1.25))
    return None, last_code


def to_stocktwits_symbol(ticker: str) -> Optional[str]:
    """Map Yahoo Finance ticker to Stocktwits public symbol (US & Crypto only)."""
    t = ticker.strip().upper()
    m_crypto = _CRYPTO_RE.match(t)
    if m_crypto:
        return f"{m_crypto.group(1)}.X"
    # Non-US suffixed tickers return 404 on Stocktwits public stream (verified Phase 0)
    if "." in t or t.startswith("^"):
        return None
    return t


def parse_stocktwits_payload(ticker: str, payload: Dict[str, Any], *, max_items: int = 25) -> List[Dict[str, Any]]:
    """Parse Stocktwits JSON into MarketItem-compatible dicts (strictly nullable engagement)."""
    msgs = payload.get("messages") or []
    out: List[Dict[str, Any]] = []
    for m in msgs[:max_items]:
        if not isinstance(m, dict):
            continue
        body = _clean(m.get("body"))
        created = m.get("created_at")
        if not body or not created:
            continue
        user = m.get("user") if isinstance(m.get("user"), dict) else {}
        likes_obj = m.get("likes") if isinstance(m.get("likes"), dict) else None
        likes_val = int(likes_obj["total"]) if (likes_obj and likes_obj.get("total") is not None) else None
        followers_val = int(user["followers"]) if user.get("followers") is not None else None
        ent = m.get("entities") if isinstance(m.get("entities"), dict) else {}
        sent_obj = ent.get("sentiment") if isinstance(ent.get("sentiment"), dict) else None
        crowd_raw = sent_obj.get("basic") if sent_obj else None
        crowd = str(crowd_raw).lower() if crowd_raw in ("Bullish", "Bearish") else None
        msg_id = str(m.get("id") or "")
        handle = user.get("username")
        url = f"https://stocktwits.com/{handle}/message/{msg_id}" if (handle and msg_id) else None
        out.append(
            {
                "item_id": _stable_id(ticker, "stocktwits", msg_id or body),
                "ticker": ticker.upper(),
                "source": "stocktwits",
                "source_type": "social",
                "publisher": "Stocktwits",
                "title": body[:180],
                "text": body[:1200],
                "url": url,
                "published_utc": str(created),
                "language_hint": "en",
                "author_handle": handle,
                "likes": likes_val,
                "reposts": None,
                "views": None,
                "comments": None,
                "author_followers": followers_val,
                "crowd_sentiment": crowd,
            }
        )
    return out


def parse_telegram_channel_html(
    channel: str,
    html_text: str,
    tickers: List[str],
    *,
    max_items: int = 25,
) -> List[Dict[str, Any]]:
    """Parse Telegram `t.me/s/{channel}` public HTML and match messages to requested tickers."""
    soup = BeautifulSoup(html_text, "html.parser")
    wrappers = soup.select(".tgme_widget_message_wrap")
    out: List[Dict[str, Any]] = []
    # Precompute simple matching tokens
    match_tokens: Dict[str, List[str]] = {}
    for tk in tickers:
        tu = tk.upper()
        base = tu.split("-")[0].split(".")[0]
        toks = [tu, f"${base}", f"#{base}"]
        if base == "BTC":
            toks.extend(["BITCOIN", "BTC"])
        elif base == "ETH":
            toks.extend(["ETHEREUM", "ETH"])
        elif base == "SOL":
            toks.extend(["SOLANA", "SOL"])
        elif len(base) >= 3 and base.isalpha():
            toks.append(base)
        match_tokens[tu] = toks

    for wrap in wrappers[-max_items:]:
        txt_el = wrap.select_one(".tgme_widget_message_text")
        time_el = wrap.select_one("time[datetime]")
        if not txt_el or not time_el:
            continue
        body = _clean(txt_el.get_text(" "))
        dt_iso = time_el.get("datetime")
        if not body or not dt_iso:
            continue
        views_el = wrap.select_one(".tgme_widget_message_views")
        views_val = parse_compact_views(views_el.get_text(strip=True)) if views_el else None
        link_el = wrap.select_one("a.tgme_widget_message_date")
        url = link_el.get("href") if link_el else f"https://t.me/s/{channel}"

        hay = body.upper()
        for tu, toks in match_tokens.items():
            if any(
                (re.search(rf"(?<![A-Z0-9]){re.escape(tok)}(?![A-Z0-9])", hay) if tok.isalpha() else tok in hay)
                for tok in toks
            ):
                out.append(
                    {
                        "item_id": _stable_id(tu, f"telegram_{channel}", str(url), body[:80]),
                        "ticker": tu,
                        "source": "telegram",
                        "source_type": "social",
                        "publisher": f"Telegram @{channel}",
                        "title": body[:180],
                        "text": body[:1200],
                        "url": url,
                        "published_utc": str(dt_iso),
                        "language_hint": "en",
                        "author_handle": f"@{channel}",
                        "likes": None,
                        "reposts": None,
                        "views": views_val,
                        "comments": None,
                        "author_followers": None,
                        "crowd_sentiment": None,
                    }
                )
    return out


def parse_naver_news_payload(ticker: str, payload: Any, *, max_items: int = 25) -> List[Dict[str, Any]]:
    """Parse Naver Mobile Stock News JSON converting KST `YYYYMMDDHHMM` -> UTC ISO."""
    if not isinstance(payload, list):
        return []
    kst = ZoneInfo("Asia/Seoul")
    out: List[Dict[str, Any]] = []
    for block in payload:
        items = block.get("items", []) if isinstance(block, dict) else []
        for it in items:
            if not isinstance(it, dict):
                continue
            title = _clean(it.get("title"))
            body = _clean(it.get("body")) or title
            dt_raw = str(it.get("datetime") or "").strip()
            if not title or len(dt_raw) != 12 or not dt_raw.isdigit():
                continue
            dt_utc = datetime.strptime(dt_raw, "%Y%m%d%H%M").replace(tzinfo=kst).astimezone(timezone.utc)
            oid = it.get("officeId", "")
            aid = it.get("articleId", "")
            url = f"https://n.news.naver.com/mnews/article/{oid}/{aid}" if (oid and aid) else None
            out.append(
                {
                    "item_id": _stable_id(ticker, "naver_news", str(it.get("id") or url or title)),
                    "ticker": ticker.upper(),
                    "source": "naver_news",
                    "source_type": "news",
                    "publisher": _clean(it.get("officeName")) or "Naver Finance",
                    "title": title,
                    "text": body[:1200],
                    "url": url,
                    "published_utc": dt_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "language_hint": "ko",
                    "author_handle": None,
                    "likes": None,
                    "reposts": None,
                    "views": None,
                    "comments": None,
                    "author_followers": None,
                    "crowd_sentiment": None,
                }
            )
            if len(out) >= max_items:
                return out
    return out


def parse_aastocks_html(
    ticker: str,
    html_text: str,
    *,
    lang: str = "en",
    max_items: int = 20,
) -> List[Dict[str, Any]]:
    """Parse AAStocks EN/TC server-rendered stock news page converting HKT -> UTC ISO.

    Handles AAStocks' inline `<script>document.write(ConvertToLocalTime({dt:'YYYY/MM/DD HH:MM'}));</script>`
    timestamp inside `.newstime4`, plus native Recommend/Positive/Negative vote counts when present.
    """
    soup = BeautifulSoup(html_text, "html.parser")
    hkt = ZoneInfo("Asia/Hong_Kong")
    out: List[Dict[str, Any]] = []
    seen_hrefs: set[str] = set()
    lang_code = "zh" if lang == "tc" else "en"
    source_name = f"aastocks_{lang}"
    vote_re = _AA_VOTE_TC_RE if lang == "tc" else _AA_VOTE_EN_RE

    for a in soup.select("a[href*='stock-aafn-con/']"):
        href = str(a.get("href") or "").strip()
        if not href or "%7B" in href or href in seen_hrefs:
            continue
        title = _clean(a.get_text(" "))
        if len(title) < 6:
            continue
        container = a.parent.parent if (a.parent and a.parent.parent) else a.parent
        raw_html = str(container) if container else ""
        # Prefer AAStocks' exact script timestamp inside the article container
        m_dt = _AA_SCRIPT_DT_RE.search(raw_html) or _DATE_RE.search(_clean(container.get_text(" ") if container else ""))
        if not m_dt:
            continue
        dt_str = m_dt.group(1).replace("/", "-")
        try:
            dt_utc = datetime.strptime(dt_str, "%Y-%m-%d %H:%M").replace(tzinfo=hkt).astimezone(timezone.utc)
        except ValueError:
            continue

        plain_txt = _clean(container.get_text(" ") if container else "")
        likes_val: Optional[int] = None
        crowd_sent: Optional[str] = None
        m_vote = vote_re.search(plain_txt)
        if m_vote:
            rec_cnt, pos_cnt, neg_cnt = int(m_vote.group(1)), int(m_vote.group(2)), int(m_vote.group(3))
            likes_val = rec_cnt if rec_cnt >= 0 else None
            total_pn = pos_cnt + neg_cnt
            if total_pn >= 3:
                if pos_cnt > neg_cnt * 1.25:
                    crowd_sent = "bullish"
                elif neg_cnt > pos_cnt * 1.25:
                    crowd_sent = "bearish"
                else:
                    crowd_sent = "neutral"

        full_url = f"https://www.aastocks.com{href}" if href.startswith("/") else href
        seen_hrefs.add(href)
        body_snippet = plain_txt[:1200] if len(plain_txt) > len(title) else title
        out.append(
            {
                "item_id": _stable_id(ticker, source_name, full_url),
                "ticker": ticker.upper(),
                "source": source_name,
                "source_type": "news",
                "publisher": f"AAStocks ({lang.upper()})",
                "title": title,
                "text": body_snippet,
                "url": full_url,
                "published_utc": dt_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "language_hint": lang_code,
                "author_handle": None,
                "likes": likes_val,
                "reposts": None,
                "views": None,
                "comments": None,
                "author_followers": None,
                "crowd_sentiment": crowd_sent,
            }
        )
        if len(out) >= max_items:
            break
    return out


def parse_hkex_rss_for_tickers(xml_text: str, hk_tickers: List[str]) -> List[Dict[str, Any]]:
    feed = feedparser.parse(xml_text)
    out: List[Dict[str, Any]] = []
    for entry in feed.entries[:60]:
        title = _clean(entry.get("title"))
        summary = _clean(entry.get("summary")) or title
        hay = f"{title} {summary}".upper()
        pub_parsed = entry.get("published_parsed")
        if not title or not pub_parsed:
            continue
        dt_utc = datetime(*pub_parsed[:6], tzinfo=timezone.utc)
        for tk in hk_tickers:
            code5 = tk.upper().replace(".HK", "").zfill(5)
            code4 = tk.upper().replace(".HK", "").zfill(4)
            if code5 in hay or f"({code4})" in hay:
                out.append(
                    {
                        "item_id": _stable_id(tk, "hkex_rss", str(entry.get("link") or title)),
                        "ticker": tk.upper(),
                        "source": "hkex_rss",
                        "source_type": "filing",
                        "publisher": "HKEXnews",
                        "title": title,
                        "text": summary[:1200],
                        "url": entry.get("link"),
                        "published_utc": dt_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
                        "language_hint": "en",
                        "author_handle": None,
                        "likes": None,
                        "reposts": None,
                        "views": None,
                        "comments": None,
                        "author_followers": None,
                        "crowd_sentiment": None,
                    }
                )
    return out


def apply_incremental_dedup(
    items: List[Dict[str, Any]],
    seen_ids: List[str],
    *,
    max_seen_state: int = 5000,
) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Filter out already-emitted item_ids and return bounded updated seen_ids list."""
    seen_set = set(seen_ids)
    fresh: List[Dict[str, Any]] = []
    updated = list(seen_ids)
    for it in items:
        iid = str(it.get("item_id") or "")
        if not iid or iid in seen_set:
            continue
        seen_set.add(iid)
        updated.append(iid)
        fresh.append(it)
    return fresh, updated[-max_seen_state:]


def collect_all_sources(
    config: Dict[str, Any],
    *,
    client: httpx.Client,
    seen_ids: Optional[List[str]] = None,
) -> Tuple[List[Dict[str, Any]], List[str], Dict[str, str]]:
    """Execute all enabled free multi-market & social collectors cleanly."""
    tickers = [str(t).strip().upper() for t in (config.get("tickers") or []) if str(t).strip()]
    max_items = int(config.get("maxItemsPerSource") or 25)
    raw_items: List[Dict[str, Any]] = []
    health: Dict[str, str] = {}

    # 1. Stocktwits (US & Crypto)
    if config.get("enableStocktwits", True):
        st_count = 0
        for tk in tickers:
            sym = to_stocktwits_symbol(tk)
            if not sym:
                continue
            r, err = fetch_with_retry(
                client, f"https://api.stocktwits.com/api/2/streams/symbol/{sym}.json", headers={"User-Agent": UA_DESKTOP}
            )
            if r is not None:
                parsed = parse_stocktwits_payload(tk, r.json(), max_items=max_items)
                raw_items.extend(parsed)
                st_count += len(parsed)
                health[f"stocktwits:{tk}"] = f"ok:{len(parsed)}"
            else:
                health[f"stocktwits:{tk}"] = err or "error"
            time.sleep(0.35)
        health["stocktwits_total"] = str(st_count)

    # 2. Telegram public channel previews
    if config.get("enableTelegram", True):
        channels = config.get("telegramChannels") or ["cointelegraph", "WatcherGuru"]
        for ch in channels:
            ch_clean = str(ch).lstrip("@").strip()
            if not ch_clean:
                continue
            r, err = fetch_with_retry(client, f"https://t.me/s/{ch_clean}", headers={"User-Agent": UA_DESKTOP})
            if r is not None:
                parsed = parse_telegram_channel_html(ch_clean, r.text, tickers, max_items=max_items)
                raw_items.extend(parsed)
                health[f"telegram:{ch_clean}"] = f"ok:{len(parsed)}"
            else:
                health[f"telegram:{ch_clean}"] = err or "error"
            time.sleep(0.35)

    # 3. Naver Mobile Stock News (.KS / .KQ)
    if config.get("enableNaverNews", True):
        for tk in tickers:
            if not (tk.endswith(".KS") or tk.endswith(".KQ")):
                continue
            code = tk.split(".")[0].zfill(6)
            r, err = fetch_with_retry(
                client,
                f"https://m.stock.naver.com/api/news/stock/{code}?pageSize={min(max_items, 20)}&page=1",
                headers={"User-Agent": UA_MOBILE, "Referer": "https://m.stock.naver.com/"},
            )
            if r is not None:
                parsed = parse_naver_news_payload(tk, r.json(), max_items=max_items)
                raw_items.extend(parsed)
                health[f"naver:{tk}"] = f"ok:{len(parsed)}"
            else:
                health[f"naver:{tk}"] = err or "error"
            time.sleep(0.35)

    # 4. AAStocks EN & TC (.HK)
    hk_tickers = [tk for tk in tickers if tk.endswith(".HK")]
    if config.get("enableAastocks", True) and hk_tickers:
        for tk in hk_tickers:
            code5 = tk.replace(".HK", "").zfill(5)
            for lang in ("en", "tc"):
                r, err = fetch_with_retry(
                    client,
                    f"https://www.aastocks.com/{lang}/stocks/analysis/stock-aafn/{code5}/0/all/1",
                    headers={"User-Agent": UA_DESKTOP, "Referer": "https://www.aastocks.com/"},
                )
                if r is not None:
                    parsed = parse_aastocks_html(tk, r.text, lang=lang, max_items=min(max_items, 20))
                    raw_items.extend(parsed)
                    health[f"aastocks_{lang}:{tk}"] = f"ok:{len(parsed)}"
                else:
                    health[f"aastocks_{lang}:{tk}"] = err or "error"
                time.sleep(0.4)

    # 5. HKEXnews regulatory RSS (.HK)
    if config.get("enableHkexRss", True) and hk_tickers:
        r, err = fetch_with_retry(
            client,
            "https://www.hkex.com.hk/Services/RSS-Feeds/regulatory-announcements?sc_lang=en",
            headers={"User-Agent": UA_DESKTOP},
        )
        if r is not None:
            parsed = parse_hkex_rss_for_tickers(r.text, hk_tickers)
            raw_items.extend(parsed)
            health["hkex_rss"] = f"ok:{len(parsed)}"
        else:
            health["hkex_rss"] = err or "error"

    # 6. Optional Daum Finance cloud-IP probe (non-fatal)
    if config.get("enableDaumProbe", True) and any(t.endswith((".KS", ".KQ")) for t in tickers):
        r, err = fetch_with_retry(
            client,
            "https://finance.daum.net/api/news/list?category=economy&page=1&perPage=5",
            headers={"User-Agent": UA_DESKTOP, "Referer": "https://finance.daum.net/"},
            retries=1,
        )
        health["daum_probe"] = "reachable_200" if r is not None else (err or "unreachable")

    fresh, updated_seen = apply_incremental_dedup(raw_items, seen_ids or [])
    health["raw_emitted"] = str(len(raw_items))
    health["new_after_kv_dedup"] = str(len(fresh))
    return fresh, updated_seen, health
