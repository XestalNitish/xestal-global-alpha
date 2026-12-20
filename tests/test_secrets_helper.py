"""Unit tests for centralized secret loading, masking, log redaction, and non-mutation."""

from __future__ import annotations

import logging
import os
import sys
import types
from unittest.mock import patch

from src.config import Settings
from src.secrets_helper import (
    RedactingLogFilter,
    get_secret,
    has_secret,
    mask_secret_status,
    redact_sensitive_text,
    resolve_secret_with_source,
)


def _fake_streamlit_module(secrets_map=None, raise_exc: Exception | None = None):
    mod = types.ModuleType("streamlit")

    class _FakeSecrets:
        def __contains__(self, key):
            if raise_exc is not None:
                raise raise_exc
            return bool(secrets_map and key in secrets_map)

        def __getitem__(self, key):
            if raise_exc is not None:
                raise raise_exc
            return secrets_map[key]

    mod.secrets = _FakeSecrets()
    return mod


def test_secret_precedence_env_over_streamlit_over_default(monkeypatch):
    fake_st = _fake_streamlit_module({"APIFY_TOKEN": "st_token_value_12345", "EXA_API_KEY": "st_exa_value_67890"})
    monkeypatch.setitem(sys.modules, "streamlit", fake_st)
    monkeypatch.setenv("APIFY_TOKEN", "env_token_value_abcde")
    monkeypatch.delenv("EXA_API_KEY", raising=False)
    monkeypatch.delenv("UNSET_TEST_KEY", raising=False)

    assert resolve_secret_with_source("APIFY_TOKEN") == ("env_token_value_abcde", "env")
    assert get_secret("APIFY_TOKEN") == "env_token_value_abcde"
    assert resolve_secret_with_source("EXA_API_KEY") == ("st_exa_value_67890", "streamlit_secrets")
    assert get_secret("EXA_API_KEY") == "st_exa_value_67890"
    assert resolve_secret_with_source("UNSET_TEST_KEY", default="fallback") == ("fallback", "missing")
    assert has_secret("APIFY_TOKEN") is True
    assert has_secret("EXA_API_KEY") is True
    assert has_secret("UNSET_TEST_KEY") is False


def test_missing_streamlit_secrets_falls_back_gracefully(monkeypatch):
    fake_st = _fake_streamlit_module(raise_exc=FileNotFoundError("No secrets.toml"))
    monkeypatch.setitem(sys.modules, "streamlit", fake_st)
    monkeypatch.delenv("APIFY_TOKEN", raising=False)

    assert get_secret("APIFY_TOKEN", default="safe_default") == "safe_default"
    assert resolve_secret_with_source("APIFY_TOKEN") == ("", "missing")
    assert has_secret("APIFY_TOKEN") is False


def test_mask_secret_status_exposes_only_boolean_and_source(monkeypatch):
    raw_apify = "apify_api_SUPERSECRETVALUE999999"
    raw_actor = "private_user/secret-actor"
    fake_st = _fake_streamlit_module({"APIFY_ACTOR_ID": raw_actor})
    monkeypatch.setitem(sys.modules, "streamlit", fake_st)
    monkeypatch.setenv("APIFY_TOKEN", raw_apify)
    monkeypatch.delenv("EXA_API_KEY", raising=False)
    monkeypatch.delenv("APIFY_ACTOR_ID", raising=False)

    status = mask_secret_status(("APIFY_TOKEN", "EXA_API_KEY", "APIFY_ACTOR_ID"))
    assert status == {
        "APIFY_TOKEN": {"available": True, "source": "env"},
        "EXA_API_KEY": {"available": False, "source": "missing"},
        "APIFY_ACTOR_ID": {"available": True, "source": "streamlit_secrets"},
    }
    blob = str(status)
    assert raw_apify not in blob
    assert raw_apify[:10] not in blob
    assert raw_actor not in blob
    assert str(len(raw_apify)) not in blob


def test_redact_sensitive_text_scrubs_values_headers_and_query_params(monkeypatch):
    monkeypatch.setenv("APIFY_TOKEN", "custom_env_secret_123456")
    monkeypatch.delenv("EXA_API_KEY", raising=False)

    sample = (
        "env=custom_env_secret_123456 "
        "byok=ephemeral_byok_987654 "
        "apify=apify_api_ABCDEFGH1234567890 "
        "gh=gho_ABCDEFGHIJ1234567890 "
        "openai=sk-proj_1234567890abcdef "
        "Authorization: Bearer tok_live_xyz987654321 "
        "x-api-key: exa_live_secret_header "
        "url=https://api.example.com/v1?token=query_secret_val&foo=bar "
        "api_key=inline_key_val_77"
    )
    scrubbed = redact_sensitive_text(sample, extra_secrets=("ephemeral_byok_987654",), include_streamlit_secrets=False)
    for leaked in (
        "custom_env_secret_123456",
        "ephemeral_byok_987654",
        "ABCDEFGH1234567890",
        "gho_ABCDEFGHIJ1234567890",
        "sk-proj_1234567890abcdef",
        "tok_live_xyz987654321",
        "exa_live_secret_header",
        "query_secret_val",
        "inline_key_val_77",
    ):
        assert leaked not in scrubbed
    assert "foo=bar" in scrubbed


def test_redacting_log_filter_scrubs_log_records():
    filt = RedactingLogFilter(extra_secrets=("my_byok_token_abcde",))
    record = logging.LogRecord(
        name="test.sec",
        level=logging.WARNING,
        pathname=__file__,
        lineno=1,
        msg="Request failed with %s and x-api-key: %s",
        args=("my_byok_token_abcde", "header_secret_xyz"),
        exc_info=None,
    )
    assert filt.filter(record) is True
    rendered = record.getMessage()
    assert "my_byok_token_abcde" not in rendered
    assert "header_secret_xyz" not in rendered
    assert "[REDACTED]" in rendered


def test_settings_from_env_overrides_do_not_mutate_os_environ(monkeypatch, tmp_path):
    monkeypatch.delenv("APIFY_TOKEN", raising=False)
    monkeypatch.delenv("EXA_API_KEY", raising=False)
    monkeypatch.delenv("APIFY_ACTOR_ID", raising=False)
    fake_st = _fake_streamlit_module(raise_exc=FileNotFoundError("no secrets"))
    monkeypatch.setitem(sys.modules, "streamlit", fake_st)

    with patch("src.config.load_dotenv"):
        cfg = Settings.from_env(
            env_path=tmp_path / "missing.env",
            overrides={"APIFY_TOKEN": "ephemeral_only_token_123", "EXA_API_KEY": "ephemeral_only_exa_456"},
        )

    assert cfg.apify_token == "ephemeral_only_token_123"
    assert cfg.exa_api_key == "ephemeral_only_exa_456"
    assert "APIFY_TOKEN" not in os.environ
    assert "EXA_API_KEY" not in os.environ
    assert "ephemeral_only_token_123" not in repr(cfg)
    assert "ephemeral_only_exa_456" not in repr(cfg)
    assert cfg.secret_status() == {
        "APIFY_TOKEN": {"available": False, "source": "missing"},
        "EXA_API_KEY": {"available": False, "source": "missing"},
        "APIFY_ACTOR_ID": {"available": False, "source": "missing"},
    }
