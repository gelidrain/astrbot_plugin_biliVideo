"""Independent video and progress messages during automatic summaries."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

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
        config=config, enable_miniapp_detect=True, logger=Mock(), http_client=None,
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
        enable_miniapp_detect=True, logger=Mock(), http_client=http, inflight=SimpleNamespace(run=run),
        orchestrator=SimpleNamespace(generate=generate),
    )
    assert [msg async for msg in auto_detect.handle_auto_detect(services, event)] == [TIP, "结果"]
    fetch.assert_awaited_once_with(http, base.bvid)
    generate.assert_awaited_once_with(base.url + "?p=3")


@pytest.mark.asyncio
@pytest.mark.parametrize("message_id", ["ordinary", "prefixBVabcdefghij123"])
async def test_share_short_url_ignores_qq_message_id(monkeypatch, message_id):
    short = "https://b23.tv/EnMoVzi"
    text = f"【水冷才买几个月就缩缸了？-哔哩哔哩】 {short}"
    raw = SimpleNamespace(id=message_id, content=text)
    event = SimpleNamespace(message_str=text, message_obj=SimpleNamespace(raw_message=raw))
    bvid = "BV1L6mRznENX"
    redirect = AsyncMock(return_value=f"https://www.bilibili.com/video/{bvid}?p=2")
    http = SimpleNamespace(follow_redirect=redirect)
    services = SimpleNamespace(
        config=PluginConfig.from_mapping({"detect": {"detect_show_video_info": True}}),
        enable_miniapp_detect=True, logger=Mock(), http_client=http,
    )
    fetch = AsyncMock(side_effect=BiliVideoError("request failed"))
    monkeypatch.setattr(auto_detect, "get_video_info", fetch)

    assert [msg async for msg in auto_detect.handle_auto_detect(services, event)] == []
    redirect.assert_awaited_once_with(short)
    fetch.assert_awaited_once_with(http, bvid)
    services.logger.debug.assert_called_once_with(f"auto-detect resolved bvid={bvid}")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("plain", "raw", "expected"),
    [
        ("你好", "id=prefixBVabcdefghij123", None),
        ("BV1L6mRznENX", "id=prefixBVabcdefghij123", "BV1L6mRznENX"),
        ("", "id=BVabcdefghij https://www.bilibili.com/video/BV1L6mRznENX?p=2", "BV1L6mRznENX?p=2"),
    ],
)
async def test_only_accept_bare_bvid_in_message_text(plain, raw, expected):
    ctx = auto_detect.parse_event(
        SimpleNamespace(message_str=plain, message_obj=SimpleNamespace(raw_message=raw))
    )
    assert await auto_detect._resolve_video_key(None, ctx, allow_full_text=True) == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("target", ["json", "elements", "path", "missing"])
async def test_qq_official_card_debug_and_resolution(monkeypatch, target):
    bvid = "BV1L6mRznENX"
    raw = SimpleNamespace(
        raw_data={"id": "prefixBVabcdefghij", "author": {"openid": "private-user"},
                  "secret-key": "private-value", "content": "[卡片消息] 小程序\nsource: 哔哩哔哩",
                  "title": "private-title", "preview": "https://qq.ugcimg.cn/private-preview"},
        msg_elements=[],
    )
    if target == "json":
        raw.raw_data["ark"] = {"kv": [{"value": '{"meta":{"detail_1":'
                                              '{"qqdocurl":"https://b23.tv/EnMoVzi?token=private"}}}'}]}
    elif target == "elements":
        raw.msg_elements.append({"data": {"bvid": bvid}})
    elif target == "path":
        raw.raw_data["mini_program"] = {"page_path": f"pages/video%3Fbvid%3D{bvid}"}
    components = [SimpleNamespace(type="at")]
    if target == "missing":
        components.append(SimpleNamespace(type="plain", text=raw.raw_data["content"]))
    event = SimpleNamespace(message_obj=SimpleNamespace(message=components, raw_message=raw))
    http = SimpleNamespace(follow_redirect=AsyncMock(return_value=f"https://www.bilibili.com/video/{bvid}"))
    services = SimpleNamespace(
        config=PluginConfig.from_mapping({"general": {"debug_mode": True},
                                          "detect": {"detect_show_video_info": True}}),
        enable_miniapp_detect=True, logger=Mock(), http_client=http,
    )
    fetch = AsyncMock(side_effect=BiliVideoError("request failed"))
    monkeypatch.setattr(auto_detect, "get_video_info", fetch)
    assert [msg async for msg in auto_detect.handle_auto_detect(services, event)] == []
    logs = str(services.logger.debug.call_args_list)
    assert "QQ card fields=" in logs
    for sensitive in ("private", "secret-key", "BVabcdefghij", "EnMoVzi", "哔哩哔哩", "https://"):
        assert sensitive not in logs
    if target == "missing":
        fetch.assert_not_awaited()
        assert "target_source=none" in logs
        assert "no video key resolved" in logs
    else:
        fetch.assert_awaited_once_with(http, bvid)
        assert "target_source=none" not in logs
    assert http.follow_redirect.await_count == int(target == "json")


@pytest.mark.asyncio
@pytest.mark.parametrize(("title", "query", "raw_only"), [
    ("以防你不知道，Codex 给 xQc 做了专属彩蛋", "以防你不知道", True),
    ("【谷谷歌歌】美国也有自己的梁文峰和梁文谷，谷歌上线谷哥峰哥时段，"
     "我看谷歌和深度求索真是一对苦命鸳鸯，谷歌 Gemini 提升闲时可用额度，谷哥时段畅享更多额度。",
     "【谷谷歌歌】美国也有自己的梁文峰和梁文谷", False),
])
async def test_qq_title_card(monkeypatch, title, query, raw_only):
    fields = [f"title: {title}", "preview: https://qq.ugcimg.cn/BVabcdefghij", "source: 哔哩哔哩"]
    text = "\n".join(["[卡片消息] 小程序", f"摘要: [QQ小程序]{title}",
                      *(fields if raw_only else reversed(fields))])
    event = SimpleNamespace(message_str=text)
    if raw_only:
        event.message_obj = SimpleNamespace(message=[SimpleNamespace(type="at")],
                                            raw_message=SimpleNamespace(raw_data={"content": text}))
    match = SimpleNamespace(bvid="BV1LFUSzTEwo", title=title.replace(" ", ""))
    other = SimpleNamespace(bvid="BV1CjUmz2Ez7", title=title + "续集")
    search = AsyncMock(return_value=SimpleNamespace(results=[other, match]))
    fetch = AsyncMock(side_effect=BiliVideoError("stop"))
    monkeypatch.setattr(auto_detect, "search_videos", search)
    monkeypatch.setattr(auto_detect, "get_video_info", fetch)
    services = SimpleNamespace(config=PluginConfig.from_mapping({}), enable_miniapp_detect=True,
                               http_client=Mock(), logger=Mock())
    assert [m async for m in auto_detect.handle_auto_detect(services, event)] == []
    search.assert_awaited_once_with(services.http_client, query)
    fetch.assert_awaited_once_with(services.http_client, match.bvid)

    other.title = title
    fetch.reset_mock()
    assert [m async for m in auto_detect.handle_auto_detect(services, event)] == []
    fetch.assert_not_awaited()


@pytest.mark.asyncio
async def test_miniapp_switch_and_source(monkeypatch):
    bvid = "BV1LFUSzTEwo"
    search = AsyncMock()
    fetch = AsyncMock(side_effect=BiliVideoError("stop"))
    monkeypatch.setattr(auto_detect, "search_videos", search)
    monkeypatch.setattr(auto_detect, "get_video_info", fetch)
    services = SimpleNamespace(config=PluginConfig.from_mapping({}), enable_miniapp_detect=True,
                               http_client=Mock(), logger=Mock())
    text = "[卡片消息] 小程序\nsource: 其他\ntitle: 测试标题"
    event = SimpleNamespace(message_str=text)
    assert [m async for m in auto_detect.handle_auto_detect(services, event)] == []
    services.config = PluginConfig.from_mapping({"detect": {"detect_miniapp_cards": False}})
    event.message_str = text.replace("其他", "哔哩哔哩")
    assert [m async for m in auto_detect.handle_auto_detect(services, event)] == []
    event.message_str = ""
    event.message_obj = SimpleNamespace(raw_message={"raw_data": {"ark": {"bvid": bvid}}})
    assert [m async for m in auto_detect.handle_auto_detect(services, event)] == []
    search.assert_not_awaited()
    fetch.assert_not_awaited()
    event.message_str = "https://www.bilibili.com/video/" + bvid
    event.message_obj.raw_message = {"raw_data": {"content": event.message_str}}
    assert [m async for m in auto_detect.handle_auto_detect(services, event)] == []
    fetch.assert_awaited_once_with(services.http_client, bvid)


@pytest.mark.asyncio
@pytest.mark.parametrize("suffix", ["", "/?share_source=copy_web&p=2"])
async def test_app_av_share(monkeypatch, suffix):
    from bilivideo.api import endpoints

    monkeypatch.setattr(endpoints, "_video_info_cache", endpoints.LRUTTLCache(max_size=8, ttl_seconds=60))
    request = AsyncMock(return_value={"data": {"bvid": "BV1xx411c7mD", "title": "分享"}})
    run = AsyncMock(side_effect=BiliVideoError("stop", user_message="结束"))
    services = SimpleNamespace(
        config=PluginConfig.from_mapping({"detect": {"detect_auto_summary": True,
                                                     "detect_show_video_info": False}}),
        enable_miniapp_detect=True, logger=Mock(), http_client=SimpleNamespace(request_json=request),
        inflight=SimpleNamespace(run=run),
    )
    event = SimpleNamespace(
        message_str="https://www.bilibili.com/video/av117837863586424" + suffix, plain_result=str,
    )
    assert [msg async for msg in auto_detect.handle_auto_detect(services, event)] == [TIP, "结束"]
    assert request.await_args.kwargs["params"] == {"aid": "117837863586424"}
    assert run.await_args.args[0] == "BV1xx411c7mD" + ("?p=2" if suffix else "")
