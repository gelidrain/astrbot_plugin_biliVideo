"""Find unseen submissions in chronological order for both check paths."""

from __future__ import annotations

from ..api.client import BilibiliHTTPClient
from ..api.endpoints import get_latest_videos
from ..core.types import LatestVideo
from .manager import Subscription

_PAGE_SIZE = 30
_LEGACY_PAGE_LIMIT = 10


async def unseen_videos(client: BilibiliHTTPClient, sub: Subscription) -> list[LatestVideo]:
    cursor = sub.scanned_bvid or sub.last_bvid
    unseen: dict[str, LatestVideo] = {}
    page = 1
    while True:
        videos = await get_latest_videos(client, sub.mid, count=_PAGE_SIZE, page=page, strict=True)
        before = len(unseen)
        for video in videos:
            if not video.bvid:
                continue
            if not cursor and not sub.scanned_at:
                return [video]  # first sighting establishes the baseline
            if video.bvid == cursor:
                return list(reversed(unseen.values()))
            if sub.scanned_at and video.pubdate and video.pubdate < sub.scanned_at:
                break
            unseen[video.bvid] = video
        else:
            # Older subscriptions have no timestamp to stop at if the
            # previously seen video has been removed.
            more = sub.scanned_at or page < _LEGACY_PAGE_LIMIT
            if len(videos) == _PAGE_SIZE and len(unseen) > before and more:
                page += 1
                continue
        break

    # A deleted cursor must not cause a replay of the entire channel.
    if not sub.scanned_at:
        return list(unseen.values())[:1]
    return [v for v in reversed(unseen.values()) if v.pubdate > sub.scanned_at]
