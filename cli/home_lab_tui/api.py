"""Home Lab /map/api/* stdlib HTTP client, background poller, and --mock adapter."""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from .mock_backend import MockLabBackend

HARD_FAULT_RE_WORDS = ("down", "unreachable", "cannot reach", "device down", "no answer", "offline", "failed", "critical")

SOURCE_NAMES = {
    "proxmox": "Proxmox",
    "snmp": "Gateway SNMP",
    "librenms": "LibreNMS",
    "influx": "InfluxDB",
    "uddi": "Universal DDI",
    "dns": "DNS probes",
    "pve_backups": "PBS Backups",
}


def node_severity(node: dict[str, Any] | None) -> str:
    if not node:
        return "unpolled"
    raw = str(node.get("status") or "unknown").lower()
    if raw in ("unknown", "unpolled", "off"):
        return "unpolled"
    if raw in ("stop", "stopped"):
        return "stopped"
    if raw == "fault":
        return "fault"
    faults = node.get("faults") or []
    if raw in ("ok", "healthy") and not faults:
        return "ok"
    for f in faults:
        low = str(f).lower()
        if any(w in low for w in HARD_FAULT_RE_WORDS):
            return "fault"
    return "warn"


class CanopyClient:
    """Zero-dependency Home Lab /map/api/* client with optional --mock backend."""

    def __init__(self, base_url: str = "", mock: bool = False, read_only: bool = False, timeout: float = 6.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.mock = mock
        self.read_only = read_only
        self.timeout = timeout
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self._mock_backend: Any = MockLabBackend(job_seconds=3.0) if mock else None

    def _request(self, method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        if method == "POST" and self.read_only:
            raise RuntimeError("Read-only mode (--read-only): POST blocked")
        url = f"{self.base_url}/{path.lstrip('/')}"
        headers = {"Accept": "application/json"}
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8")
                return json.loads(raw) if raw.strip() else {}
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            try:
                parsed = json.loads(err_body)
                msg = parsed.get("error") or f"HTTP {exc.code}"
                reasons = parsed.get("reasons") or []
                if reasons:
                    msg = f"{msg}: {'; '.join(str(r) for r in reasons)}"
            except Exception:
                msg = f"HTTP {exc.code}"
            raise RuntimeError(msg) from exc
        except Exception as exc:
            raise RuntimeError(str(exc)) from exc

    def get_state(self) -> dict[str, Any]:
        if self._mock_backend is not None:
            return self._mock_backend.get_state()
        return self._request("GET", "state")

    def get_traffic(self) -> dict[str, Any]:
        if self._mock_backend is not None:
            return self._mock_backend.get_traffic()
        return self._request("GET", "traffic")

    def post_traffic(self, mode: str) -> dict[str, Any]:
        if self.read_only:
            raise PermissionError("Read-only mode: POST disabled")
        if self._mock_backend is not None:
            status, payload = self._mock_backend.post_traffic({"mode": mode})
            if status >= 400:
                raise RuntimeError(payload.get("error") or f"HTTP {status}")
            return payload
        return self._request("POST", "traffic", {"mode": mode})

    def get_backups(self) -> dict[str, Any]:
        if self._mock_backend is not None:
            return self._mock_backend.get_backups()
        data = self._request("GET", "backups")
        return data.get("backups") if isinstance(data, dict) and "backups" in data else data

    def post_backups(self, action: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        if self.read_only:
            raise PermissionError("Read-only mode: POST disabled")
        body = payload or {}
        if self._mock_backend is not None:
            if action == "refresh":
                status, res = self._mock_backend.post_backups_refresh()
            elif action == "backup":
                status, res = self._mock_backend.post_backups_backup(body)
            elif action == "restore":
                status, res = self._mock_backend.post_backups_restore(body)
            else:
                raise RuntimeError(f"Unknown backup action: {action}")
            if status >= 400:
                msg = res.get("error") or f"HTTP {status}"
                reasons = res.get("reasons") or []
                if reasons:
                    msg = f"{msg}: {'; '.join(str(r) for r in reasons)}"
                raise RuntimeError(msg)
            return res.get("backups") if isinstance(res, dict) and "backups" in res else res
        res = self._request("POST", f"backups/{action}", body)
        return res.get("backups") if isinstance(res, dict) and "backups" in res else res

    def get_history(self, key: str, range_val: str) -> dict[str, Any]:
        if self._mock_backend is not None:
            return self._mock_backend.get_history(key, range_val)
        q = urllib.parse.urlencode({"key": key, "range": range_val})
        return self._request("GET", f"history?{q}")


class LiveStore:
    """Thread-safe background poller keeping UI input & spinner lag-free."""

    def __init__(self, client: CanopyClient, interval_s: float = 5.0) -> None:
        self.client = client
        self.interval_s = interval_s
        self.lock = threading.Lock()
        self.state: dict[str, Any] | None = None
        self.traffic: dict[str, Any] | None = None
        self.backups: dict[str, Any] | None = None
        self.history_cache: dict[tuple[str, str], dict[str, Any]] = {}
        self.last_ok_at: float = 0.0
        self.last_error: str | None = None
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._fast_traffic = False
        self._fast_backups = False

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def trigger_refresh(self) -> None:
        self._wake.set()

    def set_fast_modes(self, traffic: bool, backups: bool) -> None:
        with self.lock:
            self._fast_traffic = traffic
            self._fast_backups = backups

    def fetch_once(self) -> None:
        try:
            st = self.client.get_state()
            with self.lock:
                self.state = st
                if isinstance(st.get("traffic"), dict):
                    self.traffic = st["traffic"]
                self.last_ok_at = time.time()
                self.last_error = None
        except Exception as exc:
            with self.lock:
                self.last_error = str(exc)

    def fetch_backups_async(self) -> None:
        def _run() -> None:
            try:
                bk = self.client.get_backups()
                with self.lock:
                    self.backups = bk
            except Exception as exc:
                with self.lock:
                    self.last_error = str(exc)

        threading.Thread(target=_run, daemon=True).start()

    def fetch_history_async(self, keys: list[str], range_val: str) -> None:
        def _run() -> None:
            for k in keys:
                try:
                    data = self.client.get_history(k, range_val)
                    with self.lock:
                        self.history_cache[(k, range_val)] = data
                except Exception:
                    pass

        threading.Thread(target=_run, daemon=True).start()

    def is_stale(self) -> bool:
        with self.lock:
            if self.last_error:
                return True
            if self.last_ok_at == 0.0:
                return False
            return (time.time() - self.last_ok_at) > 15.0

    def _loop(self) -> None:
        last_state = 0.0
        last_fast = 0.0
        while not self._stop.is_set():
            now = time.time()
            if now - last_state >= self.interval_s or self._wake.is_set():
                self._wake.clear()
                self.fetch_once()
                last_state = time.time()

            with self.lock:
                ft = self._fast_traffic or bool((self.traffic or {}).get("active"))
                fb = self._fast_backups or bool((self.backups or {}).get("batch_running"))

            if (ft or fb) and (time.time() - last_fast >= 2.0):
                last_fast = time.time()
                if ft:
                    try:
                        tr = self.client.get_traffic()
                        with self.lock:
                            self.traffic = tr
                    except Exception:
                        pass
                if fb:
                    try:
                        bk = self.client.get_backups()
                        with self.lock:
                            self.backups = bk
                    except Exception:
                        pass

            self._wake.wait(timeout=0.5)
