"""Scheduled delivery and per-target retries for subscription updates."""

from __future__ import annotations

import contextlib
import time
from typing import Any

from ..core.exceptions import BiliVideoError, NoUsableSubtitles
from ..core.types import LatestVideo, VideoInfo
from ..messaging.forward import build_video_forward_nodes
from ..services import BiliVideoServices
from ..subscription.manager import Subscription
from ..subscription.updates import unseen_videos
from ._render_helper import render_note_components

try:
    from astrbot.api.event import MessageChain  # type: ignore[import]
    from astrbot.api.message_components import Image, Plain  # type: ignore[import]
except Exception:  # pragma: no cover
    Plain = Image = MessageChain = None  # type: ignore[assignment]


async def push_callback(
    services: BiliVideoServices,
    origin: str,
    sub: Subscription,
) -> int:
    if services.astrbot_context is None:
        services.logger.error("push_callback: astrbot_context is None; cannot deliver push")
        return 0
    # Serialize per subscription and re-read state under the lock: `sub` is a
    # snapshot from scan start, so a concurrent manual /检查更新 may already
    # have pushed and recorded this video.
    async with services.push_locks.acquire((origin, sub.mid)):
        fresh = await services.subscription_manager.get_subscription(origin, sub.mid)
        if fresh is None:  # unsubscribed while waiting for the lock
            return 0
        return await _push_if_new(services, origin, fresh)


async def _push_if_new(
    services: BiliVideoServices,
    origin: str,
    sub: Subscription,
) -> int:
    manager = services.subscription_manager
    targets = await manager.get_push_origins() or [origin]
    try:
        videos = await unseen_videos(services.http_client, sub)
    except BiliVideoError as exc:
        services.logger.warning(f"latest fetch failed for {sub.name}: {exc}")
        videos = []  # previously queued deliveries can still be retried
    if videos and not sub.last_bvid and not sub.scanned_at and not sub.scanned_bvid:
        latest = videos[0]
        await manager.update_last_video(origin, sub.mid, latest.bvid, latest.pubdate)
        return 0

    if videos:
        for video in videos:
            sub.pending.setdefault(video.bvid, (video, targets.copy()))
        sub.scanned_bvid = videos[-1].bvid
        sub.scanned_at = videos[-1].pubdate
        await manager.save_progress(origin, sub)

    pushed = 0
    for bvid, (video, waiting) in list(sub.pending.items()):
        # Removed targets must never receive retries. Checkpoint after each
        # accepted send so a cancelled scan won't repeat it on the next run.
        active = [target for target in waiting if target in targets]
        if active != waiting:
            waiting[:] = active
            await _save_delivery(services, origin, sub, bvid)
        if not active:
            continue
        try:
            components = await _build_chain(services, sub, video)
        except NoUsableSubtitles:
            waiting.clear()
            await _save_delivery(services, origin, sub, bvid)
            continue
        if not components:
            continue
        sent = False
        for target in active:
            try:
                mc = MessageChain(chain=components)
                ok = await services.astrbot_context.send_message(target, mc)
            except Exception as exc:
                services.logger.error(f"push to {target} failed: {exc}")
                continue
            if not ok:
                services.logger.warning(f"push to {target} rejected for {bvid}")
                continue
            sent = True
            waiting.remove(target)
            await _save_delivery(services, origin, sub, bvid)
        pushed += int(sent)
    return pushed


async def _save_delivery(
    services: BiliVideoServices, origin: str, sub: Subscription, bvid: str
) -> None:
    if not sub.pending[bvid][1]:
        del sub.pending[bvid]
    if not sub.pending:
        sub.last_bvid = sub.scanned_bvid
        sub.scanned_bvid = ""
    await services.subscription_manager.save_progress(origin, sub)


async def _build_chain(
    services: BiliVideoServices,
    sub: Subscription,
    latest: LatestVideo,
) -> list[Any]:
    push_header = f"🔔 UP主【{sub.name}】发布了新视频!\n"
    config = services.config
    if Plain is None:  # AstrBot message components unavailable; cannot build a chain
        services.logger.error("scheduled push: Plain component unavailable; skipping")
        return []
    bvid = latest.bvid
    video_url = f"https://www.bilibili.com/video/{bvid}"
    info: VideoInfo | None = None

    if not config.auto_push_summary:
        # basic info only
        lines = [push_header + f"📺 {latest.title}"]
        if latest.description:
            desc = latest.description if len(latest.description) <= 100 else latest.description[:100] + "..."
            lines.append(f"📝 简介: {desc}")
        if latest.pubdate:
            with contextlib.suppress(ValueError, OSError):
                lines.append(
                    f"📅 发布: {time.strftime('%Y-%m-%d %H:%M', time.localtime(latest.pubdate))}"
                )
        lines.append(f"🔗 {video_url}")
        chain: list[Any] = []
        if latest.pic and Image is not None:
            chain.append(Image.fromURL(latest.pic))
        chain.append(Plain("\n".join(lines)))
        return chain

    # Generate summary
    try:
        note = await services.orchestrator.generate(video_url)
        info = note.video_info
        rendered = await render_note_components(services, note.markdown)
    except NoUsableSubtitles:
        raise
    except BiliVideoError as exc:
        services.logger.warning(f"summary generation failed: {exc}")
        return [Plain(f"{push_header}📺 {latest.title}\n🔗 {video_url}\n{exc.user_message}")]

    if config.enable_forward_message and info is not None:
        try:
            forward = build_video_forward_nodes(
                info,
                rendered,
                bot_name=config.forward_bot_name,
                bot_uin=config.forward_bot_uin,
                header=push_header.rstrip(),
            )
            return [forward]
        except Exception as exc:
            services.logger.warning(f"forward path failed, fallback: {exc}")

    if isinstance(rendered, list):
        return [Plain(push_header), *list(rendered)]
    if info is not None:
        # fall back to header + info+rendered
        body = f"{push_header}━━━━━━━━━━━━━━━━━━━\n\n{rendered}"
        return [Plain(body)]
    return [Plain(push_header + str(rendered))]
