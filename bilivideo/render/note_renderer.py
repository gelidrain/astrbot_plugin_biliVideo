"""Paging shared by the renderers that screenshot the HTML note page."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import datetime
from pathlib import Path

from ..core.exceptions import PartialRenderError, RenderError
from ..core.logging import get_logger
from .note_html import build_note_html
from .pagination import split_by_chapters

logger = get_logger("BiliVideo/NoteRender")

Capture = Callable[[str, Path], None]


class HtmlNoteRenderer(ABC):
    """Renders Markdown into one or more PNG files through an HTML page."""

    def __init__(
        self, *, output_dir: str | Path, image_width: int = 900, theme: str = "light"
    ) -> None:
        self._output_dir = Path(output_dir)
        self._output_dir.mkdir(parents=True, exist_ok=True)
        self._image_width = image_width
        self._theme = theme

    @abstractmethod
    def _open_capture(self) -> AbstractContextManager[Capture]:
        """Yield a function that writes one HTML document to a PNG path.

        The function raises ``RenderError`` when that single page fails.
        """

    def render(
        self,
        markdown_text: str,
        *,
        base_filename: str,
        max_cards_per_image: int = 6,
        enable_split: bool = True,
    ) -> list[Path]:
        """Render Markdown to images; must run outside the event loop thread.

        Args:
            markdown_text: Summary Markdown.
            base_filename: Output name without extension.
            max_cards_per_image: Chapter count above which the note is split.
            enable_split: Whether long notes may become several images.

        Returns:
            The generated PNG paths in page order.

        Raises:
            PartialRenderError: Some pages failed and others were written.
            RenderError: The backend is unavailable or every page failed.
        """

        pages = [markdown_text]
        chapter_count = sum(1 for line in markdown_text.splitlines() if line.startswith("## "))
        if enable_split and chapter_count > max_cards_per_image:
            pages = split_by_chapters(markdown_text, max_cards=max_cards_per_image)

        now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
        total = len(pages)
        outputs: list[Path] = []
        page_errors: dict[int, str] = {}
        with self._open_capture() as capture:
            for idx, page_md in enumerate(pages, start=1):
                suffix = f"_p{idx}" if total > 1 else ""
                destination = self._output_dir / f"{base_filename}{suffix}.png"
                document = build_note_html(
                    page_md,
                    image_width=self._image_width,
                    footer_time=now_str,
                    page_label=f"{idx} / {total}" if total > 1 else "",
                    theme=self._theme,
                )
                try:
                    capture(document, destination)
                except RenderError as exc:
                    logger.warning(f"page {idx}/{total} failed: {exc}")
                    page_errors[idx] = str(exc)
                    continue
                outputs.append(destination)

        if not outputs:
            raise RenderError("; ".join(dict.fromkeys(page_errors.values())))
        if page_errors:
            raise PartialRenderError(
                f"partial render failed; failed_pages={list(page_errors)}",
                generated_paths=outputs,
                failed_pages=list(page_errors),
                page_errors=page_errors,
            )
        return outputs
