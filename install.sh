#!/usr/bin/env bash
# Standalone Zen TUI installer for Lab VPN (macOS WireGuard menu bar app).
#
# Usage:
#   ./install.sh [OPTIONS] [APPS_DIR [BACKUP_DIR]]
#
# Options:
#   --plain               Classic line-by-line CLI output (skip Zen TUI)
#   --non-interactive     Run unattended without prompts or Zen TUI
#   --apps-dir DIR        Target Applications directory (default: ~/Applications)
#   --backup-dir DIR      Backup directory for replaced app bundles
#   --uninstall           Remove Lab VPN.app and doctor.d registration
#   --demo                Preview the Zen TUI without modifying the system
#   --worker              Internal flag used when launched by bin/install-tui.py
#   -h, --help            Show this help

set -uo pipefail
export HOMEBREW_NO_ENV_HINTS=1
export HOMEBREW_NO_ANALYTICS=1

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_NAME="Lab VPN.app"

usage() {
  cat <<'EOF'
Usage: install.sh [OPTIONS] [APPS_DIR [BACKUP_DIR]]

Standalone installer for Lab VPN (macOS WireGuard menu bar app).

Options:
  --plain               Classic line-by-line output instead of the Zen TUI
  --non-interactive     Run without prompts (plain CLI output)
  --apps-dir DIR        Target Applications directory (default: ~/Applications)
  --backup-dir DIR      Backup directory for replaced app bundles
  --uninstall           Remove Lab VPN.app, home-lab CLI links, and doctor.d registration
  --demo                Preview the Zen TUI without modifying the system
  -h, --help            Show this help

Environment variables:
  LAB_VPN_APPS_DIR        Default target Applications directory
  LAB_VPN_PLAIN=1         Disable the Zen TUI
  LAB_VPN_NONINTERACTIVE=1 Run without prompts
  HOME_LAB_REPO           Path to companion home-lab checkout (default: sibling/~/Developer/home-lab)
  HOME_LAB_REPO_URL       Git URL used to clone home-lab when missing
EOF
}

PLAIN_FLAG=0
NONINTERACTIVE=0
WORKER_FLAG=0
UNINSTALL_FLAG=0
DEMO_FLAG=0
APPS_DIR="${LAB_VPN_APPS_DIR:-}"
BACKUP_DIR=""
PASS_ARGS=()
POSITIONAL=()

while [ "$#" -gt 0 ]; do
  case "$1" in
    -h|--help) usage; exit 0 ;;
    --plain) PLAIN_FLAG=1 ;;
    --non-interactive) NONINTERACTIVE=1; PLAIN_FLAG=1 ;;
    --worker) WORKER_FLAG=1 ;;
    --uninstall) UNINSTALL_FLAG=1; PASS_ARGS+=("$1") ;;
    --demo) DEMO_FLAG=1 ;;
    --apps-dir)
      [ "$#" -ge 2 ] || { printf 'Missing argument for --apps-dir\n' >&2; exit 2; }
      APPS_DIR="$2"
      PASS_ARGS+=("$1" "$2")
      shift
      ;;
    --apps-dir=*)
      APPS_DIR="${1#--apps-dir=}"
      PASS_ARGS+=("$1")
      ;;
    --backup-dir)
      [ "$#" -ge 2 ] || { printf 'Missing argument for --backup-dir\n' >&2; exit 2; }
      BACKUP_DIR="$2"
      PASS_ARGS+=("$1" "$2")
      shift
      ;;
    --backup-dir=*)
      BACKUP_DIR="${1#--backup-dir=}"
      PASS_ARGS+=("$1")
      ;;
    --)
      shift
      while [ "$#" -gt 0 ]; do
        POSITIONAL+=("$1")
        PASS_ARGS+=("$1")
        shift
      done
      break
      ;;
    -*)
      printf 'Unknown option: %s\n' "$1" >&2
      usage >&2
      exit 2
      ;;
    *)
      POSITIONAL+=("$1")
      PASS_ARGS+=("$1")
      ;;
  esac
  shift
done

if [ "${#POSITIONAL[@]}" -ge 1 ] && [ -z "$APPS_DIR" ]; then
  APPS_DIR="${POSITIONAL[0]}"
fi
if [ "${#POSITIONAL[@]}" -ge 2 ] && [ -z "$BACKUP_DIR" ]; then
  BACKUP_DIR="${POSITIONAL[1]}"
