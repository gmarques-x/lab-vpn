"""24-bit ANSI themes, dotfiles TUI styling, and exact cell-width layout helpers."""

from __future__ import annotations

import re
import unicodedata
from typing import Sequence

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
RESET = "\x1b[0m"
BOLD = "\x1b[1m"
DIM = "\x1b[2m"

BRAILLE = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")
SPARKS = ("▁", "▂", "▃", "▄", "▅", "▆", "▇", "█")

THEMES: dict[str, dict[str, str]] = {
    "everforest-dark": {
        "label": "everforest dark",
        "bg": "#1d232b",
        "bg_panel": "#1f252e",
        "bg_sel": "#2a333c",
        "bg_warn": "#332f28",
        "bg_fault": "#35272b",
        "border": "#3c4650",
        "border_soft": "#2f3842",
        "border_hi": "#60707c",
        "rail": "#3d4854",
        "ink": "#d8ccb4",
        "ink_2": "#bcc5b5",
        "muted": "#8e9c95",
        "dim": "#637078",
        "sage": "#a7c080",
        "sage_hi": "#c4da9f",
        "aqua": "#83c092",
        "sky": "#7fbbb3",
        "amber": "#dbbc7f",
        "coral": "#f29698",
        "plum": "#d699b6",
        "btn_ink": "#1b2229",
    },
    "nord-dark": {
        "label": "nord dark",
        "bg": "#1d222b",
        "bg_panel": "#222833",
        "bg_sel": "#2d3646",
        "bg_warn": "#353129",
        "bg_fault": "#38282f",
        "border": "#3f4b5e",
        "border_soft": "#303948",
        "border_hi": "#62738c",
        "rail": "#424f63",
        "ink": "#e5e9f0",
        "ink_2": "#c8d1de",
        "muted": "#95a3b8",
        "dim": "#68768c",
        "sage": "#a3be8c",
        "sage_hi": "#bfd5ac",
        "aqua": "#8fbcbb",
        "sky": "#88c0d0",
        "amber": "#ebcb8b",
        "coral": "#f29aa4",
        "plum": "#c39ec0",
        "btn_ink": "#1a2029",
    },
    "everforest-light": {
        "label": "everforest light",
        "bg": "#efebd8",
        "bg_panel": "#f7f3e3",
        "bg_sel": "#e6e0ca",
        "bg_warn": "#efe5c6",
        "bg_fault": "#f2deda",
        "border": "#b9b29a",
        "border_soft": "#d6cfb8",
        "border_hi": "#7c7764",
        "rail": "#b8b199",
        "ink": "#343d41",
        "ink_2": "#4b565a",
        "muted": "#606c68",
        "dim": "#7f8984",
        "sage": "#506c2e",
        "sage_hi": "#68893f",
        "aqua": "#266b56",
        "sky": "#256175",
        "amber": "#8c6012",
        "coral": "#b3383c",
        "plum": "#7d4065",
        "btn_ink": "#f7f3e3",
    },
}

THEME_ORDER = ("everforest-dark", "nord-dark", "everforest-light")


def hex_to_rgb(hex_str: str) -> tuple[int, int, int]:
    h = hex_str.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def fg(hex_str: str) -> str:
    r, g, b = hex_to_rgb(hex_str)
    return f"\x1b[38;2;{r};{g};{b}m"


def bg(hex_str: str) -> str:
    r, g, b = hex_to_rgb(hex_str)
    return f"\x1b[48;2;{r};{g};{b}m"


def style(text: str, color: str | None = None, back: str | None = None, bold: bool = False) -> str:
    parts: list[str] = []
    if bold:
        parts.append(BOLD)
    if color:
        parts.append(fg(color))
    if back:
        parts.append(bg(back))
    if not parts:
        return text
    return "".join(parts) + text + RESET


def strip_ansi(s: str) -> str:
    return ANSI_RE.sub("", s)


def char_width(ch: str) -> int:
    if not ch or ord(ch) < 32:
        return 0
    if unicodedata.combining(ch):
        return 0
    if unicodedata.east_asian_width(ch) in ("W", "F"):
        return 2
    return 1


def cell_width(s: str) -> int:
    return sum(char_width(ch) for ch in strip_ansi(s))


def truncate_plain(s: str, max_w: int) -> str:
    if max_w <= 0:
        return ""
    if cell_width(s) <= max_w:
        return s
    if max_w == 1:
        return "…"
    out: list[str] = []
    w = 0
    for ch in s:
        cw = char_width(ch)
        if w + cw > max_w - 1:
            break
        out.append(ch)
        w += cw
    return "".join(out) + "…"


