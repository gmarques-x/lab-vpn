"""Self-contained RFC-5737 / generic lab simulator for `home-lab-cli --mock`.

Contains zero real LAN IPs, private hostnames, or external repo dependencies.
"""

from __future__ import annotations

import math
import threading
import time
from typing import Any


class MockLabBackend:
    """Stateful mock backend mirroring the /map/api/* telemetry contract."""

    def __init__(self, job_seconds: float = 3.0) -> None:
        self._lock = threading.Lock()
        self._start = time.time()
        self._job_seconds = job_seconds
        self._traffic_mode = "off"
        self._traffic_started: float | None = None
        self._batch_running = False
        self._batch_ends = 0.0
        self._active_jobs: dict[int, dict[str, Any]] = {}
        self._guests: list[dict[str, Any]] = [
            {
                "vmid": 1001,
                "name": "fw-edge",
                "type": "qemu",
                "status": "running",
                "healthy": True,
                "reasons": [],
                "snapshot_count": 3,
                "last_backup": int(time.time()) - 4200,
                "last_size_bytes": 1_820_000_000,
                "snapshots": [
                    {"volid": "pbs:backup/vm/1001/2026-12-07T02:00:00Z", "ts": int(time.time()) - 4200, "size": 1_820_000_000},
                ],
            },
            {
                "vmid": 1002,
                "name": "monitor",
                "type": "qemu",
                "status": "running",
                "healthy": False,
                "reasons": ["librenms: 5 of 7 devices up"],
                "snapshot_count": 2,
                "last_backup": int(time.time()) - 14400,
                "last_size_bytes": 4_120_000_000,
                "snapshots": [
                    {"volid": "pbs:backup/vm/1002/2026-12-07T00:00:00Z", "ts": int(time.time()) - 14400, "size": 4_120_000_000},
                ],
            },
            {
                "vmid": 1003,
                "name": "automation",
                "type": "lxc",
                "status": "running",
                "healthy": True,
                "reasons": [],
                "snapshot_count": 4,
                "last_backup": int(time.time()) - 3600,
                "last_size_bytes": 920_000_000,
                "snapshots": [
                    {"volid": "pbs:backup/ct/1003/2026-12-07T03:00:00Z", "ts": int(time.time()) - 3600, "size": 920_000_000},
                ],
            },
            {
                "vmid": 2001,
                "name": "ns1",
                "type": "qemu",
                "status": "running",
                "healthy": True,
                "reasons": [],
                "snapshot_count": 5,
                "last_backup": int(time.time()) - 2800,
                "last_size_bytes": 2_410_000_000,
                "snapshots": [
                    {"volid": "pbs:backup/vm/2001/2026-12-07T03:15:00Z", "ts": int(time.time()) - 2800, "size": 2_410_000_000},
                ],
            },
            {
                "vmid": 2002,
                "name": "ns2",
                "type": "qemu",
                "status": "running",
                "healthy": True,
                "reasons": [],
                "snapshot_count": 5,
                "last_backup": int(time.time()) - 2700,
                "last_size_bytes": 2_390_000_000,
                "snapshots": [
                    {"volid": "pbs:backup/vm/2002/2026-12-07T03:16:00Z", "ts": int(time.time()) - 2700, "size": 2_390_000_000},
                ],
            },
            {
                "vmid": 2003,
                "name": "dhcp1",
                "type": "qemu",
                "status": "running",
                "healthy": True,
                "reasons": [],
                "snapshot_count": 3,
                "last_backup": int(time.time()) - 5400,
                "last_size_bytes": 1_510_000_000,
                "snapshots": [
                    {"volid": "pbs:backup/vm/2003/2026-12-07T02:30:00Z", "ts": int(time.time()) - 5400, "size": 1_510_000_000},
                ],
            },
        ]

    def _tick_jobs(self) -> None:
        now = time.time()
        done = [vmid for vmid, j in self._active_jobs.items() if now >= j["ends"]]
        for vmid in done:
            job = self._active_jobs.pop(vmid)
            for g in self._guests:
                if g["vmid"] == vmid and job["kind"] == "backup":
                    g["last_backup"] = int(now)
                    g["snapshot_count"] += 1
                    g["snapshots"].insert(
                        0,
                        {
                            "volid": f"pbs:backup/vm/{vmid}/{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(now))}",
                            "ts": int(now),
                            "size": g["last_size_bytes"],
                        },
                    )
        if self._batch_running and now >= self._batch_ends and not self._active_jobs:
            self._batch_running = False

    def _wave(self, seed: float, base: float, amp: float, points: int = 24) -> list[float]:
        t = time.time() - self._start
        return [
            round(max(10.0, base + amp * math.sin(seed + (t * 0.15) + i * 0.45)), 1)
            for i in range(points)
        ]

    def _traffic_snapshot(self) -> dict[str, Any]:
        active = self._traffic_mode != "off"
        target_map = {"off": 0.0, "low": 25.0, "medium": 120.0, "high": 450.0, "progressive": 180.0}
        target_qps = target_map.get(self._traffic_mode, 0.0)
        elapsed = (time.time() - self._traffic_started) if (active and self._traffic_started) else 0.0
        clients = []
        for idx in range(1, 5):
            qps = round(target_qps / 4.0 * (0.9 + 0.05 * idx), 1) if active else 0.0
            clients.append(
                {
                    "id": f"client{idx}",
                    "ip": f"10.0.30.{100 + idx}",
                    "reachable": True,
                    "actual_qps": qps,
                    "latency_ms": round(1.1 + 0.15 * idx, 1) if active else 0.0,
                }
            )
        return {
            "mode": self._traffic_mode,
            "active": active,
            "target_qps": target_qps,
            "actual_qps_total": round(sum(c["actual_qps"] for c in clients), 1),
            "elapsed_s": int(elapsed),
            "ramp_seconds": 300,
            "progress_pct": min(100.0, (elapsed / 300.0) * 100.0) if active else 0.0,
            "reachable_clients": len(clients),
            "total_clients": len(clients),
            "target": "10.0.53.53",
            "stats": {"ok": 1240 if active else 0, "nxdomain": 14 if active else 0, "timeout": 0, "renew": 12},
            "clients": clients,
        }

    def get_traffic(self) -> dict[str, Any]:
        with self._lock:
            return self._traffic_snapshot()

    def post_traffic(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        mode = str(body.get("mode") or "off").lower()
        if mode not in ("off", "low", "medium", "high", "progressive"):
            return 400, {"error": f"Invalid mode: {mode}"}
        with self._lock:
            self._traffic_mode = mode
            self._traffic_started = time.time() if mode != "off" else None
            return 200, self._traffic_snapshot()

    def get_backups(self) -> dict[str, Any]:
        with self._lock:
            self._tick_jobs()
            guests = []
            for g in self._guests:
                item = dict(g)
                if g["vmid"] in self._active_jobs:
                    item["active_job"] = self._active_jobs[g["vmid"]]["kind"]
                guests.append(item)
            return {
                "guests": guests,
                "batch_running": self._batch_running,
                "active_jobs": len(self._active_jobs),
                "datastore": {"name": "backup-pool", "used_bytes": 118_000_000_000, "total_bytes": 500_000_000_000},
                "updated_at": int(time.time()),
            }

    def post_backups_refresh(self) -> tuple[int, dict[str, Any]]:
        return 200, {"ok": True, "backups": self.get_backups()}

    def post_backups_backup(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        with self._lock:
            self._tick_jobs()
            now = time.time()
            if body.get("all_healthy"):
                self._batch_running = True
                self._batch_ends = now + self._job_seconds
                for g in self._guests:
                    if g["healthy"]:
                        self._active_jobs[g["vmid"]] = {"kind": "backup", "ends": now + self._job_seconds}
                return 200, {"ok": True, "backups": self.get_backups()}
            vmid = body.get("vmid")
            target = next((g for g in self._guests if g["vmid"] == vmid), None)
            if not target:
                return 404, {"error": f"Unknown VMID {vmid}"}
            if not target["healthy"]:
                return 409, {
                    "error": f"Backup blocked for {target['name']} ({vmid})",
                    "reasons": target["reasons"],
                }
            self._active_jobs[int(vmid)] = {"kind": "backup", "ends": now + self._job_seconds}
            return 200, {"ok": True, "backups": self.get_backups()}

    def post_backups_restore(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        if not body.get("confirm"):
            return 400, {"error": "Restore requires confirm=true"}
        vmid = body.get("vmid")
        with self._lock:
            target = next((g for g in self._guests if g["vmid"] == vmid), None)
            if not target:
                return 404, {"error": f"Unknown VMID {vmid}"}
            self._active_jobs[int(vmid)] = {"kind": "restore", "ends": time.time() + self._job_seconds}
            return 200, {"ok": True, "backups": self.get_backups()}

    def get_history(self, key: str, range_val: str) -> dict[str, Any]:
        now = int(time.time())
        count = 60 if range_val == "1h" else 96
        step = 60 if range_val == "1h" else 900
        seed = sum(ord(c) for c in key) * 0.13
        base = 52_000.0 if "ns" in key else (34_000.0 if "dhcp" in key else 140_000.0)
        amp = base * 0.45
        pts = [
            [now - (count - 1 - i) * step, round(max(200.0, base + amp * math.sin(seed + i * 0.35)), 1)]
            for i in range(count)
        ]
        return {"key": key, "range": range_val, "points": pts}

    def get_state(self) -> dict[str, Any]:
        with self._lock:
            self._tick_jobs()
            now = int(time.time())
            tr = self._traffic_snapshot()
            boost = 2.8 if tr["active"] else 1.0

            zones = [
                {"id": "edge", "tag": "Edge", "name": "Home & uplink", "cidr": "198.51.100.0/24", "gateway": "198.51.100.1 (isp router)", "policy": ["✓ WireGuard clients -> fw-edge", "✓ Hypervisor -> backup-server", "✓ Hypervisor -> monitor"]},
                {"id": "oam", "tag": "VLAN 10", "name": "O&M", "cidr": "10.0.10.0/24", "gateway": "10.0.10.1 (fw-edge)", "policy": ["✓ Admin WireGuard -> O&M"]},
                {"id": "ddi", "tag": "VLAN 20", "name": "DDI", "cidr": "10.0.20.0/24", "gateway": "10.0.20.1 (fw-edge)", "policy": ["✓ Clients -> Anycast VIP:53", "✓ DHCP relay -> dhcp1/dhcp2"]},
                {"id": "clients", "tag": "VLAN 30", "name": "Clients", "cidr": "10.0.30.0/24", "gateway": "10.0.30.1 (fw-edge)", "policy": ["✓ Clients -> DDI & WAN"]},
                {"id": "legacy", "tag": "VLAN 40", "name": "Legacy DDI", "cidr": "10.0.40.0/24", "gateway": "10.0.40.1 (fw-edge)", "policy": ["! Migration validation"]},
                {"id": "dmz", "tag": "VLAN 50", "name": "DMZ", "cidr": "10.0.50.0/24", "gateway": "10.0.50.1 (fw-edge)", "policy": ["○ Isolated segment"]},
                {"id": "wg", "tag": "VLAN 99", "name": "WireGuard", "cidr": "10.0.99.0/24", "gateway": "10.0.99.1 (fw-edge)", "policy": ["✓ Remote Macs -> Lab"]},
            ]

            nodes = [
                {"id": "isp-router", "name": "isp-router", "role": "Uplink router (not polled)", "vlan": "edge", "ip": "198.51.100.1", "status": "stopped", "bps": 0, "services": []},
                {"id": "hypervisor", "name": "hypervisor", "role": "Proxmox host", "vlan": "edge", "ip": "198.51.100.2", "status": "ok", "bps": 148_000, "cpu": 18.4, "mem": 54.2, "series": self._wave(0.2, 140_000, 35_000), "services": [{"name": "pveproxy", "ok": True, "detail": "12/12 guests running"}]},
                {"id": "fw-edge", "name": "fw-edge", "role": "Firewall & router", "vlan": "edge", "ip": "198.51.100.3", "status": "ok", "bps": 225_000 * boost, "cpu": 9.1, "mem": 28.0, "series": self._wave(0.5, 220_000 * boost, 45_000), "services": [{"name": "bgpd", "ok": True, "detail": "2 ECMP paths"}, {"name": "wireguard", "ok": True, "detail": "2 peers"}]},
                {"id": "monitor", "name": "monitor", "role": "Monitoring", "vlan": "oam", "ip": "10.0.10.10", "status": "warn", "faults": ["librenms: 5 of 7 devices up"], "bps": 64_000, "cpu": 24.5, "mem": 61.0, "series": self._wave(1.1, 62_000, 14_000), "services": [{"name": "librenms", "ok": False, "warn": True, "detail": "5 of 7 devices up"}, {"name": "collector", "ok": True, "detail": "live"}]},
                {"id": "automation", "name": "automation", "role": "Automation", "vlan": "oam", "ip": "10.0.10.11", "status": "ok", "bps": 12_400, "cpu": 4.2, "mem": 22.1, "series": self._wave(1.4, 12_000, 3_000), "services": [{"name": "ansible", "ok": True, "detail": "ready"}]},
                {"id": "backup", "name": "backup", "role": "Backups & share", "vlan": "oam", "ip": "10.0.10.12", "status": "ok", "bps": 28_500, "cpu": 6.8, "mem": 38.4, "series": self._wave(1.9, 28_000, 8_000), "services": [{"name": "pbs", "ok": True, "detail": "24% datastore used"}]},
                {"id": "ns1", "name": "ns1", "role": "Anycast DNS", "vlan": "ddi", "ip": "10.0.20.50", "status": "ok", "bps": 48_000 * boost, "cpu": 11.2, "mem": 34.0, "series": self._wave(2.2, 48_000 * boost, 18_000), "services": [{"name": "dns", "ok": True, "detail": "0.9 ms"}, {"name": "bgp", "ok": True, "detail": "Established"}]},
                {"id": "ns2", "name": "ns2", "role": "Anycast DNS", "vlan": "ddi", "ip": "10.0.20.51", "status": "ok", "bps": 51_000 * boost, "cpu": 10.6, "mem": 33.4, "series": self._wave(2.7, 51_000 * boost, 19_000), "services": [{"name": "dns", "ok": True, "detail": "1.0 ms"}, {"name": "bgp", "ok": True, "detail": "Established"}]},
                {"id": "anycast-dns", "name": "dns.lab.internal", "role": "Anycast address", "vlan": "ddi", "ip": "10.0.53.53", "status": "ok", "bps": 99_000 * boost, "series": self._wave(2.9, 99_000 * boost, 26_000), "services": [{"name": "10.0.20.50", "ok": True, "detail": "ns1 · Established"}, {"name": "10.0.20.51", "ok": True, "detail": "ns2 · Established"}]},
                {"id": "dhcp1", "name": "dhcp1", "role": "DHCP (HA)", "vlan": "ddi", "ip": "10.0.20.52", "status": "ok", "bps": 36_000, "cpu": 7.4, "mem": 29.0, "series": self._wave(3.1, 36_000, 12_000), "services": [{"name": "kea-dhcp4", "ok": True, "detail": "active-active"}]},
                {"id": "dhcp2", "name": "dhcp2", "role": "DHCP (HA)", "vlan": "ddi", "ip": "10.0.20.53", "status": "ok", "bps": 34_500, "cpu": 7.1, "mem": 28.6, "series": self._wave(3.4, 34_500, 11_000), "services": [{"name": "kea-dhcp4", "ok": True, "detail": "active-active"}]},
                {"id": "client1", "name": "client1", "role": "Client (traffic)", "vlan": "clients", "ip": "10.0.30.101", "status": "ok", "bps": 1_800 * boost, "services": []},
                {"id": "client2", "name": "client2", "role": "Client (traffic)", "vlan": "clients", "ip": "10.0.30.102", "status": "ok", "bps": 1_600 * boost, "services": []},
                {"id": "client3", "name": "client3", "role": "Client (traffic)", "vlan": "clients", "ip": "10.0.30.103", "status": "ok", "bps": 1_500 * boost, "services": []},
                {"id": "client4", "name": "client4", "role": "Client (traffic)", "vlan": "clients", "ip": "10.0.30.104", "status": "ok", "bps": 1_400 * boost, "services": []},
                {"id": "legacy-ns1", "name": "legacy-ns1", "role": "Legacy DDI", "vlan": "legacy", "ip": "10.0.40.10", "status": "fault", "faults": ["device down: DNS timeout"], "bps": 0, "services": [{"name": "dns", "ok": False, "detail": "timeout"}]},
                {"id": "macbook-work", "name": "macbook-work", "role": "WireGuard peer", "vlan": "wg", "ip": "10.0.99.10", "status": "ok", "bps": 920, "services": []},
                {"id": "macbook-home", "name": "macbook-home", "role": "WireGuard peer", "vlan": "wg", "ip": "10.0.99.11", "status": "stopped", "bps": 0, "services": []},
            ]

            return {
                "ts": now,
                "cidr": "10.0.0.0/16",
                "zones": zones,
                "nodes": nodes,
                "clients": [
                    {"name": f"client{i}.lab.internal", "ip": f"10.0.30.{100 + i}", "vlan": "clients", "seen": "lease ends 14:30 UTC"}
                    for i in range(1, 5)
                ],
                "kpis": [
                    {"id": "wan-in", "label": "WAN in", "value": round(82_000 * boost, 1), "unit": "bps", "series": self._wave(0.1, 82_000 * boost, 22_000)},
                    {"id": "wan-out", "label": "WAN out", "value": round(196_000 * boost, 1), "unit": "bps", "series": self._wave(0.4, 196_000 * boost, 34_000)},
                    {"id": "clients", "label": "Clients", "value": 4},
                    {"id": "guests", "label": "Guests", "value": "12/12"},
                ],
                "ddi": {
                    "probe": "lab.internal",
                    "anycast": {"ip": "10.0.53.53", "paths": 2, "expected_paths": 2, "latency_ms": 0.9, "ok": True},
                    "servers": [
                        {"id": "ns1", "ip": "10.0.20.50", "latency_ms": 0.9, "ok": True, "bgp": "Established"},
                        {"id": "ns2", "ip": "10.0.20.51", "latency_ms": 1.0, "ok": True, "bgp": "Established"},
                    ],
                    "ddns": {"ok": 4, "total": 4},
                    "dhcp": {
                        "ha": "ok (active-active)",
                        "leases": [
                            {"hostname": "client1.lab.internal", "ip": "10.0.30.101", "ends": "14:30 UTC"},
                            {"hostname": "client2.lab.internal", "ip": "10.0.30.102", "ends": "14:28 UTC"},
                            {"hostname": "client3.lab.internal", "ip": "10.0.30.103", "ends": "14:31 UTC"},
                            {"hostname": "client4.lab.internal", "ip": "10.0.30.104", "ends": "14:29 UTC"},
                        ],
                        "pool": {"used": 4, "total": 100, "start": "10.0.30.100", "end": "10.0.30.199"},
                        "renews": 42,
                    },
                },
                "storage": [
                    {"name": "local-zfs", "used": 210_000_000_000, "total": 1_000_000_000_000},
                    {"name": "backup-pool", "used": 118_000_000_000, "total": 500_000_000_000},
                ],
                "fresh": {"proxmox": now - 2, "opnsense": now - 3, "librenms": now - 4, "ddi": now - 2, "pbs": now - 5},
                "every": {"proxmox": 5, "opnsense": 5, "librenms": 15, "ddi": 5, "pbs": 30},
                "alerts": [{"severity": "warn", "host": "monitor", "msg": "librenms: 5 of 7 devices up"}],
                "events": [{"ts": now - 18, "level": "info", "msg": "Anycast BGP ECMP healthy (2/2 paths)"}],
                "traffic": tr,
                "backups_active_jobs": len(self._active_jobs),
            }