fi

if [ "$DEMO_FLAG" = 1 ]; then
  command -v python3 >/dev/null 2>&1 || { printf 'python3 is required for --demo\n' >&2; exit 1; }
  exec python3 "$REPO_DIR/bin/install-tui.py" \
    --title "lab-vpn" \
    --subtitle "macOS WireGuard Menu Bar App" \
    --log-name "lab-vpn" \
    --demo
fi

# Auto-launch the Zen TUI for interactive sessions unless disabled.
if [ "$WORKER_FLAG" = 0 ] && [ "$PLAIN_FLAG" = 0 ] && [ "$NONINTERACTIVE" = 0 ] && \
   [ -z "${LAB_VPN_PLAIN:-}" ] && [ -z "${LAB_VPN_NONINTERACTIVE:-}" ] && \
   [ -t 1 ] && (: </dev/tty) 2>/dev/null && \
   command -v python3 >/dev/null 2>&1 && [ -f "$REPO_DIR/bin/install-tui.py" ]; then
  if [ "${#PASS_ARGS[@]}" -gt 0 ]; then
    exec python3 "$REPO_DIR/bin/install-tui.py" \
      --title "lab-vpn" \
      --subtitle "macOS WireGuard Menu Bar App" \
      --log-name "lab-vpn" \
      --worker "$REPO_DIR/install.sh" \
      "${PASS_ARGS[@]}"
  else
    exec python3 "$REPO_DIR/bin/install-tui.py" \
      --title "lab-vpn" \
      --subtitle "macOS WireGuard Menu Bar App" \
      --log-name "lab-vpn" \
      --worker "$REPO_DIR/install.sh"
  fi
fi

CONFIG="${XDG_CONFIG_HOME:-$HOME/.config}"
XSTATE="${XDG_STATE_HOME:-$HOME/.local/state}"
STATE="$XSTATE/lab-vpn"
[ -n "$APPS_DIR" ] || APPS_DIR="$HOME/Applications"
[ -n "$BACKUP_DIR" ] || BACKUP_DIR="$STATE/backup/$(date +%Y%m%d-%H%M%S)"
DOCTOR_DIR="$CONFIG/dotfiles/doctor.d"
DOCTOR_LINK="$DOCTOR_DIR/lab-vpn"
DOCTOR_SRC="$REPO_DIR/bin/lab-vpn-doctor"
HELPER_SOCKET="${LAB_VPN_HELPER_SOCKET:-/Library/PrivilegedHelperTools/com.gmarques.lab-vpn/control.sock}"

# ---------------------------------------------------------------- TUI protocol

EVENT_FD="${TUI_EVENT_FD:-${DOTFILES_EVENT_FD:-}}"
REPLY_FD="${TUI_REPLY_FD:-${DOTFILES_REPLY_FD:-}}"
TUI_MODE=0
if [ "$WORKER_FLAG" = 1 ] && [ -n "$EVENT_FD" ] && [ -n "$REPLY_FD" ]; then
  case "$EVENT_FD:$REPLY_FD" in
    *[!0-9:]*) ;;
    *) TUI_MODE=1 ;;
  esac
fi

if [ -t 1 ] && [ "$TUI_MODE" = 0 ]; then
  B=$'\033[1m' DIM=$'\033[2m' G=$'\033[32m' Y=$'\033[33m' R=$'\033[31m' C=$'\033[36m' N=$'\033[0m'
else
  B="" DIM="" G="" Y="" R="" C="" N=""
fi

MANUAL_ACTIONS=()
USED_BACKUP=""

pretty() { printf '%s' "${1/#"$HOME"/\~}"; }

json_esc() {
  local s="$1"
  s="${s//\\/\\\\}"
  s="${s//\"/\\\"}"
  s="${s//$'\t'/\\t}"
  s="${s//$'\r'/\\r}"
  s="${s//$'\n'/\\n}"
  printf '%s' "$s"
}

emit() {
  [ "$TUI_MODE" = 1 ] || return 0
  eval "printf '%s\n' \"\$1\" >&$EVENT_FD"
}