def truncate_ansi(s: str, max_w: int) -> str:
    """Truncate an ANSI-styled string to fit strictly within max_w cells."""
    if max_w <= 0:
        return ""
    if cell_width(s) <= max_w:
        return s
    out: list[str] = []
    w = 0
    i = 0
    n = len(s)
    has_ansi = False
    target = max(0, max_w - 1)
    while i < n:
        if s[i] == "\x1b":
            m = ANSI_RE.match(s, i)
            if m:
                out.append(m.group(0))
                has_ansi = True
                i = m.end()
                continue
        ch = s[i]
        cw = char_width(ch)
        if w + cw > target:
            break
        out.append(ch)
        w += cw
        i += 1
    out.append("…")
    if has_ansi:
        out.append(RESET)
    return "".join(out)


def pad_line(s: str, width: int, fill_bg: str | None = None) -> str:
    """Truncate or right-pad an ANSI string to exact cell width with background fill."""
    clipped = truncate_ansi(s, width)
    rem = max(0, width - cell_width(clipped))
    if fill_bg:
        # Re-apply background after any internal RESET so line background stays solid
        bg_code = bg(fill_bg)
        clipped = bg_code + clipped.replace(RESET, RESET + bg_code) + (" " * rem) + RESET
        return clipped
    return clipped + (" " * rem)


def join_lr(left: str, right: str, width: int, min_gap: int = 1, fill_bg: str | None = None) -> str:
    """Join left-aligned and right-aligned styled strings to exact width."""
    rw = cell_width(right)
    if rw >= width:
        return pad_line(right, width, fill_bg=fill_bg)
    max_left = max(0, width - rw - min_gap)
    left_fit = truncate_ansi(left, max_left)
    gap = max(min_gap, width - cell_width(left_fit) - rw)
    return pad_line(left_fit + (" " * gap) + right, width, fill_bg=fill_bg)


def progress_bar(
    width: int,
    ratio: float,
    t: dict[str, str],
    fill_color: str | None = None,
    hi_color: str | None = None,
    back: str | None = None,
) -> str:
    """Signature dotfiles block progress bar over a 1-cell hairline track."""
    width = max(4, width)
    ratio = max(0.0, min(1.0, ratio))
    filled = int(round(width * ratio))
    if ratio > 0 and filled == 0:
        filled = 1
    fc = fill_color or t["sage"]
    hc = hi_color or (t["sage_hi"] if fc == t["sage"] else fc)

    # Subtle tonal highlight band inside the filled block (echoing dotfiles installer)
    band_start = int(filled * 0.32)
    band_end = min(filled, band_start + max(1, min(3, filled // 5)))
    parts: list[str] = []
    if filled > 0:
        p1 = "█" * band_start
        p2 = "█" * max(0, band_end - band_start)
        p3 = "█" * max(0, filled - band_end)
        if p1:
            parts.append(style(p1, fc, back=back))
        if p2:
            parts.append(style(p2, hc, back=back))
        if p3:
            parts.append(style(p3, fc, back=back))
    rem = width - filled
    if rem > 0:
        parts.append(style("─" * rem, t["border"], back=back))
    return "".join(parts)


def sparkline(values: Sequence[float], width: int, color: str, back: str | None = None) -> str:
    if not values or width <= 0:
        return ""
    vals = [max(0.0, float(v or 0.0)) for v in values]
    if len(vals) > width:
        # Downsample into `width` buckets
        step = len(vals) / width
        sampled = []
        for i in range(width):
            seg = vals[int(i * step):max(int(i * step) + 1, int((i + 1) * step))]
            sampled.append(sum(seg) / len(seg))
        vals = sampled
    hi = max(vals) if vals else 1.0
    if hi <= 0:
        hi = 1.0
    chars = "".join(SPARKS[min(7, int(round((v / hi) * 7)))] for v in vals)
    return style(chars, color, back=back)


def fmt_bps(bps: float | None) -> str:
    v = float(bps or 0.0)
    if v <= 0:
        return "0 b/s"
    if v >= 1e9:
        return f"{v / 1e9:.2f} Gb/s"
    if v >= 1e6:
        return f"{v / 1e6:.1f} Mb/s"
    if v >= 1e3:
        return f"{v / 1e3:.1f} kb/s"
    return f"{int(round(v))} b/s"


def fmt_bytes(b: float | None) -> str:
    if b is None:
        return "—"
    v = float(b)
    if v >= 1e12:
        return f"{v / 1e12:.2f} TB"
    if v >= 1e9:
        return f"{v / 1e9:.1f} GB"
    if v >= 1e6:
        return f"{v / 1e6:.1f} MB"
    return f"{int(round(v / 1e3))} kB"


def fmt_age(seconds: float | None) -> str:
    s = max(0, int(seconds or 0))
    if s < 90:
        return f"{s}s"
    if s < 5400:
        return f"{round(s / 60)}m"
    if s < 172800:
        return f"{round(s / 3600)}h"
    return f"{round(s / 86400)}d"
