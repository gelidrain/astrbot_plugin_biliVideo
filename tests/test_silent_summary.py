"""No acknowledgement, video preview or failure message for missing subtitles."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from bilivideo.core.config import PluginConfig
from bilivideo.core.exceptions import NoUsableSubtitles
from bilivideo.core.types import VideoInfo
from bilivideo.handlers import auto_detect, summary
from bilivideo.search import SearchService

INFO = VideoInfo(bvid="BV1xx411c7mD", title="测试")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("handler", "message"),
    [
        (summary.handle_summary, "/总结 " + INFO.url),
        (summary.handle_latest_video, "/最新视频 12345678"),
        (auto_detect.handle_auto_detect, INFO.url),
    ],
)
async def test_silent_summary(monkeypatch, handler, message):
    monkeypatch.setattr(auto_detect, "get_video_info", AsyncMock(return_value=INFO))
    monkeypatch.setattr(auto_detect, "Plain", str)
    monkeypatch.setattr(summary, "get_latest_videos", AsyncMock(return_value=[INFO]))
    services = Mock(
        config=PluginConfig.from_mapping({"subtitle_only": True, "detect_auto_summary": True}),
        enable_miniapp_detect=True,
    )
    services.cooldown.remaining.return_value = 0
    services.inflight.run = AsyncMock(side_effect=NoUsableSubtitles("empty"))
    event = SimpleNamespace(message_str=message, plain_result=str, chain_result=list)
    assert [msg async for msg in handler(services, event)] == []
    services.inflight.run.assert_awaited_once()


@pytest.mark.asyncio
async def test_batch_skip_without_progress(tmp_path, monkeypatch):
    monkeypatch.setattr("bilivideo.search.get_video_info", AsyncMock(return_value=INFO))
    pipeline = Mock(fetch=AsyncMock(side_effect=NoUsableSubtitles("empty")))
    service = SearchService(data_dir=tmp_path, http_client=Mock(), pipeline=pipeline)
    progress = AsyncMock()
    result = await service.process_bv_list(
        bv_list=[INFO.bvid], folder_name="test", progress_callback=progress
    )
    assert result.skipped_count == 1
    assert result.failed_count == 0
    progress.assert_not_awaited()