tui_init() {
  local title="$1" subtitle="$2"
  shift 2
  if [ "$TUI_MODE" = 1 ]; then
    local steps_json="" sep="" s=""
    for s in "$@"; do
      steps_json+="${sep}\"$(json_esc "$s")\""
      sep=","
    done
    emit "{\"type\":\"init\",\"title\":\"$(json_esc "$title")\",\"subtitle\":\"$(json_esc "$subtitle")\",\"steps\":[${steps_json}]}"
  else
    printf '%s%s%s  %s%s%s\n' "$B" "$title" "$N" "$DIM" "$subtitle" "$N"
  fi
}

tui_step() {
  local idx="$1" title="$2"
  if [ "$TUI_MODE" = 1 ]; then
    emit "{\"type\":\"step\",\"index\":${idx},\"title\":\"$(json_esc "$title")\"}"
  else
    printf '\n%s[%d] %s%s\n' "$B$C" "$((idx + 1))" "$title" "$N"
  fi
}

tui_task_start() {
  if [ "$TUI_MODE" = 1 ]; then
    emit "{\"type\":\"task_start\",\"name\":\"$(json_esc "$1")\"}"
  else
    printf '  %s·%s %s\n' "$DIM" "$N" "$1"
  fi
}

tui_task_done() {
  local name="$1" note="${2:-}"
  if [ "$TUI_MODE" = 1 ]; then
    emit "{\"type\":\"task_done\",\"name\":\"$(json_esc "$name")\",\"note\":\"$(json_esc "$note")\"}"
  else
    if [ -n "$note" ]; then
      printf '  %s✓%s %s (%s)\n' "$G" "$N" "$name" "$note"
    else
      printf '  %s✓%s %s\n' "$G" "$N" "$name"
    fi
  fi
}

tui_task_warn() {
  local name="$1" note="${2:-}"
  if [ "$TUI_MODE" = 1 ]; then
    emit "{\"type\":\"task_warn\",\"name\":\"$(json_esc "$name")\",\"note\":\"$(json_esc "$note")\"}"
  else
    if [ -n "$note" ]; then
      printf '  %s!%s %s: %s\n' "$Y" "$N" "$name" "$note"
    else
      printf '  %s!%s %s\n' "$Y" "$N" "$name"
    fi
  fi
}

tui_task_skip() {
  local name="$1"
  if [ "$TUI_MODE" = 1 ]; then
    emit "{\"type\":\"task_skip\",\"name\":\"$(json_esc "$name")\"}"
  else
    printf '  %s-%s %s (skipped)\n' "$DIM" "$N" "$name"
  fi
}

tui_detail() {
  if [ "$TUI_MODE" = 1 ]; then
    emit "{\"type\":\"detail\",\"text\":\"$(json_esc "$1")\"}"
  fi
}

tui_manual_action() {
  local title="$1" verify="$2"
  shift 2
  local steps_json="" sep="" s=""
  for s in "$@"; do
    steps_json+="${sep}\"$(json_esc "$s")\""
    sep=","
  done
  local payload="{\"type\":\"manual_action\",\"title\":\"$(json_esc "$title")\",\"steps\":[${steps_json}],\"verify\":\"$(json_esc "$verify")\"}"
  MANUAL_ACTIONS+=("$payload")
  if [ "$TUI_MODE" = 1 ]; then
    emit "$payload"
  fi
}

print_plain_manual_box() {
  [ "${#MANUAL_ACTIONS[@]}" -gt 0 ] || return 0
  if command -v python3 >/dev/null 2>&1 && [ -f "$REPO_DIR/bin/install-tui.py" ]; then
    printf '%s\n' "${MANUAL_ACTIONS[@]}" | python3 "$REPO_DIR/bin/install-tui.py" --print-manual-box
    return 0
  fi
  printf '\n%s┏━━ ▲ Manual Steps Remaining ━━━━━━━━━━━━━━━━━━━━━━━━━━━━┓%s\n' "$B$Y" "$N"
  local i=1 item=""
  for item in "${MANUAL_ACTIONS[@]}"; do
    printf '%s┃%s %d. %s\n' "$Y" "$N" "$i" "$item"
    i=$((i + 1))
  done
  printf '%s┗━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┛%s\n' "$B$Y" "$N"
}

die() {
  local msg="$1"
  if [ "$TUI_MODE" = 1 ]; then
    emit "{\"type\":\"fail\",\"msg\":\"$(json_esc "$msg")\"}"
  else
    printf '\n%s✗ %s%s\n' "$B$R" "$msg" "$N" >&2
  fi
  exit 1
}

