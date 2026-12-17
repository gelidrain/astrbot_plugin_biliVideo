"""Delivery checkpoints survive restarts and partial platform failures."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from bilivideo.access.keyed_lock import KeyedLocks
from bilivideo.core.config import PluginConfig
from bilivideo.core.exceptions import NetworkError, NoUsableSubtitles
from bilivideo.core.types import LatestVideo
from bilivideo.handlers import scheduled_push, subscription
from bilivideo.subscription import updates
from bilivideo.subscription.manager import SubscriptionManager

OLD = LatestVideo("old", "old", pubdate=1)
A = LatestVideo("a", "first", pubdate=2)
B = LatestVideo("b", "second", pubdate=3)


async def setup_push(tmp_path, monkeypatch, videos):
    manager = SubscriptionManager(str(tmp_path))
    await manager.add_subscription("o", "mid", "up")
    await manager.update_last_video("o", "mid", OLD.bvid, OLD.pubdate)
    monkeypatch.setattr(updates, "get_latest_videos", AsyncMock(return_value=videos))
    monkeypatch.setattr(scheduled_push, "MessageChain", SimpleNamespace)
    monkeypatch.setattr(scheduled_push, "Plain", str)
    return SimpleNamespace(
        subscription_manager=manager, http_client=None, push_locks=KeyedLocks(),
        config=PluginConfig.from_mapping({"enable_auto_push": True, "auto_push_summary": False}),
        astrbot_context=SimpleNamespace(send_message=AsyncMock(return_value=True)), logger=Mock(),
    )


async def push(services):
    sub = await services.subscription_manager.get_subscription("o", "mid")
    return await scheduled_push.push_callback(services, "o", sub)


@pytest.mark.asyncio
async def test_catch_up_in_order_and_only_once(tmp_path, monkeypatch):
    services = await setup_push(tmp_path, monkeypatch, [B, A, A, OLD])
    assert await push(services) == 2
    assert await push(services) == 0
    calls = services.astrbot_context.send_message.await_args_list
    assert [c.args[1].chain[0].splitlines()[1] for c in calls] == ["📺 first", "📺 second"]


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [False, RuntimeError("offline")])
async def test_retry_only_failed_target_after_restart(tmp_path, monkeypatch, failure):
    services = await setup_push(tmp_path, monkeypatch, [A, OLD])
    manager = services.subscription_manager
    await manager.add_push_target("x")
    await manager.add_push_target("y")
    send = services.astrbot_context.send_message
    send.side_effect = [True, failure, True]
    assert await push(services) == 1
    manager.close()
    services.subscription_manager = SubscriptionManager(str(tmp_path))
    updates.get_latest_videos.side_effect = NetworkError()
    assert await push(services) == 1
    assert [call.args[0] for call in send.await_args_list] == ["x", "y", "y"]
    assert await push(services) == 0


@pytest.mark.asyncio
async def test_false_is_failure_and_newer_post_does_not_displace_retry(tmp_path, monkeypatch):
    videos = [A, OLD]
    services = await setup_push(tmp_path, monkeypatch, videos)
    send = services.astrbot_context.send_message
    send.side_effect = [False, True, True]
    assert await push(services) == 0
    assert (await services.subscription_manager.get_subscription("o", "mid")).last_bvid == OLD.bvid
    videos.insert(0, B)
    assert await push(services) == 2
    assert await push(services) == 0


@pytest.mark.asyncio
async def test_manual_check_preserves_other_targets(tmp_path, monkeypatch):
    services = await setup_push(tmp_path, monkeypatch, [B, A, OLD])
    await services.subscription_manager.add_push_target("x")
    services.orchestrator = SimpleNamespace(generate=AsyncMock(side_effect=NetworkError()))
    event = SimpleNamespace(unified_msg_origin="o", plain_result=str)
    messages = [msg async for msg in subscription.handle_check_updates(services, event)]
    assert "2 个新视频" in messages[-1]
    assert await push(services) == 2
    updates.get_latest_videos.side_effect = NetworkError()
    messages = [msg async for msg in subscription.handle_check_updates(services, event)]
    assert "检查失败" in messages[-1]


@pytest.mark.asyncio
async def test_pagination_handles_overlap_and_legacy_cursor(tmp_path, monkeypatch):
    services = await setup_push(tmp_path, monkeypatch, [])
    await services.subscription_manager.update_last_video("o", "mid", OLD.bvid)
    monkeypatch.setattr(updates, "_PAGE_SIZE", 2)
    updates.get_latest_videos.side_effect = [[B, A], [A, OLD]]
    assert await push(services) == 2
    assert [c.kwargs["page"] for c in updates.get_latest_videos.await_args_list] == [1, 2]


@pytest.mark.asyncio
async def test_empty_channel_first_post_and_removed_target(tmp_path, monkeypatch):
    services = await setup_push(tmp_path, monkeypatch, [A])
    manager = services.subscription_manager
    await manager.update_last_video("o", "mid", "", pubdate=1)
    await manager.add_push_target("x")
    services.astrbot_context.send_message.return_value = False
    assert await push(services) == 0
    await manager.remove_push_target("x")
    assert await push(services) == 0
    services.astrbot_context.send_message.assert_awaited_once()
    assert not (await manager.get_subscription("o", "mid")).pending


@pytest.mark.asyncio
async def test_first_scan_legacy_subscription_does_not_replay(tmp_path, monkeypatch):
    services = await setup_push(tmp_path, monkeypatch, [B, A])
    await services.subscription_manager.update_last_video("o", "mid", "")
    assert await push(services) == 0
    services.astrbot_context.send_message.assert_not_awaited()
    assert (await services.subscription_manager.get_subscription("o", "mid")).last_bvid == B.bvid


@pytest.mark.asyncio
@pytest.mark.parametrize("manual", [True, False])
async def test_no_subtitles_skipped_without_message_or_retry(tmp_path, monkeypatch, manual):
    services = await setup_push(tmp_path, monkeypatch, [A, OLD])
    services.config = PluginConfig.from_mapping({"subtitle_only": True, "auto_push_summary": True})
    generate = AsyncMock(side_effect=NoUsableSubtitles("empty"))
    services.orchestrator = SimpleNamespace(generate=generate)
    if manual:
        event = SimpleNamespace(unified_msg_origin="o", plain_result=str)
        assert [msg async for msg in subscription.handle_check_updates(services, event)] == []
    else:
        assert await push(services) == 0
    assert await push(services) == 0
    generate.assert_awaited_once()
    services.astrbot_context.send_message.assert_not_awaited()
