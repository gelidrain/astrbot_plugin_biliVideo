"""Screenshot the note page in a local Chromium."""

from __future__ import annotations

import importlib.util
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from ..core.exceptions import RenderError
from ..core.logging import get_logger
from .note_renderer import Capture, HtmlNoteRenderer

logger = get_logger("BiliVideo/PlaywrightRender")

INSTALL_HINT = "run `python -m playwright install --with-deps chromium` in AstrBot's environment"


def check_playwright_ready() -> tuple[bool, str]:
    """Check the Python package without starting a browser.

    Only a real launch proves the browser works, and that takes seconds, so a
    missing browser is reported by the first render instead.
    """

    if importlib.util.find_spec("playwright") is None:
        return False, "missing Python package: playwright"
    return True, "package installed; browser is checked on first render"


class PlaywrightRenderer(HtmlNoteRenderer):
    """Starts its own browser for each note.

    That costs about a second next to a minutes-long summary and leaves no
    idle Chromium process behind.
    """

    @contextmanager
    def _open_capture(self) -> Iterator[Capture]:
        from playwright.sync_api import Error, sync_playwright

        with sync_playwright() as playwright:
            try:
                browser = playwright.chromium.launch()
            except Error as exc:
                # Playwright appends a multi-line banner or the browser log.
                reason = exc.message.strip().splitlines()[0]
                raise RenderError(f"Chromium launch failed: {reason}; {INSTALL_HINT}") from exc

            # The page is static and self-contained, so untrusted summary
            # text gets neither scripts nor network access.
            context = browser.new_context(
                viewport={"width": self._image_width, "height": 100},
                java_script_enabled=False,
                offline=True,
            )

            def capture(document: str, destination: Path) -> None:
                started = time.monotonic()
                try:
                    page = context.new_page()
                    page.set_content(document)
                    page.screenshot(path=str(destination), full_page=True)
                    page.close()
                except Error as exc:
                    raise RenderError(f"Chromium screenshot failed: {exc.message}") from exc
                logger.info(f"rendered {destination.name} ({time.monotonic() - started:.2f}s)")

            try:
                yield capture
            finally:
                browser.close()
