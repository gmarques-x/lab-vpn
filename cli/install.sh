#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BIN_DIR="${HOME}/.local/bin"

mkdir -p "${BIN_DIR}"

for cmd in home-lab-cli home-lab-web; do
  TARGET="${SCRIPT_DIR}/${cmd}"
  LINK="${BIN_DIR}/${cmd}"
  chmod +x "${TARGET}"
  ln -sfn "${TARGET}" "${LINK}"
  echo "Installed: ${LINK} -> ${TARGET}"
done

if ! command -v home-lab-cli >/dev/null 2>&1; then
  echo "Note: add ${BIN_DIR} to your PATH to invoke 'home-lab-cli' and 'home-lab-web' from anywhere."
fi
