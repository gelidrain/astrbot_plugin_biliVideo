"""`on_all_message` auto-detect handler.

Refactored from a ~300-line nested branch in the original `main.py` into
clear stages:

  1. Reject obvious quoted/replied messages (the user is likely answering
     someone, not requesting a summary).
  2. Build a `MessageContext` so subsequent code knows what the user
     actually typed vs. what was quoted.
  3. Search a strict ordering of sources for a Bilibili URL.
  4. If found, fetch info via the typed API and send back the configured
     fields (cover, uploader, etc.). Optionally trigger a summary.
"""

from __future__ import annotations

import html
import re
import unicodedata
from collections.abc import AsyncIterator

from ..access.control import is_allowed
from ..api.endpoints import get_video_info, search_videos
from ..core.constants import BV_REGEX
from ..core.exceptions import BiliVideoError, NoUsableSubtitles
from ..messaging.builders import format_video_summary_lines
from ..parsing.message_router import (
    looks_like_quoted_message,
    parse_event,
    url_from_card,
    url_from_raw_payload,
)
from ..parsing.qq_card import QQCard, bili_card_title, inspect_qq_card, miniapp_text
from ..parsing.triggers import TriggerSet
from ..parsing.url_extractor import (
    extract_long_url,
    extract_short_url,
    extract_video_key,
    is_bilibili_domain,
)
from ..services import BiliVideoServices
from ._render_helper import render_note_components
from ._send_helper import yield_note_response

try:
    from astrbot.api.message_components import Image, Plain  # type: ignore[import]
except Exception:  # pragma: no cover - test stub
    Image = Plain = None  # type: ignore[assignment]


async def handle_auto_detect(
    services: BiliVideoServices, event: object
) -> AsyncIterator[object]:
    if not services.enable_miniapp_detect:
        return

    if not (services.config.detect_show_video_info or services.config.detect_auto_summary):
        return

    ctx = parse_event(event)

    # Hard intercept: any message with reply markers is *not* a paste.
    if looks_like_quoted_message(ctx.raw_message, ctx.plain_text) or ctx.is_reply:
        triggers = TriggerSet(services.config.trigger_keywords)
        if not triggers.matches(ctx.plain_text):
            services.logger.debug("auto-detect skip: quoted message without trigger")
            return

    # Skip command messages
    if ctx.plain_text.strip().startswith("/"):
        return

    if not is_allowed(getattr(event, "unified_msg_origin", ""), config=services.config):
        return

    # An @mention can be the only visible component of a QQ Official card.
    card = inspect_qq_card(ctx.raw_payload)
    text_card = miniapp_text(ctx.plain_text, ctx.raw_payload)
    if not services.config.detect_miniapp_cards:
        if text_card or ctx.json_card_text or url_from_card(ctx.plain_text):
            return
        if card and card.target and card.source != "raw_data.content":
            return
        if not card and url_from_raw_payload(ctx.raw_payload):
            return
    hint = TriggerSet.has_bilibili_hint(ctx.plain_text)
    if card and services.config.debug_mode and (
        hint or card.target or ctx.json_card_text or "小程序" in ctx.plain_text
        or card.fields.intersection({"ark", "card", "miniapp", "miniprogram", "msgelements", "aid"})
    ):
        fields = ",".join(sorted(card.fields))
        services.logger.debug(
            f"QQ card fields=[{fields}] target_source={card.source} truncated={card.truncated}"
        )
    if ctx.has_at and not text_card and not ctx.json_card_text and not hint and not (card and card.target):
        return

    key = await _resolve_video_key(
        services, ctx, allow_full_text=not ctx.is_reply, card=card, text_card=bool(text_card)
    )
    if not key and text_card and not ctx.is_reply:
        title = bili_card_title(text_card)
        if title:
            key = await _search_card_title(services, title)
    if not key:
        if card and (hint or card.target or ctx.json_card_text):
            services.logger.debug("QQ card: no video key resolved")
        return

    video_id, separator, query = key.partition("?")
    id_type = "aid" if video_id.startswith("av") else "bvid"
    services.logger.debug(f"auto-detect resolved {id_type}={video_id}")
    try:
        info = await get_video_info(services.http_client, video_id)
        key = info.bvid + separator + query
        info = info.for_key(key)
    except BiliVideoError as exc:
        services.logger.warning(f"video info fetch failed: {exc}")
        return

    defer_info = services.config.detect_auto_summary and services.config.subtitle_only
    chain: list[object] = []
    if services.config.detect_show_video_info:
        if services.config.detect_show_cover and info.normalized_pic and Image is not None:
            chain.append(Image.fromURL(info.normalized_pic))
        if Plain is not None:
            text = "\n".join(format_video_summary_lines(info, config=services.config))
            chain.append(Plain(text))

        if chain and not defer_info:
            yield event.chain_result(chain)  # type: ignore[attr-defined]

    if services.config.detect_auto_summary:
        if services.config.detect_show_summary_tip and not defer_info:
            yield event.plain_result("⏳ 正在生成视频总结...")  # type: ignore[attr-defined]
        try:
            note = await services.inflight.run(
                key, lambda: services.orchestrator.generate(info.url)
            )
        except NoUsableSubtitles:
            return
        except BiliVideoError as exc:
            yield event.plain_result(exc.user_message)  # type: ignore[attr-defined]
            return
        if chain and defer_info:
            yield event.chain_result(chain)  # type: ignore[attr-defined]
        components = await render_note_components(services, note.markdown)
        async for resp in yield_note_response(services, event, components, video_info=info):
            yield resp


