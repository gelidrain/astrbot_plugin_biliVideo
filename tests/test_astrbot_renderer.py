"""Contract with AstrBot's `html_render`, whose result is not trustworthy."""

from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image

from bilivideo.core.exceptions import RenderError
from bilivideo.render.astrbot_renderer import AstrBotRenderer


def test_summary_text_is_sent_as_data_not_as_template(tmp_path) -> None:
    calls = []

    async def html_render(tmpl, data, return_url=True, options=None):
        calls.append((tmpl, data, return_url, options))
        path = tmp_path / "service.jpg"
        Image.new("RGB", (900, 10)).save(path, format="PNG")
        return str(path)

    renderer = AstrBotRenderer(html_render=html_render, output_dir=tmp_path / "out", image_width=900)
    outputs = renderer.render("# 标题\n\n## 章节\n{{ config }}", base_filename="note")

    tmpl, data, return_url, options = calls[0]
    assert outputs == [tmp_path / "out" / "note.png"]
    assert "config" not in tmpl
    assert "{{ config }}" in data["document"]
    assert return_url is False
    assert options["viewport_width"] == 900
    assert not (tmp_path / "service.jpg").exists()


def test_error_response_saved_as_image_is_rejected(tmp_path) -> None:
    async def html_render(*args, **kwargs):
        path = tmp_path / "service.jpg"
        path.write_bytes(b'{"message":"rate limit exceeded"}')
        return str(path)

    renderer = AstrBotRenderer(html_render=html_render, output_dir=tmp_path / "out")
    with pytest.raises(RenderError, match="rate limit exceeded"):
        renderer.render("# 标题", base_filename="note")
    assert list(Path(tmp_path / "out").iterdir()) == []


def test_dropped_connection_is_retried_once(tmp_path) -> None:
    attempts = []

    async def html_render(*args, **kwargs):
        attempts.append(1)
        if len(attempts) == 1:
            raise RuntimeError("All endpoints failed")
        path = tmp_path / "service.jpg"
        Image.new("RGB", (900, 10)).save(path, format="PNG")
        return str(path)

    renderer = AstrBotRenderer(html_render=html_render, output_dir=tmp_path / "out")
    assert len(renderer.render("# 标题", base_filename="note")) == 1
    assert len(attempts) == 2
