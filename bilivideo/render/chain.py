"""Select the image renderer and its fallback."""

from __future__ import annotations

import shutil
from pathlib import Path

from ..core.exceptions import RenderError
from ..core.logging import get_logger
from .astrbot_renderer import AstrBotRenderer, HtmlRender
from .note_renderer import HtmlNoteRenderer
from .pillow_renderer import PillowRenderer, check_pillow_ready
from .playwright_renderer import PlaywrightRenderer, check_playwright_ready
from .wkhtml_renderer import WkHtmlRenderer

logger = get_logger("BiliVideo/Render")


def _wkhtmltoimage_path() -> str | None:
    return shutil.which("wkhtmltoimage") or shutil.which("wkhtmltoimage.exe")


class RenderChain:
    """Pick a renderer from the configured backend and the host's tools.

    ``auto`` uses wkhtmltoimage when installed and the Python renderer
    otherwise. ``playwright`` (local Chromium) and ``astrbot`` (AstrBot's
    text-to-image service) are tried first and keep the ``auto`` choice as a
    fallback, because a missing browser or service only shows up on use.
    """

    def __init__(
        self,
        *,
        output_dir: str | Path,
        image_width: int = 900,
        backend: str = "auto",
        theme: str = "light",
        html_render: HtmlRender | None = None,
    ) -> None:
        self._preferred: HtmlNoteRenderer | None = None
        self._preferred_name = backend
        self._renderer: WkHtmlRenderer | PillowRenderer | None = None
        self._backend_name: str | None = None
        self._diagnostics: dict[str, str] = {}

        if backend == "playwright":
            ready, reason = check_playwright_ready()
            self._diagnostics[backend] = ("ready: " if ready else "unavailable: ") + reason
            if ready:
                self._preferred = PlaywrightRenderer(
                    output_dir=output_dir, image_width=image_width, theme=theme
                )
            else:
                logger.warning(f"Playwright renderer unavailable: {reason}; using the auto backend")
        elif backend == "astrbot" and html_render is not None:
            self._preferred = AstrBotRenderer(
                html_render=html_render, output_dir=output_dir, image_width=image_width, theme=theme
            )
            self._diagnostics[backend] = "ready: service is checked on first render"

        wkhtml_path = _wkhtmltoimage_path()
        if wkhtml_path:
            self._renderer = WkHtmlRenderer(output_dir=output_dir, image_width=image_width)
            self._backend_name = "wkhtmltopdf"
            self._diagnostics["wkhtmltopdf"] = f"ready ({wkhtml_path})"
            self._diagnostics["python"] = "standby: wkhtmltopdf selected"
            return

        self._diagnostics["wkhtmltopdf"] = "missing wkhtmltoimage on PATH"
        logger.warning("wkhtmltoimage not found on PATH; using the Python image renderer")

        ready, reason = check_pillow_ready()
        self._diagnostics["python"] = ("ready " if ready else "unavailable: ") + reason
        if ready:
            self._renderer = PillowRenderer(output_dir=output_dir, image_width=image_width)
            self._backend_name = "python"
        else:
            logger.warning(f"Python image renderer unavailable: {reason}")

    def render(
        self,
        markdown_text: str,
        *,
        base_filename: str,
        max_cards_per_image: int = 6,
        enable_split: bool = True,
    ) -> list[Path]:
        if self._preferred is not None:
            try:
                outputs = self._preferred.render(
                    markdown_text,
                    base_filename=base_filename,
                    max_cards_per_image=max_cards_per_image,
                    enable_split=enable_split,
                )
            except (RenderError, OSError) as exc:
                # Partial results too: a complete set in the fallback style
                # beats some images followed by the whole note as text.
                self._diagnostics[self._preferred_name] = f"last render failed: {exc}"
                if self._renderer is None:
                    raise
                logger.warning(
                    f"{self._preferred_name} render failed; falling back to {self._backend_name}: {exc}"
                )
            else:
                self._diagnostics[self._preferred_name] = "ready: last render succeeded"
                return outputs

        if self._renderer is None:
            raise RenderError("no image renderer available")
        return self._renderer.render(
            markdown_text,
            base_filename=base_filename,
            max_cards_per_image=max_cards_per_image,
            enable_split=enable_split,
        )

    @property
    def available_backends(self) -> list[str]:
        """Usable backends in the order they are tried."""

        names = [self._preferred_name] if self._preferred is not None else []
        return names + ([self._backend_name] if self._backend_name is not None else [])

    @property
    def backend_diagnostics(self) -> dict[str, str]:
        return dict(self._diagnostics)
