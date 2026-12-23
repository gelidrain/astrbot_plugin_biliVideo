"""Convert summary Markdown into the standalone HTML page that gets captured.

The Markdown is untrusted (an LLM wrote it from a video transcript), so raw
HTML stays escaped and images become text: the page never needs the network.
"""

from __future__ import annotations

import base64
import functools
import html
import io
import logging
import re
import string
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..core.logging import get_logger
from .pillow_renderer import _normalize_block_math_boundaries, _render_math_image
from .theme import NOTE_THEMES

if TYPE_CHECKING:  # pragma: no cover
    from markdown_it import MarkdownIt
    from markdown_it.token import Token

logger = get_logger("BiliVideo/NoteHtml")

# CSS pixels the template is designed for. The page is zoomed to the configured
# image width, so a wider image is sharper, not sparser.
_LAYOUT_WIDTH = 600

_DEFAULT_TITLE = "AI 视频总结"
_TEMPLATE_PATH = Path(__file__).with_name("note.html.j2")
_FONTS_DIR = Path(__file__).resolve().parents[2] / "fonts"

_TIMESTAMP_RE = re.compile(r"(?:⏱\s*)?\[((?:\d{1,2}:)?\d{1,2}:\d{2})\]")
_TEXT_BLOCK_CLOSERS = {
    "paragraph_close",
    "list_item_close",
    "bullet_list_close",
    "ordered_list_close",
    "blockquote_close",
}
_CJK_RE = re.compile(r"[぀-ヿ㐀-鿿가-힯豈-﫿]")

# Formulas are rasterized above the largest practical screenshot scale.
_MATH_FONT_SIZE = 64


@dataclass(slots=True, frozen=True)
class NoteSection:
    """One chapter; the ``*_html`` fields are already safe to embed."""

    title_html: str
    timestamp: str
    body_html: str
    is_summary: bool


def build_note_html(
    markdown_text: str,
    *,
    image_width: int,
    footer_time: str,
    page_label: str = "",
    theme: str = "light",
) -> str:
    """Render one page of summary Markdown into a self-contained document.

    Args:
        markdown_text: Summary Markdown with one h1 title and h2 chapters.
        image_width: Viewport width in pixels the page has to fill.
        footer_time: Generation time shown in the footer.
        page_label: Page position such as ``2 / 3``; empty for a single image.
        theme: A key of ``NOTE_THEMES``.

    Returns:
        A complete HTML document without external resources.
    """

    md = _markdown_parser()
    colors = NOTE_THEMES[theme]
    # Formulas are images, so their color cannot come from CSS.
    env: dict[str, Any] = {"math_color": colors.ink}
    header_env: dict[str, Any] = {"math_color": colors.header_ink}
    tokens = md.parse(_normalize_block_math_boundaries(markdown_text), env)

    title = _DEFAULT_TITLE
    title_seen = False
    intro: list[Token] = []
    chapters: list[tuple[Token, list[Token]]] = []
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token.type == "heading_open" and token.level == 0 and token.tag in {"h1", "h2"}:
            heading = tokens[index + 1]
            if token.tag == "h1" and not title_seen and not chapters:
                title, title_seen = heading.content, True
            else:
                chapters.append((heading, []))
            index += 3
            continue
        (chapters[-1][1] if chapters else intro).append(token)
        index += 1

    # Continuation pages carry a "(续)" suffix; the page label already says so.
    title, _, author = title.removesuffix("(续)").strip().rpartition(" - ")
    if not title:
        title, author = author, ""

    cjk_font, mono_font = (
        _font_data_uri(name, markdown_text + _TEMPLATE_PATH.read_text(encoding="utf-8"))
        for name in ("NotoSansSC-Regular.subset.otf", "JetBrainsMono-Light.ttf")
    )
    return _template().render(
        title_html=md.renderInline(title, header_env),
        author_html=md.renderInline(author, header_env),
        intro_html=md.renderer.render(intro, md.options, env),
        sections=[_build_section(md, env, heading, body) for heading, body in chapters],
        theme=theme,
        colors=colors,
        footer_time=footer_time,
        page_label=page_label,
        layout_width=_LAYOUT_WIDTH,
        zoom=image_width / _LAYOUT_WIDTH,
        cjk_font=cjk_font,
        mono_font=mono_font,
    )


def _build_section(
    md: MarkdownIt, env: dict[str, Any], heading: Token, body: list[Token]
) -> NoteSection:
    timestamp = ""
    for child in heading.children or []:
        if child.type == "text" and (match := _TIMESTAMP_RE.search(child.content)):
            timestamp = match.group(1)
            child.content = child.content[: match.start()] + child.content[match.end() :]
            break

    # Models sometimes put the marker alone on the line after the heading.
    if not timestamp and body and body[0].type == "paragraph_open":
        first_line, _, rest = body[1].content.partition("\n")
        if match := _TIMESTAMP_RE.fullmatch(first_line.strip()):
            timestamp = match.group(1)
            if rest:
                body[1].children = md.parseInline(rest, env)[0].children
            else:
                body = body[3:]
    if not timestamp:
        timestamp = _pop_trailing_timestamp(body)

    title_html = md.renderer.render([heading], md.options, env).strip()
    return NoteSection(
        title_html=title_html,
        timestamp=timestamp,
        body_html=md.renderer.render(body, md.options, env),
        is_summary="AI总结" in re.sub(r"\s", "", heading.content),
    )


