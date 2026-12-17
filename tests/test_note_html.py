"""Markdown semantics of the HTML page used by the Playwright renderer."""

from __future__ import annotations

import base64
import io
import re

import pytest
from PIL import Image

from bilivideo.render.note_html import build_note_html


def _main(markdown: str) -> str:
    document = build_note_html(markdown, image_width=900, footer_time="2026-01-01 00:00")
    return document.split("<header>", 1)[1]


@pytest.mark.parametrize(
    ("markdown", "expected"),
    [
        ("**重点：**内容", "<strong>重点：</strong>内容"),
        ("这是**“核心”**观点", "这是<strong>“核心”</strong>观点"),
        ("**占比（30%）**的部分", "<strong>占比（30%）</strong>的部分"),
        ("2 * 3 * 4", "2 * 3 * 4"),
        ("从 $5 涨到 $10", "从 $5 涨到 $10"),
    ],
)
def test_chinese_emphasis_and_prices(markdown: str, expected: str) -> None:
    assert expected in _main(markdown)


@pytest.mark.parametrize(
    "chapter",
    ["## 章节 [01:02]\n正文", "## 章节\n[01:02]\n正文", "## 章节\n\n[01:02]\n\n正文"],
)
def test_chapter_timestamp_moves_into_heading(chapter: str) -> None:
    body = _main(f"# 视频标题 - 作者\n\n{chapter}")

    assert "<h1>视频标题</h1>" in body
    assert '<p class="author">作者</p>' in body
    assert "<h2>章节</h2>" in body
    assert body.count('<span class="ts">01:02</span>') == 1
    assert "<p>正文</p>" in body


def test_timestamps_and_math_inside_code_stay_literal() -> None:
    body = _main("`[01:02]`\n\n```\n$x^2$ [03:04]\n```")

    assert "[01:02]" in body
    assert "$x^2$ [03:04]" in body
    assert 'class="ts"' not in body


def test_untrusted_markdown_cannot_inject_markup_or_load_resources() -> None:
    body = _main(
        '# <script>alert(1)</script>\n\n## <img src="file:///etc/passwd">\n'
        "![x](https://example.com/a.png) [y](javascript:alert(1))\n\n"
        "$\\bad{<iframe>}$\n\n- a"
    )

    for markup in ("<script", "<img", "<iframe", 'href="javascript:', "https://example.com"):
        assert markup not in body


def test_formula_color_follows_theme() -> None:
    # Formulas are images: a fixed dark color would vanish on the dark theme.
    def formula_colors(theme: str) -> list[tuple[int, ...]]:
        document = build_note_html(
            "# $x$\n\n$y$", image_width=900, footer_time="2026-01-01 00:00", theme=theme
        )
        images = re.findall(r"data:image/png;base64,([^\"]+)", document)
        return [Image.open(io.BytesIO(base64.b64decode(data))).getpixel((0, 0))[:3] for data in images]

    assert formula_colors("light") == [(24, 25, 28), (24, 25, 28)]
    assert formula_colors("dark") == [(243, 245, 248), (243, 245, 248)]
    assert formula_colors("pink") == [(255, 255, 255), (24, 25, 28)]
