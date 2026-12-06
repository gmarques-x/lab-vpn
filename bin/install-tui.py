#!/usr/bin/env python3
"""Zero-dependency Zen-mode full-screen animated installer TUI.

Python 3.9+ standard library only. Repo-agnostic and driven strictly by a
line-delimited JSON FD protocol from a worker script (default: install.sh --worker),
or runs a generic non-destructive `--demo` simulation.

CLI Flags
---------
  --title <text>        Header title displayed in the TUI (default: worker folder or 'installer')
  --subtitle <text>     Optional header subtitle displayed below the title
  --worker <path>       Path to worker script invoked with `--worker` (default: ../install.sh)
  --demo                Run a generic non-destructive animated demo
  --demo-auto           Run the demo automatically and exit (for automated tests)
  --log-name <slug>     Subdirectory under $XDG_STATE_HOME for last-install.log
  --print-manual-box    Read JSON manual_action objects from stdin and print the
                        highlighted Manual Steps Remaining box (non-TUI fallback)
  --dotfiles <dir>      Legacy alias for the repository root directory

Worker Environment Variables
----------------------------
  TUI_EVENT_FD / DOTFILES_EVENT_FD    Writable FD for worker -> TUI JSON lines
  TUI_REPLY_FD / DOTFILES_REPLY_FD    Readable FD for TUI -> worker JSON lines
  SUDO_ASKPASS                        Temporary RAM-only Unix-socket askpass helper
  TUI_ASKPASS / DOTFILES_TUI_ASKPASS  Set to "1" when SUDO_ASKPASS is active

JSON FD Protocol (worker -> TUI)
--------------------------------
  {"type": "init", "steps": ["Step 1", ...], "title": "...", "subtitle": "..."}
  {"type": "step", "index": 0, "title": "Step 1"}
  {"type": "step_skip"}
  {"type": "task_start", "name": "..."}
  {"type": "task_done", "name": "...", "note": "..."}
  {"type": "task_warn", "name": "...", "note": "..."}
  {"type": "task_skip", "name": "..."}
  {"type": "detail", "text": "..."}
  {"type": "log", "level": "info|ok|warn|fail|raw", "msg": "..."}
  {"type": "manual_action", "title": "...", "steps": ["..."], "verify": "..."}
  {"type": "tty_start", "reason": "..."}     (alias: tty_suspend) -> reply {"ok": true}
  {"type": "tty_end"}                        (alias: tty_resume)  -> reply {"ok": true}
  {"type": "done", "backup": "...", "next": "...", "reboot": false, "reboot_note": "..."}
                                             (alias: finish)
  {"type": "fail", "msg": "..."}

Interactive Modal Requests (worker -> TUI -> worker reply)
----------------------------------------------------------
  request_select:
    req:   {"type": "request_select", "id": "...", "title": "...", "subtitle": "...",
            "options": ["A", {"value": "b", "label": "B", "description": "..."}], "default": 0}
    reply: {"id": "...", "index": 0, "value": "...", "label": "...", "cancelled": false}

  request_checklist (alias: request_apps):
    req:   {"type": "request_checklist", "id": "...", "title": "...", "subtitle": "...",
            "confirm_label": "confirm",
            "items": [{"id": "x", "label": "x", "description": "...", "category": "...",
                       "selected": true, "installed": false, "badge": ""}]}
    reply: {"id": "...", "cancelled": false, "selected": ["x"], "chosen": ["x"]}

  request_prompt:
    req:   {"type": "request_prompt", "id": "...", "title": "...", "subtitle": "...",
            "fields": [{"key": "k", "label": "Label", "default": "", "required": true}]}
    reply: {"id": "...", "cancelled": false, "values": {"k": "..."}}

  request_confirm:
    req:   {"type": "request_confirm", "id": "...", "title": "...", "subtitle": "...",
            "items": ["..."], "confirm_label": "Confirm", "cancel_label": "Cancel"}
    reply: {"id": "...", "confirmed": true}

  request_manual:
    req:   {"type": "request_manual", "id": "...", "title": "...", "subtitle": "...",
            "steps": ["..."], "continue_label": "Verify & Continue", "skip_label": "Skip for now"}
    reply: {"id": "...", "skipped": false, "cancelled": false}

Non-TUI / Plain CLI Fallback for Manual Steps
---------------------------------------------
When running an installer with `--plain` or without a TTY, render collected
manual actions either by piping JSON lines into:

    python3 bin/install-tui.py --print-manual-box <<'EOF'
    {"title": "Enable permissions", "steps": ["Open System Settings..."], "verify": "my-doctor"}
    EOF

or in pure POSIX/bash with ANSI amber highlighting:

    printf '\n\033[1;33m┏━━ ▲ Manual Steps Remaining ━━━━━━━━━━━━━━━━━━━━━━━━━━━━┓\033[0m\n'
    printf '\033[33m┃\033[0m \033[1m1. %s\033[0m\n' "$title"
    printf '\033[33m┃\033[0m    • %s\n' "$step"
    printf '\033[1;33m┗━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┛\033[0m\n'
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import math
import os
import queue
import re
import select
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import termios
import textwrap
import threading
import time
import tty
import unicodedata
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple


# ---------------------------------------------------------------------------
# Constants & ANSI helpers
# ---------------------------------------------------------------------------

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[a-zA-Z]")

SPINNER_FRAMES = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")
BLOCK_SUBCHARS = (" ", "▏", "▎", "▍", "▌", "▋", "▊", "▉", "█")

DEFAULT_PALETTE: Dict[str, str] = {
    "name": "Everforest Dark",
    "mode": "dark",
    "accent": "green",
    "bg": "#2d353b",
    "bg_dim": "#232a2e",
    "bg1": "#343f44",
    "bg2": "#3d484d",
    "bg3": "#475258",
    "fg": "#d3c6aa",
    "grey": "#7a8478",
    "grey2": "#859289",
    "red": "#e67e80",
    "orange": "#e69875",
    "yellow": "#dbbc7f",
    "green": "#a7c080",
    "aqua": "#83c092",
    "blue": "#7fbbb3",
    "purple": "#d699b6",
}


def strip_ansi(text: str) -> str:
    return ANSI_RE.sub("", text)


def char_width(ch: str) -> int:
    if ord(ch) < 32 or ord(ch) == 127:
        return 0
    if unicodedata.combining(ch):
        return 0
    eaw = unicodedata.east_asian_width(ch)
    return 2 if eaw in ("W", "F") else 1


def vis_len(text: str) -> int:
    plain = strip_ansi(text)
    return sum(char_width(ch) for ch in plain)


def truncate_vis(text: str, max_w: int, ellipsis: str = "…") -> str:
    if max_w <= 0:
        return ""
    if vis_len(text) <= max_w:
        return text
    ell_w = vis_len(ellipsis)
    if max_w <= ell_w:
        return ellipsis[:max_w]
    target = max_w - ell_w
    out: List[str] = []
    w = 0
    i = 0
    has_ansi = False
    while i < len(text):
        if text[i] == "\x1b":
            m = ANSI_RE.match(text, i)
            if m:
                out.append(m.group(0))
                has_ansi = True
                i = m.end()
                continue
        cw = char_width(text[i])
        if w + cw > target:
            break
        out.append(text[i])
        w += cw
        i += 1
    if has_ansi:
        out.append("\x1b[0m")
    out.append(ellipsis)
    return "".join(out)


def pad_vis(text: str, width: int, align: str = "left") -> str:
    cur = vis_len(text)
    if cur >= width:
        return truncate_vis(text, width)
    gap = width - cur
    if align == "right":
        return (" " * gap) + text
    if align == "center":
        left = gap // 2
        return (" " * left) + text + (" " * (gap - left))
    return text + (" " * gap)


def format_duration(seconds: float) -> str:
    if seconds < 0:
        seconds = 0.0
    if seconds < 10:
        return f"{seconds:.1f}s"
    if seconds < 60:
        return f"{int(round(seconds))}s"
    mins, secs = divmod(int(seconds), 60)
    if mins < 60:
        return f"{mins:02d}:{secs:02d}"
    hours, mins = divmod(mins, 60)
    return f"{hours}:{mins:02d}:{secs:02d}"


def sanitize_slug(name: str, fallback: str = "installer") -> str:
    slug = re.sub(r"[^a-zA-Z0-9._-]+", "-", name.strip().lower()).strip("-.")
    return slug or fallback


# ---------------------------------------------------------------------------
# Color & Theme Engine
# ---------------------------------------------------------------------------


def parse_hex(hex_color: str) -> Tuple[int, int, int]:
    h = hex_color.lstrip("#")
    if len(h) != 6:
        return (200, 200, 200)
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def mix_hex(a: str, b: str, t: float) -> str:
    t = max(0.0, min(1.0, t))
    ar, ag, ab = parse_hex(a)
    br, bg, bb = parse_hex(b)
    r = int(round(ar + (br - ar) * t))
    g = int(round(ag + (bg - ag) * t))
    bl = int(round(ab + (bb - ab) * t))
    return f"#{r:02x}{g:02x}{bl:02x}"


def rgb_to_256(r: int, g: int, b: int) -> int:
    cube_levels = (0, 95, 135, 175, 215, 255)

    def nearest_cube(v: int) -> Tuple[int, int]:
        best_i = 0
        best_d = 999999
        for idx, lv in enumerate(cube_levels):
            d = abs(v - lv)
            if d < best_d:
                best_d = d
                best_i = idx
        return best_i, cube_levels[best_i]

    ri, rv = nearest_cube(r)
    gi, gv = nearest_cube(g)
    bi, bv = nearest_cube(b)
    cube_idx = 16 + 36 * ri + 6 * gi + bi
    cube_dist = (r - rv) ** 2 + (g - gv) ** 2 + (b - bv) ** 2

    gray_avg = (r + g + b) / 3.0
    gray_step = max(0, min(23, int(round((gray_avg - 8.0) / 10.0))))
    gray_val = 8 + gray_step * 10
    gray_idx = 232 + gray_step
    gray_dist = (r - gray_val) ** 2 + (g - gray_val) ** 2 + (b - gray_val) ** 2

    return gray_idx if gray_dist < cube_dist else cube_idx


def detect_truecolor() -> bool:
    ct = os.environ.get("COLORTERM", "").lower()
    if ct in ("truecolor", "24bit"):
        return True
    tp = os.environ.get("TERM_PROGRAM", "")
    if tp in ("ghostty", "iTerm.app", "WezTerm", "vscode", "Hyper"):
        return True
    term = os.environ.get("TERM", "").lower()
    if "direct" in term or "truecolor" in term:
        return True
    return False


class ColorEngine:
    def __init__(self, palette: Dict[str, str], truecolor: Optional[bool] = None) -> None:
        self.p = dict(DEFAULT_PALETTE)
        self.p.update(palette)
        self.truecolor = detect_truecolor() if truecolor is None else truecolor
        accent_key = self.p.get("accent", "green")
        self.accent_hex = self.p.get(accent_key, self.p["green"])
        self._fg_cache: Dict[str, str] = {}
        self._bg_cache: Dict[str, str] = {}

    def fg(self, hex_color: str) -> str:
        cached = self._fg_cache.get(hex_color)
        if cached is not None:
            return cached
        r, g, b = parse_hex(hex_color)
        if self.truecolor:
            code = f"\x1b[38;2;{r};{g};{b}m"
        else:
            code = f"\x1b[38;5;{rgb_to_256(r, g, b)}m"
        self._fg_cache[hex_color] = code
        return code

    def bg(self, hex_color: str) -> str:
        cached = self._bg_cache.get(hex_color)
        if cached is not None:
            return cached
        r, g, b = parse_hex(hex_color)
        if self.truecolor:
            code = f"\x1b[48;2;{r};{g};{b}m"
        else:
            code = f"\x1b[48;5;{rgb_to_256(r, g, b)}m"
        self._bg_cache[hex_color] = code
        return code

    def paint(self, hex_color: str, text: str, bold: bool = False, dim: bool = False) -> str:
        mods = ""
        if bold:
            mods += "\x1b[1m"
        if dim:
            mods += "\x1b[2m"
        return f"{mods}{self.fg(hex_color)}{text}\x1b[0m"


def _find_theme_file(theme_id: str, base_dir: Optional[Path]) -> Optional[Path]:
    env_file = os.environ.get("TUI_THEME_FILE", "").strip()
    if env_file:
        p = Path(env_file)
        if p.is_file():
            return p

    candidates: List[Path] = []
    if base_dir is not None:
        candidates.append(base_dir / "themes" / f"{theme_id}.sh")
    config_home = Path(os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config")))
    candidates.append(config_home / "dotfiles" / "themes" / f"{theme_id}.sh")
    candidates.append(Path.home() / "Developer" / "dotfiles" / "themes" / f"{theme_id}.sh")
    for cand in candidates:
        try:
            if cand.is_file():
                return cand
        except OSError:
            continue
    return None


def load_palette(base_dir: Optional[Path] = None) -> Tuple[str, Dict[str, str]]:
    state_home = Path(os.environ.get("XDG_STATE_HOME", str(Path.home() / ".local" / "state")))
    theme_id = os.environ.get("TUI_THEME", "").strip() or "everforest-dark"
    theme_file = state_home / "dotfiles" / "theme"
    try:
        if not os.environ.get("TUI_THEME") and theme_file.is_file():
            val = theme_file.read_text(encoding="utf-8").strip()
            if val and _find_theme_file(val, base_dir) is not None:
                theme_id = val
    except OSError:
        pass

    sh_path = _find_theme_file(theme_id, base_dir)
    palette = dict(DEFAULT_PALETTE)
    try:
        if sh_path is not None and sh_path.is_file():
            text = sh_path.read_text(encoding="utf-8")
            for k in (
                "name",
                "mode",
                "accent",
                "bg",
                "bg_dim",
                "bg1",
                "bg2",
                "bg3",
                "fg",
                "grey",
                "grey2",
                "red",
                "orange",
                "yellow",
                "green",
                "aqua",
                "blue",
                "purple",
            ):
                m = re.search(rf'\b{k}=(?:"([^"]*)"|\'([^\']*)\'|([^\s#;]+))', text)
                if m:
                    val = m.group(1) if m.group(1) is not None else (m.group(2) if m.group(2) is not None else m.group(3))
                    if val:
                        palette[k] = val
    except OSError:
        pass
    return theme_id, palette


# ---------------------------------------------------------------------------
# Generic Checklist & Optional Brewfile Helpers
# ---------------------------------------------------------------------------


@dataclasses.dataclass
class ChecklistItem:
    id: str
    label: str
    description: str = ""
    category: str = ""
    installed: bool = False
    selected: bool = True
    badge: str = ""

    @property
    def token(self) -> str:
        return self.id


def parse_brewfile(path: Path, default_category: str = "Packages") -> List[ChecklistItem]:
    """Generically parse cask/brew entries from a Brewfile."""
    items: List[ChecklistItem] = []
    if not path.is_file():
        return items
    category = default_category
    cat_re = re.compile(r"^\s*#\s*(?:──|--)?\s*(.+?)\s*$")
    entry_re = re.compile(r'^\s*(cask|brew)\s+"([^"]+)"(?:\s*#\s*(.*))?$')
    for raw in path.read_text(encoding="utf-8").splitlines():
        m_entry = entry_re.match(raw)
        if m_entry:
            token = m_entry.group(2).strip()
            desc = (m_entry.group(3) or token).strip()
            items.append(
                ChecklistItem(
                    id=token,
                    label=token,
                    description=desc,
                    category=category,
                    selected=True,
                )
            )
            continue
        if raw.strip().startswith("# ──"):
            m_cat = cat_re.match(raw)
            if m_cat:
                category = m_cat.group(1).strip("─ ").strip()
    return items


def _find_brew() -> Optional[str]:
    for candidate in ("/opt/homebrew/bin/brew", "/usr/local/bin/brew"):
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return shutil.which("brew")


def probe_brew_installed() -> set[str]:
    installed: set[str] = set()
    brew = _find_brew()
    if brew is None:
        return installed
    for flag in ("--cask", "--formula"):
        try:
            res = subprocess.run(
                [brew, "list", flag],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=5,
                check=False,
            )
            if res.returncode == 0:
                for line in res.stdout.splitlines():
                    tok = line.strip()
                    if tok:
                        installed.add(tok)
        except (OSError, subprocess.SubprocessError):
            pass
    return installed


def normalize_checklist_items(raw_items: Sequence[Any]) -> List[ChecklistItem]:
    items: List[ChecklistItem] = []
    for raw in raw_items:
        if isinstance(raw, ChecklistItem):
            items.append(raw)
        elif isinstance(raw, dict):
            item_id = str(
                raw.get("id")
                or raw.get("token")
                or raw.get("value")
                or raw.get("label")
                or raw.get("name")
                or ""
            ).strip()
            if not item_id:
                continue
            label = str(raw.get("label") or raw.get("name") or raw.get("token") or item_id)
            desc = str(raw.get("description") if "description" in raw else raw.get("desc", ""))
            cat = str(raw.get("category") if "category" in raw else raw.get("group", ""))
            installed = bool(raw.get("installed", False))
            if "selected" in raw:
                selected = bool(raw["selected"])
            elif "checked" in raw:
                selected = bool(raw["checked"])
            else:
                selected = True
            badge = str(raw.get("badge", "installed" if installed else ""))
            items.append(
                ChecklistItem(
                    id=item_id,
                    label=label,
                    description=desc,
                    category=cat,
                    installed=installed,
                    selected=selected,
                    badge=badge,
                )
            )
        else:
            text = str(raw).strip()
            if text:
                items.append(ChecklistItem(id=text, label=text, selected=True))
    return items


def build_checklist_rows(items: Sequence[ChecklistItem], filter_text: str) -> List[Tuple[str, Any]]:
    q = filter_text.strip().lower()
    rows: List[Tuple[str, Any]] = []
    last_cat: Optional[str] = None
    for idx, item in enumerate(items):
        if q:
            hay = f"{item.id} {item.label} {item.description} {item.category}".lower()
            if q not in hay:
                continue
        if item.category and item.category != last_cat:
            rows.append(("cat", item.category))
            last_cat = item.category
        rows.append(("item", idx))
    return rows


# ---------------------------------------------------------------------------
# Process Tree Cleanup
# ---------------------------------------------------------------------------


def _child_pids(pid: int) -> List[int]:
    try:
        res = subprocess.run(
            ["pgrep", "-P", str(pid)],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=2,
            check=False,
        )
        return [int(line) for line in res.stdout.splitlines() if line.strip().isdigit()]
    except (OSError, subprocess.SubprocessError, ValueError):
        return []


def _collect_descendants(pid: int) -> List[int]:
    descendants: List[int] = []
    for child in _child_pids(pid):
        descendants.extend(_collect_descendants(child))
        descendants.append(child)
    return descendants


def _terminate_process_tree(proc: subprocess.Popen[str]) -> None:
    own_pgid = os.getpgrp()
    descendants = _collect_descendants(proc.pid)
    child_pgids: set[int] = set()
    for pid in [proc.pid, *descendants]:
        try:
            pgid = os.getpgid(pid)
        except OSError:
            continue
        if pgid > 0 and pgid != own_pgid:
            child_pgids.add(pgid)

    for pid in descendants:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
    for pgid in child_pgids:
        try:
            os.killpg(pgid, signal.SIGTERM)
        except OSError:
            pass
    try:
        proc.terminate()
        proc.wait(timeout=2)
    except (OSError, subprocess.SubprocessError):
        for pid in descendants:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
        for pgid in child_pgids:
            try:
                os.killpg(pgid, signal.SIGKILL)
            except OSError:
                pass
        try:
            proc.kill()
        except OSError:
            pass
        try:
            proc.wait(timeout=1)
        except (OSError, subprocess.SubprocessError):
            pass
    else:
        if child_pgids:
            deadline = time.monotonic() + 0.5
            while time.monotonic() < deadline:
                still_alive = []
                for pgid in child_pgids:
                    try:
                        os.killpg(pgid, 0)
                        still_alive.append(pgid)
                    except OSError:
                        pass
                if not still_alive:
                    break
                time.sleep(0.05)
            else:
                for pgid in child_pgids:
                    try:
                        os.killpg(pgid, signal.SIGKILL)
                    except OSError:
                        pass


# ---------------------------------------------------------------------------
# State Model
# ---------------------------------------------------------------------------


@dataclasses.dataclass
class TaskItem:
    name: str
    status: str = "running"  # running, done, warn, skip
    note: str = ""


@dataclasses.dataclass
class StepState:
    index: int
    title: str
    status: str = "pending"  # pending, running, done, warn, skip, fail
    started_at: Optional[float] = None
    ended_at: Optional[float] = None
    warnings: int = 0
    tasks: List[TaskItem] = dataclasses.field(default_factory=list)
    detail: str = ""

    def duration(self, now: float) -> Optional[float]:
        if self.started_at is None:
            return None
        end = self.ended_at if self.ended_at is not None else now
        return max(0.0, end - self.started_at)


@dataclasses.dataclass
class LogEntry:
    ts: str
    level: str  # info, ok, warn, fail, raw
    text: str


@dataclasses.dataclass
class SelectOption:
    value: str
    label: str
    description: str = ""


@dataclasses.dataclass
class ManualActionItem:
    title: str
    steps: List[str] = dataclasses.field(default_factory=list)
    verify: str = ""


@dataclasses.dataclass
class ModalState:
    kind: str  # checklist, prompt, select, confirm, manual, password
    req_id: str
    title: str
    subtitle: str = ""
    # Checklist
    checklist_items: List[ChecklistItem] = dataclasses.field(default_factory=list)
    checklist_rows: List[Tuple[str, Any]] = dataclasses.field(default_factory=list)  # ("cat", str) | ("item", int)
    cursor: int = 0
    scroll: int = 0
    filter_active: bool = False
    filter_text: str = ""
    # Prompt
    fields: List[Dict[str, Any]] = dataclasses.field(default_factory=list)
    field_idx: int = 0
    error: str = ""
    # Select
    options: List[SelectOption] = dataclasses.field(default_factory=list)
    # Confirm
    items: List[str] = dataclasses.field(default_factory=list)
    confirm_label: str = "Confirm"
    cancel_label: str = "Cancel"
    # Manual action modal
    manual_steps: List[str] = dataclasses.field(default_factory=list)
    continue_label: str = "Verify & Continue"
    skip_label: str = "Skip for now"
    manual_verify: str = ""
    # Password
    password_value: str = ""
    password_validating: bool = False


class AppState:
    def __init__(
        self,
        title: str = "installer",
        subtitle: str = "",
        theme_id: str = "everforest-dark",
        demo: bool = False,
    ) -> None:
        self.lock = threading.Lock()
        self.title = title or "installer"
        self.subtitle = subtitle
        self.theme_id = theme_id
        self.demo = demo
        self.start_time = time.monotonic()
        self.steps: List[StepState] = []
        self.current_step: int = -1
        self.finished: bool = False
        self.finished_at: Optional[float] = None
        self.failed: bool = False
        self.fail_message: str = ""
        self.summary_label: str = "Setup complete"
        self.backup_path: str = ""
        self.next_hint: str = ""
        self.reboot_note: str = ""
        self.manual_actions: List[ManualActionItem] = []

        # Progress smoothing
        self.target_progress: float = 0.0
        self.display_progress: float = 0.0

        # Modals & overlays
        self.modal: Optional[ModalState] = None
        self.show_logs: bool = False
        self.log_scroll: int = 0
        self.log_follow: bool = True
        self.logs: List[LogEntry] = []
        self.warnings_list: List[Tuple[str, str]] = []
        self.log_file: Optional[Any] = None
        self.log_path: Optional[Path] = None

        # Worker lifecycle
        self.quit_requested: bool = False
        self.tty_suspended: bool = False

    def add_log(self, level: str, text: str) -> None:
        ts = time.strftime("%H:%M:%S")
        clean = strip_ansi(text).rstrip()
        if not clean:
            return
        self.logs.append(LogEntry(ts=ts, level=level, text=clean))
        if len(self.logs) > 2000:
            self.logs = self.logs[-1500:]
        if self.log_file is not None:
            try:
                self.log_file.write(f"[{ts}] [{level.upper()}] {clean}\n")
                self.log_file.flush()
            except OSError:
                pass
        if level == "warn":
            step_title = (
                self.steps[self.current_step].title
                if 0 <= self.current_step < len(self.steps)
                else self.title
            )
            msg = clean.lstrip(" !")
            if msg and (step_title, msg) not in self.warnings_list:
                self.warnings_list.append((step_title, msg))

    def add_manual_action(self, title: str, steps: Sequence[str], verify: str = "") -> None:
        clean_title = title.strip()
        clean_steps = [str(s).strip() for s in steps if str(s).strip()]
        clean_verify = verify.strip()
        if not clean_title and not clean_steps:
            return
        item = ManualActionItem(
            title=clean_title or "Manual follow-up",
            steps=clean_steps,
            verify=clean_verify,
        )
        for existing in self.manual_actions:
            if (
                existing.title == item.title
                and existing.steps == item.steps
                and existing.verify == item.verify
            ):
                return
        self.manual_actions.append(item)
        self.add_log("info", f"Manual step recorded: {item.title}")

    def _ensure_step(self, idx: int, title: str = "") -> StepState:
        while len(self.steps) <= idx:
            n = len(self.steps)
            self.steps.append(StepState(n, f"Step {n + 1}"))
        st = self.steps[idx]
        if title:
            st.title = title
        return st

    def _close_current_step(self, now: float) -> None:
        if 0 <= self.current_step < len(self.steps):
            st = self.steps[self.current_step]
            if st.status == "running":
                for tk in st.tasks:
                    if tk.status == "running":
                        tk.status = "done"
                if any(tk.status == "skip" for tk in st.tasks) and not any(
                    tk.status in ("done", "warn") for tk in st.tasks
                ):
                    st.status = "skip"
                elif st.warnings > 0:
                    st.status = "warn"
                else:
                    st.status = "done"
                st.ended_at = now
                st.detail = ""

    def recompute_target_progress(self) -> None:
        total = max(1, len(self.steps))
        if self.finished and not self.failed:
            self.target_progress = 1.0
            return
        if not self.steps:
            self.target_progress = 0.0
            return
        done = sum(1 for s in self.steps if s.status in ("done", "warn", "skip"))
        active_bonus = 0.0
        if 0 <= self.current_step < len(self.steps):
            cur = self.steps[self.current_step]
            if cur.status == "running":
                if cur.tasks:
                    finished_tasks = sum(1 for t in cur.tasks if t.status != "running")
                    active_bonus = min(0.85, (finished_tasks + 0.35) / max(len(cur.tasks) + 1, 2))
                else:
                    active_bonus = 0.25
        self.target_progress = min(0.99, (done + active_bonus) / total)

    def handle_event(self, ev: Dict[str, Any]) -> None:
        now = time.monotonic()
        etype = str(ev.get("type", ""))

        if etype == "init":
            if ev.get("title"):
                self.title = str(ev["title"])
            if "subtitle" in ev and ev.get("subtitle") is not None:
                self.subtitle = str(ev["subtitle"])
            titles = ev.get("steps")
            if isinstance(titles, list) and titles:
                self.steps = [StepState(i, str(t)) for i, t in enumerate(titles)]
                self.current_step = -1
            self.recompute_target_progress()
            return

        if etype == "step":
            self._close_current_step(now)
            idx = int(ev.get("index", self.current_step + 1))
            if idx < 0:
                idx = 0
            title = str(ev.get("title", ""))
            st = self._ensure_step(idx, title)
            st.status = "running"
            st.started_at = now
            st.ended_at = None
            st.detail = ""
            self.current_step = idx
            self.add_log("info", f"[{idx + 1}/{len(self.steps)}] {st.title}")
            self.recompute_target_progress()
            return

        if etype == "step_skip":
            idx = int(ev.get("index", self.current_step))
            if 0 <= idx < len(self.steps):
                st = self.steps[idx]
                st.status = "skip"
                st.ended_at = now
                st.detail = ""
                self.add_log("info", f"– {st.title} (skipped)")
            self.recompute_target_progress()
            return

        if etype == "task_start":
            name = str(ev.get("name", ""))
            if 0 <= self.current_step < len(self.steps) and name:
                st = self.steps[self.current_step]
                for tk in st.tasks:
                    if tk.status == "running":
                        tk.status = "done"
                st.tasks.append(TaskItem(name=name, status="running"))
                st.detail = ""
                self.add_log("info", f"  ▸ {name}")
            self.recompute_target_progress()
            return

        if etype in ("task_done", "task_warn", "task_skip"):
            name = str(ev.get("name", ""))
            note = str(ev.get("note", ""))
            status = {"task_done": "done", "task_warn": "warn", "task_skip": "skip"}[etype]
            if 0 <= self.current_step < len(self.steps):
                st = self.steps[self.current_step]
                matched = None
                for tk in reversed(st.tasks):
                    if tk.status == "running" and (not name or tk.name == name):
                        matched = tk
                        break
                if matched is None and name:
                    matched = TaskItem(name=name, status=status, note=note)
                    st.tasks.append(matched)
                elif matched is not None:
                    matched.status = status
                    if note:
                        matched.note = note
                if status == "warn":
                    st.warnings += 1
                    self.add_log("warn", f"  ! {name}{': ' + note if note else ''}")
                elif status == "done":
                    self.add_log("ok", f"  ✓ {name}{': ' + note if note else ''}")
                else:
                    self.add_log("info", f"  – {name} (skipped)")
                st.detail = ""
            self.recompute_target_progress()
            return

        if etype == "detail":
            text = str(ev.get("text", "")).strip()
            if 0 <= self.current_step < len(self.steps):
                self.steps[self.current_step].detail = text
            return

        if etype == "log":
            level = str(ev.get("level", "info"))
            msg = str(ev.get("msg", ""))
            self.add_log(level, msg)
            if 0 <= self.current_step < len(self.steps):
                st = self.steps[self.current_step]
                if level == "warn":
                    st.warnings += 1
                elif level == "info" and msg.strip():
                    st.detail = strip_ansi(msg).strip()
            return

        if etype == "manual_action":
            raw_steps = ev.get("steps", [])
            if isinstance(raw_steps, str):
                steps_list = [raw_steps]
            elif isinstance(raw_steps, list):
                steps_list = [str(s) for s in raw_steps]
            else:
                steps_list = []
            if not steps_list and ev.get("step"):
                steps_list = [str(ev["step"])]
            self.add_manual_action(
                title=str(ev.get("title", "")),
                steps=steps_list,
                verify=str(ev.get("verify", "")),
            )
            return

        if etype in ("done", "finish"):
            self._close_current_step(now)
            self.finished = True
            self.finished_at = now
            if ev.get("summary"):
                self.summary_label = str(ev["summary"])
            if "backup" in ev:
                self.backup_path = str(ev.get("backup") or "")
            if ev.get("next"):
                self.next_hint = str(ev["next"])
            if ev.get("reboot_note"):
                self.reboot_note = str(ev["reboot_note"])
            elif ev.get("reboot"):
                self.reboot_note = "Reboot recommended to finish applying system changes."
            inline_manual = ev.get("manual_actions")
            if isinstance(inline_manual, list):
                for entry in inline_manual:
                    if isinstance(entry, dict):
                        self.handle_event({"type": "manual_action", **entry})
            self.target_progress = 1.0
            self.add_log("ok", "Installation complete.")
            if self.reboot_note:
                self.add_log("info", self.reboot_note)
            return

        if etype == "fail":
            msg = str(ev.get("msg", "Installation failed"))
            if 0 <= self.current_step < len(self.steps):
                st = self.steps[self.current_step]
                st.status = "fail"
                st.ended_at = now
                st.detail = msg
            self.failed = True
            self.finished = True
            self.finished_at = now
            self.fail_message = msg
            self.add_log("fail", f"✗ {msg}")
            return


# ---------------------------------------------------------------------------
# Manual Actions Box Formatter (shared by TUI done screen & plain fallback)
# ---------------------------------------------------------------------------


def render_manual_actions_box(
    actions: Sequence[ManualActionItem],
    ce: ColorEngine,
    width: int,
    max_lines: Optional[int] = None,
) -> List[str]:
    """Render a prominent amber-highlighted Manual Steps Remaining box."""
    if not actions:
        return []
    p = ce.p
    accent = p["yellow"]
    orange = p["orange"]
    box_w = max(24, width)
    inner_w = max(16, box_w - 4)  # "┃ " + content + " ┃"

    header_label = f" ▲ Manual Steps Remaining ({len(actions)}) "
    header_plain = truncate_vis(header_label, max(8, box_w - 4))
    bar_fill = max(0, box_w - 2 - vis_len(header_plain) - 1)
    top = (
        ce.paint(accent, "┏━", bold=True)
        + ce.paint(orange, header_plain, bold=True)
        + ce.paint(accent, ("━" * bar_fill) + "┓", bold=True)
    )
    bot = ce.paint(accent, "┗" + ("━" * (box_w - 2)) + "┛", bold=True)
    vl = ce.paint(accent, "┃", bold=True)
    vr = ce.paint(accent, "┃", bold=True)

    body: List[str] = []
    for idx, act in enumerate(actions, start=1):
        title_lines = textwrap.wrap(
            f"{idx}. {act.title}",
            width=inner_w,
            subsequent_indent="   ",
        ) or [f"{idx}. {act.title}"]
        for tl in title_lines:
            painted = ce.paint(p["fg"], tl, bold=True)
            body.append(f"{vl} {pad_vis(painted, inner_w)} {vr}")

        for step in act.steps:
            step_lines = textwrap.wrap(
                step,
                width=max(10, inner_w - 5),
                initial_indent="",
                subsequent_indent="",
            ) or [step]
            for s_i, sl in enumerate(step_lines):
                if s_i == 0:
                    prefix = f"   {ce.paint(accent, '•')} "
                else:
                    prefix = "     "
                row = prefix + ce.paint(p["fg"], sl)
                body.append(f"{vl} {pad_vis(row, inner_w)} {vr}")

        if act.verify:
            v_lines = textwrap.wrap(
                f"Verify: {act.verify}",
                width=max(10, inner_w - 3),
            ) or [f"Verify: {act.verify}"]
            for vl_txt in v_lines:
                row = "   " + ce.paint(p["aqua"], vl_txt, bold=True)
                body.append(f"{vl} {pad_vis(row, inner_w)} {vr}")

        if idx < len(actions):
            sep = ce.paint(p["bg3"], "─" * inner_w)
            body.append(f"{vl} {sep} {vr}")

    if max_lines is not None and max_lines >= 4 and len(body) + 2 > max_lines:
        keep = max(1, max_lines - 3)
        body = body[:keep]
        more_row = ce.paint(p["grey2"], "   … full steps printed on exit", dim=True)
        body.append(f"{vl} {pad_vis(more_row, inner_w)} {vr}")

    return [top, *body, bot]


# ---------------------------------------------------------------------------
# Zen Renderer
# ---------------------------------------------------------------------------


def extract_live_detail(line: str) -> Optional[str]:
    clean = strip_ansi(line).strip()
    if not clean:
        return None
    if clean.startswith("==> "):
        return clean[4:].strip()
    for prefix in (
        "Installing ",
        "Pouring ",
        "Downloading ",
        "Fetching ",
        "Upgrading ",
        "Reinstalling ",
        "Using ",
        "Moving App ",
        "Linking ",
        "Compiling ",
        "Building ",
        "Cloning ",
    ):
        if clean.startswith(prefix):
            return clean
    return None


class ZenRenderer:
    def __init__(self, ce: ColorEngine) -> None:
        self.ce = ce

    def render(self, state: AppState, cols: int, rows: int, now: float) -> str:
        ce = self.ce
        p = ce.p

        # Responsive Zen card geometry
        card_w = min(max(cols - 6, 44), 78)
        if cols < 48:
            card_w = max(cols - 2, 26)
        inner_w = max(16, card_w - 4)  # 2 spaces left/right padding inside border

        with state.lock:
            is_manual_modal = state.modal is not None and state.modal.kind == "manual"
            lines = self._build_card_lines(state, inner_w, rows, now)

        # Highlight outer frame in amber when a Manual Action modal is active
        border_col = p["yellow"] if is_manual_modal else p["bg3"]
        top_border = ce.paint(border_col, "╭" + ("─" * (card_w - 2)) + "╮", bold=is_manual_modal)
        bot_border = ce.paint(border_col, "╰" + ("─" * (card_w - 2)) + "╯", bold=is_manual_modal)
        side_l = ce.paint(border_col, "│", bold=is_manual_modal)
        side_r = ce.paint(border_col, "│", bold=is_manual_modal)

        framed: List[str] = [top_border]
        for ln in lines:
            content = pad_vis(ln, inner_w)
            framed.append(f"{side_l} {content} {side_r}")
        framed.append(bot_border)

        box_h = len(framed)
        if box_h > rows and rows >= 6:
            keep_top = max(2, rows // 2 - 1)
            keep_bot = max(2, rows - keep_top - 1)
            framed = framed[:keep_top] + framed[-keep_bot:]
            box_h = len(framed)

        pad_top = max(0, (rows - box_h) // 2)
        pad_left = max(0, (cols - card_w) // 2)
        margin = " " * pad_left

        buf: List[str] = ["\x1b[?2026h\x1b[H\x1b[2J"]
        for _ in range(pad_top):
            buf.append("\r\n")
        for i, fln in enumerate(framed):
            buf.append(f"{margin}{fln}")
            if i < len(framed) - 1:
                buf.append("\r\n")
        buf.append("\x1b[?2026l")
        return "".join(buf)

    def _divider(self, w: int) -> str:
        return self.ce.paint(self.ce.p["bg3"], "─" * w)

    def _build_header(self, state: AppState, w: int, now: float) -> List[str]:
        ce = self.ce
        p = ce.p
        pulse = 0.5 + 0.5 * math.sin(now * 2.6)
        emblem_hex = mix_hex(p["aqua"], ce.accent_hex, pulse)
        emblem = ce.paint(emblem_hex, "✦", bold=True)
        brand = ce.paint(p["fg"], state.title, bold=True)
        if state.demo:
            brand += " " + ce.paint(p["yellow"], "demo")

        elapsed = (state.finished_at or now) - state.start_time
        meta = f"{p['name'].lower()} · {format_duration(elapsed)}"
        left = f"{emblem}  {brand}"
        right = ce.paint(p["grey2"], meta)
        if vis_len(left) + 1 + vis_len(right) > w:
            right = ce.paint(p["grey2"], format_duration(elapsed))
        if vis_len(left) + 1 + vis_len(right) > w:
            left = truncate_vis(left, max(8, w - vis_len(right) - 1))
        gap = max(1, w - vis_len(left) - vis_len(right))
        out = [left + (" " * gap) + right]
        if state.subtitle:
            out.append("   " + ce.paint(p["grey2"], truncate_vis(state.subtitle, max(8, w - 3))))
        return out

    def _build_progress_bar(self, state: AppState, w: int, now: float) -> str:
        ce = self.ce
        p = ce.p
        total = len(state.steps)
        done_count = sum(1 for s in state.steps if s.status in ("done", "warn", "skip"))
        if state.finished and not state.failed and total > 0:
            done_count = total

        diff = state.target_progress - state.display_progress
        snap = 0.01 if state.finished else 0.002
        rate = 0.48 if state.finished else 0.24
        if abs(diff) < snap:
            state.display_progress = state.target_progress
        else:
            state.display_progress += diff * rate

        pct = int(round(state.display_progress * 100))
        count_txt = f" {done_count:>2}/{total}" if total > 0 else "  …"
        label = ce.paint(p["grey2"], f"{count_txt} · {pct:>3}%")
        bar_w = max(8, w - vis_len(label) - 1)

        fill_exact = max(0.0, min(float(bar_w), state.display_progress * bar_w))
        full_cells = int(fill_exact)
        frac_idx = int((fill_exact - full_cells) * 8)

        shimmer_pos = (now * 16.0) % max(1, bar_w + 8)
        bar_parts: List[str] = []
        base_col = p["red"] if state.failed else ce.accent_hex
        hi_col = p["yellow"] if state.failed else mix_hex(p["aqua"], "#ffffff", 0.35)

        for i in range(bar_w):
            if i < full_cells:
                dist = abs(i - shimmer_pos)
                if not state.finished and dist < 2.2:
                    t = 1.0 - (dist / 2.2)
                    col = mix_hex(base_col, hi_col, t * 0.65)
                else:
                    col = base_col
                bar_parts.append(ce.fg(col) + "█")
            elif i == full_cells and frac_idx > 0:
                bar_parts.append(ce.fg(base_col) + BLOCK_SUBCHARS[frac_idx])
            else:
                bar_parts.append(ce.fg(p["bg2"]) + "─")
        bar_parts.append("\x1b[0m")
        return "".join(bar_parts) + " " + label

    def _build_card_lines(self, state: AppState, w: int, term_rows: int, now: float) -> List[str]:
        ce = self.ce
        p = ce.p
        lines: List[str] = []
        lines.extend(self._build_header(state, w, now))
        lines.append("")

        if state.modal is not None:
            lines.extend(self._build_modal_view(state, state.modal, w, term_rows, now))
            return lines

        if state.show_logs:
            lines.extend(self._build_log_view(state, w, term_rows))
            return lines

        lines.append(self._build_progress_bar(state, w, now))
        lines.append(self._divider(w))
        lines.append("")

        spin = SPINNER_FRAMES[int(now * 12) % len(SPINNER_FRAMES)]
        wave_elapsed = (now - state.finished_at) if state.finished_at is not None else -1.0

        manual_box: List[str] = []
        if state.finished and state.manual_actions:
            manual_box = render_manual_actions_box(state.manual_actions, ce, w)

        # Estimate whether the full step list + manual box fits in the terminal.
        # If tight on a small terminal, compact finished steps and cap box height so
        # the Manual Steps Remaining header and actions are never clipped out.
        compact_steps = False
        tight_layout = False
        if state.finished and manual_box:
            estimated = len(lines) + len(state.steps) + len(manual_box) + 9
            if estimated > term_rows:
                compact_steps = True
            if term_rows <= 22:
                tight_layout = True
                # Reserve lines for outer border(2), header(2), progress+div(2), summary(1), footer(1)
                avail_box = max(4, term_rows - len(lines) - 7)
                manual_box = render_manual_actions_box(state.manual_actions, ce, w, max_lines=avail_box)

        if not state.steps:
            if not state.finished:
                lines.append(f" {ce.paint(p['aqua'], spin, bold=True)}  {ce.paint(p['grey2'], 'Preparing installer…')}")
        elif compact_steps:
            done_n = sum(1 for s in state.steps if s.status == "done")
            warn_n = sum(1 for s in state.steps if s.status == "warn")
            skip_n = sum(1 for s in state.steps if s.status == "skip")
            fail_n = sum(1 for s in state.steps if s.status == "fail")
            parts = [f"{done_n} done"]
            if warn_n:
                parts.append(f"{warn_n} warned")
            if skip_n:
                parts.append(f"{skip_n} skipped")
            if fail_n:
                parts.append(f"{fail_n} failed")
            if not tight_layout:
                lines.append(
                    f" {ce.paint(p['green'] if not fail_n else p['red'], '✓' if not fail_n else '✗')}  "
                    + ce.paint(p["grey2"], f"Steps: {' · '.join(parts)}")
                )
        else:
            for idx, st in enumerate(state.steps):
                dur = st.duration(now)
                if st.status == "done":
                    if 0.0 <= wave_elapsed < 1.2 and abs(wave_elapsed * 12 - idx) < 1.8:
                        icon = ce.paint(mix_hex(p["green"], "#ffffff", 0.45), "✓", bold=True)
                    else:
                        icon = ce.paint(p["green"], "✓")
                    title = ce.paint(p["fg"], st.title)
                    meta = ce.paint(p["grey"], format_duration(dur) if dur is not None else "done")
                elif st.status == "warn":
                    icon = ce.paint(p["yellow"], "▲", bold=True)
                    title = ce.paint(p["fg"], st.title)
                    wtxt = f"{st.warnings} warning{'s' if st.warnings != 1 else ''}" if st.warnings else "warning"
                    meta = ce.paint(p["yellow"], wtxt)
                elif st.status == "skip":
                    icon = ce.paint(p["grey"], "–", dim=True)
                    title = ce.paint(p["grey"], st.title, dim=True)
                    meta = ce.paint(p["grey"], "skipped", dim=True)
                elif st.status == "fail":
                    icon = ce.paint(p["red"], "✗", bold=True)
                    title = ce.paint(p["red"], st.title, bold=True)
                    meta = ce.paint(p["red"], "failed")
                elif st.status == "running":
                    icon = ce.paint(p["aqua"], spin, bold=True)
                    title = ce.paint(p["fg"], st.title, bold=True)
                    meta = ce.paint(p["aqua"], format_duration(dur) if dur is not None else "running")
                else:
                    icon = ce.paint(p["grey"], "○", dim=True)
                    title = ce.paint(p["grey2"], st.title, dim=True)
                    meta = ""

                left_max = max(10, w - vis_len(meta) - 4)
                row_left = f" {icon}  {truncate_vis(title, left_max)}"
                gap = max(1, w - vis_len(row_left) - vis_len(meta))
                lines.append(row_left + (" " * gap) + meta)

                if st.status in ("running", "fail") and (st.tasks or st.detail):
                    rail = ce.paint(p["bg3"], "│")
                    visible_tasks = st.tasks[-4:] if len(st.tasks) > 4 else st.tasks
                    if len(st.tasks) > 4:
                        lines.append(f"     {rail}  {ce.paint(p['grey'], f'… {len(st.tasks) - 4} earlier', dim=True)}")
                    for tk in visible_tasks:
                        if tk.status == "done":
                            ti = ce.paint(p["green"], "✓")
                            tn = ce.paint(p["grey2"], tk.name)
                        elif tk.status == "warn":
                            ti = ce.paint(p["yellow"], "▲")
                            tn = ce.paint(p["yellow"], tk.name)
                        elif tk.status == "skip":
                            ti = ce.paint(p["grey"], "–", dim=True)
                            tn = ce.paint(p["grey"], tk.name, dim=True)
                        else:
                            ti = ce.paint(p["aqua"], spin)
                            tn = ce.paint(p["fg"], tk.name)
                        note = f"  {ce.paint(p['grey'], tk.note, dim=True)}" if tk.note else ""
                        task_str = truncate_vis(f"{ti} {tn}{note}", max(10, w - 8))
                        lines.append(f"     {rail}  {task_str}")
                    if st.detail:
                        dots = "." * (int(now * 3) % 4) if st.status == "running" else ""
                        detail_txt = st.detail.rstrip(".") + dots
                        col = p["red"] if st.status == "fail" else p["grey2"]
                        lines.append(
                            f"     {rail}  {ce.paint(p['grey'], '↳')} "
                            f"{truncate_vis(ce.paint(col, detail_txt), max(10, w - 10))}"
                        )

        if not tight_layout:
            lines.append("")
        if state.finished:
            if not tight_layout:
                lines.append(self._divider(w))
            warn_total = sum(s.warnings for s in state.steps)
            if state.failed:
                summary = ce.paint(p["red"], f"✗ {truncate_vis(state.fail_message, w - 4)}", bold=True)
            elif warn_total > 0:
                summary = ce.paint(
                    p["yellow"],
                    f"▲ {state.summary_label} with {warn_total} warning{'s' if warn_total != 1 else ''}",
                    bold=True,
                )
            else:
                summary = ce.paint(p["green"], f"✓ {state.summary_label}", bold=True)
            lines.append(f" {summary}")

            if manual_box:
                if not tight_layout:
                    lines.append("")
                lines.extend(manual_box)

            if not tight_layout:
                if not state.failed and state.reboot_note:
                    wrapped_reboot = textwrap.wrap(
                        f"↻ {state.reboot_note}",
                        width=max(16, w - 2),
                        subsequent_indent="  ",
                    )
                    for rline in wrapped_reboot[:2]:
                        lines.append(" " + ce.paint(p["yellow"], truncate_vis(rline, w - 2), bold=True))
                if state.backup_path:
                    lines.append(" " + ce.paint(p["grey2"], truncate_vis(f"Backup saved: {state.backup_path}", w - 2)))
                if state.next_hint:
                    lines.append(" " + ce.paint(p["grey2"], truncate_vis(state.next_hint, w - 2)))
                lines.append("")
            footer = f" {ce.paint(p['fg'], 'enter')} {ce.paint(p['grey'], 'exit')}   ·   {ce.paint(p['fg'], 'l')} {ce.paint(p['grey'], 'view logs')}"
        else:
            lines.append(self._divider(w))
            footer = f" {ce.paint(p['fg'], 'l')} {ce.paint(p['grey'], 'logs')}   ·   {ce.paint(p['fg'], 'q')} {ce.paint(p['grey'], 'quit')}"
        lines.append(footer)
        return lines

    def _build_log_view(self, state: AppState, w: int, term_rows: int) -> List[str]:
        ce = self.ce
        p = ce.p
        lines: List[str] = [
            ce.paint(p["fg"], "Installation Log", bold=True)
            + "  "
            + ce.paint(p["grey"], f"({len(state.logs)} lines)"),
            self._divider(w),
        ]
        view_h = max(6, min(22, term_rows - 11))
        total = len(state.logs)
        if state.log_follow:
            start = max(0, total - view_h)
            state.log_scroll = start
        else:
            state.log_scroll = max(0, min(state.log_scroll, max(0, total - view_h)))
            start = state.log_scroll
        chunk = state.logs[start : start + view_h]
        for entry in chunk:
            col = {
                "ok": p["green"],
                "warn": p["yellow"],
                "fail": p["red"],
                "info": p["fg"],
                "raw": p["grey2"],
            }.get(entry.level, p["grey2"])
            ts = ce.paint(p["grey"], entry.ts, dim=True)
            msg = ce.paint(col, truncate_vis(entry.text, max(10, w - 10)))
            lines.append(f"{ts} {msg}")
        for _ in range(view_h - len(chunk)):
            lines.append("")
        lines.append(self._divider(w))
        lines.append(
            f" {ce.paint(p['fg'], '↑/↓')} {ce.paint(p['grey'], 'scroll')}   ·   "
            f"{ce.paint(p['fg'], 'g/G')} {ce.paint(p['grey'], 'top/end')}   ·   "
            f"{ce.paint(p['fg'], 'l / esc')} {ce.paint(p['grey'], 'back')}"
        )
        return lines

    def _build_modal_view(self, state: AppState, modal: ModalState, w: int, term_rows: int, now: float) -> List[str]:
        if modal.kind == "checklist":
            return self._build_checklist_modal(modal, w, term_rows)
        if modal.kind == "manual":
            return self._build_manual_modal(modal, w, term_rows)
        if modal.kind == "prompt":
            return self._build_prompt_modal(modal, w, now)
        if modal.kind == "select":
            return self._build_select_modal(modal, w, term_rows)
        if modal.kind == "confirm":
            return self._build_confirm_modal(modal, w)
        if modal.kind == "password":
            return self._build_password_modal(modal, w, now)
        return [self.ce.paint(self.ce.p["fg"], modal.title)]

    def _build_checklist_modal(self, modal: ModalState, w: int, term_rows: int) -> List[str]:
        ce = self.ce
        p = ce.p
        selected_count = sum(1 for a in modal.checklist_items if a.selected)
        head_r = ce.paint(ce.accent_hex, f"{selected_count} selected", bold=True)
        head_l = ce.paint(p["fg"], truncate_vis(modal.title, max(10, w - vis_len(head_r) - 2)), bold=True)
        gap = max(1, w - vis_len(head_l) - vis_len(head_r))
        lines: List[str] = [head_l + (" " * gap) + head_r]

        if modal.filter_active or modal.filter_text:
            f_icon = ce.paint(p["aqua"], "/")
            f_cur = ce.paint(p["aqua"], "▏") if modal.filter_active else ""
            lines.append(f"{f_icon} {ce.paint(p['fg'], modal.filter_text)}{f_cur}")
        elif modal.subtitle:
            lines.append(ce.paint(p["grey2"], truncate_vis(modal.subtitle, w)))
        lines.append(self._divider(w))

        rows = modal.checklist_rows
        view_h = max(6, min(20, term_rows - 12))
        if not rows:
            lines.append("")
            msg = "  No matching items." if modal.filter_text else "  No selectable items."
            lines.append(ce.paint(p["grey"], msg))
            for _ in range(view_h - 2):
                lines.append("")
        else:
            if modal.cursor < modal.scroll:
                modal.scroll = modal.cursor
            elif modal.cursor >= modal.scroll + view_h:
                modal.scroll = modal.cursor - view_h + 1
            if modal.scroll > 0 and rows[modal.scroll][0] == "item" and rows[modal.scroll - 1][0] == "cat":
                if modal.cursor == modal.scroll:
                    modal.scroll -= 1
            modal.scroll = max(0, min(modal.scroll, max(0, len(rows) - view_h)))
            window = rows[modal.scroll : modal.scroll + view_h]
            tok_w = 24 if w >= 72 else (18 if w >= 52 else 12)
            for r_idx, (kind, payload) in enumerate(window):
                actual_idx = modal.scroll + r_idx
                if kind == "cat":
                    lines.append(ce.paint(p["blue"], f"  {payload}", bold=True))
                    continue
                item = modal.checklist_items[payload]
                is_cur = actual_idx == modal.cursor
                ptr = ce.paint(p["aqua"], "▸", bold=True) if is_cur else " "
                chk = ce.paint(p["green"], "◉") if item.selected else ce.paint(p["grey"], "◯")
                badge = ce.paint(p["grey"], item.badge) if item.badge else ""
                if item.description:
                    tok_label = truncate_vis(item.label, tok_w)
                    name_str = ce.paint(p["fg"], f"{tok_label:<{tok_w}}", bold=is_cur)
                    desc_budget = max(6, w - (tok_w + 6) - (vis_len(badge) + 2 if badge else 0))
                    desc = truncate_vis(item.description, desc_budget)
                    desc_painted = ce.paint(p["fg"] if is_cur else p["grey2"], desc)
                    left_part = f"{ptr} {chk} {name_str} {desc_painted}"
                else:
                    lbl_budget = max(8, w - 5 - (vis_len(badge) + 2 if badge else 0))
                    left_part = f"{ptr} {chk} {ce.paint(p['fg'], truncate_vis(item.label, lbl_budget), bold=is_cur)}"
                if badge:
                    g = max(1, w - vis_len(left_part) - vis_len(badge))
                    row_line = left_part + (" " * g) + badge
                else:
                    row_line = left_part
                if is_cur:
                    row_line = f"{ce.bg(p['bg1'])}{pad_vis(row_line, w)}\x1b[0m"
                lines.append(row_line)
            for _ in range(view_h - len(window)):
                lines.append("")

        lines.append(self._divider(w))
        if modal.filter_active:
            lines.append(
                f" {ce.paint(p['fg'], 'type')} {ce.paint(p['grey'], 'filter')}   ·   "
                f"{ce.paint(p['fg'], 'enter / esc')} {ce.paint(p['grey'], 'done filtering')}"
            )
        else:
            confirm_lbl = modal.confirm_label or "confirm"
            lines.append(
                f" {ce.paint(p['fg'], 'space')} {ce.paint(p['grey'], 'toggle')}   ·   "
                f"{ce.paint(p['fg'], 'a')} {ce.paint(p['grey'], 'all')}   ·   "
                f"{ce.paint(p['fg'], '/')} {ce.paint(p['grey'], 'filter')}   ·   "
                f"{ce.paint(p['fg'], 'enter')} {ce.paint(p['grey'], confirm_lbl)}   ·   "
                f"{ce.paint(p['fg'], 'esc')} {ce.paint(p['grey'], 'cancel')}"
            )
        return lines

    def _build_manual_modal(self, modal: ModalState, w: int, term_rows: int) -> List[str]:
        ce = self.ce
        p = ce.p
        accent = p["yellow"]
        orange = p["orange"]

        badge = f"{ce.bg(p['bg2'])}{ce.paint(orange, ' ▲ MANUAL ACTION ', bold=True)}"
        title_str = ce.paint(p["fg"], truncate_vis(modal.title, max(10, w - 2)), bold=True)
        lines: List[str] = [badge, title_str]
        if modal.subtitle:
            for sline in textwrap.wrap(modal.subtitle, width=max(12, w))[:2]:
                lines.append(ce.paint(accent, sline))
        lines.append(ce.paint(accent, "━" * w, bold=True))

        # Build wrapped body lines with a bright amber left callout bar
        body: List[str] = [""]
        rail = ce.paint(accent, "┃", bold=True)
        text_w = max(12, w - 8)
        for idx, step in enumerate(modal.manual_steps, start=1):
            wrapped = textwrap.wrap(step, width=text_w) or [step]
            for j, seg in enumerate(wrapped):
                if j == 0:
                    num = ce.paint(orange, f"{idx}.", bold=True)
                    body.append(f" {rail} {num} {ce.paint(p['fg'], seg)}")
                else:
                    body.append(f" {rail}    {ce.paint(p['fg'], seg)}")
            body.append(f" {rail}")

        if modal.manual_verify:
            body.append(
                f" {rail} {ce.paint(p['aqua'], 'Verify:', bold=True)} "
                f"{ce.paint(p['fg'], truncate_vis(modal.manual_verify, max(10, w - 13)))}"
            )
            body.append(f" {rail}")

        if not modal.manual_steps:
            body.append(f" {rail} {ce.paint(p['fg'], 'Complete the required manual step, then continue.')}")
            body.append(f" {rail}")

        max_body = max(4, term_rows - len(lines) - 8)
        if len(body) > max_body:
            modal.scroll = max(0, min(modal.scroll, len(body) - max_body))
            visible = body[modal.scroll : modal.scroll + max_body]
            lines.extend(visible)
        else:
            modal.scroll = 0
            lines.extend(body)

        lines.append(ce.paint(accent, "━" * w, bold=True))
        cont = modal.continue_label or "Continue"
        parts = [f" {ce.paint(p['green'], 'enter', bold=True)} {ce.paint(p['fg'], cont)}"]
        if modal.skip_label:
            parts.append(f"{ce.paint(accent, 's', bold=True)} {ce.paint(p['grey2'], modal.skip_label)}")
        parts.append(f"{ce.paint(p['grey2'], 'esc')} {ce.paint(p['grey'], 'cancel')}")
        lines.append(truncate_vis("   ·   ".join(parts), w))
        return lines

    def _build_prompt_modal(self, modal: ModalState, w: int, now: float) -> List[str]:
        ce = self.ce
        p = ce.p
        blink = int(now * 2) % 2 == 0
        lines: List[str] = [ce.paint(p["fg"], modal.title, bold=True)]
        if modal.subtitle:
            lines.append(ce.paint(p["grey2"], truncate_vis(modal.subtitle, w)))
        lines.append(self._divider(w))
        lines.append("")
        for idx, fld in enumerate(modal.fields):
            active = idx == modal.field_idx
            req_tag = "" if fld.get("required", True) else ce.paint(p["grey"], " (optional)")
            lbl = ce.paint(p["fg"] if active else p["grey2"], fld["label"], bold=active) + req_tag
            val = str(fld.get("value", ""))
            placeholder = str(fld.get("placeholder", ""))
            caret = ce.paint(p["aqua"], "▏") if (active and blink) else (" " if active else "")
            box_bg = ce.bg(p["bg1"]) if active else ce.bg(p["bg_dim"])
            if val:
                shown = ce.paint(p["fg"], truncate_vis(val, max(10, w - 8)))
            elif placeholder and not active:
                shown = ce.paint(p["grey"], truncate_vis(placeholder, max(10, w - 8)))
            else:
                shown = ""
            box_content = pad_vis(f" {shown}{caret}", max(12, w - 4))
            lines.append(f"  {lbl}")
            lines.append(f"  {box_bg}{box_content}\x1b[0m")
            lines.append("")
        if modal.error:
            lines.append(f"  {ce.paint(p['red'], '✗ ' + truncate_vis(modal.error, w - 6))}")
            lines.append("")
        lines.append(self._divider(w))
        lines.append(
            f" {ce.paint(p['fg'], 'tab / ↑↓')} {ce.paint(p['grey'], 'switch field')}   ·   "
            f"{ce.paint(p['fg'], 'enter')} {ce.paint(p['grey'], 'submit')}   ·   "
            f"{ce.paint(p['fg'], 'esc')} {ce.paint(p['grey'], 'cancel')}"
        )
        return lines

    def _build_select_modal(self, modal: ModalState, w: int, term_rows: int) -> List[str]:
        ce = self.ce
        p = ce.p
        lines: List[str] = [ce.paint(p["fg"], modal.title, bold=True)]
        if modal.subtitle:
            lines.append(ce.paint(p["grey2"], truncate_vis(modal.subtitle, w)))
        lines.append(self._divider(w))
        lines.append("")

        opts = modal.options
        view_h = max(4, min(14, term_rows - 12))
        if opts:
            if modal.cursor < modal.scroll:
                modal.scroll = modal.cursor
            elif modal.cursor >= modal.scroll + view_h:
                modal.scroll = modal.cursor - view_h + 1
            modal.scroll = max(0, min(modal.scroll, max(0, len(opts) - view_h)))
            window = opts[modal.scroll : modal.scroll + view_h]
            for i, opt in enumerate(window):
                actual_idx = modal.scroll + i
                is_cur = actual_idx == modal.cursor
                ptr = ce.paint(p["aqua"], "▸", bold=True) if is_cur else " "
                dot = ce.paint(p["green"], "◉") if is_cur else ce.paint(p["grey"], "◯")
                text_body = opt.label
                if opt.description:
                    lbl_p = ce.paint(p["fg"], opt.label, bold=is_cur)
                    rem = max(6, w - 6 - vis_len(opt.label) - 3)
                    desc_p = ce.paint(p["grey2"], f" — {truncate_vis(opt.description, rem)}")
                    row = f"{ptr} {dot} {truncate_vis(lbl_p + desc_p, w - 4)}"
                else:
                    row = f"{ptr} {dot} {ce.paint(p['fg'], truncate_vis(text_body, w - 6), bold=is_cur)}"
                if is_cur:
                    row = f"{ce.bg(p['bg1'])}{pad_vis(row, w)}\x1b[0m"
                lines.append(row)
        else:
            lines.append(ce.paint(p["grey"], "  No options available."))

        lines.append("")
        lines.append(self._divider(w))
        lines.append(
            f" {ce.paint(p['fg'], '↑/↓')} {ce.paint(p['grey'], 'choose')}   ·   "
            f"{ce.paint(p['fg'], 'enter')} {ce.paint(p['grey'], 'confirm')}   ·   "
            f"{ce.paint(p['fg'], 'esc')} {ce.paint(p['grey'], 'cancel')}"
        )
        return lines

    def _build_confirm_modal(self, modal: ModalState, w: int) -> List[str]:
        ce = self.ce
        p = ce.p
        lines: List[str] = [ce.paint(p["fg"], modal.title, bold=True)]
        if modal.subtitle:
            lines.append(ce.paint(p["grey2"], truncate_vis(modal.subtitle, w)))
        lines.append(self._divider(w))
        lines.append("")
        for item in modal.items[:10]:
            lines.append(f"  {ce.paint(p['yellow'], '•')} {ce.paint(p['fg'], truncate_vis(item, w - 6))}")
        if len(modal.items) > 10:
            lines.append(ce.paint(p["grey"], f"  … and {len(modal.items) - 10} more"))
        lines.append("")
        lines.append(self._divider(w))
        lines.append(
            f" {ce.paint(p['green'], 'y')} {ce.paint(p['fg'], modal.confirm_label)}   ·   "
            f"{ce.paint(p['grey2'], 'n / esc')} {ce.paint(p['grey'], modal.cancel_label)}"
        )
        return lines

    def _build_password_modal(self, modal: ModalState, w: int, now: float) -> List[str]:
        ce = self.ce
        p = ce.p
        blink = int(now * 2) % 2 == 0
        lines: List[str] = [ce.paint(p["fg"], modal.title, bold=True)]
        if modal.subtitle:
            lines.append(ce.paint(p["grey2"], truncate_vis(modal.subtitle, w)))
        lines.append(ce.paint(p["grey"], truncate_vis("Stays in memory only — never written to disk or logs", w)))
        lines.append(self._divider(w))
        lines.append("")
        masked = "•" * len(modal.password_value)
        caret = ce.paint(p["aqua"], "▏") if (blink and not modal.password_validating) else " "
        box_bg = ce.bg(p["bg1"])
        box_content = pad_vis(f" {ce.paint(p['fg'], truncate_vis(masked, max(10, w - 8)))}{caret}", max(12, w - 4))
        lines.append(f"  {ce.paint(p['fg'], 'Password', bold=True)}")
        lines.append(f"  {box_bg}{box_content}\x1b[0m")
        lines.append("")
        if modal.password_validating:
            spin = SPINNER_FRAMES[int(now * 10) % len(SPINNER_FRAMES)]
            lines.append(f"  {ce.paint(p['aqua'], spin)} {ce.paint(p['grey2'], 'Verifying password…')}")
            lines.append("")
        elif modal.error:
            lines.append(f"  {ce.paint(p['red'], '✗ ' + truncate_vis(modal.error, w - 6))}")
            lines.append("")
        lines.append(self._divider(w))
        lines.append(
            f" {ce.paint(p['fg'], 'enter')} {ce.paint(p['grey'], 'confirm')}   ·   "
            f"{ce.paint(p['fg'], 'esc')} {ce.paint(p['grey'], 'cancel')}"
        )
        return lines


# ---------------------------------------------------------------------------
# Key Input Decoder
# ---------------------------------------------------------------------------


def read_key(fd: int) -> str:
    b = os.read(fd, 1)
    if not b:
        return ""
    if b == b"\x1b":
        r, _, _ = select.select([fd], [], [], 0.03)
        if not r:
            return "ESC"
        first = os.read(fd, 1)
        if first == b"O":
            r2, _, _ = select.select([fd], [], [], 0.02)
            if not r2:
                return "ESC"
            second = os.read(fd, 1)
            return {
                b"A": "UP",
                b"B": "DOWN",
                b"C": "RIGHT",
                b"D": "LEFT",
                b"H": "HOME",
                b"F": "END",
            }.get(second, "ESC")
        if first == b"[":
            r2, _, _ = select.select([fd], [], [], 0.02)
            if not r2:
                return "ESC"
            second = os.read(fd, 1)
            simple = {
                b"A": "UP",
                b"B": "DOWN",
                b"C": "RIGHT",
                b"D": "LEFT",
                b"H": "HOME",
                b"F": "END",
            }
            if second in simple:
                return simple[second]
            seq = bytearray(second)
            while len(seq) < 8 and not (0x40 <= seq[-1] <= 0x7E):
                r3, _, _ = select.select([fd], [], [], 0.02)
                if not r3:
                    break
                ch = os.read(fd, 1)
                if not ch:
                    break
                seq.extend(ch)
            if seq == b"5~":
                return "PGUP"
            if seq == b"6~":
                return "PGDN"
            if seq.endswith(b"A"):
                return "UP"
            if seq.endswith(b"B"):
                return "DOWN"
            if seq.endswith(b"C"):
                return "RIGHT"
            if seq.endswith(b"D"):
                return "LEFT"
            if seq.endswith(b"H"):
                return "HOME"
            if seq.endswith(b"F"):
                return "END"
            return "ESC"
        return "ESC"
    if b in (b"\r", b"\n"):
        return "ENTER"
    if b == b"\t":
        return "TAB"
    if b in (b"\x7f", b"\x08"):
        return "BACKSPACE"
    if b == b"\x03":
        return "CTRL_C"
    if b == b" ":
        return "SPACE"
    if b[0] >= 0x80:
        need = 1 if b[0] < 0xE0 else (2 if b[0] < 0xF0 else 3)
        extra = os.read(fd, need)
        b += extra
    try:
        return b.decode("utf-8", errors="ignore")
    except UnicodeDecodeError:
        return ""


# ---------------------------------------------------------------------------
# Generic Demo Runner (non-destructive simulation)
# ---------------------------------------------------------------------------


def run_demo_worker(
    event_q: "queue.Queue[Dict[str, Any]]",
    reply_fn: Callable[[Dict[str, Any]], Dict[str, Any]],
    auto_demo: bool = False,
) -> None:
    def emit(ev: Dict[str, Any]) -> None:
        event_q.put(ev)

    def pause(sec: float) -> None:
        time.sleep(0.03 if auto_demo else sec)

    demo_steps = [
        "Preflight & Profile",
        "Select Components",
        "Configure Environment",
        "Manual Verification",
        "Finalize",
    ]
    emit({"type": "init", "steps": demo_steps})

    # Step 0: Preflight & Profile
    emit({"type": "step", "index": 0, "title": demo_steps[0]})
    emit({"type": "task_start", "name": "Checking system prerequisites"})
    pause(0.25)
    emit({"type": "task_done", "name": "Checking system prerequisites", "note": "ok"})
    if auto_demo:
        profile = "standard"
    else:
        reply = reply_fn({
            "type": "request_select",
            "id": "demo-profile",
            "title": "Select Installation Profile",
            "subtitle": "Preview mode — nothing is modified in --demo",
            "options": [
                {"value": "standard", "label": "Standard Setup", "description": "Recommended defaults"},
                {"value": "minimal", "label": "Minimal Setup", "description": "Core components only"},
            ],
        })
        profile = str(reply.get("value", "standard"))
    emit({"type": "task_done", "name": "Profile selected", "note": profile})

    # Step 1: Select Components
    emit({"type": "step", "index": 1, "title": demo_steps[1]})
    emit({"type": "task_start", "name": "Choosing components"})
    demo_items = [
        {"id": "core-cli", "label": "core-cli", "description": "Essential command-line utilities", "category": "Core", "selected": True, "installed": True},
        {"id": "shell-config", "label": "shell-config", "description": "Interactive shell aliases & prompt", "category": "Core", "selected": True},
        {"id": "editor-pack", "label": "editor-pack", "description": "Editor configuration & plugins", "category": "Tools", "selected": True},
        {"id": "extra-themes", "label": "extra-themes", "description": "Additional color palettes", "category": "Appearance", "selected": False},
    ]
    if auto_demo:
        chosen = ["core-cli", "shell-config", "editor-pack"]
    else:
        reply = reply_fn({
            "type": "request_checklist",
            "id": "demo-components",
            "title": "Select Components to Install",
            "subtitle": "Preview mode — nothing is installed in --demo",
            "confirm_label": "apply",
            "items": demo_items,
        })
        chosen = reply.get("selected", []) or ["core-cli"]
    emit({"type": "task_done", "name": "Choosing components", "note": f"{len(chosen)} selected"})

    # Step 2: Configure Environment
    emit({"type": "step", "index": 2, "title": demo_steps[2]})
    for comp in chosen[:3]:
        emit({"type": "task_start", "name": f"Configuring {comp}"})
        emit({"type": "detail", "text": f"Linking {comp} configuration files"})
        pause(0.22)
        emit({"type": "task_done", "name": f"Configuring {comp}", "note": "ready"})

    # Step 3: Manual Verification
    emit({"type": "step", "index": 3, "title": demo_steps[3]})
    emit({"type": "task_start", "name": "Checking interactive setup step"})
    if not auto_demo:
        m_reply = reply_fn({
            "type": "request_manual",
            "id": "demo-manual",
            "title": "Manual Step — Confirm Application Settings",
            "subtitle": "Some system settings require one-time interactive confirmation",
            "steps": [
                "Open the target application from your Applications folder",
                "Approve the requested system permission prompt",
                "Return here and press Enter to verify and continue",
            ],
            "continue_label": "Verify & Continue",
            "skip_label": "Skip for now",
        })
        if m_reply.get("skipped") or m_reply.get("cancelled"):
            emit({"type": "task_skip", "name": "Checking interactive setup step"})
        else:
            emit({"type": "task_done", "name": "Checking interactive setup step", "note": "confirmed"})
    else:
        pause(0.15)
        emit({"type": "task_done", "name": "Checking interactive setup step", "note": "simulated"})

    # Step 4: Finalize
    emit({"type": "step", "index": 4, "title": demo_steps[4]})
    emit({"type": "task_start", "name": "Running health checks"})
    pause(0.2)
    emit({"type": "task_done", "name": "Running health checks", "note": "all checks passed"})

    emit({
        "type": "manual_action",
        "title": "Grant macOS Privacy permissions",
        "steps": [
            "Open System Settings -> Privacy & Security -> Accessibility",
            "Enable your installed helper utilities",
        ],
        "verify": "Run your repository doctor command",
    })
    emit({
        "type": "done",
        "summary": "Setup complete",
        "next": "Demo complete — run ./install.sh to run the live installer.",
    })


# ---------------------------------------------------------------------------
# Main TUI Controller
# ---------------------------------------------------------------------------


class InstallerTUI:
    def __init__(
        self,
        worker: Optional[Path] = None,
        *,
        base_dir: Optional[Path] = None,
        title: str = "installer",
        subtitle: str = "",
        demo: bool = False,
        auto_demo: bool = False,
        worker_args: Sequence[str] = (),
        log_slug: Optional[str] = None,
    ) -> None:
        self.worker = worker
        if base_dir is not None:
            self.base_dir = base_dir
        elif worker is not None:
            self.base_dir = worker.parent
        else:
            self.base_dir = Path(__file__).resolve().parent.parent

        self.demo = demo
        self.auto_demo = auto_demo
        self.worker_args = list(worker_args)
        self.log_slug = sanitize_slug(log_slug or title or self.base_dir.name)

        theme_id, palette = load_palette(self.base_dir)
        self.ce = ColorEngine(palette)
        self.renderer = ZenRenderer(self.ce)
        self.state = AppState(title=title, subtitle=subtitle, theme_id=theme_id, demo=demo)

        self.tty_fd: Optional[int] = None
        self._in_fd: Optional[int] = None
        self._owns_tty_fd: bool = False
        self.old_termios: Any = None
        self.in_alt_screen: bool = False

        self.event_q: "queue.Queue[Dict[str, Any]]" = queue.Queue()
        self.reply_lock = threading.Lock()
        self.pending_replies: Dict[str, Tuple[threading.Event, Dict[str, Any]]] = {}
        self.reply_write_fd: Optional[int] = None
        self.proc: Optional[subprocess.Popen[str]] = None

        self._pending_pw_validation: Optional[Tuple[ModalState, str]] = None
        self._askpass_dir: Optional[Path] = None
        self._askpass_sock: Optional[socket.socket] = None
        self._askpass_script: Optional[Path] = None
        self._cached_sudo_pw: Optional[str] = None
        self._sudo_cancel_until: float = 0.0
        self._askpass_waiter: Optional[Tuple[threading.Event, Dict[str, Any]]] = None
        self._askpass_lock = threading.Lock()

    def _reload_theme(self) -> None:
        """Reload the active theme palette from disk after an external TTY step."""
        theme_id, pal = load_palette(self.base_dir)
        with self.state.lock:
            self.state.theme_id = theme_id
        self.ce = ColorEngine(pal, truecolor=self.ce.truecolor)
        self.renderer = ZenRenderer(self.ce)

    def _enter_screen(self) -> None:
        if self.tty_fd is None:
            return
        if self.old_termios is None:
            self.old_termios = termios.tcgetattr(self.tty_fd)
        tty.setcbreak(self.tty_fd)
        os.write(self.tty_fd, b"\x1b[?1049h\x1b[?25l\x1b[2J")
        self.in_alt_screen = True

    def _leave_screen(self) -> None:
        if self.tty_fd is None:
            return
        if self.in_alt_screen:
            try:
                os.write(self.tty_fd, b"\x1b[0m\x1b[?25h\x1b[?1049l")
            except OSError:
                pass
            self.in_alt_screen = False
        if self.old_termios is not None:
            try:
                termios.tcsetattr(self.tty_fd, termios.TCSADRAIN, self.old_termios)
            except termios.error:
                pass
            self.old_termios = None

    def _send_reply(self, req_id: str, payload: Dict[str, Any]) -> None:
        if self.demo:
            pair = self.pending_replies.get(req_id)
            if pair:
                ev, box = pair
                box.update(payload)
                ev.set()
            return
        if self.reply_write_fd is not None:
            line = json.dumps(payload) + "\n"
            with self.reply_lock:
                os.write(self.reply_write_fd, line.encode("utf-8"))

    def _demo_request_reply(self, req: Dict[str, Any]) -> Dict[str, Any]:
        req_id = str(req.get("id", "demo"))
        ev = threading.Event()
        box: Dict[str, Any] = {}
        self.pending_replies[req_id] = (ev, box)
        self.event_q.put(req)
        ev.wait()
        self.pending_replies.pop(req_id, None)
        return box

    def _build_legacy_apps_items(self, ev: Dict[str, Any]) -> List[ChecklistItem]:
        """Fallback parser when a caller sends request_apps without an explicit items list."""
        items: List[ChecklistItem] = []
        apps_file = self.base_dir / "Brewfile.apps"
        cli_file = self.base_dir / "Brewfile"
        if apps_file.is_file():
            items.extend(parse_brewfile(apps_file, default_category="Apps"))
        if cli_file.is_file():
            items.extend(parse_brewfile(cli_file, default_category="Command-Line Tools"))

        exclude = {str(x) for x in ev.get("exclude", [])}
        if exclude:
            items = [it for it in items if it.id not in exclude]

        default_unselected = {str(x) for x in ev.get("default_unselected", [])}
        saved_tokens: Optional[set[str]] = None
        state_file = ev.get("state_file")
        if state_file:
            sf = Path(str(state_file)).expanduser()
            if sf.is_file():
                saved_tokens = {ln.strip() for ln in sf.read_text(encoding="utf-8").splitlines() if ln.strip()}

        installed = probe_brew_installed() if ev.get("probe_brew", True) else set()
        for it in items:
            it.installed = it.id in installed
            it.badge = "installed" if it.installed else ""
            if saved_tokens is not None:
                it.selected = it.id in saved_tokens
            else:
                it.selected = it.id not in default_unselected
        return items

    def _open_modal_from_event(self, ev: Dict[str, Any]) -> None:
        kind = str(ev.get("type", ""))
        req_id = str(ev.get("id", ""))

        if kind in ("request_checklist", "request_apps"):
            if "items" in ev and isinstance(ev["items"], list):
                items = normalize_checklist_items(ev["items"])
            else:
                items = self._build_legacy_apps_items(ev)
            rows = build_checklist_rows(items, "")
            first_item = next((i for i, (rk, _) in enumerate(rows) if rk == "item"), 0)
            with self.state.lock:
                self.state.show_logs = False
                self.state.modal = ModalState(
                    kind="checklist",
                    req_id=req_id,
                    title=str(ev.get("title", "Select Items")),
                    subtitle=str(ev.get("subtitle", "")),
                    checklist_items=items,
                    checklist_rows=rows,
                    cursor=first_item,
                    confirm_label=str(ev.get("confirm_label", "confirm")),
                )

        elif kind == "request_manual":
            raw_steps = ev.get("steps", [])
            if isinstance(raw_steps, str):
                steps = [raw_steps]
            elif isinstance(raw_steps, list):
                steps = [str(s) for s in raw_steps if str(s).strip()]
            else:
                steps = []
            title = str(ev.get("title", "Manual Action Required"))
            with self.state.lock:
                self.state.show_logs = False
                self.state.add_log("info", f"Manual action prompt: {title}")
                self.state.modal = ModalState(
                    kind="manual",
                    req_id=req_id,
                    title=title,
                    subtitle=str(ev.get("subtitle", "")),
                    manual_steps=steps,
                    continue_label=str(ev.get("continue_label", "Verify & Continue")),
                    skip_label=str(ev.get("skip_label", "Skip for now")) if ev.get("skip_label") is not None else "",
                    manual_verify=str(ev.get("verify", "")),
                )

        elif kind == "request_prompt":
            allow_empty_all = bool(ev.get("allow_empty", False))
            fields = [
                {
                    "key": str(f.get("key", f"f{i}")),
                    "label": str(f.get("label", "")),
                    "value": str(f.get("default", "")),
                    "required": bool(f.get("required", not allow_empty_all)),
                    "placeholder": str(f.get("placeholder", "")),
                }
                for i, f in enumerate(ev.get("fields", []))
            ]
            with self.state.lock:
                self.state.show_logs = False
                self.state.modal = ModalState(
                    kind="prompt",
                    req_id=req_id,
                    title=str(ev.get("title", "Input Required")),
                    subtitle=str(ev.get("subtitle", "")),
                    fields=fields,
                    field_idx=0,
                )

        elif kind == "request_select":
            options: List[SelectOption] = []
            for raw_opt in ev.get("options", []):
                if isinstance(raw_opt, dict):
                    val = str(raw_opt.get("value", raw_opt.get("label", "")))
                    lbl = str(raw_opt.get("label", val))
                    desc = str(raw_opt.get("description", raw_opt.get("desc", "")))
                    options.append(SelectOption(value=val, label=lbl, description=desc))
                else:
                    s = str(raw_opt)
                    options.append(SelectOption(value=s, label=s))
            default_idx = int(ev.get("default", 0)) if options else 0
            if not (0 <= default_idx < len(options)):
                default_idx = 0
            with self.state.lock:
                self.state.show_logs = False
                self.state.modal = ModalState(
                    kind="select",
                    req_id=req_id,
                    title=str(ev.get("title", "Choose an option")),
                    subtitle=str(ev.get("subtitle", "")),
                    options=options,
                    cursor=default_idx,
                )

        elif kind == "request_confirm":
            with self.state.lock:
                self.state.show_logs = False
                self.state.modal = ModalState(
                    kind="confirm",
                    req_id=req_id,
                    title=str(ev.get("title", "Confirm")),
                    subtitle=str(ev.get("subtitle", "")),
                    items=[str(x) for x in ev.get("items", [])],
                    confirm_label=str(ev.get("confirm_label", "Confirm")),
                    cancel_label=str(ev.get("cancel_label", "Cancel")),
                )

    def _handle_key(self, key: str) -> bool:
        """Handle a keypress. Returns True if TUI should exit."""
        pending_pw: Optional[Tuple[ModalState, str]] = None
        should_exit = False
        with self.state.lock:
            modal = self.state.modal
            if modal is not None:
                self._pending_pw_validation = None
                should_exit = self._handle_modal_key(modal, key)
                pending_pw = self._pending_pw_validation
                self._pending_pw_validation = None
            elif self.state.show_logs:
                if key in ("l", "L", "ESC", "q", "Q"):
                    self.state.show_logs = False
                elif key in ("UP", "k"):
                    self.state.log_follow = False
                    self.state.log_scroll = max(0, self.state.log_scroll - 1)
                elif key in ("DOWN", "j"):
                    self.state.log_follow = False
                    self.state.log_scroll += 1
                elif key == "PGUP":
                    self.state.log_follow = False
                    self.state.log_scroll = max(0, self.state.log_scroll - 10)
                elif key == "PGDN":
                    self.state.log_follow = False
                    self.state.log_scroll += 10
                elif key == "g":
                    self.state.log_follow = False
                    self.state.log_scroll = 0
                elif key == "G":
                    self.state.log_follow = True
                return False
            elif key in ("l", "L"):
                self.state.show_logs = True
                self.state.log_follow = True
                return False
            elif self.state.finished and key in ("ENTER", "ESC", "q", "Q", "SPACE", " "):
                return True
            elif key in ("q", "Q", "CTRL_C"):
                self.state.quit_requested = True
                return True

        if pending_pw is not None:
            self._run_password_validation(*pending_pw)
        return should_exit

    def _handle_modal_key(self, modal: ModalState, key: str) -> bool:
        if key == "CTRL_C":
            if modal.kind == "password":
                modal.password_validating = False
                modal.password_value = ""
            self.state.quit_requested = True
            return True

        if modal.kind == "checklist":
            if modal.filter_active:
                if key in ("ESC", "ENTER"):
                    modal.filter_active = False
                elif key == "BACKSPACE":
                    modal.filter_text = modal.filter_text[:-1]
                    modal.checklist_rows = build_checklist_rows(modal.checklist_items, modal.filter_text)
                    modal.cursor = next((i for i, (rk, _) in enumerate(modal.checklist_rows) if rk == "item"), 0)
                else:
                    ch = " " if key == "SPACE" else key
                    if len(ch) == 1 and ch.isprintable():
                        modal.filter_text += ch
                        modal.checklist_rows = build_checklist_rows(modal.checklist_items, modal.filter_text)
                        modal.cursor = next((i for i, (rk, _) in enumerate(modal.checklist_rows) if rk == "item"), 0)
                return False

            item_indices = [i for i, (rk, _) in enumerate(modal.checklist_rows) if rk == "item"]
            if key in ("UP", "k") and item_indices:
                pos = item_indices.index(modal.cursor) if modal.cursor in item_indices else 0
                modal.cursor = item_indices[(pos - 1) % len(item_indices)]
            elif key in ("DOWN", "j") and item_indices:
                pos = item_indices.index(modal.cursor) if modal.cursor in item_indices else -1
                modal.cursor = item_indices[(pos + 1) % len(item_indices)]
            elif key == "SPACE" and modal.cursor in item_indices:
                idx = modal.checklist_rows[modal.cursor][1]
                modal.checklist_items[idx].selected = not modal.checklist_items[idx].selected
                pos = item_indices.index(modal.cursor)
                if pos + 1 < len(item_indices):
                    modal.cursor = item_indices[pos + 1]
            elif key in ("a", "A") and item_indices:
                visible = [modal.checklist_items[modal.checklist_rows[i][1]] for i in item_indices]
                target = not all(a.selected for a in visible)
                for a in visible:
                    a.selected = target
            elif key == "/":
                modal.filter_active = True
            elif key == "ENTER":
                selected = [a.id for a in modal.checklist_items if a.selected]
                self.state.modal = None
                self._send_reply(
                    modal.req_id,
                    {"id": modal.req_id, "cancelled": False, "selected": selected, "chosen": selected},
                )
            elif key == "ESC":
                self.state.modal = None
                self._send_reply(
                    modal.req_id,
                    {"id": modal.req_id, "cancelled": True, "selected": [], "chosen": []},
                )
            return False

        if modal.kind == "manual":
            if key in ("UP", "k"):
                modal.scroll = max(0, modal.scroll - 1)
            elif key in ("DOWN", "j"):
                modal.scroll += 1
            elif key == "ENTER":
                self.state.modal = None
                self._send_reply(
                    modal.req_id,
                    {"id": modal.req_id, "skipped": False, "cancelled": False},
                )
            elif key in ("s", "S") and modal.skip_label:
                self.state.modal = None
                self._send_reply(
                    modal.req_id,
                    {"id": modal.req_id, "skipped": True, "cancelled": False},
                )
            elif key == "ESC":
                self.state.modal = None
                self._send_reply(
                    modal.req_id,
                    {"id": modal.req_id, "skipped": False, "cancelled": True},
                )
            return False

        if modal.kind == "prompt":
            if not modal.fields:
                if key in ("ENTER", "ESC"):
                    self.state.modal = None
                    self._send_reply(modal.req_id, {"id": modal.req_id, "cancelled": key == "ESC", "values": {}})
                return False
            fld = modal.fields[modal.field_idx]
            if key in ("TAB", "DOWN") and len(modal.fields) > 1:
                modal.field_idx = (modal.field_idx + 1) % len(modal.fields)
                modal.error = ""
            elif key == "UP" and len(modal.fields) > 1:
                modal.field_idx = (modal.field_idx - 1) % len(modal.fields)
                modal.error = ""
            elif key == "BACKSPACE":
                fld["value"] = str(fld["value"])[:-1]
                modal.error = ""
            elif key == "ENTER":
                if modal.field_idx < len(modal.fields) - 1:
                    modal.field_idx += 1
                else:
                    empty = [
                        f["label"]
                        for f in modal.fields
                        if f.get("required", True) and not str(f["value"]).strip()
                    ]
                    if empty:
                        modal.error = f"Required: {empty[0]}"
                    else:
                        values = {f["key"]: str(f["value"]).strip() for f in modal.fields}
                        self.state.modal = None
                        self._send_reply(modal.req_id, {"id": modal.req_id, "cancelled": False, "values": values})
            elif key == "ESC":
                self.state.modal = None
                self._send_reply(modal.req_id, {"id": modal.req_id, "cancelled": True, "values": {}})
            else:
                ch = " " if key == "SPACE" else key
                if len(ch) == 1 and ch.isprintable():
                    fld["value"] = str(fld["value"]) + ch
                    modal.error = ""
            return False

        if modal.kind == "select":
            if key in ("UP", "k") and modal.options:
                modal.cursor = (modal.cursor - 1) % len(modal.options)
            elif key in ("DOWN", "j") and modal.options:
                modal.cursor = (modal.cursor + 1) % len(modal.options)
            elif key == "ENTER":
                opt = modal.options[modal.cursor] if modal.options else SelectOption("", "")
                self.state.modal = None
                self._send_reply(
                    modal.req_id,
                    {
                        "id": modal.req_id,
                        "index": modal.cursor,
                        "value": opt.value,
                        "label": opt.label,
                        "cancelled": False,
                    },
                )
            elif key == "ESC":
                opt = modal.options[0] if modal.options else SelectOption("", "")
                self.state.modal = None
                self._send_reply(
                    modal.req_id,
                    {
                        "id": modal.req_id,
                        "index": 0,
                        "value": opt.value,
                        "label": opt.label,
                        "cancelled": True,
                    },
                )
            return False

        if modal.kind == "confirm":
            if key in ("y", "Y", "ENTER"):
                self.state.modal = None
                self._send_reply(modal.req_id, {"id": modal.req_id, "confirmed": True})
            elif key in ("n", "N", "ESC"):
                self.state.modal = None
                self._send_reply(modal.req_id, {"id": modal.req_id, "confirmed": False})
            return False

        if modal.kind == "password":
            if key == "ESC":
                self._sudo_cancel_until = time.monotonic() + 5.0
                modal.password_validating = False
                modal.password_value = ""
                self.state.modal = None
                waiter = self._askpass_waiter
                if waiter is not None:
                    ev, box = waiter
                    box.clear()
                    box["ok"] = False
                    ev.set()
            elif modal.password_validating:
                return False
            elif key == "BACKSPACE":
                modal.password_value = modal.password_value[:-1]
                modal.error = ""
            elif key == "ENTER":
                pw = modal.password_value
                if not pw:
                    modal.error = "Password cannot be empty"
                else:
                    modal.error = ""
                    modal.password_validating = True
                    self._pending_pw_validation = (modal, pw)
            else:
                ch = " " if key == "SPACE" else key
                if len(ch) == 1 and ch.isprintable():
                    modal.password_value += ch
                    modal.error = ""
            return False

        return False

    def _apply_password_validation_result(self, modal: ModalState, pw: str, ok: bool) -> None:
        with self.state.lock:
            if self.state.quit_requested or self.state.modal is not modal or not modal.password_validating:
                return
            modal.password_validating = False
            if ok:
                self._cached_sudo_pw = pw
                modal.password_value = ""
                self.state.modal = None
                waiter = self._askpass_waiter
                if waiter is not None:
                    ev, box = waiter
                    box.clear()
                    box["ok"] = True
                    box["password"] = pw
                    ev.set()
            else:
                modal.password_value = ""
                modal.error = "Incorrect password — try again"

    def _run_password_validation(self, modal: ModalState, pw: str) -> None:
        def job() -> None:
            try:
                ok = self._validate_sudo_password(pw)
            except Exception:
                ok = False
            self._apply_password_validation_result(modal, pw, ok)

        if self.tty_fd is None:
            job()
        else:
            threading.Thread(target=job, daemon=True).start()

    def _validate_sudo_password(self, pw: str) -> bool:
        try:
            res = subprocess.run(
                ["/usr/bin/sudo", "-k", "-S", "-v"],
                input=pw + "\n",
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=5,
                check=False,
            )
            return res.returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False

    def _start_askpass_server(self) -> None:
        if self._askpass_sock is not None:
            return
        tmp_dir = Path(tempfile.mkdtemp(prefix="installer-askpass-"))
        os.chmod(tmp_dir, 0o700)
        sock_path = tmp_dir / "askpass.sock"
        script_path = tmp_dir / "askpass.py"

        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(str(sock_path))
        os.chmod(sock_path, 0o600)
        srv.listen(4)

        client_src = (
            f"#!{sys.executable} -B\n"
            "import json, socket, sys\n"
            f"sock_path = {str(sock_path)!r}\n"
            "prompt = ' '.join(sys.argv[1:]).strip()\n"
            "s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)\n"
            "try:\n"
            "    s.connect(sock_path)\n"
            "    s.sendall((json.dumps({'prompt': prompt}) + '\\n').encode('utf-8'))\n"
            "    chunks = []\n"
            "    while True:\n"
            "        data = s.recv(4096)\n"
            "        if not data:\n"
            "            break\n"
            "        chunks.append(data)\n"
            "        if b'\\n' in data:\n"
            "            break\n"
            "    resp = json.loads(b''.join(chunks).decode('utf-8'))\n"
            "finally:\n"
            "    s.close()\n"
            "if resp.get('ok'):\n"
            "    sys.stdout.write(resp.get('password', '') + '\\n')\n"
            "    sys.exit(0)\n"
            "sys.exit(1)\n"
        )
        script_path.write_text(client_src, encoding="utf-8")
        os.chmod(script_path, 0o700)

        self._askpass_dir = tmp_dir
        self._askpass_sock = srv
        self._askpass_script = script_path

        def serve() -> None:
            while True:
                try:
                    conn, _ = srv.accept()
                except OSError:
                    break
                with conn:
                    with self._askpass_lock:
                        try:
                            raw = conn.recv(4096).decode("utf-8", errors="ignore").strip()
                            req = json.loads(raw) if raw else {}
                        except (OSError, json.JSONDecodeError):
                            req = {}
                        prompt = str(req.get("prompt", "")).strip()

                        if self._cached_sudo_pw is not None:
                            resp: Dict[str, Any] = {"ok": True, "password": self._cached_sudo_pw}
                        elif time.monotonic() < self._sudo_cancel_until:
                            resp = {"ok": False}
                        else:
                            with self.state.lock:
                                suspended = self.state.tty_suspended
                            if suspended:
                                resp = {"ok": False}
                            else:
                                ev = threading.Event()
                                box: Dict[str, Any] = {}
                                self._askpass_waiter = (ev, box)
                                self.event_q.put({"type": "_request_sudo_password", "prompt": prompt})
                                ev.wait(timeout=300)
                                self._askpass_waiter = None
                                if box.get("ok"):
                                    resp = {"ok": True, "password": str(box.get("password", ""))}
                                else:
                                    resp = {"ok": False}

                        try:
                            conn.sendall((json.dumps(resp) + "\n").encode("utf-8"))
                        except OSError:
                            pass

        threading.Thread(target=serve, daemon=True).start()

    def _stop_askpass_server(self) -> None:
        self._cached_sudo_pw = None
        waiter = self._askpass_waiter
        if waiter is not None:
            ev, box = waiter
            box.clear()
            box["ok"] = False
            ev.set()
            self._askpass_waiter = None
        if self._askpass_sock is not None:
            try:
                self._askpass_sock.close()
            except OSError:
                pass
            self._askpass_sock = None
        if self._askpass_dir is not None:
            shutil.rmtree(self._askpass_dir, ignore_errors=True)
            self._askpass_dir = None
        self._askpass_script = None

    def _build_worker_cmd(self) -> List[str]:
        worker_path = self.worker if self.worker is not None else (self.base_dir / "install.sh")
        if worker_path.suffix == ".sh" or not os.access(worker_path, os.X_OK):
            return ["bash", str(worker_path), "--worker", *self.worker_args]
        return [str(worker_path), "--worker", *self.worker_args]

    def _start_worker(self) -> None:
        if self.demo:
            threading.Thread(
                target=run_demo_worker,
                args=(self.event_q, self._demo_request_reply, self.auto_demo),
                daemon=True,
            ).start()
            return

        ev_r, ev_w = os.pipe()
        rp_r, rp_w = os.pipe()
        os.set_inheritable(ev_w, True)
        os.set_inheritable(rp_r, True)
        self.reply_write_fd = rp_w

        env = dict(os.environ)
        env["TUI_EVENT_FD"] = str(ev_w)
        env["TUI_REPLY_FD"] = str(rp_r)
        env["DOTFILES_EVENT_FD"] = str(ev_w)
        env["DOTFILES_REPLY_FD"] = str(rp_r)
        if self._askpass_script is not None:
            env["SUDO_ASKPASS"] = str(self._askpass_script)
            env["TUI_ASKPASS"] = "1"
            env["DOTFILES_TUI_ASKPASS"] = "1"

        cmd = self._build_worker_cmd()
        self.proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            pass_fds=(ev_w, rp_r),
            env=env,
            text=True,
            bufsize=1,
        )
        os.close(ev_w)
        os.close(rp_r)

        def read_events() -> None:
            with os.fdopen(ev_r, "r", encoding="utf-8", errors="replace") as f:
                for raw in f:
                    raw = raw.strip()
                    if not raw:
                        continue
                    try:
                        ev = json.loads(raw)
                        if isinstance(ev, dict):
                            self.event_q.put(ev)
                    except json.JSONDecodeError:
                        self.event_q.put({"type": "log", "level": "raw", "msg": raw})

        def read_stdout() -> None:
            assert self.proc is not None and self.proc.stdout is not None
            for raw in self.proc.stdout:
                line = raw.rstrip("\r\n")
                self.event_q.put({"type": "log", "level": "raw", "msg": line})
                detail = extract_live_detail(line)
                if detail:
                    self.event_q.put({"type": "detail", "text": detail})
            rc = self.proc.wait()
            self.event_q.put({"type": "_worker_exit", "rc": rc})

        threading.Thread(target=read_events, daemon=True).start()
        threading.Thread(target=read_stdout, daemon=True).start()

    def _dispatch_event(self, ev: Dict[str, Any]) -> None:
        etype = str(ev.get("type", ""))
        if etype == "_worker_exit":
            rc = int(ev.get("rc", 0))
            with self.state.lock:
                if not self.state.finished:
                    if rc == 0:
                        self.state.handle_event({"type": "done"})
                    else:
                        self.state.handle_event({"type": "fail", "msg": f"Installer exited with code {rc}"})
        elif etype in ("tty_start", "tty_suspend"):
            reason = str(ev.get("reason", "Interactive step"))
            with self.state.lock:
                self.state.tty_suspended = True
            self._leave_screen()
            if self.tty_fd is not None:
                msg = f"\n── {reason} ──\n"
                os.write(self.tty_fd, msg.encode("utf-8"))
            self._send_reply("", {"ok": True})
        elif etype in ("tty_end", "tty_resume"):
            self._reload_theme()
            self._enter_screen()
            with self.state.lock:
                self.state.tty_suspended = False
            self._send_reply("", {"ok": True})
        elif etype == "_request_sudo_password":
            prompt_text = str(ev.get("prompt", "")).strip()
            with self.state.lock:
                if self.state.tty_suspended:
                    waiter = self._askpass_waiter
                    if waiter is not None:
                        w_ev, w_box = waiter
                        w_box.clear()
                        w_box["ok"] = False
                        w_ev.set()
                else:
                    self.state.show_logs = False
                    self.state.modal = ModalState(
                        kind="password",
                        req_id="sudo",
                        title="Administrator Password",
                        subtitle=prompt_text or "Required for administrator actions",
                    )
        elif etype in (
            "request_checklist",
            "request_apps",
            "request_manual",
            "request_prompt",
            "request_select",
            "request_confirm",
        ):
            self._open_modal_from_event(ev)
        else:
            with self.state.lock:
                self.state.handle_event(ev)

    def run(self) -> int:
        self._owns_tty_fd = False
        if sys.stdin.isatty() and sys.stdout.isatty():
            self.tty_fd = sys.stdout.fileno()
            self._in_fd = sys.stdin.fileno()
        else:
            try:
                self.tty_fd = os.open("/dev/tty", os.O_RDWR)
                self._in_fd = self.tty_fd
                self._owns_tty_fd = True
            except OSError:
                self.tty_fd = sys.stdout.fileno()
                self._in_fd = sys.stdin.fileno()

        if not self.demo:
            log_path = (
                Path(os.environ.get("XDG_STATE_HOME", str(Path.home() / ".local" / "state")))
                / self.log_slug
                / "last-install.log"
            )
            try:
                log_path.parent.mkdir(parents=True, exist_ok=True)
                fh = log_path.open("w", encoding="utf-8")
                fh.write(f"{self.state.title} install log — {time.strftime('%Y-%m-%d %H:%M:%S')}\n")
                fh.flush()
                with self.state.lock:
                    self.state.log_file = fh
                    self.state.log_path = log_path
            except OSError:
                pass

        if not self.demo:
            self._start_askpass_server()
        self._start_worker()

        resized = {"flag": False}
        resumed = {"flag": False}

        def on_winch(_sig: int, _frame: Any) -> None:
            resized["flag"] = True

        def on_tstp(_sig: int, _frame: Any) -> None:
            if not self.state.tty_suspended:
                self._leave_screen()
            signal.signal(signal.SIGTSTP, signal.SIG_DFL)
            os.kill(os.getpid(), signal.SIGTSTP)

        def on_cont(_sig: int, _frame: Any) -> None:
            signal.signal(signal.SIGTSTP, on_tstp)
            resumed["flag"] = True

        prev_winch = signal.signal(signal.SIGWINCH, on_winch)
        prev_tstp = signal.signal(signal.SIGTSTP, on_tstp)
        prev_cont = signal.signal(signal.SIGCONT, on_cont)
        try:
            self._enter_screen()
            auto_exit_at: Optional[float] = None

            while True:
                now = time.monotonic()

                while True:
                    try:
                        ev = self.event_q.get_nowait()
                    except queue.Empty:
                        break
                    self._dispatch_event(ev)

                with self.state.lock:
                    finished = self.state.finished
                    suspended = self.state.tty_suspended

                if resumed["flag"]:
                    resumed["flag"] = False
                    if not suspended:
                        self._enter_screen()

                if self.auto_demo and finished:
                    if auto_exit_at is None:
                        auto_exit_at = now + 0.55
                    elif now >= auto_exit_at and self.state.display_progress >= 0.999:
                        break

                if not suspended:
                    sz = shutil.get_terminal_size((100, 32))
                    frame = self.renderer.render(self.state, sz.columns, sz.lines, now)
                    if self.tty_fd is not None:
                        os.write(self.tty_fd, frame.encode("utf-8"))

                if not suspended and self._in_fd is not None:
                    r, _, _ = select.select([self._in_fd], [], [], 0.05)
                    if r:
                        key = read_key(self._in_fd)
                        if key and self._handle_key(key):
                            break
                else:
                    time.sleep(0.05)

                if resized["flag"]:
                    resized["flag"] = False

        finally:
            signal.signal(signal.SIGWINCH, prev_winch)
            signal.signal(signal.SIGTSTP, prev_tstp)
            signal.signal(signal.SIGCONT, prev_cont)
            self._leave_screen()
            if self._owns_tty_fd and self.tty_fd is not None:
                try:
                    os.close(self.tty_fd)
                except OSError:
                    pass
            if self.reply_write_fd is not None:
                try:
                    os.close(self.reply_write_fd)
                except OSError:
                    pass
            if self.proc is not None and self.proc.poll() is None:
                _terminate_process_tree(self.proc)
            self._stop_askpass_server()
            with self.state.lock:
                if self.state.log_file is not None:
                    try:
                        self.state.log_file.close()
                    except OSError:
                        pass
                    self.state.log_file = None

        self._print_post_summary()
        return 1 if (self.state.failed or (self.state.quit_requested and not self.state.finished)) else 0

    def _print_post_summary(self) -> None:
        ce = self.ce
        p = ce.p
        with self.state.lock:
            done_n = sum(1 for s in self.state.steps if s.status == "done")
            warn_n = sum(1 for s in self.state.steps if s.status == "warn")
            skip_n = sum(1 for s in self.state.steps if s.status == "skip")
            warnings_list = list(self.state.warnings_list)
            manual_actions = list(self.state.manual_actions)
            log_path = self.state.log_path
            pretty_log = ""
            if log_path is not None:
                home_str = str(Path.home())
                s_log = str(log_path)
                pretty_log = "~" + s_log[len(home_str):] if s_log.startswith(home_str) else s_log
            if self.state.quit_requested and not self.state.finished:
                print(ce.paint(p["yellow"], "Installer cancelled."))
                if pretty_log:
                    print(ce.paint(p["grey2"], f"  Log: {pretty_log}"))
                return
            if self.state.failed:
                print(ce.paint(p["red"], f"✗ {self.state.fail_message}", bold=True))
                if pretty_log:
                    print(ce.paint(p["grey2"], f"  Log: {pretty_log}"))
                return

            print(
                ce.paint(p["green"], f"✓ {self.state.title}", bold=True)
                + ce.paint(p["grey2"], f"  {done_n} done · {warn_n} warned · {skip_n} skipped")
            )
            if warnings_list:
                print(ce.paint(p["yellow"], "  Warnings:", bold=True))
                for step_title, msg in warnings_list:
                    print(ce.paint(p["yellow"], f"    ! [{step_title}] ") + ce.paint(p["grey2"], msg))
            if pretty_log:
                print(ce.paint(p["grey2"], f"  Log: {pretty_log}"))
            if self.state.backup_path:
                print(ce.paint(p["grey2"], f"  Backup: {self.state.backup_path}"))
            if manual_actions:
                box_w = min(76, max(44, shutil.get_terminal_size((76, 24)).columns - 2))
                print()
                for line in render_manual_actions_box(manual_actions, ce, box_w):
                    print(line)
                print()
            if self.state.reboot_note:
                print(ce.paint(p["yellow"], f"  ↻ {self.state.reboot_note}", bold=True))
            if self.state.next_hint:
                print(ce.paint(p["grey2"], f"  {self.state.next_hint}"))


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def _run_print_manual_box(base_dir: Optional[Path] = None) -> int:
    raw = sys.stdin.read()
    actions: List[ManualActionItem] = []
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, list):
            entries = obj
        elif isinstance(obj, dict):
            entries = [obj]
        else:
            continue
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            raw_steps = entry.get("steps", [])
            if isinstance(raw_steps, str):
                steps = [raw_steps]
            elif isinstance(raw_steps, list):
                steps = [str(s) for s in raw_steps if str(s).strip()]
            else:
                steps = []
            title = str(entry.get("title", "")).strip()
            verify = str(entry.get("verify", "")).strip()
            if title or steps:
                actions.append(ManualActionItem(title=title or "Manual follow-up", steps=steps, verify=verify))

    if not actions:
        return 0
    _, palette = load_palette(base_dir)
    ce = ColorEngine(palette)
    box_w = min(76, max(44, shutil.get_terminal_size((76, 24)).columns - 2))
    for line in render_manual_actions_box(actions, ce, box_w):
        print(line)
    return 0


def parse_cli_args(argv: Optional[Sequence[str]] = None) -> Tuple[argparse.Namespace, List[str]]:
    parser = argparse.ArgumentParser(
        description="Zero-dependency Zen-mode installer TUI driven by JSON FD protocol"
    )
    parser.add_argument("--title", default="", help="Header title shown in the TUI")
    parser.add_argument("--subtitle", default="", help="Optional header subtitle")
    parser.add_argument("--worker", default="", help="Path to worker executable/script run with --worker")
    parser.add_argument("--dotfiles", default="", help=argparse.SUPPRESS)
    parser.add_argument("--demo", action="store_true", help="Run a generic non-destructive animated demo")
    parser.add_argument("--demo-auto", action="store_true", help="Run demo automatically and exit (for testing)")
    parser.add_argument("--log-name", default="", help="State subdirectory name for last-install.log")
    parser.add_argument(
        "--print-manual-box",
        action="store_true",
        help="Read JSON manual_action lines from stdin and print highlighted summary box",
    )
    args, unknown = parser.parse_known_args(argv)
    if unknown and unknown[0] == "--":
        unknown = unknown[1:]
    return args, unknown


def main(argv: Optional[Sequence[str]] = None) -> int:
    args, unknown = parse_cli_args(argv)

    default_base = Path(__file__).resolve().parent.parent
    if args.worker:
        worker_path = Path(args.worker).resolve()
        base_dir = Path(args.dotfiles).resolve() if args.dotfiles else worker_path.parent
    elif args.dotfiles:
        base_dir = Path(args.dotfiles).resolve()
        worker_path = base_dir / "install.sh"
    else:
        base_dir = default_base
        worker_path = base_dir / "install.sh"

    if args.print_manual_box:
        return _run_print_manual_box(base_dir)

    is_demo = bool(args.demo or args.demo_auto)
    title = args.title.strip()
    if not title:
        if is_demo:
            title = "installer"
        else:
            title = base_dir.name or "installer"
    subtitle = args.subtitle.strip()
    if not subtitle and is_demo and not args.title:
        subtitle = "interactive setup preview"

    tui = InstallerTUI(
        worker=worker_path,
        base_dir=base_dir,
        title=title,
        subtitle=subtitle,
        demo=is_demo,
        auto_demo=bool(args.demo_auto),
        worker_args=unknown,
        log_slug=args.log_name.strip() or None,
    )
    return tui.run()


if __name__ == "__main__":
    sys.exit(main())
