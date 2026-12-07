# AGENTS.md — `lab-vpn`

Standalone macOS 13+ Swift/SwiftUI menu bar app for managing Homebrew WireGuard tunnels, with a root-owned launchd helper for password-free tunnel control and a Zen TUI installer that auto-bonds with `dotfiles` via `~/.config/dotfiles/profile` and `~/.config/dotfiles/doctor.d/lab-vpn`.

## Repository Layout
- `Sources/` — Swift app sources (`LabVPNApp.swift`, `Configuration.swift`, `Profiles.swift`, `WireGuard.swift`, `HelperProtocol.swift`).
- `Helper/` — Root-owned launchd helper (`main.swift`), Homebrew tool bundler (`bundle-tools.py`), and root installer (`install-service.sh`).
- `Tests/main.swift` — Swift test suite covering WireGuard config validation, key generation, encrypted backup restore, and dynamic `<Cloud>/lab-vpn` lookup.
- `bin/install-tui.py` — Vendored zero-dependency Python 3.9+ Zen TUI driver.
- `bin/lab-vpn-doctor` — Executable health check registered into `~/.config/dotfiles/doctor.d/lab-vpn`.
- `cli/` — Self-contained `home-lab-cli` (24-bit TUI), `home-lab-web` (browser launcher), and `home_lab_tui/` package (zero external repo dependencies, zero hardcoded LAN IPs; reads URL from `~/.config/lab-vpn/config` or `<Cloud>/lab-vpn/dashboard.conf`).
- `build.sh`, `test.sh`, `install.sh` — Build, test, and Zen TUI install/uninstall entrypoints.

## Safe Commands
```bash
./test.sh                                          # Swift unit tests (validation, keys, backup restore, cloud path)
./build.sh                                         # Build & ad-hoc sign dist/Lab VPN.app
codesign --verify --strict "dist/Lab VPN.app"      # Strict code signature verification
./bin/lab-vpn-doctor                               # Read-only health check
./install.sh --non-interactive --plain             # Non-interactive CLI install (use sandboxed HOME for tests)
./install.sh --uninstall --plain                   # Clean uninstall of app and doctor.d registration
```

## Public Repository & Security Rules (NEVER Rules)
- **Public repo:** NEVER commit private keys, passphrases, `.conf` / `.enc` files, API tokens, or real home-lab LAN IPs / server public keys. All real tunnel credentials live exclusively in macOS Keychain and the encrypted `<Cloud>/lab-vpn/*.enc` backup.
- **No shell hooks in configs:** `Configuration.validate` intentionally blocks `PreUp`, `PostUp`, `PreDown`, `PostDown`, `SaveConfig`, and `Table`. Never weaken this allowlist.
- **Sandboxed testing:** Never run `./install.sh` against the live `$HOME` or modify `/Library/PrivilegedHelperTools` during automated tests; pass a temporary `HOME` and/or `--apps-dir`.
- **Keep `bin/install-tui.py` generic:** Do not hardcode repo-specific strings into `bin/install-tui.py`.

## Definition of Done
- `./test.sh` passes cleanly.
- `./build.sh` and `codesign --verify --strict "dist/Lab VPN.app"` pass cleanly.
- `./bin/lab-vpn-doctor` and `./install.sh --non-interactive` / `--uninstall` are verified in a sandboxed temp `$HOME`.
- Zero secrets, private keys, or real LAN IPs exist in tracked files (`git ls-files`).
