"""Color palettes used by the renderer.

Kept in a tiny module so designers can edit colors without touching either
renderer implementation.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

# Card border-left + background pairs cycled through the chapter list.
CARD_COLORS: Final[tuple[tuple[str, str], ...]] = (
    ("#60a5fa", "rgba(96,165,250,.10)"),   # blue
    ("#34d399", "rgba(52,211,153,.10)"),    # green
    ("#a78bfa", "rgba(167,139,250,.10)"),   # purple
    ("#fb923c", "rgba(251,146,60,.10)"),    # orange
    ("#22d3ee", "rgba(34,211,238,.10)"),    # cyan
    ("#f472b6", "rgba(244,114,182,.10)"),   # pink
)


def card_color_for(index: int) -> tuple[str, str]:
    return CARD_COLORS[index % len(CARD_COLORS)]


@dataclass(slots=True, frozen=True)
class NoteTheme:
    """Colors of the HTML note page; layout differences live in its template."""

    background: str = "#ffffff"
    ink: str = "#18191c"  # headings and bold text
    body: str = "#2f3238"
    muted: str = "#6b7078"
    line: str = "#e6e9ed"
    accent: str = "#007ea8"
    tint: str = "#eef7fb"  # header and closing summary
    code: str = "#f3f5f7"
    header_ink: str = "#18191c"
    header_muted: str = "#6b7078"


# Keys are the `render_theme` config values and the `theme-*` template classes.
NOTE_THEMES: Final[dict[str, NoteTheme]] = {
    "light": NoteTheme(),
    "dark": NoteTheme(
        background="#17191e",
        ink="#f3f5f8",
        body="#c8cdd6",
        muted="#939aa6",
        line="#30343c",
        accent="#5ec4ec",
        tint="#1f2430",
        code="#252932",
        header_ink="#f3f5f8",
        header_muted="#939aa6",
    ),
    "paper": NoteTheme(
        background="#f7f2e6",
        ink="#33291c",
        body="#4b4032",
        muted="#7a6c58",
        line="#dfd4bd",
        accent="#8a5518",
        tint="#efe6d2",
        code="#eee5d1",
        header_ink="#33291c",
        header_muted="#7a6c58",
    ),
    "pink": NoteTheme(
        accent="#c8386b",
        tint="#fdf0f4",
        line="#f0e2e7",
        code="#f8f2f4",
        header_ink="#ffffff",
        header_muted="#ffe9f0",
    ),
    "card": NoteTheme(background="#eceff3", tint="#e3f1f7"),
}
