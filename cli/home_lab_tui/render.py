"""Dotfiles-inspired 24-bit TUI frame renderer for home-lab."""

from __future__ import annotations

import datetime
import time
from typing import Any

from .api import SOURCE_NAMES, node_severity
from .theme import (
    BRAILLE,
    RESET,
    THEMES,
    bg,
    cell_width,
    fmt_age,
    fmt_bps,
    fmt_bytes,
    join_lr,
    pad_line,
    progress_bar,
    sparkline,
    style,
    truncate_plain,
)


def status_glyph(sev: str, active: bool, spinner_idx: int, t: dict[str, str]) -> str:
    if active:
        return style(BRAILLE[spinner_idx % len(BRAILLE)], t["aqua"])
    if sev == "ok":
        return style("✓", t["sage"])
    if sev == "warn":
        return style("▲", t["amber"])
    if sev == "fault":
        return style("!", t["coral"], bold=True)
    return style("○", t["dim"])


def build_tree_rows(
    state: dict[str, Any],
    expanded_zones: set[str],
    traffic: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    """Flatten zones + expanded child nodes into navigable list rows."""
    zones = state.get("zones") or []
    nodes = state.get("nodes") or []
    rows: list[dict[str, Any]] = []
    t_active = bool((traffic or {}).get("active"))
    t_clients = {c["id"]: c for c in ((traffic or {}).get("clients") or [])}

    for z in zones:
        zid = z.get("id", "")
        z_nodes = [n for n in nodes if n.get("vlan") == zid]
        sevs = [node_severity(n) for n in z_nodes]
        if not z_nodes:
            z_sev = "stopped"
        elif "fault" in sevs:
            z_sev = "fault"
        elif "warn" in sevs:
            z_sev = "warn"
        else:
            z_sev = "ok"
        is_t_zone = t_active and zid in ("clients", "ddi")
        expanded = zid in expanded_zones
        rows.append(
            {
                "kind": "zone",
                "id": zid,
                "zone": z,
                "nodes": z_nodes,
                "sev": z_sev,
                "active": is_t_zone,
                "expanded": expanded,
            }
        )
        if expanded:
            if not z_nodes:
                rows.append({"kind": "empty", "id": f"empty-{zid}", "zone_id": zid})
            else:
                for n in z_nodes:
                    nid = n.get("id", "")
                    tc = t_clients.get(nid)
                    c_active = t_active and tc is not None and tc.get("reachable", True)
                    rows.append(
                        {
                            "kind": "node",
                            "id": nid,
                            "node": n,
                            "zone_id": zid,
                            "sev": node_severity(n),
                            "active": c_active,
                            "qps": float(tc.get("actual_qps") or 0.0) if tc else 0.0,
                        }
                    )
    return rows


def _extract_series(raw: Any) -> list[float]:
    if not isinstance(raw, list) or not raw:
        return []
    if isinstance(raw[0], (list, tuple)):
        return [max(0.0, float(p[1] or 0.0)) for p in raw]
    return [max(0.0, float(v or 0.0)) for v in raw]


def _render_multi_chart(
    series: list[tuple[str, str, list[float]]],
    width: int,
    height: int,
    t: dict[str, str],
) -> list[str]:
    """Render a crisp multi-row terminal block/bar chart with calibrated max scale."""
    width = max(20, width)
    height = max(4, height)
    all_vals = [v for _, _, vals in series for v in vals]
    peak = max(all_vals) if all_vals else 1.0
    if peak <= 0:
        peak = 1.0
    ceil = peak * 1.12

    # Downsample each series to `width` columns
    sampled: list[tuple[str, str, list[float]]] = []
    for label, col, vals in series:
        if not vals:
            s = [0.0] * width
        elif len(vals) >= width:
            step = len(vals) / width
            s = [
                sum(vals[int(i * step):max(int(i * step) + 1, int((i + 1) * step))])
                / max(1, int((i + 1) * step) - int(i * step))
                for i in range(width)
            ]
        else:
            s = [vals[min(len(vals) - 1, int(i * len(vals) / width))] for i in range(width)]
        sampled.append((label, col, s))

    lines: list[str] = []
    blocks = (" ", "▁", "▂", "▃", "▄", "▅", "▆", "▇", "█")
    for row in range(height - 1, -1, -1):
        row_low = (row / height) * ceil
        row_hi = ((row + 1) / height) * ceil
        chars: list[str] = []
        for x in range(width):
            # Pick highest series value at column x (gives clean layered silhouette)
            best_v = -1.0
            best_col = t["border_soft"]
            for _, col, vals in sampled:
                v = vals[x]
                if v > best_v:
                    best_v = v
                    best_col = col
            if best_v <= row_low:
                ch = "·" if row == 0 else " "
                chars.append(style(ch, t["border_soft"]))
            elif best_v >= row_hi:
                chars.append(style("█", best_col))
            else:
                frac = (best_v - row_low) / max(1e-9, (row_hi - row_low))
                idx = max(1, min(8, int(round(frac * 8))))
                chars.append(style(blocks[idx], best_col))
        lines.append("".join(chars))
    return lines


def _render_header(ui: Any, inner_w: int, t: dict[str, str]) -> list[str]:
    state = ui.state
    traffic = ui.traffic
    stale = ui.is_stale
    now_str = datetime.datetime.now().strftime("%H:%M:%S")
    dot = style(" · ", t["dim"])

    left_top = style("✦ ", t["aqua"]) + style("home-lab", t["ink"], bold=True)
    if ui.mock:
        left_top += style(" (mock)", t["dim"])

    right_parts: list[str] = []
    if traffic and traffic.get("active"):
        qps = float(traffic.get("actual_qps_total") or 0.0)
        mode = str(traffic.get("mode") or "active")
        sp = BRAILLE[ui.spinner_idx % len(BRAILLE)]
        right_parts.append(style(f"{sp} {mode} {qps:.1f} qps", t["amber"], bold=True))

    if stale:
        right_parts.append(style("! stale", t["coral"], bold=True))
    elif state is None:
        sp = BRAILLE[ui.spinner_idx % len(BRAILLE)]
        right_parts.append(style(f"{sp} connecting", t["aqua"]))
    else:
        sp = BRAILLE[ui.spinner_idx % len(BRAILLE)]
        right_parts.append(style(f"{sp} live", t["aqua"]))

    right_parts.append(style(t["label"], t["muted"]))
    right_parts.append(style(now_str, t["muted"]))
    right_top = dot.join(right_parts)

    cidr = (state or {}).get("cidr")
    sub_txt = f"Home Lab Telemetry & Topology · {cidr}" if cidr else "Home Lab Telemetry & Topology"
    sub_left = "  " + style(sub_txt, t["muted"])
    sub_right = style(ui.toast_msg, ui.toast_color or t["aqua"]) if ui.toast_msg else ""

    # Signature dotfiles progress bar
    bk_active = bool((state or {}).get("backups_active_jobs")) or bool((ui.backups or {}).get("batch_running"))
    if bk_active:
        ratio = 0.65
        fc = t["aqua"]
        stats_txt = style("Seedvault", t["ink"], bold=True) + style(" backup active", t["muted"])
    elif traffic and traffic.get("active") and traffic.get("mode") == "progressive":
        pct = float(traffic.get("progress_pct") or 0.0)
        ratio = max(0.04, min(1.0, pct / 100.0))
        fc = t["amber"]
        qps = float(traffic.get("actual_qps_total") or 0.0)
        stats_txt = (
            style(f"{qps:.1f} qps", t["ink"], bold=True)
            + style(" ramp", t["muted"])
            + dot
            + style(f"{int(round(pct))}%", t["muted"])
        )
    elif state:
        nodes = state.get("nodes") or []
        polled = [n for n in nodes if node_severity(n) not in ("unpolled", "stopped")]
        healthy = sum(1 for n in polled if node_severity(n) == "ok")
        total = max(1, len(polled))
        ratio = healthy / total
        fc = t["coral"] if stale else t["sage"]
        stats_txt = (
            style(f"{healthy}/{len(polled)}", t["ink"], bold=True)
            + style(" healthy", t["muted"])
            + dot
            + style(f"{int(round(ratio * 100))}%", t["muted"])
        )
    else:
        ratio = 0.0
        fc = t["sage"]
        stats_txt = style("--/-- healthy", t["muted"])

    bar_w = max(10, inner_w - cell_width(stats_txt) - 2)
    bar_line = progress_bar(bar_w, ratio, t, fill_color=fc) + "  " + stats_txt

    return [
        join_lr(left_top, right_top, inner_w),
        join_lr(sub_left, sub_right, inner_w),
        "",
        pad_line(bar_line, inner_w),
    ]


def _render_ribbon(state: dict[str, Any] | None, inner_w: int, t: dict[str, str]) -> str:
    if not state:
        return pad_line(style("Waiting for /map/api/state…", t["muted"]), inner_w)

    kpis = {k.get("key"): k for k in (state.get("kpis") or [])}
    ddi = state.get("ddi") or {}
    sep = style("  │  ", t["border_soft"])

    def kv(label: str, val: str, col: str | None = None, extra: str = "") -> str:
        return style(label + " ", t["muted"]) + style(val, col or t["ink"], bold=True) + extra

    items: list[str] = []
    kin = kpis.get("wan-in")
    if kin:
        sp = " " + sparkline(kin.get("spark") or [], 6, t["aqua"]) if inner_w >= 112 else ""
        items.append(kv("WAN in", fmt_bps(kin.get("bps")), extra=sp))
    kout = kpis.get("wan-out")
    if kout:
        sp = " " + sparkline(kout.get("spark") or [], 6, t["sky"]) if inner_w >= 112 else ""
        items.append(kv("WAN out", fmt_bps(kout.get("bps")), extra=sp))

    kc = kpis.get("clients")
    if kc:
        items.append(kv("Clients", str(kc.get("value", "—"))))
    kg = kpis.get("guests")
    if kg:
        items.append(kv("Guests", str(kg.get("value", "—"))))

    # DNS & DHCP highlights
    servers = ddi.get("servers") or []
    probe_ms = (ddi.get("anycast") or {}).get("probe", {}).get("ms")
    if probe_ms is not None:
        items.append(kv("DNS", f"{float(probe_ms):.1f}ms", t["sky"]))
    elif servers:
        items.append(kv("DNS", f"{len(servers)} srv", t["sky"]))

    pool = (ddi.get("dhcp") or {}).get("pool") or {}
    if pool.get("total"):
        items.append(kv("DHCP", f"{pool.get('used', 0)}/{pool.get('total')}", t["sage"]))

    kb = kpis.get("backups")
    if kb:
        st = kb.get("status")
        col = t["coral"] if st == "fault" else (t["amber"] if st == "warn" else t["sage"])
        glyph = " !" if st == "fault" else (" ▲" if st == "warn" else "")
        items.append(kv("Backups", f"{kb.get('value', '—')}{kb.get('unit', '')}{glyph}", col))

    # Fit as many items cleanly as terminal width allows
    out = ""
    for i, item in enumerate(items):
        cand = item if i == 0 else out + sep + item
        if cell_width(cand) <= inner_w:
            out = cand
        else:
            break
    return pad_line(out, inner_w)


def _render_tree_pane(ui: Any, width: int, height: int, t: dict[str, str]) -> list[str]:
    state = ui.state
    if not state:
        return [pad_line(style("Connecting to telemetry collector…", t["muted"]), width)] + [""] * max(0, height - 1)

    rows = ui.tree_rows
    lines: list[str] = []

    # Pane header
    hdr_left = style("Installer tree", t["ink"], bold=True) + style("  ·  schematic (v)", t["dim"])
    hdr_right = style(f"{len(state.get('nodes') or [])} stations", t["muted"])
    lines.append(join_lr(hdr_left, hdr_right, width))
    lines.append(style("─" * width, t["border_soft"]))

    avail = max(1, height - 2)
    # Keep cursor visible
    cur = max(0, min(ui.cursor, max(0, len(rows) - 1)))
    if cur < ui.tree_scroll:
        ui.tree_scroll = cur
    elif cur >= ui.tree_scroll + avail:
        ui.tree_scroll = cur - avail + 1

    visible = rows[ui.tree_scroll:ui.tree_scroll + avail]
    for idx_rel, row in enumerate(visible):
        abs_idx = ui.tree_scroll + idx_rel
        selected = abs_idx == cur
        row_bg = None
        if selected:
            row_bg = t["bg_fault"] if row.get("sev") == "fault" else (t["bg_warn"] if row.get("sev") == "warn" else t["bg_sel"])

        if row["kind"] == "zone":
            z = row["zone"]
            g = status_glyph(row["sev"], row["active"], ui.spinner_idx, t)
            chev = "▾" if row["expanded"] else "▸"
            name_col = t["ink"] if (selected or row["expanded"]) else t["ink_2"]
            left = (
                f"{g} "
                + style(f"{z.get('tag', z.get('id'))} · {z.get('name', '')}", name_col, bold=(selected or row["expanded"]))
                + style(f" {z.get('subnet', '')}", t["dim"])
            )
            bps = float(z.get("bps") or 0.0)
            right_txt = fmt_bps(bps) if bps > 0 else f"{len(row['nodes'])} nodes"
            right = style(f"{right_txt} {chev}", t["aqua"] if row["active"] else t["muted"])
            lines.append(join_lr(left, right, width, fill_bg=row_bg))
        elif row["kind"] == "empty":
            rail = style("│ ", t["rail"])
            left = "  " + rail + style("○ no stations deployed", t["dim"])
            lines.append(pad_line(left, width, fill_bg=row_bg))
        else:
            n = row["node"]
            g = status_glyph(row["sev"], row["active"], ui.spinner_idx, t)
            rail = style("│ ", t["rail"])
            dim_node = row["sev"] in ("stopped", "unpolled")
            name_col = t["dim"] if dim_node else t["ink"]
            role_txt = f" {n.get('role', '')}" if width >= 56 else ""
            left = "  " + rail + f"{g} " + style(str(n.get("name", n.get("id"))), name_col, bold=(selected or row["active"])) + style(role_txt, t["dim"])
            if row["active"]:
                right = style(f"{row['qps']:.1f} qps", t["aqua"], bold=True)
            elif row["sev"] in ("fault", "warn"):
                fc = len(n.get("faults") or []) or 1
                right = style(f"{fc} {'fault' if row['sev'] == 'fault' else 'warn'}", t["coral"] if row["sev"] == "fault" else t["amber"])
            else:
                ip_short = str(n.get("ip") or "").split(" · ")[0]
                right = style(ip_short, t["muted"])
            lines.append(join_lr(left, right, width, fill_bg=row_bg))

    while len(lines) < height:
        lines.append(pad_line("", width))
    return lines[:height]


def _render_zone_box(
    z: dict[str, Any],
    z_nodes: list[dict[str, Any]],
    box_w: int,
    max_nodes: int,
    ui: Any,
    t: dict[str, str],
) -> list[str]:
    inner_w = max(8, box_w - 2)
    sel_id = ui.selected_id
    sel_type = ui.selected_type
    is_sel_zone = sel_type == "zone" and sel_id == z.get("id")
    bcol = t["aqua"] if is_sel_zone else t["border"]

    title = f" {z.get('tag', z.get('id'))} {z.get('name', '')} "
    title_fit = truncate_plain(title, max(4, inner_w - 2))
    dash_rem = max(0, inner_w - cell_width(title_fit))
    top = style("╭", bcol) + style(title_fit, t["aqua"] if is_sel_zone else t["ink_2"], bold=is_sel_zone) + style("─" * dash_rem + "╮", bcol)

    lines = [top]
    t_active = bool((ui.traffic or {}).get("active"))
    t_clients = {c["id"]: c for c in ((ui.traffic or {}).get("clients") or [])}

    if not z_nodes:
        body = style(" ○ empty", t["dim"])
        lines.append(style("│", bcol) + pad_line(body, inner_w) + style("│", bcol))
    else:
        for n in z_nodes[:max_nodes]:
            nid = n.get("id", "")
            sev = node_severity(n)
            tc = t_clients.get(nid)
            c_act = t_active and tc is not None and tc.get("reachable", True)
            is_sel = sel_type == "node" and sel_id == nid
            row_bg = (t["bg_fault"] if sev == "fault" else (t["bg_warn"] if sev == "warn" else t["bg_sel"])) if is_sel else None
            g = status_glyph(sev, c_act, ui.spinner_idx, t)
            ncol = t["dim"] if sev in ("stopped", "unpolled") else t["ink"]
            left = f" {g} " + style(str(n.get("name", nid)), ncol, bold=is_sel)
            if c_act:
                right = style(f"{float(tc.get('actual_qps') or 0):.0f}q ", t["aqua"])
            elif sev in ("fault", "warn"):
                right = style("!" if sev == "fault" else "▲", t["coral"] if sev == "fault" else t["amber"]) + " "
            else:
                right = ""
            lines.append(style("│", bcol) + join_lr(left, right, inner_w, min_gap=1, fill_bg=row_bg) + style("│", bcol))
        if len(z_nodes) > max_nodes:
            more = style(f" … +{len(z_nodes) - max_nodes} more", t["dim"])
            lines.append(style("│", bcol) + pad_line(more, inner_w) + style("│", bcol))

    lines.append(style("╰" + "─" * inner_w + "╯", bcol))
    return lines


def _render_schematic_pane(ui: Any, width: int, height: int, t: dict[str, str]) -> list[str]:
    state = ui.state
    if not state:
        return [pad_line(style("Connecting…", t["muted"]), width)] + [""] * max(0, height - 1)

    zones = {z.get("id"): z for z in (state.get("zones") or [])}
    nodes = state.get("nodes") or []
    by_zone: dict[str, list[dict[str, Any]]] = {}
    for n in nodes:
        by_zone.setdefault(n.get("vlan", ""), []).append(n)

    lines: list[str] = []
    hdr_left = style("tree (v)  ·  ", t["dim"]) + style("Schematic map", t["ink"], bold=True)
    hdr_right = style("↑↓ step · Enter inspect", t["muted"])
    lines.append(join_lr(hdr_left, hdr_right, width))
    lines.append(style("─" * width, t["border_soft"]))

    def merge_cols(boxes: list[list[str]], col_ws: list[int], gap: int = 1) -> list[str]:
        max_h = max(len(b) for b in boxes)
        out: list[str] = []
        for r in range(max_h):
            parts = []
            for b, cw in zip(boxes, col_ws):
                parts.append(b[r] if r < len(b) else (" " * cw))
            out.append((" " * gap).join(parts))
        return out

    # Row 1: Edge centered
    edge_w = min(width, max(28, int(width * 0.62)))
    pad_l = (width - edge_w) // 2
    if "edge" in zones:
        eb = _render_zone_box(zones["edge"], by_zone.get("edge", []), edge_w, 3, ui, t)
        for bl in eb:
            lines.append(pad_line((" " * pad_l) + bl, width))

    # Routing spine connector
    cx = width // 2
    col_w = max(14, (width - 2) // 3)
    c1 = col_w // 2
    c3 = min(width - 2, col_w * 2 + 2 + col_w // 2)
    conn = [" "] * width
    for x in range(c1, c3 + 1):
        conn[x] = "─"
    conn[c1] = "╭"
    conn[c3] = "╮"
    conn[cx] = "┴"
    lines.append(style("".join(conn), t["aqua"] if (ui.traffic or {}).get("active") else t["border"]))

    # Row 2: Legacy | O&M | WireGuard
    w1 = col_w
    w2 = width - 2 * w1 - 2
    row2_ws = [w1, w2, w1]
    row2_ids = ("legacy", "oam", "wg")
    r2_boxes = [_render_zone_box(zones.get(zid, {"id": zid, "tag": zid}), by_zone.get(zid, []), cw, 3, ui, t) for zid, cw in zip(row2_ids, row2_ws)]
    for ml in merge_cols(r2_boxes, row2_ws):
        lines.append(pad_line(ml, width))

    # Row 2 -> Row 3 spine
    conn2 = [" "] * width
    for x in range(c1, c3 + 1):
        conn2[x] = "─"
    conn2[c1] = "╭"
    conn2[c3] = "╮"
    conn2[cx] = "┼"
    lines.append(style("".join(conn2), t["amber"] if (ui.traffic or {}).get("active") else t["border"]))

    # Row 3: Clients | DDI | DMZ
    row3_ids = ("clients", "ddi", "dmz")
    max_n3 = max(3, min(5, height - len(lines) - 3))
    r3_boxes = [_render_zone_box(zones.get(zid, {"id": zid, "tag": zid}), by_zone.get(zid, []), cw, max_n3, ui, t) for zid, cw in zip(row3_ids, row2_ws)]
    for ml in merge_cols(r3_boxes, row2_ws):
        lines.append(pad_line(ml, width))

    while len(lines) < height:
        lines.append(pad_line("", width))
    return lines[:height]


def _render_inspector_pane(ui: Any, width: int, height: int, t: dict[str, str]) -> list[str]:
    state = ui.state
    if not state:
        return [pad_line("", width)] * height

    lines: list[str] = []
    zones = state.get("zones") or []
    nodes = state.get("nodes") or []
    rail = style("│ ", t["rail"])

    if ui.selected_type == "zone":
        z = next((x for x in zones if x.get("id") == ui.selected_id), zones[0] if zones else None)
        if not z:
            return [pad_line("", width)] * height
        z_nodes = [n for n in nodes if n.get("vlan") == z.get("id")]
        sevs = [node_severity(n) for n in z_nodes]
        z_sev = "stopped" if not z_nodes else ("fault" if "fault" in sevs else ("warn" if "warn" in sevs else "ok"))
        g = status_glyph(z_sev, False, ui.spinner_idx, t)
        lines.append(join_lr(f"{g} " + style(f"{z.get('tag')} · {z.get('name')}", t["ink"], bold=True), style(fmt_bps(z.get("bps")), t["aqua"]), width))
        lines.append(pad_line("  " + style(str(z.get("subnet") or ""), t["muted"]), width))
        lines.append(style("─" * width, t["border_soft"]))
        lines.append(join_lr(style("gateway", t["dim"]), style(str(z.get("gw") or "—"), t["ink_2"]), width))
        lines.append(join_lr(style("stations", t["dim"]), style(str(len(z_nodes)), t["ink_2"]), width))
        pool = z.get("pool")
        if pool:
            lines.append(join_lr(style("dhcp pool", t["dim"]), style(f"{pool.get('used')}/{pool.get('total')} ({pool.get('text', '')})", t["sage"]), width))
        lines.append("")
        rules = z.get("rules") or []
        lines.append(join_lr(style("Firewall policy", t["muted"], bold=True), style(f"{len(rules)} rules", t["dim"]), width))
        for act, txt in rules:
            sym = style("✓", t["sage"]) if act == "allow" else style("✕", t["coral"])
            lines.append(pad_line(" " + rail + f"{sym} " + style(str(txt), t["ink_2"]), width))
    else:
        n = next((x for x in nodes if x.get("id") == ui.selected_id), nodes[0] if nodes else None)
        if not n:
            return [pad_line("", width)] * height
        sev = node_severity(n)
        g = status_glyph(sev, False, ui.spinner_idx, t)
        up = n.get("up")
        up_txt = "idle" if not up or up == "—" else f"up {up}"
        up_col = t["coral"] if sev == "fault" else (t["amber"] if sev == "warn" else (t["dim"] if up_txt == "idle" else t["aqua"]))
        lines.append(join_lr(f"{g} " + style(str(n.get("name", "")), t["ink"], bold=True), style(up_txt, up_col), width))
        lines.append(pad_line("  " + style(str(n.get("role") or ""), t["muted"]), width))
        lines.append(style("─" * width, t["border_soft"]))

        z = next((x for x in zones if x.get("id") == n.get("vlan")), None)
        lines.append(join_lr(style("address", t["dim"]), style(str(n.get("ip") or "—"), t["ink_2"]), width))
        if z:
            lines.append(join_lr(style("zone", t["dim"]), style(f"{z.get('tag')} · {z.get('name')}", t["ink_2"]), width))
        if n.get("model"):
            lines.append(join_lr(style("spec", t["dim"]), style(str(n.get("model")), t["ink_2"]), width))
        if n.get("os"):
            lines.append(join_lr(style("system", t["dim"]), style(str(n.get("os")), t["ink_2"]), width))

        # Resource block meters
        cpu, ram, bps = n.get("cpu"), n.get("ram"), float(n.get("bps") or 0.0)
        if cpu is not None or ram is not None or bps > 0:
            lines.append("")
            bar_w = max(8, width - 17)
            if cpu is not None:
                c_val = float(cpu)
                cc = t["amber"] if c_val > 75 else t["sage"]
                lines.append(join_lr(style("cpu  ", t["muted"]) + progress_bar(bar_w, c_val / 100.0, t, cc), style(f"{c_val:.1f}%", t["ink_2"]), width))
            if ram is not None:
                r_val = float(ram)
                rc = t["coral"] if r_val > 80 else (t["amber"] if r_val > 65 else t["sky"])
                lines.append(join_lr(style("ram  ", t["muted"]) + progress_bar(bar_w, r_val / 100.0, t, rc), style(f"{r_val:.1f}%", t["ink_2"]), width))
            if bps > 0:
                lines.append(join_lr(style("rate ", t["muted"]) + progress_bar(bar_w, min(1.0, bps / 1_200_000.0), t, t["sky"]), style(fmt_bps(bps), t["ink_2"]), width))

        # Inline 10m sparkline (for Anycast, combine ns1+ns2!)
        if n.get("id") == "anycast":
            ns1 = next((x for x in nodes if x.get("id") == "ns1"), None)
            ns2 = next((x for x in nodes if x.get("id") == "ns2"), None)
            s1 = _extract_series((ns1 or {}).get("spark"))
            s2 = _extract_series((ns2 or {}).get("spark"))
            comb = [a + b for a, b in zip(s1, s2)] if (s1 and s2) else (s1 or s2)
            if comb:
                lines.append(join_lr(style("dns  ", t["muted"]) + sparkline(comb, max(10, width - 18), t["sky"]), style(fmt_bps(comb[-1]), t["sky"]), width))
        elif n.get("spark") and any(float(v or 0) > 0 for v in n.get("spark") or []):
            sp_w = max(10, width - 16)
            lines.append(join_lr(style("10m  ", t["muted"]) + sparkline(n["spark"], sp_w, t["aqua"]), style("trend", t["dim"]), width))

        faults = n.get("faults") or []
        if faults:
            lines.append("")
            lines.append(join_lr(style("Active alerts", t["amber"], bold=True), style(str(len(faults)), t["amber"]), width))
            for f in faults[:4]:
                hard = any(w in str(f).lower() for w in ("down", "unreachable", "85%", "failed"))
                col = t["coral"] if hard else t["amber"]
                sym = "!" if hard else "▲"
                lines.append(pad_line(" " + rail + style(f"{sym} {f}", col), width))

        svc = n.get("svc") or []
        if svc:
            lines.append("")
            lines.append(join_lr(style(str(n.get("svcTitle") or "Services"), t["muted"], bold=True), style(f"{len(svc)} items", t["dim"]), width))
            for row in svc:
                k, v = str(row[0]), str(row[1]) if len(row) > 1 else ""
                st = str(row[2]) if len(row) > 2 else "off"
                sg = status_glyph("ok" if st == "ok" else ("warn" if st == "warn" else ("fault" if st == "fault" else "stopped")), False, ui.spinner_idx, t)
                lines.append(join_lr(" " + rail + f"{sg} " + style(k, t["ink"]), style(v, t["muted"]), width))

    while len(lines) < height:
        lines.append(pad_line("", width))
    return lines[:height]


def _render_service_overlay(ui: Any, inner_w: int, body_h: int, t: dict[str, str]) -> list[str]:
    """Full-body DNS or DHCP service overview with multi-row terminal chart."""
    state = ui.state or {}
    nodes = state.get("nodes") or []
    ddi = state.get("ddi") or {}
    rng = ui.service_range
    is_dns = ui.overlay == "dns"
    rail = style("│ ", t["rail"])

    def get_hist(key: str, fallback: Any) -> list[float]:
        if rng != "10m":
            cached = ui.history_cache.get((key, rng))
            if cached and cached.get("points"):
                return _extract_series(cached["points"])
        return _extract_series(fallback)

    rng_pills = "  ".join(
        style(f"[{i + 1}] {r}", t["btn_ink"], back=t["sage"], bold=True) if rng == r else style(f"[{i + 1}] {r}", t["muted"])
        for i, r in enumerate(("10m", "1h", "24h"))
    )

    lines: list[str] = []
    if is_dns:
        any_info = ddi.get("anycast") or {}
        ddns = ddi.get("ddns") or {}
        servers = ddi.get("servers") or []
        ns1 = next((n for n in nodes if n.get("id") == "ns1"), {})
        ns2 = next((n for n in nodes if n.get("id") == "ns2"), {})
        lines.append(join_lr(style("✦ Lab DNS Service", t["sky"], bold=True) + style(f"  ·  {any_info.get('ip', '—')}", t["muted"]), rng_pills, inner_w))
        lines.append(style("─" * inner_w, t["border_soft"]))

        # 4-stat summary
        probe_ms = (any_info.get("probe") or {}).get("ms")
        qps = float((ui.traffic or {}).get("actual_qps_total") or 0.0)
        stats = (
            style("Anycast ", t["muted"]) + style(f"{any_info.get('paths', 0)}/{any_info.get('of', 2)}", t["ink"], bold=True)
            + style("   VIP ", t["muted"]) + style(f"{float(probe_ms):.1f}ms" if probe_ms is not None else "—", t["sky"], bold=True)
            + style("   DDNS ", t["muted"]) + style(f"{ddns.get('found', 0)}/{ddns.get('of', 0)}", t["sage"], bold=True)
            + style("   QPS ", t["muted"]) + style(f"{qps:.1f}", t["amber"] if qps > 0 else t["ink_2"], bold=True)
        )
        lines.append(pad_line(stats, inner_w))
        lines.append("")

        s1 = get_hist("node-ns1", ns1.get("spark"))
        s2 = get_hist("node-ns2", ns2.get("spark"))
        legend = (
            style("DNS throughput  ", t["muted"])
            + style("■", t["sky"]) + style(f" ns1 ({fmt_bps(s1[-1] if s1 else 0)})  ", t["ink_2"])
            + style("■", t["aqua"]) + style(f" ns2 ({fmt_bps(s2[-1] if s2 else 0)})", t["ink_2"])
        )
        peak = max((s1 or [0]) + (s2 or [0]))
        lines.append(join_lr(legend, style(f"peak {fmt_bps(peak)} · {rng}", t["muted"]), inner_w))
        chart_h = max(4, min(7, body_h - 14))
        for cl in _render_multi_chart([("ns1", t["sky"], s1), ("ns2", t["aqua"], s2)], inner_w, chart_h, t):
            lines.append(pad_line(cl, inner_w))
        lines.append("")

        # Probe latency bars
        bars = [("anycast", float(probe_ms or 0.0), (any_info.get("probe") or {}).get("ok", True))]
        for s in servers:
            bars.append((str(s.get("id") or s.get("ip")), float(s.get("ms") or 0.0), bool(s.get("ok", True))))
        max_ms = max([b[1] for b in bars] + [2.0])
        lines.append(join_lr(style(f"Probe latency ({ddi.get('probe', 'lab')})", t["muted"], bold=True), style("NOERROR", t["sage"]), inner_w))
        bw = max(12, min(42, inner_w - 22))
        for lbl, ms, ok in bars:
            lines.append(join_lr(" " + rail + style(f"{lbl:<9}", t["ink"]) + progress_bar(bw, ms / max_ms, t, t["sky"] if ok else t["coral"]), style(f"{ms:.1f} ms", t["ink_2"]), inner_w))

        lines.append("")
        recs = list((ddns.get("records") or {}).items())
        lines.append(join_lr(style("DDNS records", t["muted"], bold=True), style(f"{ddns.get('found', 0)}/{ddns.get('of', 0)} synced", t["sage"]), inner_w))
        for fqdn, rec in recs:
            ok = bool(rec.get("ok"))
            sym = style("✓", t["sage"]) if ok else style("!", t["coral"])
            lines.append(join_lr(" " + rail + f"{sym} " + style(fqdn, t["ink"]), style(str(rec.get("answer") or "missing"), t["muted"]), inner_w))
    else:
        dhcp = ddi.get("dhcp") or {}
        pool = dhcp.get("pool") or {}
        ha = dhcp.get("ha") if isinstance(dhcp.get("ha"), dict) else {}
        d1 = next((n for n in nodes if n.get("id") == "dhcp1"), {})
        d2 = next((n for n in nodes if n.get("id") == "dhcp2"), {})
        lines.append(join_lr(style("✦ Lab DHCP Service", t["sage"], bold=True) + style(f"  ·  {ha.get('name', 'lab-dhcp')}", t["muted"]), rng_pills, inner_w))
        lines.append(style("─" * inner_w, t["border_soft"]))

        used, total = int(pool.get("used") or 0), max(1, int(pool.get("total") or 100))
        pct = int(round((used / total) * 100))
        renews = int(((ui.traffic or {}).get("stats") or {}).get("renew") or 0)
        stats = (
            style("HA ", t["muted"]) + style(f"{ha.get('status', 'ok')} ({ha.get('mode', 'active-active')})", t["sage"], bold=True)
            + style("   Pool ", t["muted"]) + style(f"{used}/{total} ({pct}%)", t["ink"], bold=True)
            + style("   Leases ", t["muted"]) + style(str(dhcp.get("leases", used)), t["ink"], bold=True)
            + style("   Renews ", t["muted"]) + style(str(renews), t["amber"] if renews > 0 else t["ink_2"], bold=True)
        )
        lines.append(pad_line(stats, inner_w))
        lines.append("")

        s1 = get_hist("node-dhcp1", d1.get("spark"))
        s2 = get_hist("node-dhcp2", d2.get("spark"))
        legend = (
            style("DHCP HA throughput  ", t["muted"])
            + style("■", t["sage"]) + style(f" dhcp1 ({fmt_bps(s1[-1] if s1 else 0)})  ", t["ink_2"])
            + style("■", t["amber"]) + style(f" dhcp2 ({fmt_bps(s2[-1] if s2 else 0)})", t["ink_2"])
        )
        peak = max((s1 or [0]) + (s2 or [0]))
        lines.append(join_lr(legend, style(f"peak {fmt_bps(peak)} · {rng}", t["muted"]), inner_w))
        chart_h = max(4, min(7, body_h - 14))
        for cl in _render_multi_chart([("dhcp1", t["sage"], s1), ("dhcp2", t["amber"], s2)], inner_w, chart_h, t):
            lines.append(pad_line(cl, inner_w))
        lines.append("")

        p_start, p_end = pool.get("start"), pool.get("end")
        pool_lbl = f"Client DHCP pool ({p_start} – {p_end})" if (p_start and p_end) else "Client DHCP pool"
        lines.append(join_lr(style(pool_lbl, t["muted"], bold=True), style(f"{total - used} free", t["sage"]), inner_w))
        lines.append(pad_line(progress_bar(max(12, inner_w - 14), used / total, t, t["amber"] if pct > 80 else t["sage"]) + f"  {used}/{total} ({pct}%)", inner_w))
        lines.append("")

        clients = [c for c in (state.get("clients") or []) if c.get("vlan") == "clients"]
        lines.append(join_lr(style("Active DHCP leases (Warden relay → dhcp1, dhcp2)", t["muted"], bold=True), style(f"{len(clients)} clients", t["dim"]), inner_w))
        for c in clients:
            lines.append(join_lr(" " + rail + style("✓ ", t["sage"]) + style(str(c.get("name")), t["ink"]) + style(f"  {c.get('ip')}", t["muted"]), style(str(c.get("seen") or ""), t["dim"]), inner_w))

    while len(lines) < body_h:
        lines.append(pad_line("", inner_w))
    return lines[:body_h]


def _render_traffic_overlay(ui: Any, inner_w: int, body_h: int, t: dict[str, str]) -> list[str]:
    tr = ui.traffic or {}
    mode = str(tr.get("mode") or "off")
    active = bool(tr.get("active"))
    qps = float(tr.get("actual_qps_total") or 0.0)
    st = tr.get("stats") or {}
    clients = tr.get("clients") or []
    rail = style("│ ", t["rail"])

    lines: list[str] = []
    lines.append(join_lr(style("✦ DDI Traffic Generator", t["amber"] if active else t["aqua"], bold=True) + style("  ·  POST /map/api/traffic", t["muted"]), style(f"{qps:.1f} qps" if active else "idle", t["amber"] if active else t["dim"], bold=active), inner_w))
    lines.append(style("─" * inner_w, t["border_soft"]))

    modes = (("0", "off"), ("1", "low"), ("2", "medium"), ("3", "high"), ("4", "progressive"))
    chips = "  ".join(
        style(f" [{k}] {m} ", t["btn_ink"], back=(t["amber"] if m != "off" else t["sage"]), bold=True)
        if mode == m else style(f"[{k}] {m}", t["muted"])
        for k, m in modes
    )
    lines.append(pad_line(chips + (style("   (read-only)", t["coral"]) if ui.read_only else ""), inner_w))
    lines.append("")

    if mode == "progressive" and active:
        pct = float(tr.get("progress_pct") or 0.0)
        elapsed = int(tr.get("elapsed_s") or 0)
        ramp_s = int(tr.get("ramp_seconds") or 300)
        t_lbl = f"{elapsed // 60}:{elapsed % 60:02d} / {ramp_s // 60}:{ramp_s % 60:02d}"
        lines.append(join_lr(progress_bar(max(12, inner_w - 22), pct / 100.0, t, t["amber"]), style(f"{int(round(pct))}% · {t_lbl}", t["amber"]), inner_w))
        lines.append("")

    counters = (
        style("DNS OK ", t["muted"]) + style(f"{int(st.get('ok') or 0):,}", t["sage"], bold=True)
        + style("   NXDOMAIN ", t["muted"]) + style(f"{int(st.get('nxdomain') or 0):,}", t["ink"], bold=True)
        + style("   Timeouts ", t["muted"]) + style(f"{int(st.get('timeout') or 0):,}", t["coral"] if int(st.get("timeout") or 0) else t["ink_2"], bold=True)
        + style("   DHCP renew ", t["muted"]) + style(f"{int(st.get('renew') or 0):,}", t["sky"], bold=True)
    )
    lines.append(pad_line(counters, inner_w))
    lines.append("")

    target_vip = tr.get("target") or (((ui.state or {}).get("ddi") or {}).get("anycast") or {}).get("ip") or "anycast"
    lines.append(join_lr(style(f"Traffic clients ({tr.get('reachable_clients', 0)}/{tr.get('total_clients', len(clients))} reachable)", t["muted"], bold=True), style(f"target {target_vip}", t["dim"]), inner_w))
    for c in clients:
        c_act = active and c.get("reachable", True)
        g = status_glyph("fault" if not c.get("reachable", True) else "ok", c_act, ui.spinner_idx, t)
        right = "offline" if not c.get("reachable", True) else (f"{float(c.get('actual_qps') or 0.0):.1f} qps" if c_act else "idle")
        c_lbl = str(c.get("fqdn") or c.get("name") or c.get("id") or "")
        lines.append(join_lr(" " + rail + f"{g} " + style(c_lbl, t["ink"]) + style(f"  {c.get('ip', '')}", t["dim"]), style(right, t["aqua"] if c_act else t["muted"]), inner_w))

    if ui.confirm_action and ui.confirm_action.get("kind") == "traffic_high":
        lines.append("")
        lines.append(pad_line(style("! Confirm High traffic load (100 qps across 5 clients)? Press [y] to start or [n] to cancel", t["amber"], bold=True), inner_w))

    while len(lines) < body_h:
        lines.append(pad_line("", inner_w))
    return lines[:body_h]


def _render_backups_overlay(ui: Any, inner_w: int, body_h: int, t: dict[str, str]) -> list[str]:
    bk = ui.backups
    rail = style("│ ", t["rail"])
    lines: list[str] = []
    if not bk:
        lines.append(pad_line(style(f"{BRAILLE[ui.spinner_idx % len(BRAILLE)]} Loading Seedvault backups (/map/api/backups)…", t["aqua"]), inner_w))
        while len(lines) < body_h:
            lines.append(pad_line("", inner_w))
        return lines[:body_h]

    policy = bk.get("policy") or {}
    sv = bk.get("seedvault") or {}
    guests_all = bk.get("guests") or []
    flt = ui.backup_filter
    guests = [g for g in guests_all if flt == "all" or (flt == "lab" and g.get("is_lab")) or (flt == "other" and not g.get("is_lab"))]
    elig = int(bk.get("healthy_eligible_count") or 0)
    dedup = f" · {float(sv['dedup']):.1f}× dedup" if sv.get("dedup") is not None else ""

    lines.append(join_lr(
        style("✦ Seedvault Backups & Restore", t["aqua"], bold=True) + style(f"  ·  max {policy.get('max_per_node', 2)}/node · {policy.get('nightly_schedule', '01:30')}{dedup}", t["muted"]),
        style(f"[f] {flt} ({len(guests)})  [A] all healthy ({elig})  [B] backup  [R] refresh", t["muted"]),
        inner_w,
    ))
    lines.append(style("─" * inner_w, t["border_soft"]))

    running_jobs = [j for j in (bk.get("jobs") or []) if j.get("status") == "running"]
    if running_jobs:
        for j in running_jobs[:2]:
            sp = style(BRAILLE[ui.spinner_idx % len(BRAILLE)], t["aqua"])
            lines.append(join_lr(f"{sp} " + style(str(j.get("name") or j.get("kind")), t["ink"], bold=True), style(str(j.get("message") or j.get("phase")), t["aqua"]), inner_w))
        lines.append(style("─" * inner_w, t["border_soft"]))

    if ui.confirm_action and ui.confirm_action.get("kind") == "restore":
        g = ui.confirm_action["guest"]
        lines.append(pad_line(style(f"! CONFIRM RESTORE: stop {g['name']} ({g['vmid']}) and overwrite local-lvm? Press [y] or [n]", t["coral"], bold=True), inner_w))
        lines.append(style("─" * inner_w, t["border_soft"]))

    host_bks = bk.get("host_backups") or []
    footer_rows = (len(host_bks) + 2) if host_bks else 0
    avail = max(3, body_h - len(lines) - footer_rows)

    cur = max(0, min(ui.backup_cursor, max(0, len(guests) - 1)))
    ui.backup_cursor = cur
    if cur < ui.backup_scroll:
        ui.backup_scroll = cur
    elif cur >= ui.backup_scroll + avail:
        ui.backup_scroll = cur - avail + 1

    for idx_rel, g in enumerate(guests[ui.backup_scroll:ui.backup_scroll + avail]):
        abs_idx = ui.backup_scroll + idx_rel
        sel = abs_idx == cur
        row_bg = t["bg_sel"] if sel else None
        g_run = bool((g.get("active_job") or {}).get("status") == "running")
        sev = "stopped" if g.get("excluded") else ("ok" if g.get("healthy") else "warn")
        sym = status_glyph(sev, g_run, ui.spinner_idx, t)
        meta = f"{g.get('type')} {g.get('vmid')} · {g.get('snapshot_count', 0)}/{g.get('max_backups', 2)} · {g.get('latest_age') or '—'}"
        left = " " + rail + f"{sym} " + style(str(g.get("name")), t["dim"] if g.get("excluded") else t["ink"], bold=sel) + style(f"  {meta}", t["muted"])
        if not g.get("backup_allowed"):
            reason = str(g.get("backup_block_reason") or "blocked")
            right = style(truncate_plain(reason, max(12, inner_w // 3)), t["dim"] if g.get("excluded") else t["amber"])
        else:
            right = style("eligible [B]", t["sage"]) + (style(" · [X] restore", t["muted"]) if g.get("restore_allowed") else "")
        lines.append(join_lr(left, right, inner_w, fill_bg=row_bg))

    if host_bks:
        lines.append("")
        lines.append(pad_line(style("Host & share backups", t["muted"], bold=True), inner_w))
        for hb in host_bks:
            lines.append(join_lr(" " + rail + style("✓ ", t["sage"]) + style(str(hb.get("name")), t["ink"]), style(f"{hb.get('age')} · {hb.get('count')} kept · {fmt_bytes(hb.get('size'))}", t["muted"]), inner_w))

    while len(lines) < body_h:
        lines.append(pad_line("", inner_w))
    return lines[:body_h]


def _render_logs_overlay(ui: Any, inner_w: int, body_h: int, t: dict[str, str]) -> list[str]:
    state = ui.state or {}
    rail = style("│ ", t["rail"])
    lines: list[str] = []
    lines.append(join_lr(style("✦ Event Log, Alerts & Storage", t["aqua"], bold=True), style("Esc to return", t["muted"]), inner_w))
    lines.append(style("─" * inner_w, t["border_soft"]))

    fresh = state.get("fresh") or {}
    every = state.get("every") or {}
    errors = state.get("errors") or {}
    lines.append(join_lr(style("Collector freshness", t["muted"], bold=True), style("STALE" if ui.is_stale else "nominal", t["coral"] if ui.is_stale else t["sage"]), inner_w))
    for k, age_s in fresh.items():
        err = errors.get(k)
        col = t["coral"] if err else (t["amber"] if float(age_s or 0) > 90 else t["sage"])
        sym = "!" if err else ("▲" if float(age_s or 0) > 90 else "✓")
        ev_s = f" · every {every[k]}s" if k in every else ""
        lines.append(join_lr(" " + rail + style(f"{sym} ", col) + style(SOURCE_NAMES.get(k, k), t["ink"]), style(str(err) if err else f"{fmt_age(age_s)}{ev_s}", t["coral"] if err else t["muted"]), inner_w))

    storage = state.get("storage") or []
    if storage:
        lines.append("")
        lines.append(pad_line(style("Storage pools", t["muted"], bold=True), inner_w))
        bw = max(12, min(40, inner_w - 30))
        for p in storage:
            total = max(1.0, float(p.get("total") or 1.0))
            used = max(0.0, float(p.get("used") or 0.0))
            ratio = used / total
            col = t["coral"] if ratio >= 0.85 else (t["amber"] if ratio >= 0.70 else t["sky"])
            lines.append(join_lr(" " + rail + style(f"{str(p.get('name')):<11}", t["ink"]) + progress_bar(bw, ratio, t, col), style(f"{int(round(ratio * 100))}% ({fmt_bytes(used)}/{fmt_bytes(total)})", t["muted"]), inner_w))

    alerts = state.get("alerts") or []
    if alerts:
        lines.append("")
        lines.append(join_lr(style("Active LibreNMS alerts", t["coral"], bold=True), style(str(len(alerts)), t["coral"]), inner_w))
        for a in alerts[:5]:
            lines.append(pad_line(" " + rail + style(f"! {a}", t["coral"]), inner_w))

    events = state.get("events") or []
    lines.append("")
    lines.append(join_lr(style("Recent events", t["muted"], bold=True), style(f"{len(events)} entries", t["dim"]), inner_w))
    for ev in events[:max(1, body_h - len(lines))]:
        lvl = str(ev.get("lvl") or "info").lower()
        sym = style("✓", t["sage"]) if lvl == "ok" else (style("▲", t["amber"]) if lvl in ("warn", "fault") else style("·", t["sky"]))
        ts = datetime.datetime.fromtimestamp(float(ev.get("t") or time.time())).strftime("%H:%M")
        lines.append(join_lr(" " + rail + f"{sym} " + style(f"[{ev.get('src', 'lab')}] {ev.get('msg', '')}", t["ink_2"]), style(ts, t["dim"]), inner_w))

    while len(lines) < body_h:
        lines.append(pad_line("", inner_w))
    return lines[:body_h]


def _render_search_overlay(ui: Any, inner_w: int, body_h: int, t: dict[str, str]) -> list[str]:
    nodes = (ui.state or {}).get("nodes") or []
    q = ui.search_query.strip().lower()
    matches = [
        n for n in nodes
        if not q or q in " ".join([
            str(n.get("name", "")),
            str(n.get("id", "")),
            str(n.get("role", "")),
            str(n.get("ip", "")),
            str(n.get("vlan", "")),
            " ".join(str(x) for row in (n.get("svc") or []) for x in row),
        ]).lower()
    ]
    ui.search_matches = matches
    cur = max(0, min(ui.search_cursor, max(0, len(matches) - 1)))
    ui.search_cursor = cur

    lines = [
        join_lr(style("/ Find Station, IP, or Service", t["aqua"], bold=True), style(f"{len(matches)}/{len(nodes)} matches", t["muted"]), inner_w),
        style("─" * inner_w, t["border_soft"]),
        pad_line(style("> ", t["aqua"], bold=True) + style(ui.search_query, t["ink"], bold=True) + style("█", t["sage"]), inner_w),
        style("─" * inner_w, t["border_soft"]),
    ]

    if not matches:
        lines.append(pad_line(style("  ○ No matching station", t["dim"]), inner_w))
    else:
        avail = max(1, body_h - len(lines))
        for idx, n in enumerate(matches[:avail]):
            sel = idx == cur
            sev = node_severity(n)
            g = status_glyph(sev, False, ui.spinner_idx, t)
            left = f"  {g} " + style(str(n.get("name")), t["ink"], bold=sel) + style(f"  {n.get('role', '')}", t["muted"])
            right = style(str(n.get("ip") or "").split(" · ")[0], t["ink_2"] if sel else t["muted"])
            lines.append(join_lr(left, right, inner_w, fill_bg=t["bg_sel"] if sel else None))

    while len(lines) < body_h:
        lines.append(pad_line("", inner_w))
    return lines[:body_h]


def _render_help_overlay(inner_w: int, body_h: int, t: dict[str, str]) -> list[str]:
    rail = style("│ ", t["rail"])
    lines = [
        join_lr(style("? Keybindings & Status Legend", t["aqua"], bold=True), style("Esc to return", t["muted"]), inner_w),
        style("─" * inner_w, t["border_soft"]),
        pad_line(style("Navigation", t["muted"], bold=True), inner_w),
        join_lr(" " + rail + style("↑ / ↓  or  j / k", t["ink"], bold=True), style("move selection / scroll", t["muted"]), inner_w),
        join_lr(" " + rail + style("Enter / Space", t["ink"], bold=True), style("expand or collapse VLAN group", t["muted"]), inner_w),
        join_lr(" " + rail + style("v", t["ink"], bold=True), style("toggle Installer tree / Schematic map", t["muted"]), inner_w),
        join_lr(" " + rail + style("i", t["ink"], bold=True), style("toggle right Tree Inspector pane", t["muted"]), inner_w),
        join_lr(" " + rail + style("/", t["ink"], bold=True), style("quick jump finder (host, IP, service)", t["muted"]), inner_w),
        join_lr(" " + rail + style("n", t["ink"], bold=True), style("jump to next warning / fault station", t["muted"]), inner_w),
        "",
        pad_line(style("Service Overviews & Actions", t["muted"], bold=True), inner_w),
        join_lr(" " + rail + style("d  /  h", t["ink"], bold=True), style("Lab DNS / Lab DHCP views with 10m·1h·24h charts", t["muted"]), inner_w),
        join_lr(" " + rail + style("g", t["ink"], bold=True), style("DDI Traffic Generator (0=off, 1..4=modes)", t["muted"]), inner_w),
        join_lr(" " + rail + style("b", t["ink"], bold=True), style("Seedvault Backups & Restore ([A] all, [B] one, [X] restore)", t["muted"]), inner_w),
        join_lr(" " + rail + style("l", t["ink"], bold=True), style("Event Log, collector freshness, alerts & storage", t["muted"]), inner_w),
        join_lr(" " + rail + style("t  /  r  /  q", t["ink"], bold=True), style("cycle theme / force refresh / quit", t["muted"]), inner_w),
        "",
        pad_line(style("Glyphs: ", t["muted"]) + style("✓", t["sage"]) + style(" ok  ", t["muted"]) + style("⠇", t["aqua"]) + style(" active  ", t["muted"]) + style("▲", t["amber"]) + style(" warn  ", t["muted"]) + style("!", t["coral"]) + style(" fault  ", t["muted"]) + style("○", t["dim"]) + style(" idle", t["muted"]), inner_w),
    ]
    while len(lines) < body_h:
        lines.append(pad_line("", inner_w))
    return lines[:body_h]


def _render_footer(ui: Any, inner_w: int, t: dict[str, str]) -> str:
    dot = style(" · ", t["dim"])

    def hint(k: str, lbl: str) -> str:
        return style(k, t["ink"], bold=True) + " " + style(lbl, t["muted"])

    if ui.overlay:
        items = [hint("esc", "back")]
        if ui.overlay in ("dns", "dhcp"):
            items.append(hint("1/2/3", "10m·1h·24h"))
        elif ui.overlay == "traffic":
            items.append(hint("0-4", "mode"))
        elif ui.overlay == "backups":
            items.extend([hint("↑↓", "select"), hint("f", "filter"), hint("B", "backup"), hint("A", "all healthy"), hint("X", "restore")])
        items.extend([hint("t", "theme"), hint("q", "quit")])
    else:
        items = [
            hint("↑↓", "select"),
            hint("v", "map/tree"),
            hint("/", "find"),
            hint("d", "dns"),
            hint("h", "dhcp"),
            hint("g", "traffic"),
            hint("b", "backups"),
            hint("l", "logs"),
            hint("n", "fault"),
            hint("t", "theme"),
            hint("?", "help"),
            hint("q", "quit"),
        ]

    out = ""
    for i, it in enumerate(items):
        cand = it if i == 0 else out + dot + it
        if cell_width(cand) <= inner_w:
            out = cand
        else:
            break
    return pad_line(out, inner_w)


def render_frame(ui: Any, cols: int, rows: int, once_mode: bool = False) -> str:
    """Render the complete dotfiles-framed 24-bit TUI frame."""
    t = THEMES.get(ui.theme, THEMES["everforest-dark"])
    cols = max(56, cols)
    rows = max(18, rows)

    # Slight outer breathing margin on wide screens (matching dotfiles installer screenshot)
    margin_x = 2 if (not once_mode and cols >= 96) else 0
    margin_y = 1 if (not once_mode and rows >= 26) else 0
    frame_w = cols - (margin_x * 2)
    frame_h = rows - (margin_y * 2)
    inner_w = frame_w - 6  # `│  ` + content + `  │`
    frame_bg = t["bg_panel"]
    outer_bg = t["bg"]

    def box_line(content: str) -> str:
        inner = pad_line(content, inner_w, fill_bg=frame_bg)
        return (
            bg(outer_bg) + (" " * margin_x)
            + style("│", t["border"], back=frame_bg)
            + bg(frame_bg) + "  " + inner + bg(frame_bg) + "  "
            + style("│", t["border"], back=frame_bg)
            + bg(outer_bg) + (" " * margin_x) + RESET
        )

    def full_rule() -> str:
        return box_line(style("─" * inner_w, t["border_soft"], back=frame_bg))

    top_border = (
        bg(outer_bg) + (" " * margin_x)
        + style("╭" + "─" * (frame_w - 2) + "╮", t["border"], back=frame_bg)
        + bg(outer_bg) + (" " * margin_x) + RESET
    )
    bot_border = (
        bg(outer_bg) + (" " * margin_x)
        + style("╰" + "─" * (frame_w - 2) + "╯", t["border"], back=frame_bg)
        + bg(outer_bg) + (" " * margin_x) + RESET
    )
    blank_outer = bg(outer_bg) + (" " * cols) + RESET

    header_lines = _render_header(ui, inner_w, t)
    ribbon_line = _render_ribbon(ui.state, inner_w, t)
    footer_line = _render_footer(ui, inner_w, t)

    # Fixed rows: top border (1) + header (4) + rule (1) + ribbon (1) + rule (1) + rule (1) + footer (1) + bot border (1) = 11
    body_h = max(6, frame_h - 11)

    body_lines: list[str]
    if ui.overlay in ("dns", "dhcp"):
        body_lines = _render_service_overlay(ui, inner_w, body_h, t)
    elif ui.overlay == "traffic":
        body_lines = _render_traffic_overlay(ui, inner_w, body_h, t)
    elif ui.overlay == "backups":
        body_lines = _render_backups_overlay(ui, inner_w, body_h, t)
    elif ui.overlay == "logs":
        body_lines = _render_logs_overlay(ui, inner_w, body_h, t)
    elif ui.overlay == "search":
        body_lines = _render_search_overlay(ui, inner_w, body_h, t)
    elif ui.overlay == "help":
        body_lines = _render_help_overlay(inner_w, body_h, t)
    else:
        show_insp = ui.show_inspector and inner_w >= 88
        if show_insp:
            left_w = int(inner_w * 0.57)
            right_w = inner_w - left_w - 3  # ` │ `
            left_lines = _render_schematic_pane(ui, left_w, body_h, t) if ui.view == "schematic" else _render_tree_pane(ui, left_w, body_h, t)
            right_lines = _render_inspector_pane(ui, right_w, body_h, t)
            div = style(" │ ", t["border_soft"], back=frame_bg)
            body_lines = [
                pad_line(left_lines[i], left_w, fill_bg=frame_bg) + div + pad_line(right_lines[i], right_w, fill_bg=frame_bg)
                for i in range(body_h)
            ]
        else:
            body_lines = _render_schematic_pane(ui, inner_w, body_h, t) if ui.view == "schematic" else _render_tree_pane(ui, inner_w, body_h, t)

    out_rows: list[str] = []
    for _ in range(margin_y):
        out_rows.append(blank_outer)
    out_rows.append(top_border)
    for hl in header_lines:
        out_rows.append(box_line(hl))
    out_rows.append(full_rule())
    out_rows.append(box_line(ribbon_line))
    out_rows.append(full_rule())
    for bl in body_lines:
        out_rows.append(box_line(bl))
    out_rows.append(full_rule())
    out_rows.append(box_line(footer_line))
    out_rows.append(bot_border)
    for _ in range(margin_y):
        out_rows.append(blank_outer)

    return "\r\n".join(out_rows) if not once_mode else "\n".join(out_rows) + "\n"
