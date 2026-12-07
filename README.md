# Lab VPN

A standalone macOS 13+ menu bar app for managing Homebrew WireGuard tunnels, with optional password-free controls and automatic integration with `dotfiles` (`~/.config/dotfiles/profile` and `doctor.d/`).

## Quick Install

```bash
git clone https://github.com/gmarques-x/lab-vpn.git ~/Developer/lab-vpn
cd ~/Developer/lab-vpn
./install.sh
```

The installer launches the interactive **Zen TUI** (with automatic plain-CLI fallback when non-interactive or when `--plain` is passed):
1. Checks and installs `wireguard-tools` via Homebrew if missing.
2. Builds `dist/Lab VPN.app` (`./build.sh`) and verifies `codesign --verify --strict`.
3. Atomically stages and installs `Lab VPN.app` into `~/Applications/Lab VPN.app` (backing up any previous version).
4. Registers `~/.config/dotfiles/doctor.d/lab-vpn` so `dots-doctor` automatically checks Lab VPN health.
5. Installs self-contained `home-lab-cli` (24-bit dotfiles TUI) and `home-lab-web` (default browser launcher) into `~/.local/bin` — zero dependency on any other repository.
6. Displays highlighted manual steps remaining (enabling Password-Free Controls and restoring your encrypted tunnel backup).

### Installer Options

```bash
./install.sh                         # Interactive Zen TUI install into ~/Applications
./install.sh --plain                 # Plain line-by-line CLI output
./install.sh --non-interactive       # Unattended install (no prompts)
./install.sh --apps-dir /path/to/dir # Custom Applications target directory
./install.sh --uninstall             # Remove ~/Applications/Lab VPN.app, home-lab CLI links, and doctor.d symlink
```

## Setup & Daily Use

1. Open **Lab VPN.app** — a shield icon appears in the menu bar.
2. **Restore an encrypted backup (recommended):** Choose **Manage Profiles… → Add → Restore Home Lab Backup…**. Lab VPN automatically opens your cloud backup folder by checking:
   1. `CLOUD_ROOT/lab-vpn` from `~/.config/dotfiles/profile` (if present)
   2. `~/My Drive/lab-vpn`
   3. `~/Google Drive/My Drive/lab-vpn`
   4. `~/OneDrive/lab-vpn`
   5. `~` (fallback)
3. **Or create a new profile:** Choose **Manage Profiles… → Add → Home Lab** (or **Empty Profile** / **Import WireGuard File…**), fill in your server `PublicKey`, `Endpoint`, `Address`, and `AllowedIPs`, save, and choose **Copy Public Key** to register the client peer on your WireGuard server.
4. Click **Connect** to bring up the tunnel and **Disconnect** to stop it. Quitting the app leaves an active tunnel running until you disconnect it.

Profiles are stored in the macOS Keychain. `Configuration.validate` allows standard WireGuard interface/peer fields (including multiple peers) and rejects shell-execution hooks (`PreUp`, `PostUp`, `PreDown`, `PostDown`) and routing overrides (`Table`, `SaveConfig`). During connection, `wg-quick` reads a temporary root-owned `0600` config that is deleted immediately afterward.

## Password-Free Controls

Choose **Enable Password-Free Controls…** from the menu bar shield and approve the one-time macOS administrator prompt. This installs a root-owned `launchd` helper (`/Library/PrivilegedHelperTools/com.gmarques.lab-vpn`) along with bundled copies of `wg`, `wg-quick`, `wireguard-go`, and `bash`. The helper only accepts validated tunnel requests over its local Unix socket from the installing macOS UID.

> **Note:** The helper keeps the WireGuard tool binaries bundled at setup time. Re-run `./install.sh` and re-enable the helper if you want it to pick up newer Homebrew WireGuard releases.

## Health Check & Development

```bash
./test.sh                                      # Run Swift unit tests
./build.sh                                     # Build & ad-hoc sign dist/Lab VPN.app
codesign --verify --strict "dist/Lab VPN.app"  # Verify bundle signature
./bin/lab-vpn-doctor                           # Run standalone health check
```

## Home Lab CLI & Web Launcher

`./install.sh` also installs two self-contained commands into `~/.local/bin`:

- **`home-lab-cli`** — zero-dependency Python 3 24-bit TUI for `/map/api/*` telemetry (`home-lab-cli status`, `home-lab-cli --mock`, `home-lab-cli --read-only`, `home-lab-cli --configure http://<host>/map/`)
- **`home-lab-web`** — opens the web dashboard in your default browser (`--url`, `--print`, `--configure`)

Both commands read your dashboard URL without storing any private LAN IP in Git, checking in order:
1. `--url <URL>`
2. `$HOME_LAB_URL` / `$HOME_LAB_WEB_URL`
3. `~/.config/lab-vpn/config` (`DASHBOARD_URL=...`)
4. `<Cloud>/lab-vpn/dashboard.conf` (alongside your encrypted VPN backup)
5. Interactive one-time prompt saved to `~/.config/lab-vpn/config`