tui_done() {
  local next_msg="$1"
  if [ "$TUI_MODE" = 1 ]; then
    emit "{\"type\":\"done\",\"backup\":\"$(json_esc "$USED_BACKUP")\",\"next\":\"$(json_esc "$next_msg")\",\"reboot\":false}"
  else
    print_plain_manual_box
    if [ -n "$USED_BACKUP" ]; then
      printf '\n%sBackup saved to:%s %s\n' "$DIM" "$N" "$(pretty "$USED_BACKUP")"
    fi
    printf '\n%s%s%s\n' "$G$B" "$next_msg" "$N"
  fi
}

# ---------------------------------------------------------------- Helpers

find_bin() {
  local name="$1"
  if command -v "$name" >/dev/null 2>&1; then
    command -v "$name"
    return 0
  fi
  for candidate in "/opt/homebrew/bin/$name" "/usr/local/bin/$name"; do
    if [ -x "$candidate" ]; then
      printf '%s' "$candidate"
      return 0
    fi
  done
  return 1
}

read_profile_cloud_root() {
  local profile="$CONFIG/dotfiles/profile"
  [ -r "$profile" ] || return 1
  local raw="" line="" val=""
  while IFS= read -r raw || [ -n "$raw" ]; do
    line="${raw#"${raw%%[![:space:]]*}"}"
    [ -z "$line" ] && continue
    case "$line" in
      \#*) continue ;;
      export\ *) line="${line#export }" ; line="${line#"${line%%[![:space:]]*}"}" ;;
    esac
    case "$line" in
      CLOUD_ROOT=*)
        val="${line#CLOUD_ROOT=}"
        val="${val#"${val%%[![:space:]]*}"}"
        val="${val%"${val##*[![:space:]]}"}"
        local single=0
        case "$val" in
          \"*\") val="${val#\"}"; val="${val%\"}" ;;
          \'*\') val="${val#\'}"; val="${val%\'}"; single=1 ;;
        esac
        if [ "$single" = 0 ]; then
          val="${val//\$\{HOME\}/$HOME}"
          val="${val//\$HOME/$HOME}"
        fi
        case "$val" in
          "~") val="$HOME" ;;
          "~/"*) val="$HOME/${val#\~/}" ;;
        esac
        if [ -n "$val" ]; then
          printf '%s' "$val"
          return 0
        fi
        ;;
    esac
  done < "$profile"
  return 1
}

resolve_backup_dir() {
  local cloud_root=""
  local candidates=()
  if cloud_root="$(read_profile_cloud_root 2>/dev/null)"; then
    candidates+=("$cloud_root/lab-vpn")
  fi
  candidates+=(
    "$HOME/My Drive/lab-vpn"
    "$HOME/Google Drive/My Drive/lab-vpn"
    "$HOME/OneDrive/lab-vpn"
  )
  local candidate=""
  for candidate in "${candidates[@]}"; do
    if [ -d "$candidate" ]; then
      printf '%s' "$candidate"
      return 0
    fi
  done
  return 1
}

resolve_home_lab_repo() {
  local candidates=()
  if [ -n "${HOME_LAB_REPO:-}" ]; then
    candidates+=("$HOME_LAB_REPO")
  else
    candidates+=(
      "$(dirname "$REPO_DIR")/home-lab"
      "$HOME/Developer/home-lab"
    )
  fi
  local candidate=""
  for candidate in "${candidates[@]}"; do
    if [ -x "$candidate/cli/install.sh" ] || [ -f "$candidate/cli/install.sh" ]; then
      printf '%s' "$candidate"
      return 0
    fi
  done
  return 1
}

resolve_home_lab_clone_url() {
  if [ -n "${HOME_LAB_REPO_URL:-}" ]; then
    printf '%s' "$HOME_LAB_REPO_URL"
    return 0
  fi
  local origin=""
  origin="$(git -C "$REPO_DIR" remote get-url origin 2>/dev/null || true)"
  if [ -n "$origin" ]; then
    case "$origin" in
      */lab-vpn.git) printf '%s' "${origin%/lab-vpn.git}/home-lab.git"; return 0 ;;
      */lab-vpn)     printf '%s' "${origin%/lab-vpn}/home-lab"; return 0 ;;
    esac
  fi
  printf '%s' "https://github.com/gmarques-x/home-lab.git"
}

