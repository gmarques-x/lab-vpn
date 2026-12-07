"""Dashboard URL configuration resolver for home-lab-cli and home-lab-web.

Resolution order (zero hardcoded LAN IPs in Git):
  1. Explicit --url CLI argument
  2. Environment variables ($HOME_LAB_WEB_URL / $HOME_LAB_URL)
  3. Local config: $XDG_CONFIG_HOME/lab-vpn/config (default ~/.config/lab-vpn/config)
  4. Cloud config: <Cloud>/lab-vpn/dashboard.conf (via ~/.config/dotfiles/profile CLOUD_ROOT,
     ~/My Drive/lab-vpn, ~/Google Drive/My Drive/lab-vpn, or ~/OneDrive/lab-vpn)
  5. Interactive first-run prompt (when stdin is a TTY), saved to ~/.config/lab-vpn/config
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from urllib.parse import urlparse


def _unquote(val: str) -> str:
    val = val.strip()
    if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
        return val[1:-1]
    return val


def _expand_path(val: str, expand_vars: bool = True) -> str:
    if expand_vars:
        home = str(Path.home())
        val = val.replace("${HOME}", home).replace("$HOME", home)
    if val == "~":
        return str(Path.home())
    if val.startswith("~/"):
        return str(Path.home() / val[2:])
    return val


def _parse_kv_file(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not path.is_file():
        return out
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return out
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        v = v.strip()
        single = len(v) >= 2 and v[0] == "'" and v[-1] == "'"
        v = _unquote(v)
        if not single:
            v = _expand_path(v, expand_vars=True)
        if k:
            out[k] = v
    return out


def local_config_path() -> Path:
    cfg = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
    return cfg / "lab-vpn" / "config"


def cloud_lab_vpn_dir() -> Path | None:
    cfg = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
    profile = cfg / "dotfiles" / "profile"
    candidates: list[Path] = []
    kv = _parse_kv_file(profile)
    cloud_root = kv.get("CLOUD_ROOT", "").strip()
    if cloud_root:
        candidates.append(Path(cloud_root) / "lab-vpn")
    home = Path.home()
    candidates.extend(
        [
            home / "My Drive" / "lab-vpn",
            home / "Google Drive" / "My Drive" / "lab-vpn",
            home / "OneDrive" / "lab-vpn",
        ]
    )
    for cand in candidates:
        if cand.is_dir():
            return cand
    return None


def cloud_config_path() -> Path | None:
    d = cloud_lab_vpn_dir()
    return (d / "dashboard.conf") if d is not None else None


def normalize_urls(raw: str) -> tuple[str, str]:
    """Return (web_url, api_base_url) from a user-supplied host or URL.

    Examples:
      'http://198.51.100.10'          -> ('http://198.51.100.10/map/', 'http://198.51.100.10/map/api')
      'http://198.51.100.10/map/'     -> ('http://198.51.100.10/map/', 'http://198.51.100.10/map/api')
      'http://198.51.100.10/map/api'  -> ('http://198.51.100.10/map/', 'http://198.51.100.10/map/api')
      '198.51.100.10'                 -> ('http://198.51.100.10/map/', 'http://198.51.100.10/map/api')
    """
    s = raw.strip()
    if not s:
        raise ValueError("Empty dashboard URL")
    if "://" not in s:
        s = "http://" + s
    parsed = urlparse(s)
    if not parsed.scheme or not parsed.netloc:
        raise ValueError(f"Invalid dashboard URL: {raw!r}")
    origin = f"{parsed.scheme}://{parsed.netloc}"
    path = parsed.path or ""

    if path in ("", "/"):
        web_path = "/map/"
        api_path = "/map/api"
    elif path.rstrip("/").endswith("/api"):
        base = path.rstrip("/")
        api_path = base
        web_path = base[:-4].rstrip("/") + "/"
        if web_path == "//":
            web_path = "/"
    else:
        base = path.rstrip("/")
        web_path = base + "/"
        api_path = base + "/api"

    return origin + web_path, origin + api_path


def find_configured_url(cli_url: str | None = None, prefer_web_env: bool = False) -> tuple[str | None, str]:
    """Locate configured URL without prompting. Returns (raw_url_or_None, source_label)."""
    if cli_url and cli_url.strip():
        return cli_url.strip(), "--url"

    env_order = (
        ("HOME_LAB_WEB_URL", "HOME_LAB_URL")
        if prefer_web_env
        else ("HOME_LAB_URL", "HOME_LAB_WEB_URL")
    )
    for var in env_order:
        val = (os.environ.get(var) or "").strip()
        if val:
            return val, f"${var}"

    local_cfg = local_config_path()
    kv = _parse_kv_file(local_cfg)
    for key in ("DASHBOARD_URL", "HOME_LAB_URL", "HOME_LAB_WEB_URL"):
        if kv.get(key):
            return kv[key], str(local_cfg)

    cloud_cfg = cloud_config_path()
    if cloud_cfg is not None:
        kv = _parse_kv_file(cloud_cfg)
        for key in ("DASHBOARD_URL", "HOME_LAB_URL", "HOME_LAB_WEB_URL"):
            if kv.get(key):
                return kv[key], str(cloud_cfg)

    return None, ""


def save_dashboard_url(web_url: str, also_cloud: bool = False) -> Path:
    """Save DASHBOARD_URL to ~/.config/lab-vpn/config (and optionally <Cloud>/lab-vpn/dashboard.conf)."""
    cfg = local_config_path()
    cfg.parent.mkdir(parents=True, exist_ok=True)
    lines: list[str] = []
    replaced = False
    if cfg.is_file():
        for raw in cfg.read_text(encoding="utf-8").splitlines():
            if raw.strip().startswith("DASHBOARD_URL="):
                lines.append(f"DASHBOARD_URL={web_url}")
                replaced = True
            else:
                lines.append(raw)
    if not replaced:
        if not lines:
            lines.append("# Lab VPN / Home Lab dashboard configuration (local, untracked)")
        lines.append(f"DASHBOARD_URL={web_url}")
    cfg.write_text("\n".join(lines) + "\n", encoding="utf-8")

    if also_cloud:
        ccfg = cloud_config_path()
        if ccfg is not None:
            ccfg.write_text(
                "# Shared Home Lab dashboard URL (synced via Cloud Drive, outside Git)\n"
                f"DASHBOARD_URL={web_url}\n",
                encoding="utf-8",
            )
    return cfg


def resolve_urls(
    cli_url: str | None = None,
    *,
    prefer_web_env: bool = False,
    allow_prompt: bool = True,
) -> tuple[str, str, str]:
    """Resolve (web_url, api_base_url, source), prompting once on TTY if unconfigured."""
    raw, src = find_configured_url(cli_url=cli_url, prefer_web_env=prefer_web_env)
    if raw:
        web_url, api_url = normalize_urls(raw)
        return web_url, api_url, src

    if not allow_prompt or not sys.stdin.isatty():
        cfg = local_config_path()
        raise RuntimeError(
            "Home Lab dashboard URL is not configured.\n"
            "Set it with one of:\n"
            "  • --url http://<host>/map/\n"
            "  • export HOME_LAB_URL=http://<host>/map/\n"
            f"  • echo 'DASHBOARD_URL=http://<host>/map/' > {cfg}\n"
            "  • <Cloud>/lab-vpn/dashboard.conf"
        )

    sys.stderr.write("Home Lab dashboard URL not configured yet.\n")
    sys.stderr.write("Enter dashboard URL (e.g. http://<monitor-ip>/map/): ")
    sys.stderr.flush()
    entered = sys.stdin.readline().strip()
    if not entered:
        raise RuntimeError("Cancelled: no dashboard URL provided.")
    web_url, api_url = normalize_urls(entered)
    saved = save_dashboard_url(web_url, also_cloud=False)
    sys.stderr.write(f"Saved DASHBOARD_URL={web_url} to {saved}\n")
    return web_url, api_url, str(saved)