# ──────────────────────────── helpers ──────────────────────────────


def _normalize_title(title: str) -> str:
    return "".join(unicodedata.normalize("NFKC", html.unescape(title)).casefold().split())


async def _search_card_title(services: BiliVideoServices, title: str) -> str | None:
    # Long queries and mixed-language titles can give zero results on Bilibili.
    clause = re.split(r"[，,。！？!?]", title, maxsplit=1)[0].strip()
    queries = [title[:30]]
    if 6 <= len(clause) < len(queries[0]):
        queries.insert(0, clause)
    expected = _normalize_title(title)
    for query in queries:
        try:
            result = await search_videos(services.http_client, query)
        except BiliVideoError:
            services.logger.debug("QQ card title search failed")
            return None
        if not result:
            return None
        matches = {
            item.bvid for item in result.results
            if _normalize_title(item.title) == expected and BV_REGEX.fullmatch(item.bvid)
        }
        if matches:
            if len(matches) == 1:
                return matches.pop()
            services.logger.debug("QQ card title search ambiguous")
            return None
    services.logger.debug("QQ card title search found no exact match")
    return None


async def _resolve_video_key(
    services: BiliVideoServices,
    ctx,
    *,
    allow_full_text: bool,
    card: QQCard | None = None,
    text_card: bool = False,
) -> str | None:
    """Run the resolution waterfall: card → JSON in raw → text → short URL."""

    # 1. JSON card from raw payload
    bili_url = card.target if card else url_from_raw_payload(ctx.raw_payload)
    if (
        not text_card and card and card.source == "raw_data.content"
        and bili_url and bili_url in ctx.plain_text
    ):
        # Preserve ordinary text ordering and avoid retrying a failed short link.
        bili_url = None

    # 2. JSON card stringified into a component
    if not bili_url and ctx.json_card_text:
        bili_url = url_from_card(ctx.json_card_text)

    # 3. message_str itself may be a JSON object (rare)
    if not card and not bili_url and ctx.raw_message.strip().startswith("{"):
        bili_url = url_from_card(ctx.raw_message)

    if text_card and not bili_url:
        bili_url = extract_long_url(ctx.plain_text) or extract_short_url(ctx.plain_text)

    if bili_url:
        key = extract_video_key(bili_url, allow_av_url=True)
        if key:
            return key
        if is_bilibili_domain(bili_url):
            resolved = await services.http_client.follow_redirect(bili_url)
            if resolved:
                key = extract_video_key(resolved, allow_av_url=True)
                if key:
                    return key

    # Preview tokens and titles in a rendered card are not user-entered IDs.
    if text_card:
        return None

    # QQ message IDs can contain BV-like tokens. Only accept bare IDs in user text.
    key = extract_video_key(ctx.plain_text, allow_av_url=True)
    if key:
        return key

    short_url = extract_short_url(ctx.plain_text)
    if not card and not short_url and allow_full_text:
        long_url = extract_long_url(ctx.raw_message)
        if long_url:
            key = extract_video_key(long_url, allow_av_url=True)
            if key:
                return key
        short_url = extract_short_url(ctx.raw_message)
    if short_url:
        resolved = await services.http_client.follow_redirect(short_url)
        if resolved:
            return extract_video_key(resolved, allow_av_url=True)

    return None
