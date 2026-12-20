"""Configuration, presets, exchange/benchmark registry, and runtime settings."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from dotenv import load_dotenv

from src.secrets_helper import get_secret, mask_secret_status

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
DATA_RUNS_DIR = DATA_DIR / "runs"
CACHE_DIR = DATA_DIR / "cache"
REPORTS_DIR = PROJECT_ROOT / "reports"
REPORTS_RUNS_DIR = REPORTS_DIR / "runs"

DEFAULT_SEC_USER_AGENT = "XestalGlobalAlpha/0.1 (research@example.org)"

PRESETS: Dict[str, List[str]] = {
    "global_mix": [
        "AAPL",
        "NVDA",
        "RELIANCE.NS",
        "TCS.NS",
        "0700.HK",
        "005930.KS",
        "BTC-USD",
    ],
    "us_tech": ["AAPL", "MSFT", "NVDA", "GOOGL", "AMZN", "META", "QQQ"],
    "india_nifty": [
        "RELIANCE.NS",
        "TCS.NS",
        "HDFCBANK.NS",
        "INFY.NS",
        "ICICIBANK.NS",
        "NIFTYBEES.NS",
    ],
    "hkex_krx": [
        "0700.HK",
        "9988.HK",
        "3690.HK",
        "005930.KS",
        "000660.KS",
        "035420.KS",
    ],
    "crypto_core": ["BTC-USD", "ETH-USD", "SOL-USD", "BNB-USD", "XRP-USD"],
}

HF_MODELS: Dict[str, str] = {
    "en": "ProsusAI/finbert",
    "ko": "snunlp/KR-FinBert-SC",
    "multi": "cardiffnlp/twitter-xlm-roberta-base-sentiment",
}

# Suffix -> exchange metadata & real regional benchmark index
EXCHANGE_BY_SUFFIX: Dict[str, Dict[str, str]] = {
    ".NS": {
        "exchange": "NSI",
        "exchange_label": "NSE India",
        "country": "India",
        "currency": "INR",
        "timezone": "Asia/Kolkata",
        "benchmark_index": "^NSEI",
        "gn_hl": "en-IN",
        "gn_gl": "IN",
        "gn_ceid": "IN:en",
    },
    ".BO": {
        "exchange": "BSE",
        "exchange_label": "BSE India",
        "country": "India",
        "currency": "INR",
        "timezone": "Asia/Kolkata",
        "benchmark_index": "^BSESN",
        "gn_hl": "en-IN",
        "gn_gl": "IN",
        "gn_ceid": "IN:en",
    },
    ".HK": {
        "exchange": "HKG",
        "exchange_label": "HKEX Hong Kong",
        "country": "Hong Kong",
        "currency": "HKD",
        "timezone": "Asia/Hong_Kong",
        "benchmark_index": "^HSI",
        "gn_hl": "en-US",
        "gn_gl": "US",
        "gn_ceid": "US:en",
        "gn_local_hl": "zh-HK",
        "gn_local_gl": "HK",
        "gn_local_ceid": "HK:zh-Hant",
    },
    ".KS": {
        "exchange": "KSC",
        "exchange_label": "KRX KOSPI",
        "country": "South Korea",
        "currency": "KRW",
        "timezone": "Asia/Seoul",
        "benchmark_index": "^KS11",
        "gn_hl": "en-US",
        "gn_gl": "US",
        "gn_ceid": "US:en",
        "gn_local_hl": "ko",
        "gn_local_gl": "KR",
        "gn_local_ceid": "KR:ko",
    },
    ".KQ": {
        "exchange": "KOE",
        "exchange_label": "KRX KOSDAQ",
        "country": "South Korea",
        "currency": "KRW",
        "timezone": "Asia/Seoul",
        "benchmark_index": "^KQ11",
        "gn_hl": "en-US",
        "gn_gl": "US",
        "gn_ceid": "US:en",
        "gn_local_hl": "ko",
        "gn_local_gl": "KR",
        "gn_local_ceid": "KR:ko",
    },
    ".T": {
        "exchange": "TYO",
        "exchange_label": "TSE Tokyo",
        "country": "Japan",
        "currency": "JPY",
        "timezone": "Asia/Tokyo",
        "benchmark_index": "^N225",
        "gn_hl": "en-US",
        "gn_gl": "US",
        "gn_ceid": "US:en",
        "gn_local_hl": "ja",
        "gn_local_gl": "JP",
        "gn_local_ceid": "JP:ja",
    },
    ".L": {
        "exchange": "LSE",
        "exchange_label": "LSE London",
        "country": "United Kingdom",
        "currency": "GBP",
        "timezone": "Europe/London",
        "benchmark_index": "^FTSE",
        "gn_hl": "en-GB",
        "gn_gl": "GB",
        "gn_ceid": "GB:en",
    },
    ".DE": {
        "exchange": "GER",
        "exchange_label": "XETRA Germany",
        "country": "Germany",
        "currency": "EUR",
        "timezone": "Europe/Berlin",
        "benchmark_index": "^GDAXI",
        "gn_hl": "en-US",
        "gn_gl": "US",
        "gn_ceid": "US:en",
        "gn_local_hl": "de",
        "gn_local_gl": "DE",
        "gn_local_ceid": "DE:de",
    },
    ".F": {
        "exchange": "FRA",
        "exchange_label": "Frankfurt Germany",
        "country": "Germany",
        "currency": "EUR",
        "timezone": "Europe/Berlin",
        "benchmark_index": "^GDAXI",
        "gn_hl": "en-US",
        "gn_gl": "US",
        "gn_ceid": "US:en",
    },
    ".PA": {
        "exchange": "PAR",
        "exchange_label": "Euronext Paris",
        "country": "France",
        "currency": "EUR",
        "timezone": "Europe/Paris",
        "benchmark_index": "^FCHI",
        "gn_hl": "en-US",
        "gn_gl": "US",
        "gn_ceid": "US:en",
        "gn_local_hl": "fr",
        "gn_local_gl": "FR",
        "gn_local_ceid": "FR:fr",
    },
    ".TO": {
        "exchange": "TOR",
        "exchange_label": "TSX Toronto",
        "country": "Canada",
        "currency": "CAD",
        "timezone": "America/Toronto",
        "benchmark_index": "^GSPTSE",
        "gn_hl": "en-CA",
        "gn_gl": "CA",
        "gn_ceid": "CA:en",
    },
    ".V": {
        "exchange": "VAN",
        "exchange_label": "TSX Venture",
        "country": "Canada",
        "currency": "CAD",
        "timezone": "America/Toronto",
        "benchmark_index": "^GSPTSE",
        "gn_hl": "en-CA",
        "gn_gl": "CA",
        "gn_ceid": "CA:en",
    },
    ".AX": {
        "exchange": "ASX",
        "exchange_label": "ASX Australia",
        "country": "Australia",
        "currency": "AUD",
        "timezone": "Australia/Sydney",
        "benchmark_index": "^AXJO",
        "gn_hl": "en-AU",
        "gn_gl": "AU",
        "gn_ceid": "AU:en",
    },
    ".SS": {
        "exchange": "SHH",
        "exchange_label": "SSE Shanghai",
        "country": "China",
        "currency": "CNY",
        "timezone": "Asia/Shanghai",
        "benchmark_index": "000001.SS",
        "gn_hl": "en-US",
        "gn_gl": "US",
        "gn_ceid": "US:en",
    },
    ".SZ": {
        "exchange": "SHZ",
        "exchange_label": "SZSE Shenzhen",
        "country": "China",
        "currency": "CNY",
        "timezone": "Asia/Shanghai",
        "benchmark_index": "399001.SZ",
        "gn_hl": "en-US",
        "gn_gl": "US",
        "gn_ceid": "US:en",
    },
    ".SA": {
        "exchange": "SAO",
        "exchange_label": "B3 Brazil",
        "country": "Brazil",
        "currency": "BRL",
        "timezone": "America/Sao_Paulo",
        "benchmark_index": "^BVSP",
        "gn_hl": "en-US",
        "gn_gl": "US",
        "gn_ceid": "US:en",
    },
    ".SI": {
        "exchange": "SES",
        "exchange_label": "SGX Singapore",
        "country": "Singapore",
        "currency": "SGD",
        "timezone": "Asia/Singapore",
        "benchmark_index": "^STI",
        "gn_hl": "en-SG",
        "gn_gl": "SG",
        "gn_ceid": "SG:en",
    },
    ".TW": {
        "exchange": "TAI",
        "exchange_label": "TWSE Taiwan",
        "country": "Taiwan",
        "currency": "TWD",
        "timezone": "Asia/Taipei",
        "benchmark_index": "^TWII",
        "gn_hl": "en-US",
        "gn_gl": "US",
        "gn_ceid": "US:en",
    },
    ".SW": {
        "exchange": "EBS",
        "exchange_label": "SIX Swiss",
        "country": "Switzerland",
        "currency": "CHF",
        "timezone": "Europe/Zurich",
        "benchmark_index": "^SSMI",
        "gn_hl": "en-US",
        "gn_gl": "US",
        "gn_ceid": "US:en",
    },
    ".AS": {
        "exchange": "AMS",
        "exchange_label": "Euronext Amsterdam",
        "country": "Netherlands",
        "currency": "EUR",
        "timezone": "Europe/Amsterdam",
        "benchmark_index": "^AEX",
        "gn_hl": "en-US",
        "gn_gl": "US",
        "gn_ceid": "US:en",
    },
}

DEFAULT_US_META: Dict[str, str] = {
    "exchange": "NMS",
    "exchange_label": "US Equities / ETF",
    "country": "United States",
    "currency": "USD",
    "timezone": "America/New_York",
    "benchmark_index": "^GSPC",
    "gn_hl": "en-US",
    "gn_gl": "US",
    "gn_ceid": "US:en",
}

CRYPTO_META: Dict[str, str] = {
    "exchange": "CCC",
    "exchange_label": "Crypto (USD Spot)",
    "country": "Global",
    "currency": "USD",
    "timezone": "UTC",
    # BTC-USD serves as market beta benchmark for alts; ^GSPC serves as risk-on macro benchmark for BTC-USD
    "benchmark_index": "BTC-USD",
    "gn_hl": "en-US",
    "gn_gl": "US",
    "gn_ceid": "US:en",
}

EXCHANGE_DISPLAY_OVERRIDES: Dict[str, str] = {
    "NMS": "NASDAQ / NYSE (US)",
    "NGM": "NASDAQ (US)",
    "NCM": "NASDAQ (US)",
    "NYQ": "NYSE (US)",
    "PCX": "NYSE Arca / ETF (US)",
    "ASE": "NYSE American (US)",
    "BTS": "Cboe / ETF (US)",
    "NSI": "NSE India",
    "BSE": "BSE India",
    "HKG": "HKEX Hong Kong",
    "KSC": "KRX KOSPI",
    "KOE": "KRX KOSDAQ",
    "TYO": "TSE Tokyo",
    "JPX": "TSE Tokyo",
    "LSE": "LSE London",
    "GER": "XETRA Germany",
    "FRA": "Frankfurt Germany",
    "PAR": "Euronext Paris",
    "TOR": "TSX Toronto",
    "CCC": "Crypto (Spot)",
}

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)


@dataclass
class Settings:
    """Runtime settings loaded from environment variables (optional plug-ins)."""

    apify_token: Optional[str] = field(default=None, repr=False)
    apify_actor_id: Optional[str] = None
    apify_proxy_group: str = "NONE"
    apify_fallback_actor_id: str = "apify/cheerio-scraper"
    exa_api_key: Optional[str] = field(default=None, repr=False)
    sec_user_agent: str = DEFAULT_SEC_USER_AGENT
    hf_home: Optional[str] = None

    @classmethod
    def from_env(
        cls,
        env_path: Optional[Path] = None,
        *,
        overrides: Optional[Dict[str, Optional[str]]] = None,
    ) -> "Settings":
        """Load runtime settings using `os.environ` (via optional `.env`) -> `st.secrets` -> defaults.

        `overrides` supports strictly ephemeral in-memory BYOK credentials without
        mutating `os.environ` or writing secrets to disk.
        """
        target = env_path or (PROJECT_ROOT / ".env")
        if target.exists():
            load_dotenv(target, override=False)
        else:
            load_dotenv(override=False)

        ov = overrides or {}

        def _val(key: str, default: str = "") -> str:
            if key in ov and ov[key] is not None and str(ov[key]).strip():
                return str(ov[key]).strip()
            return get_secret(key, default=default).strip()

        hf_home = _val("HF_HOME") or None
        if hf_home:
            os.environ["HF_HOME"] = hf_home

        return cls(
            apify_token=_val("APIFY_TOKEN") or None,
            apify_actor_id=_val("APIFY_ACTOR_ID") or None,
            apify_proxy_group=(_val("APIFY_PROXY_GROUP", "NONE").upper() or "NONE"),
            apify_fallback_actor_id=_val("APIFY_FALLBACK_ACTOR_ID", "apify/cheerio-scraper")
            or "apify/cheerio-scraper",
            exa_api_key=_val("EXA_API_KEY") or None,
            sec_user_agent=_val("SEC_USER_AGENT", DEFAULT_SEC_USER_AGENT) or DEFAULT_SEC_USER_AGENT,
            hf_home=hf_home,
        )

    def secret_status(self) -> Dict[str, Dict[str, Any]]:
        """Safe diagnostic status — ONLY boolean availability & source tag (never values/prefixes/lengths)."""
        return mask_secret_status(("APIFY_TOKEN", "EXA_API_KEY", "APIFY_ACTOR_ID"))


def ensure_dirs() -> None:
    """Create standard workspace runtime directories."""
    for d in (DATA_RUNS_DIR, CACHE_DIR, REPORTS_RUNS_DIR):
        d.mkdir(parents=True, exist_ok=True)
