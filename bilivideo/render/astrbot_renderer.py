"""Screenshot the note page through AstrBot's native ``Star.html_render``."""

from __future__ import annotations

import asyncio
import io
import time
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from ..core.exceptions import RenderError
from ..core.logging import get_logger
from .note_renderer import Capture, HtmlNoteRenderer

logger = get_logger("BiliVideo/AstrBotRender")

HtmlRender = Callable[..., Awaitable[str]]

PAGE_TIMEOUT_SECONDS = 60

# The finished page travels as data: the service evaluates the template with
# Jinja, so summary text containing "{{ }}" must never be part of it. Naming
# the script id makes AstrBot skip injecting its 1.2 MB highlighter.
_TEMPLATE = "{# astrbot-t2i-shiki-runtime #}{{ document | safe }}"


class AstrBotRenderer(HtmlNoteRenderer):
    """Uses the text-to-image service configured in AstrBot."""

    def __init__(
        self,
        *,
        html_render: HtmlRender,
        output_dir: str | Path,
        image_width: int = 900,
        theme: str = "light",
    ) -> None:
        super().__init__(output_dir=output_dir, image_width=image_width, theme=theme)
        self._html_render = html_render

    @contextmanager
    def _open_capture(self) -> Iterator[Capture]:
        yield self._capture

    def _capture(self, document: str, destination: Path) -> None:
        from PIL import Image

        async def request() -> str:
            return await self._html_render(
                _TEMPLATE,
                {"document": document},
                return_url=False,
                options={
                    "type": "png",
                    "full_page": True,
                    "viewport_width": self._image_width,
                    "viewport_height": 100,
                },
            )

        async def request_with_retry() -> str:
            try:
                return await request()
            except Exception as exc:
                # Connections to the public service drop now and then.
                logger.warning(f"AstrBot html_render failed; retrying once: {exc}")
                return await request()

        started = time.monotonic()
        try:
            # html_render opens its HTTP session per call, so it can run on a
            # private loop in this worker thread.
            downloaded = Path(
                asyncio.run(asyncio.wait_for(request_with_retry(), PAGE_TIMEOUT_SECONDS))
            )
        except Exception as exc:  # AstrBot raises bare Exception types here
            raise RenderError(f"AstrBot html_render failed: {str(exc) or type(exc).__name__}") from exc

        # AstrBot saves the response body without checking the HTTP status, so
        # a rate-limit or server error arrives as a "picture" holding JSON.
        content = downloaded.read_bytes()
        downloaded.unlink()
        try:
            with Image.open(io.BytesIO(content)) as image:
                image.verify()
        except OSError as exc:
            reply = content[:200].decode("utf-8", errors="replace")
            raise RenderError(f"AstrBot html_render returned no image: {reply}") from exc
        destination.write_bytes(content)
        logger.info(f"rendered {destination.name} ({time.monotonic() - started:.2f}s)")
