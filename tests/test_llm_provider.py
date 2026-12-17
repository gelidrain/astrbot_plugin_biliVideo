"""LLM provider factory tests."""

from __future__ import annotations

import pytest

from bilivideo.core.config import PluginConfig
from bilivideo.core.exceptions import LLMError
from bilivideo.llm.provider import DisabledLLMProvider, build_provider


@pytest.mark.asyncio
async def test_openai_compatible_without_credentials_is_disabled() -> None:
    cfg = PluginConfig.from_mapping({"llm_provider": "openai_compatible"})
    provider = build_provider(cfg, astrbot_context=None)

    assert isinstance(provider, DisabledLLMProvider)
    with pytest.raises(LLMError) as exc:
        await provider.chat("hello")
    assert "AI 未配置" in exc.value.user_message


@pytest.mark.asyncio
async def test_openai_http_uses_llm_timeout(monkeypatch) -> None:
    import asyncio

    import aiohttp

    cfg = PluginConfig.from_mapping({
        "llm": {
            "llm_provider": "openai_compatible",
            "llm_api_base": "https://example.com/v1",
            "llm_api_key": "test",
            "llm_timeout": "241",
        }
    })
    provider = build_provider(cfg, astrbot_context=None)

    def timed_out_session(*, timeout):
        assert timeout.total == 241
        raise asyncio.TimeoutError

    monkeypatch.setattr(aiohttp, "ClientSession", timed_out_session)
    with pytest.raises(asyncio.TimeoutError):
        await provider.chat("hello")
