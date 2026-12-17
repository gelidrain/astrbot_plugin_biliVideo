"""Independent video and progress messages during automatic summaries."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bilivideo.core.config import PluginConfig
from bilivideo.core.exceptions import BiliVideoError
from bilivideo.core.types import VideoInfo
from bilivideo.handlers import auto_detect

TIP = "⏳ 正在生成视频总结..."


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("settings", "fail", "expected"),
    [
        ({}, False, ["info", TIP, "总结"]),
        ({"detect_show_video_info": False}, False, [TIP, "总结"]),
        ({"detect_show_summary_tip": False}, False, ["info", "总结"]),
        ({"detect_show_video_info": False, "detect_show_summary_tip": False}, False, ["总结"]),
        ({"detect_show_video_info": False, "detect_show_summary_tip": False}, True, ["总结失败"]),
        ({"detect_show_video_info": False, "detect_auto_summary": False}, False, []),
    ],
)
async def test_auto_detect_messages(monkeypatch, settings, fail, expected):
    config = PluginConfig.from_mapping({"detect": {"detect_auto_summary": True, **settings}})
    info = VideoInfo(bvid="BV1xx411c7mD", title="标题", pic="//example.org/cover.jpg")
    fetch = AsyncMock(return_value=info)
    monkeypatch.setattr(auto_detect, "get_video_info", fetch)
    monkeypatch.setattr(auto_detect, "Plain", str)
    monkeypatch.setattr(auto_detect, "Image", SimpleNamespace(fromURL=str))
    monkeypatch.setattr(auto_detect, "render_note_components", AsyncMock(return_value="总结"))
    run = AsyncMock(return_value=SimpleNamespace(markdown="总结"))
    if fail:
        run.side_effect = BiliVideoError("internal", user_message="总结失败")
    services = SimpleNamespace(
        config=config, enable_miniapp_detect=True, http_client=None,
        inflight=SimpleNamespace(run=run),
    )

    def chain_result(chain):
        assert chain[0] == info.normalized_pic
        assert info.title in chain[1]
        return "info"

    event = SimpleNamespace(message_str=info.url, plain_result=str, chain_result=chain_result)
    assert [msg async for msg in auto_detect.handle_auto_detect(services, event)] == expected
    if not expected:
        fetch.assert_not_awaited()


@pytest.mark.asyncio
async def test_napcat_json_without_text_resolves_part(monkeypatch):
    base = VideoInfo(bvid="BV1xx411c7mD", title="课程")
    fetch = AsyncMock(return_value=base)
    monkeypatch.setattr(auto_detect, "get_video_info", fetch)
    monkeypatch.setattr(auto_detect, "render_note_components", AsyncMock(return_value="结果"))
    card = {"meta": {"detail_1": {"qqdocurl": "https://b23.tv/test"}}}
    component = SimpleNamespace(type="json", data=card)
    event = SimpleNamespace(
        message_str="", message_obj=SimpleNamespace(message=[component]), plain_result=str
    )
    http = SimpleNamespace(follow_redirect=AsyncMock(return_value=base.url + "?share=1&p=3"))
    generate = AsyncMock(return_value=SimpleNamespace(markdown="结果"))

    async def run(key, factory):
        assert key == base.bvid + "?p=3"
        return await factory()

    services = SimpleNamespace(
        config=PluginConfig.from_mapping({"detect": {"detect_auto_summary": True,
                                                     "detect_show_video_info": False}}),
        enable_miniapp_detect=True, http_client=http, inflight=SimpleNamespace(run=run),
        orchestrator=SimpleNamespace(generate=generate),
    )
    assert [msg async for msg in auto_detect.handle_auto_detect(services, event)] == [TIP, "结果"]
    fetch.assert_awaited_once_with(http, base.bvid)
    generate.assert_awaited_once_with(base.url + "?p=3")
