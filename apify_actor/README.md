# Xestal Global Alpha — Custom Apify Actor

Lightweight Python Apify Actor (no headless browser, minimal compute units, **$0 proxy default**) that aggregates:
- **Stocktwits public JSON streams** (`US equities` & `Crypto`, native `likes`, `author_followers`, `crowd_sentiment`)
- **Telegram public web previews** (`t.me/s/{channel}`, native `views` count)
- **Naver Mobile Stock News API** (`.KS`/`.KQ`, KST→UTC conversion)
- **AAStocks EN & TC** (`.HK`, HKT→UTC conversion)
- **HKEXnews Regulatory RSS** (`.HK`)
- **Daum Finance cloud-IP probe** (non-fatal reachability check)

Features:
- Incremental Key-Value Store dedup state (`COLLECTOR_STATE`) so repeat runs push only new items.
- Exponential backoff + jitter and structured error tags (`RATE_LIMIT_429`, `BLOCKED_403`, `NOT_FOUND_404`, `TIMEOUT`, `CONNECT_OR_DNS_FAIL`).
- Strictly nullable engagement fields — zero fabricated counts.

See `../SETUP_AND_CONNECT.md` for step-by-step deployment & `.env` setup.