def _pop_trailing_timestamp(body: list[Token]) -> str:
    """Remove and return a chapter's only timestamp if it ends the body text.

    Several timestamps, or one inside a sentence or table, refer to specific
    content rather than the chapter, so they stay where they are.
    """

    texts = [
        child.content
        for token in body
        for child in token.children or []
        if child.type == "text"
    ]
    if sum(len(_TIMESTAMP_RE.findall(text)) for text in texts) != 1:
        return ""

    index = len(body) - 1
    while index >= 0 and body[index].type in _TEXT_BLOCK_CLOSERS:
        index -= 1
    children = body[index].children if index >= 0 and body[index].type == "inline" else None
    if not children or children[-1].type != "text":
        return ""
    text = children[-1].content.rstrip()
    match = _TIMESTAMP_RE.search(text)
    if not match or match.end() != len(text):
        return ""

    children[-1].content = text[: match.start()].rstrip()
    while children and (
        children[-1].type in {"softbreak", "hardbreak"}
        or (children[-1].type == "text" and not children[-1].content)
    ):
        children.pop()
    if not children:
        # Drop the blocks that held only the marker, e.g. an empty list item.
        start, end = index, index + 1
        while start > 0 and end < len(body) and body[start - 1].nesting == 1:
            start, end = start - 1, end + 1
        del body[start:end]
    return match.group(1)


@functools.lru_cache(maxsize=1)
def _template() -> Any:
    from jinja2 import Environment

    return Environment(autoescape=True, trim_blocks=True, lstrip_blocks=True).from_string(
        _TEMPLATE_PATH.read_text(encoding="utf-8")
    )


def _font_data_uri(filename: str, text: str) -> str:
    """Embed only the glyphs ``text`` needs: the full CJK font is 4.6 MB."""

    from fontTools import subset  # a matplotlib dependency

    # It logs dozens of INFO lines per font.
    logging.getLogger("fontTools.subset").setLevel(logging.WARNING)
    options = subset.Options()
    options.hinting = False
    try:
        font = subset.load_font(str(_FONTS_DIR / filename), options)
    except OSError as exc:
        logger.warning(f"font read failed ({filename}): {exc}")
        return ""
    with font:
        subsetter = subset.Subsetter(options)
        # ASCII and punctuation cover what rendering adds, e.g. list numbers.
        subsetter.populate(text=text + string.printable + "•◦▪·（）：")
        subsetter.subset(font)
        buffer = io.BytesIO()
        font.save(buffer)
    return f"data:font/{filename.rsplit('.', 1)[1]};base64,{base64.b64encode(buffer.getvalue()).decode()}"


def _markdown_parser() -> MarkdownIt:
    from markdown_it import MarkdownIt
    from mdit_py_plugins.dollarmath import dollarmath_plugin
    from mdit_py_plugins.tasklists import tasklists_plugin
    from mdit_py_plugins.texmath import texmath_plugin

    md = (
        MarkdownIt("commonmark", {"html": False, "breaks": True})
        .enable(["table", "strikethrough"])
        .use(texmath_plugin, delimiters="brackets")
        # Reject "$5 涨到 $10": prices are far more common than padded math.
        .use(dollarmath_plugin, allow_space=False, allow_digits=False, double_inline=True)
        .use(tasklists_plugin)
    )
    md.inline.ruler.at("emphasis", _cjk_friendly_emphasis)
    md.add_render_rule("text", _render_text)
    md.add_render_rule("image", _render_image)
    for rule in ("math_inline", "math_inline_double", "math_block", "math_block_label"):
        md.add_render_rule(rule, _render_math)
    return md


def _cjk_friendly_emphasis(state: Any, silent: bool) -> bool:
    """Let ``**重点：**内容`` close next to CJK text.

    CommonMark expects whitespace around a marker that touches punctuation,
    which Chinese does not write, so the asterisks would stay visible.
    """

    from markdown_it.rules_inline.emphasis import tokenize

    start = state.pos
    if not tokenize(state, silent):
        return False
    if state.src[start] == "*":
        before = state.src[start - 1 : start]
        after = state.src[state.pos : state.pos + 1]
        can_open = bool(_CJK_RE.match(before)) and bool(after.strip())
        can_close = bool(_CJK_RE.match(after)) and bool(before.strip())
        for delimiter in state.delimiters[start - state.pos :]:
            delimiter.open = delimiter.open or can_open
            delimiter.close = delimiter.close or can_close
    return True


def _render_text(_renderer: Any, tokens: list[Token], idx: int, _options: Any, _env: Any) -> str:
    return _TIMESTAMP_RE.sub(r'<span class="ts">\1</span>', html.escape(tokens[idx].content))


def _render_image(_renderer: Any, tokens: list[Token], idx: int, _options: Any, _env: Any) -> str:
    return f"[图片: {html.escape(tokens[idx].content or '未命名')}]"


def _render_math(_renderer: Any, tokens: list[Token], idx: int, _options: Any, env: Any) -> str:
    formula = tokens[idx].content.strip()
    display = tokens[idx].type != "math_inline"
    # MathText has no display style, so ask for full-size fractions directly.
    source = re.sub(r"\\frac(?![a-zA-Z])", r"\\dfrac", formula) if display else formula
    red, green, blue = bytes.fromhex(env["math_color"].lstrip("#"))
    try:
        image = _render_math_image(
            source, font_size=_MATH_FONT_SIZE, color=(red, green, blue), max_width=100_000
        )
    except Exception as exc:  # MathText raises many types for unsupported TeX
        logger.warning(f"formula render failed; using source: {exc}")
        element = f"<code>{html.escape(formula)}</code>"
    else:
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        descent = image.height - image.info["baseline_ascent"]
        element = (
            f'<img class="math" alt="{html.escape(formula)}" '
            f'src="data:image/png;base64,{base64.b64encode(buffer.getvalue()).decode()}" '
            f'style="width:{image.width / _MATH_FONT_SIZE:.3f}em;'
            f'vertical-align:{-descent / _MATH_FONT_SIZE:.3f}em">'
        )
    return f'<div class="math-block">{element}</div>' if display else element
