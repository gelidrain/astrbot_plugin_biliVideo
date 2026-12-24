"""Inspect structured QQ Official messages without logging their contents."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from urllib.parse import unquote

from ..core.constants import BV_REGEX
from .url_extractor import extract_long_url, extract_short_url, extract_video_key

# Only fixed labels can enter diagnostics. Even unknown dictionary keys can be IDs.
_LINKS = {"qqdocurl", "jumpurl", "url", "link", "pagepath", "path", "targeturl", "videourl"}
_IDS = {"bvid", "videoid"}
_LABELS = _LINKS | _IDS | {
    "ark", "card", "miniapp", "miniprogram", "meta", "detail1", "kv", "value",
    "content", "data", "json", "preview", "source", "title", "msgelements", "extra",
    "attachments", "desc", "summary", "aid", "appid",
}
_SKIP = {"author", "mentions", "messagereference", "reply", "quote", "preview", "sourcelogo", "title"}


@dataclass
class QQCard:
    target: str | None = None
    source: str = "none"
    fields: set[str] = field(default_factory=set)
    truncated: bool = False


def _label(name: object) -> str:
    return name.lower().replace("_", "") if isinstance(name, str) else ""


def miniapp_text(plain: str, raw: object) -> str:
    """QQ Official can expose the card as Plain or only in raw_data.content."""
    data = raw.get("raw_data", raw) if isinstance(raw, dict) else getattr(raw, "raw_data", None)
    content = data.get("content") if isinstance(data, dict) else None
    for text in (content, plain):
        if isinstance(text, str) and re.search(r"\[卡片消息\]\s*小程序", text):
            return text
    return ""


def bili_card_title(text: str) -> str:
    """Read labelled lines in any order. Never use preview URLs as targets."""
    fields = {}
    for line in text.splitlines():
        match = re.fullmatch(r"\s*(source|title|摘要)\s*[:：]\s*(.+)", line, re.I)
        if match:
            fields[match[1].lower()] = match[2].strip()
    if fields.get("source", "").casefold() not in {"哔哩哔哩", "bilibili"}:
        return ""
    title = fields.get("title") or fields.get("摘要", "").removeprefix("[QQ小程序]").strip()
    return title if 2 <= len(title) <= 256 else ""


def inspect_qq_card(raw: object) -> QQCard | None:
    """Read the adapter's raw_data and msg_elements, including JSON inside Ark values."""
    if isinstance(raw, dict):
        data = raw.get("raw_data")
        if data is None and "msg_elements" in raw:
            data = raw
        elements = raw.get("msg_elements")
    else:
        data = getattr(raw, "raw_data", None)
        elements = getattr(raw, "msg_elements", None)
    if not isinstance(data, dict) and not isinstance(elements, list):
        return None

    result = QQCard()
    remaining = 512
    fallback: tuple[str, str] | None = None

    def visit(value: object, path: str, label: str = "", depth: int = 0) -> None:
        nonlocal remaining, fallback
        if depth > 12 or remaining <= 0:
            result.truncated = True
            return
        remaining -= 1
        if isinstance(value, dict):
            for name, child in value.items():
                if remaining <= 0:
                    result.truncated = True
                    break
                key = _label(name)
                if key == "value" and _label(value.get("key")) in _LINKS | _IDS:
                    key = _label(value["key"])
                if key in _LABELS:
                    result.fields.add(key)
                if key not in _SKIP:
                    visit(child, path + "." + (key if key in _LABELS else "*"), key, depth + 1)
        elif isinstance(value, list):
            for child in value:
                if remaining <= 0:
                    result.truncated = True
                    break
                visit(child, path + "[]", label, depth + 1)
        elif isinstance(value, str):
            if len(value) > 65536:
                result.truncated = True
                return
            text = value.strip()
            if text.startswith(("{", "[")):
                try:
                    nested = json.loads(text)
                except (ValueError, RecursionError):
                    pass  # QQ also sends plain text beginning with "[卡片消息]".
                else:
                    visit(nested, path, label, depth + 1)
                    return
            if result.target:
                return
            if label in _IDS and BV_REGEX.fullmatch(text):
                result.target = text
            elif label in _LINKS or label in {"content", "value"}:
                text = text.replace(r"\/", "/").replace("&amp;", "&")
                if label in _LINKS and "://" not in text:
                    text = unquote(text)
                url = extract_long_url(text)
                if url and extract_video_key(url.partition("?")[0]):
                    result.target = url
                else:
                    result.target = extract_short_url(text)
                if not result.target and label in _LINKS and "://" not in text:
                    match = re.search(r"[?&]bvid=(BV[A-Za-z0-9]{10})(?:[&#]|$)", text)
                    if match:
                        result.target = match[1]
            if result.target:
                if label == "content":
                    fallback = fallback or (result.target, path)
                    result.target = None
                else:
                    result.source = path

    if isinstance(data, dict):
        result.fields.add("raw_data")
        visit(data, "raw_data")
    if isinstance(elements, list):
        result.fields.add(f"msg_elements[{len(elements)}]")
        if not isinstance(data, dict) or elements is not data.get("msg_elements"):
            visit(elements, "msg_elements")
    if not result.target and fallback:
        result.target, result.source = fallback
    return result
