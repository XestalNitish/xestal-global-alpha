"""Apify Python Actor entrypoint with KV Store incremental dedup state & $0 proxy default."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone

import httpx
from apify import Actor

from src.scrapers import collect_all_sources

STATE_KEY = "COLLECTOR_STATE"
SUMMARY_KEY = "LAST_RUN_SUMMARY"


async def main() -> None:
    async with Actor:
        actor_input = await Actor.get_input() or {}
        use_proxy = bool(actor_input.get("useProxy", False))
        proxy_group = str(actor_input.get("proxyGroup", "NONE")).upper()
        proxy_url = None

        if use_proxy and proxy_group == "DATACENTER":
            proxy_cfg = await Actor.create_proxy_configuration(groups=["DATACENTER"])
            if proxy_cfg:
                proxy_url = await proxy_cfg.new_url()

        kv_store = await Actor.open_key_value_store(name="xestal-global-alpha-state")
        prior_state = await kv_store.get_value(STATE_KEY) or {}
        seen_ids = [] if actor_input.get("resetDedupState", False) else list(prior_state.get("seen_ids") or [])

        Actor.log.info(
            "Starting Xestal Global Alpha Collector | tickers=%s | use_proxy=%s | prior_seen=%d",
            actor_input.get("tickers"),
            use_proxy,
            len(seen_ids),
        )

        client_kwargs = {"timeout": 15.0, "follow_redirects": True}
        if proxy_url:
            client_kwargs["proxy"] = proxy_url

        with httpx.Client(**client_kwargs) as client:
            fresh_items, updated_seen, health = collect_all_sources(
                actor_input, client=client, seen_ids=seen_ids
            )

        if fresh_items:
            await Actor.push_data(fresh_items)

        now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        await kv_store.set_value(STATE_KEY, {"seen_ids": updated_seen, "last_run_utc": now_utc})
        await kv_store.set_value(SUMMARY_KEY, {"run_utc": now_utc, "pushed_items": len(fresh_items), "health": health})
        Actor.log.info("Done | pushed=%d | health=%s", len(fresh_items), health)


if __name__ == "__main__":
    asyncio.run(main())
