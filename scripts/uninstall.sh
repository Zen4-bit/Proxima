#!/usr/bin/env bash
# Proxima — Uninstall script for macOS and Linux.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

say() { printf '\033[36m[proxima]\033[0m %s\n' "$1"; }
warn() { printf '\033[33m[proxima]\033[0m %s\n' "$1" >&2; }

if [ "$(uname -s)" = Darwin ]; then
  BASE="$HOME/Library/Application Support"
else
  BASE="${XDG_CONFIG_HOME:-$HOME/.config}"
fi
# Packaged builds use "Proxima", source runs (npm start) "proxima".
DATA_DIRS=("$BASE/Proxima" "$BASE/proxima")
AGENT_DIR="$HOME/.proxima-agent"
OLD_AGENT_DIR="$HOME/.proxima"

PURGE=ask
case "${1:-}" in
  --purge) PURGE=yes ;;
  --keep-data) PURGE=no ;;
  "") ;;
  *) warn "Unknown option: $1 (use --purge or --keep-data)"; exit 2 ;;
esac

if command -v pgrep >/dev/null 2>&1; then
  if pgrep -f 'proxima_agent[.]mcp_server' >/dev/null 2>&1 \
     || pgrep -x Proxima >/dev/null 2>&1 || pgrep -x proxima >/dev/null 2>&1 \
     || pgrep -f "$ROOT/node_modules/electron" >/dev/null 2>&1; then
    warn "Proxima is still running. Quit Proxima, then run this again."
    exit 1
  fi
fi

if [ "$PURGE" = ask ]; then
  printf 'Also remove ALL Proxima data (settings, saved API keys, the Python environment, and the agent'"'"'s memory and browser logins)? [y/N] '
  read -r ans || ans=n
  case "$ans" in y|Y|yes|YES) PURGE=yes ;; *) PURGE=no ;; esac
fi

say "Removing the build files of this source folder (Python environment, offline bundle, agent package)…"
rm -rf "$ROOT/proxima-agent/.venv" "$ROOT/proxima-agent/build" "$ROOT/proxima-agent/proxima_agent.egg-info" \
  "$ROOT/build/wheels" 2>/dev/null || warn "Some build files could not be removed."
# Tracked folders (.gitkeep): remove only their contents.
for dir in "$ROOT/build/offline/python" "$ROOT/build/offline/wheels"; do
  [ -d "$dir" ] && find "$dir" -mindepth 1 -maxdepth 1 ! -name .gitkeep -exec rm -rf {} + 2>/dev/null || true
done

say "Removing the proxima command…"
for dir in "${DATA_DIRS[@]}"; do
  rm -f "$dir/bin/proxima" 2>/dev/null || true
done
LINK=/usr/local/bin/proxima
if [ -L "$LINK" ]; then
  # Remove only a link into a Proxima bin folder.
  case "$(readlink "$LINK")" in
    */[Pp]roxima/bin/proxima) rm -f "$LINK" 2>/dev/null || warn "Could not remove $LINK. Remove it with: sudo rm $LINK" ;;
  esac
fi
for rc in "$HOME/.zshrc" "$HOME/.bashrc" "$HOME/.profile" "$HOME/.zprofile"; do
  [ -f "$rc" ] || continue
  grep -q '# Proxima CLI' "$rc" 2>/dev/null || continue
  tmp="$(mktemp)"
  grep -v '# Proxima CLI' "$rc" > "$tmp" || true
  # cat > keeps the file's permissions and symlinks, unlike mv.
  if cat "$tmp" > "$rc"; then
    say "Removed the Proxima line from $rc"
  else
    warn "Could not edit $rc. Remove the line that ends with '# Proxima CLI' yourself."
  fi
  rm -f "$tmp"
done

if [ "$PURGE" = yes ]; then
  for dir in "${DATA_DIRS[@]}" "$AGENT_DIR"; do
    [ -e "$dir" ] || continue
    say "Removing $dir"
    rm -rf "$dir" 2>/dev/null || warn "Could not remove everything in $dir"
  done
  if [ -d "$OLD_AGENT_DIR" ]; then
    rm -rf "$OLD_AGENT_DIR/skills.db" "$OLD_AGENT_DIR/skills.db-wal" "$OLD_AGENT_DIR/skills.db-shm" \
      "$OLD_AGENT_DIR/telemetry" 2>/dev/null || true
    rmdir "$OLD_AGENT_DIR" 2>/dev/null || true
  fi
  say "Proxima data removed."
  say "Files the agent made for you in ~/Proxima were kept. Delete that folder yourself if you no longer need it."
else
  say "Kept Proxima data (settings, keys and the agent's memory). Run with --purge to remove it too."
fi

say "Done."