# ---------------------------------------------------------------- Uninstall

run_uninstall() {
  tui_init "lab-vpn" "Uninstall Lab VPN" "Remove App" "Remove Doctor Hook" "Remove Home Lab CLI"

  tui_step 0 "Remove App"
  local destination="$APPS_DIR/$APP_NAME"
  if [ -e "$destination" ] || [ -L "$destination" ]; then
    tui_task_start "Removing $(pretty "$destination")"
    rm -rf "$destination" || die "Could not remove $destination"
    tui_task_done "Removed Lab VPN.app" "$(pretty "$destination")"
  else
    tui_task_skip "$(pretty "$destination") not installed"
  fi

  tui_step 1 "Remove Doctor Hook"
  if [ -L "$DOCTOR_LINK" ]; then
    local target=""
    target="$(readlink "$DOCTOR_LINK" 2>/dev/null || true)"
    if [ "$target" = "$DOCTOR_SRC" ] || [ "$DOCTOR_LINK" -ef "$DOCTOR_SRC" ]; then
      rm -f "$DOCTOR_LINK" || die "Could not remove $DOCTOR_LINK"
      tui_task_done "Removed doctor.d/lab-vpn" "$(pretty "$DOCTOR_LINK")"
    else
      tui_task_warn "doctor.d/lab-vpn points elsewhere ($target)" "left untouched"
    fi
  elif [ -e "$DOCTOR_LINK" ]; then
    tui_task_warn "doctor.d/lab-vpn is not a symlink" "left untouched"
  else
    tui_task_skip "doctor.d/lab-vpn not registered"
  fi

  tui_step 2 "Remove Home Lab CLI"
  local bin_dir="$HOME/.local/bin" cmd="" link_path="" link_target=""
  for cmd in home-lab-cli home-lab-web; do
    link_path="$bin_dir/$cmd"
    if [ -L "$link_path" ]; then
      link_target="$(readlink "$link_path" 2>/dev/null || true)"
      case "$link_target" in
        */home-lab/cli/"$cmd")
          rm -f "$link_path" || die "Could not remove $link_path"
          tui_task_done "Removed $cmd" "$(pretty "$link_path")"
          ;;
        *)
          tui_task_warn "$cmd points elsewhere ($link_target)" "left untouched"
          ;;
      esac
    elif [ -e "$link_path" ]; then
      tui_task_warn "$cmd is not a symlink" "left untouched"
    else
      tui_task_skip "$cmd not installed"
    fi
  done

  local helper_dir="${LAB_VPN_HELPER_DIR:-$(dirname "$HELPER_SOCKET")}"
  if [ -e "$HELPER_SOCKET" ] || [ -d "$helper_dir" ]; then
    tui_manual_action \
      "Optional: remove root-owned Lab VPN helper daemon" \
      "ls /Library/PrivilegedHelperTools/com.gmarques.lab-vpn" \
      "sudo launchctl bootout system/com.gmarques.lab-vpn" \
      "sudo rm -rf /Library/PrivilegedHelperTools/com.gmarques.lab-vpn /Library/LaunchDaemons/com.gmarques.lab-vpn.plist"
  fi

  tui_done "Lab VPN uninstalled (Keychain profiles were kept)."
}

# ---------------------------------------------------------------- Install

