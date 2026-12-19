"""Tests for global symbol resolver and HK/KR/IN/US/Crypto normalization."""

from __future__ import annotations

from src.resolver import normalize_ticker_syntax, resolve_many, resolve_symbol


def test_hk_normalization():
    assert normalize_ticker_syntax("700.HK") == "0700.HK"
    assert normalize_ticker_syntax("00700.HK") == "0700.HK"
    assert normalize_ticker_syntax("09988.HK") == "9988.HK"
    assert normalize_ticker_syntax("5.hk") == "0005.HK"
    assert normalize_ticker_syntax("12345.HK") == "12345.HK"


def test_kr_suffix_preserved():
    ks = resolve_symbol("005930.KS", offline=True)
    kq = resolve_symbol("247540.KQ", offline=True)
    assert ks.ticker == "005930.KS"
    assert ks.currency == "KRW"
    assert ks.benchmark_index == "^KS11"
    assert ks.timezone == "Asia/Seoul"

    assert kq.ticker == "247540.KQ"
    assert kq.currency == "KRW"
    assert kq.benchmark_index == "^KQ11"


def test_global_benchmarks_and_crypto():
    aapl = resolve_symbol("AAPL", offline=True)
    assert aapl.benchmark_index == "^GSPC"
    assert aapl.currency == "USD"

    rel = resolve_symbol("RELIANCE.NS", offline=True)
    assert rel.benchmark_index == "^NSEI"
    assert rel.currency == "INR"
    assert rel.timezone == "Asia/Kolkata"

    btc = resolve_symbol("BTC-USD", offline=True)
    assert btc.is_crypto is True
    assert btc.benchmark_index == "^GSPC"
    assert btc.timezone == "UTC"

    eth = resolve_symbol("ETH-USD", offline=True)
    assert eth.is_crypto is True
    assert eth.benchmark_index == "BTC-USD"


def test_resolve_many_deduplicates_normalized_hk():
    res = resolve_many(["700.HK", "00700.HK", "AAPL", "aapl"], offline=True)
    assert [r.ticker for r in res] == ["0700.HK", "AAPL"]
