"""Interactive terminal lifecycle, key dispatcher, and CLI entrypoint for home-lab."""

from __future__ import annotations

import argparse
import os
import select
import shutil
import signal
import sys
import termios
import threading
import time
import tty
from typing import Any

from .api import CanopyClient, LiveStore, node_severity
from .config import resolve_urls, save_dashboard_url, normalize_urls
from .render import build_tree_rows, render_frame
from .theme import THEME_ORDER, THEMES


class HomeLabApp:
    def __init__(
        self,
        client: CanopyClient,
        theme: str = "everforest-dark",
        initial_overlay: str | None = None,
        initial_view: str = "tree",
    ) -> None:
        self.client = client
        self.store = LiveStore(client, interval_s=5.0)
        self.mock = client.mock
        self.read_only = client.read_only
        self.theme = theme if theme in THEMES else "everforest-dark"
        self.view = initial_view
        self.overlay: str | None = initial_overlay
        self.show_inspector = True
        self.expanded_zones: set[str] = {"edge", "oam", "ddi", "clients"}
        self.tree_rows: list[dict[str, Any]] = []
        self.cursor = 0
        self.tree_scroll = 0
        self.selected_type = "node"
        self.selected_id = "warden"
        self.spinner_idx = 0
        self.fault_cursor = 0
        self.service_range = "10m"
        self.backup_filter = "all"
        self.backup_cursor = 0
        self.backup_scroll = 0
        self.search_query = ""
        self.search_cursor = 0
        self.search_matches: list[dict[str, Any]] = []
        self.confirm_action: dict[str, Any] | None = None
        self.toast_msg = ""
        self.toast_color = ""
        self._toast_until = 0.0
        self._dirty = True
        self._running = True

        # Snapshot mirrors updated each frame under store.lock
        self.state: dict[str, Any] | None = None
        self.traffic: dict[str, Any] | None = None
        self.backups: dict[str, Any] | None = None
        self.history_cache: dict[tuple[str, str], dict[str, Any]] = {}
        self.is_stale = False

    def toast(self, msg: str, color_key: str = "aqua", duration: float = 3.0) -> None:
        t = THEMES.get(self.theme, THEMES["everforest-dark"])
        self.toast_msg = msg
        self.toast_color = t.get(color_key, t["aqua"])
        self._toast_until = time.time() + duration
        self._dirty = True

    def _sync_from_store(self) -> None:
        with self.store.lock:
            self.state = self.store.state
            self.traffic = self.store.traffic
            self.backups = self.store.backups
            self.history_cache = dict(self.store.history_cache)
            err = self.store.last_error
        self.is_stale = self.store.is_stale()
        if err and not self.toast_msg:
            self.toast(f"! {err}", "coral", duration=4.0)
        if self._toast_until and time.time() > self._toast_until:
            self.toast_msg = ""
            self._toast_until = 0.0

        if self.state:
            self.tree_rows = build_tree_rows(self.state, self.expanded_zones, self.traffic)
            if self.tree_rows:
                self.cursor = max(0, min(self.cursor, len(self.tree_rows) - 1))
                row = self.tree_rows[self.cursor]
                if row["kind"] == "node":
                    self.selected_type = "node"
                    self.selected_id = row["id"]
                elif row["kind"] == "zone":
                    self.selected_type = "zone"
                    self.selected_id = row["id"]

        self.store.set_fast_modes(
            traffic=(self.overlay == "traffic"),
            backups=(self.overlay == "backups"),
        )

    def _jump_to_node(self, nid: str) -> None:
        if not self.state:
            return
        node = next((n for n in (self.state.get("nodes") or []) if n.get("id") == nid), None)
        if not node:
            return
        self.expanded_zones.add(str(node.get("vlan") or ""))
        self.tree_rows = build_tree_rows(self.state, self.expanded_zones, self.traffic)
        for i, r in enumerate(self.tree_rows):
            if r["kind"] == "node" and r["id"] == nid:
                self.cursor = i
                self.selected_type = "node"
                self.selected_id = nid
                break

    def _open_overlay(self, name: str | None) -> None:
        self.overlay = None if self.overlay == name else name
        self.confirm_action = None
        if self.overlay == "backups":
            self.store.fetch_backups_async()
        elif self.overlay in ("dns", "dhcp"):
            self.service_range = "10m"
        elif self.overlay == "search":
            self.search_query = ""
            self.search_cursor = 0
        self._dirty = True

    def _set_service_range(self, rng: str) -> None:
        self.service_range = rng
        if rng != "10m":
            keys = ["node-ns1", "node-ns2"] if self.overlay == "dns" else ["node-dhcp1", "node-dhcp2"]
            self.store.fetch_history_async(keys, rng)
        self._dirty = True

    def _post_traffic_async(self, mode: str) -> None:
        def _run() -> None:
            try:
                tr = self.client.post_traffic(mode)
                with self.store.lock:
                    self.store.traffic = tr
                self.toast("Traffic stopped" if mode == "off" else f"Traffic set to {mode}", "sage" if mode == "off" else "amber")
            except Exception as exc:
                self.toast(f"! {exc}", "coral", duration=4.5)

        threading.Thread(target=_run, daemon=True).start()

    def _post_backup_async(self, action: str, payload: dict[str, Any], ok_msg: str) -> None:
        def _run() -> None:
            try:
                bk = self.client.post_backups(action, payload)
                with self.store.lock:
                    self.store.backups = bk
                self.toast(ok_msg, "sage")
            except Exception as exc:
                self.toast(f"! {exc}", "coral", duration=4.5)

        threading.Thread(target=_run, daemon=True).start()

    def handle_key(self, key: str) -> None:
        self._dirty = True

        if key == "\x03":  # Ctrl+C
            self._running = False
            return

        # Confirmation prompt handling
        if self.confirm_action:
            if key in ("y", "Y"):
                act = self.confirm_action
                self.confirm_action = None
                if act["kind"] == "traffic_high":
                    self._post_traffic_async("high")
                elif act["kind"] == "restore":
                    g = act["guest"]
                    snaps = g.get("snapshots") or []
                    if snaps:
                        self._post_backup_async(
                            "restore",
                            {"vmid": g["vmid"], "volid": snaps[0]["volid"], "confirm": True},
                            f"Restore started for {g['name']}",
                        )
            elif key in ("n", "N", "\x1b"):
                self.confirm_action = None
                self.toast("Cancelled", "muted")
            return

        # Search typing mode
        if self.overlay == "search":
            if key == "\x1b":
                self.overlay = None
            elif key in ("\r", "\n"):
                if self.search_matches:
                    target = self.search_matches[self.search_cursor]
                    self.overlay = None
                    self._jump_to_node(str(target.get("id")))
            elif key in ("\x7f", "\x08"):
                self.search_query = self.search_query[:-1]
                self.search_cursor = 0
            elif key == "UP":
                self.search_cursor = max(0, self.search_cursor - 1)
            elif key == "DOWN":
                self.search_cursor = min(max(0, len(self.search_matches) - 1), self.search_cursor + 1)
            elif len(key) == 1 and key.isprintable():
                self.search_query += key
                self.search_cursor = 0
            return

        # Global quit / escape
        if key == "q":
            self._running = False
            return
        if key == "\x1b":
            if self.overlay:
                self.overlay = None
            return

        # Global hotkeys
        if key == "t":
            idx = THEME_ORDER.index(self.theme)
            self.theme = THEME_ORDER[(idx + 1) % len(THEME_ORDER)]
            self.toast(f"Theme: {THEMES[self.theme]['label']}", "aqua")
            return
        if key == "r":
            self.store.trigger_refresh()
            if self.overlay == "backups":
                self.store.fetch_backups_async()
            self.toast("Refreshing telemetry…", "aqua")
            return
        if key == "?":
            self._open_overlay("help")
            return
        if key == "/":
            self._open_overlay("search")
            return
        if key == "d":
            self._open_overlay("dns")
            return
        if key == "h":
            self._open_overlay("dhcp")
            return
        if key == "g":
            self._open_overlay("traffic")
            return
        if key == "b":
            self._open_overlay("backups")
            return
        if key == "l":
            self._open_overlay("logs")
            return

        # Overlay-specific controls
        if self.overlay in ("dns", "dhcp"):
            if key == "1":
                self._set_service_range("10m")
            elif key == "2":
                self._set_service_range("1h")
            elif key == "3":
                self._set_service_range("24h")
            return

        if self.overlay == "traffic":
            if key in ("0", "x"):
                self._post_traffic_async("off")
            elif key == "1":
                self._post_traffic_async("low")
            elif key == "2":
                self._post_traffic_async("medium")
            elif key == "3":
                self.confirm_action = {"kind": "traffic_high"}
            elif key == "4":
                self._post_traffic_async("progressive")
            return

        if self.overlay == "backups":
            bk = self.backups or {}
            guests_all = bk.get("guests") or []
            flt = self.backup_filter
            guests = [g for g in guests_all if flt == "all" or (flt == "lab" and g.get("is_lab")) or (flt == "other" and not g.get("is_lab"))]
            if key in ("DOWN", "j"):
                self.backup_cursor = min(max(0, len(guests) - 1), self.backup_cursor + 1)
            elif key in ("UP", "k"):
                self.backup_cursor = max(0, self.backup_cursor - 1)
            elif key == "f":
                order = ("all", "lab", "other")
                self.backup_filter = order[(order.index(self.backup_filter) + 1) % len(order)]
                self.backup_cursor = 0
                self.backup_scroll = 0
            elif key == "R":
                self._post_backup_async("refresh", {}, "Refreshed Seedvault snapshots")
            elif key == "A":
                self._post_backup_async("backup", {"all_healthy": True}, "Started backup for all healthy guests")
            elif key == "B" and guests:
                g = guests[self.backup_cursor]
                if not g.get("backup_allowed"):
                    self.toast(f"Blocked: {g.get('backup_block_reason') or 'unhealthy'}", "amber")
                else:
                    self._post_backup_async("backup", {"vmid": g["vmid"]}, f"Started backup for {g['name']}")
            elif key == "X" and guests:
                g = guests[self.backup_cursor]
                if not g.get("restore_allowed") or not g.get("snapshots"):
                    self.toast(f"Restore blocked: {g.get('restore_block_reason') or 'no snapshot'}", "amber")
                else:
                    self.confirm_action = {"kind": "restore", "guest": g}
            return

        # Main view controls
        if key == "v":
            self.view = "schematic" if self.view == "tree" else "tree"
        elif key == "i":
            self.show_inspector = not self.show_inspector
        elif key in ("DOWN", "j"):
            if self.tree_rows:
                self.cursor = (self.cursor + 1) % len(self.tree_rows)
        elif key in ("UP", "k"):
            if self.tree_rows:
                self.cursor = (self.cursor - 1) % len(self.tree_rows)
        elif key in ("\r", "\n", " "):
            if self.tree_rows:
                row = self.tree_rows[self.cursor]
                if row["kind"] == "zone":
                    zid = row["id"]
                    if zid in self.expanded_zones:
                        self.expanded_zones.remove(zid)
                    else:
                        self.expanded_zones.add(zid)
        elif key == "n":
            nodes = (self.state or {}).get("nodes") or []
            faulted = [n for n in nodes if node_severity(n) in ("fault", "warn")]
            if not faulted:
                self.toast("All stations nominal", "sage")
            else:
                target = faulted[self.fault_cursor % len(faulted)]
                self.fault_cursor += 1
                self._jump_to_node(str(target.get("id")))
                self.toast(f"Focused alert: {target.get('name')}", "amber")

    def _read_key(self, fd: int) -> str | None:
        raw = os.read(fd, 32)
        if not raw:
            return None
        s = raw.decode("utf-8", errors="ignore")
        if s.startswith("\x1b[A"):
            return "UP"
        if s.startswith("\x1b[B"):
            return "DOWN"
        if s.startswith("\x1b[C"):
            return "RIGHT"
        if s.startswith("\x1b[D"):
            return "LEFT"
        if s.startswith("\x1b[<"):
            # SGR mouse wheel up/down
            if s.startswith("\x1b[<64;"):
                return "UP"
            if s.startswith("\x1b[<65;"):
                return "DOWN"
            return None
        return s[0]

    def run_once(self) -> int:
        self.store.fetch_once()
        if self.overlay == "backups":
            try:
                self.store.backups = self.client.get_backups()
            except Exception as exc:
                self.store.last_error = str(exc)
        self._sync_from_store()
        if self.state and self.selected_id == "warden":
            self._jump_to_node("warden")
        sz = shutil.get_terminal_size((120, 34))
        frame = render_frame(self, sz.columns, max(24, min(38, sz.lines)), once_mode=True)
        sys.stdout.write(frame)
        sys.stdout.flush()
        return 0

    def run_interactive(self) -> int:
        if not sys.stdin.isatty() or not sys.stdout.isatty():
            return self.run_once()

        self.store.start()
        if self.overlay == "backups":
            self.store.fetch_backups_async()

        fd = sys.stdin.fileno()
        old_term = termios.tcgetattr(fd)

        def on_resize(_sig: int, _frame: Any) -> None:
            self._dirty = True

        prev_winch = signal.signal(signal.SIGWINCH, on_resize)
        try:
            tty.setraw(fd)
            # Enter alt screen, hide cursor, enable SGR mouse wheel
            sys.stdout.write("\x1b[?1049h\x1b[?25l\x1b[?1000h\x1b[?1006h")
            sys.stdout.flush()

            last_tick = 0.0
            first_jumped = False
            while self._running:
                rlist, _, _ = select.select([fd], [], [], 0.12)
                if rlist:
                    key = self._read_key(fd)
                    if key:
                        self.handle_key(key)

                now = time.time()
                if now - last_tick >= 0.14:
                    self.spinner_idx = (self.spinner_idx + 1) % 10
                    last_tick = now
                    self._dirty = True

                if self._dirty:
                    self._sync_from_store()
                    if self.state and not first_jumped:
                        first_jumped = True
                        self._jump_to_node("warden")
                        self._sync_from_store()
                    sz = shutil.get_terminal_size((120, 36))
                    frame = render_frame(self, sz.columns, sz.lines, once_mode=False)
                    # Synchronized update + home cursor for zero flicker
                    sys.stdout.write("\x1b[?2026h\x1b[H" + frame + "\x1b[?2026l")
                    sys.stdout.flush()
                    self._dirty = False
        finally:
            self.store.stop()
            signal.signal(signal.SIGWINCH, prev_winch)
            termios.tcsetattr(fd, termios.TCSADRAIN, old_term)
            sys.stdout.write("\x1b[?1006l\x1b[?1000l\x1b[?25h\x1b[?1049l")
            sys.stdout.flush()
        return 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="home-lab-cli",
        description="Dotfiles-inspired 24-bit TUI for Home Lab telemetry (/map/api/*).",
    )
    parser.add_argument(
        "view",
        nargs="?",
        choices=["status", "map", "dns", "dhcp", "traffic", "backups", "logs"],
        help="Optional starting view ('status' prints a static snapshot and exits)",
    )
    parser.add_argument(
        "--url",
        default=None,
        help="Dashboard or /map/api URL (default: $HOME_LAB_URL, ~/.config/lab-vpn/config, or <Cloud>/lab-vpn/dashboard.conf)",
    )
    parser.add_argument(
        "--configure",
        metavar="URL",
        default=None,
        help="Save dashboard URL to ~/.config/lab-vpn/config and exit",
    )
    parser.add_argument("--mock", action="store_true", help="Run offline using built-in generic lab simulator")
    parser.add_argument("--read-only", action="store_true", help="Disable mutating POST actions (traffic/backups)")
    parser.add_argument("--once", action="store_true", help="Render a single static frame to stdout and exit")
    parser.add_argument(
        "--theme",
        choices=list(THEME_ORDER),
        default=os.environ.get("HOME_LAB_THEME", "everforest-dark"),
        help="Color theme (default: everforest-dark)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.configure is not None:
        try:
            web_url, _ = normalize_urls(args.configure)
            saved = save_dashboard_url(web_url, also_cloud=False)
            print(f"Saved DASHBOARD_URL={web_url} -> {saved}")
            return 0
        except Exception as exc:
            sys.stderr.write(f"home-lab-cli: {exc}\n")
            return 2

    once = bool(args.once or args.view == "status")
    initial_overlay = args.view if args.view in ("dns", "dhcp", "traffic", "backups", "logs") else None
    initial_view = "schematic" if args.view == "map" else "tree"

    if args.mock:
        api_url = ""
    else:
        try:
            _, api_url, _ = resolve_urls(cli_url=args.url, prefer_web_env=False, allow_prompt=not once)
        except Exception as exc:
            sys.stderr.write(f"home-lab-cli: {exc}\n")
            return 2

    client = CanopyClient(base_url=api_url, mock=args.mock, read_only=args.read_only)
    app = HomeLabApp(
        client=client,
        theme=args.theme,
        initial_overlay=initial_overlay,
        initial_view=initial_view,
    )
    return app.run_once() if once else app.run_interactive()