run_install() {
  tui_init "lab-vpn" "macOS WireGuard Menu Bar App" \
    "WireGuard Tools" \
    "Build & Sign" \
    "Install App" \
    "Doctor Hook" \
    "Home Lab CLI" \
    "Cloud Backup & Summary"

  # Step 0: Ensure wireguard-tools is installed
  tui_step 0 "WireGuard Tools"
  local missing_tools=() tool=""
  for tool in wg wg-quick wireguard-go; do
    if ! find_bin "$tool" >/dev/null 2>&1; then
      missing_tools+=("$tool")
    fi
  done

  if [ "${#missing_tools[@]}" -eq 0 ]; then
    tui_task_done "wireguard-tools" "wg, wg-quick, wireguard-go available"
  else
    local brew_bin=""
    brew_bin="$(find_bin brew 2>/dev/null || true)"
    [ -n "$brew_bin" ] || die "Missing wireguard-tools (${missing_tools[*]}) and Homebrew is not installed."
    tui_task_start "Installing wireguard-tools via Homebrew"
    tui_detail "Running: $brew_bin install wireguard-tools"
    if ! "$brew_bin" install wireguard-tools >/dev/null 2>&1; then
      die "Homebrew failed to install wireguard-tools."
    fi
    for tool in wg wg-quick wireguard-go; do
      find_bin "$tool" >/dev/null 2>&1 || die "$tool is still missing after installing wireguard-tools."
    done
    tui_task_done "wireguard-tools installed" "via Homebrew"
  fi

  # Step 1: Build and verify code signature
  tui_step 1 "Build & Sign"
  tui_task_start "Building dist/$APP_NAME"
  local build_log=""
  build_log="$(mktemp "${TMPDIR:-/tmp}/lab-vpn-build.XXXXXXXX")"
  if ! "$REPO_DIR/build.sh" >"$build_log" 2>&1; then
    local tail_err=""
    tail_err="$(tail -n 5 "$build_log" | tr '\n' ' ')"
    rm -f "$build_log"
    die "build.sh failed: $tail_err"
  fi
  rm -f "$build_log"
  tui_task_done "Built dist/$APP_NAME"

  local source="$REPO_DIR/dist/$APP_NAME"
  tui_task_start "Verifying code signature"
  if ! /usr/bin/codesign --verify --strict "$source" >/dev/null 2>&1; then
    die "codesign --verify --strict failed for $source"
  fi
  tui_task_done "Verified code signature" "codesign --verify --strict"

  # Step 2: Atomic stage and install into target Applications directory
  tui_step 2 "Install App"
  local destination="$APPS_DIR/$APP_NAME"
  if [ ! -L "$destination" ] && [ -d "$destination" ] && \
     /usr/bin/diff -qr "$source" "$destination" >/dev/null 2>&1 && \
     /usr/bin/codesign --verify --strict "$destination" >/dev/null 2>&1; then
    tui_task_done "$APP_NAME" "already up to date in $(pretty "$APPS_DIR")"
  else
    tui_task_start "Staging $APP_NAME into $(pretty "$APPS_DIR")"
    mkdir -p "$APPS_DIR" || die "Could not create $APPS_DIR"
    local stage=""
    stage="$(mktemp -d "$APPS_DIR/.lab-vpn.XXXXXXXX")" || die "Could not create staging directory"
    trap '/bin/rm -rf "$stage"' EXIT

    /usr/bin/ditto "$source" "$stage/$APP_NAME" || die "Failed to copy $APP_NAME into staging directory"
    /usr/bin/codesign --verify --strict "$stage/$APP_NAME" >/dev/null 2>&1 || die "Staged $APP_NAME failed signature verification"

    local previous=""
    if [ -e "$destination" ] || [ -L "$destination" ]; then
      mkdir -p "$BACKUP_DIR" || die "Could not create backup directory $BACKUP_DIR"
      previous="$(mktemp -d "$BACKUP_DIR/lab-vpn.XXXXXXXX")/$APP_NAME"
      mv "$destination" "$previous" || die "Could not back up existing $destination"
      USED_BACKUP="$BACKUP_DIR"
    fi

    if ! mv "$stage/$APP_NAME" "$destination"; then
      if [ -n "$previous" ] && [ -e "$previous" ]; then
        mv "$previous" "$destination" >/dev/null 2>&1 || true
      fi
      die "Could not move staged $APP_NAME to $destination"
    fi
    /bin/rm -rf "$stage"
    trap - EXIT
    tui_task_done "Installed $APP_NAME" "$(pretty "$destination")"
  fi

  # Step 3: Register dotfiles doctor.d health check
  tui_step 3 "Doctor Hook"
  mkdir -p "$DOCTOR_DIR" || die "Could not create $DOCTOR_DIR"
  chmod +x "$DOCTOR_SRC" 2>/dev/null || true
  if [ -L "$DOCTOR_LINK" ] && [ "$DOCTOR_LINK" -ef "$DOCTOR_SRC" ]; then
    tui_task_done "doctor.d/lab-vpn" "already registered"
  else
    if [ -e "$DOCTOR_LINK" ] || [ -L "$DOCTOR_LINK" ]; then
      mkdir -p "$BACKUP_DIR" || die "Could not create backup directory $BACKUP_DIR"
      mv "$DOCTOR_LINK" "$BACKUP_DIR/doctor.d-lab-vpn" || die "Could not back up existing $DOCTOR_LINK"
      USED_BACKUP="$BACKUP_DIR"
    fi
    ln -s "$DOCTOR_SRC" "$DOCTOR_LINK" || die "Could not link $DOCTOR_LINK -> $DOCTOR_SRC"
    tui_task_done "Registered doctor.d/lab-vpn" "$(pretty "$DOCTOR_LINK")"
  fi

  # Step 4: Install companion home-lab-cli and home-lab-web launchers
  tui_step 4 "Home Lab CLI"
  local home_lab_repo=""
  if home_lab_repo="$(resolve_home_lab_repo 2>/dev/null)"; then
    tui_task_start "Installing home-lab-cli & home-lab-web"
    if bash "$home_lab_repo/cli/install.sh" >/dev/null 2>&1; then
      tui_task_done "Installed home-lab-cli & home-lab-web" "$(pretty "$HOME/.local/bin")"
    else
      tui_task_warn "home-lab CLI installer failed" "$(pretty "$home_lab_repo/cli/install.sh")"
    fi
  elif [ "${LAB_VPN_SKIP_HOME_LAB_CLONE:-0}" = "1" ]; then
    tui_task_skip "home-lab repo not found (clone skipped)"
  elif command -v git >/dev/null 2>&1; then
    local clone_url="" clone_dest=""
    clone_url="$(resolve_home_lab_clone_url)"
    clone_dest="${HOME_LAB_REPO:-$HOME/Developer/home-lab}"
    tui_task_start "Cloning companion home-lab repo"
    tui_detail "Running: git clone --depth 1 $clone_url $clone_dest"
    if [ ! -e "$clone_dest" ] && mkdir -p "$(dirname "$clone_dest")" && \
       git clone --depth 1 "$clone_url" "$clone_dest" >/dev/null 2>&1 && \
       [ -f "$clone_dest/cli/install.sh" ] && \
       bash "$clone_dest/cli/install.sh" >/dev/null 2>&1; then
      tui_task_done "Installed home-lab-cli & home-lab-web" "$(pretty "$HOME/.local/bin")"
    else
      tui_task_warn "Could not install home-lab CLI automatically" "clone home-lab and run cli/install.sh"
    fi
  else
    tui_task_warn "home-lab repo not found and git is unavailable" "run home-lab/cli/install.sh manually"
  fi

  # Step 5: Cloud backup check & manual actions
  tui_step 5 "Cloud Backup & Summary"
  local backup_display="<Cloud>/lab-vpn"
  local detected_backup=""
  if detected_backup="$(resolve_backup_dir 2>/dev/null)"; then
    backup_display="$(pretty "$detected_backup")"
    local enc_count=0 f=""
    for f in "$detected_backup"/*.enc; do
      [ -e "$f" ] && enc_count=$((enc_count + 1))
    done
    if [ "$enc_count" -gt 0 ]; then
      tui_task_done "Cloud backup folder ready" "$backup_display ($enc_count .enc file(s))"
    else
      tui_task_warn "Cloud backup folder has no .enc files yet" "$backup_display"
    fi
  else
    tui_task_warn "Cloud backup folder not found yet" "expected <Cloud>/lab-vpn (Google Drive Mirror or OneDrive)"
  fi

  local pretty_app
  pretty_app="$(pretty "$destination")"

  tui_manual_action \
    "Enable Password-Free Controls in Lab VPN" \
    "$(pretty "$DOCTOR_SRC")" \
    "Open $pretty_app (shield icon appears in the menu bar)" \
    "Click 'Enable Password-Free Controls…' and approve the macOS administrator prompt"

  tui_manual_action \
    "Restore encrypted WireGuard configuration" \
    "$(pretty "$DOCTOR_SRC")" \
    "Click the Lab VPN shield -> Manage Profiles… -> Add -> Restore Home Lab Backup…" \
    "Select your encrypted backup in $backup_display and enter your backup passphrase" \
    "Click Save Profile, then Connect to verify the tunnel"

  tui_done "Lab VPN installed at $pretty_app. Run $(pretty "$DOCTOR_SRC") to verify."
}

if [ "$UNINSTALL_FLAG" = 1 ]; then
  run_uninstall
else
  run_install
fi
