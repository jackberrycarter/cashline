#!/usr/bin/env bash
# Cashline — Easy Linux & macOS Installer
# One-liner:
#   curl -fsSL https://raw.githubusercontent.com/jackberrycarter/cashline/main/install.sh | bash
# Or from a downloaded copy:
#   ./install.sh

set -euo pipefail

REPO_RAW="https://raw.githubusercontent.com/jackberrycarter/cashline/main"
PORT="${CASHLINE_PORT:-8787}"
INSTALL_ROOT="${CASHLINE_DIR:-$HOME/.local/share/cashline}"
APP_DIR="$INSTALL_ROOT/app"
DATA_DIR="$INSTALL_ROOT/data"

say()  { printf "\n\033[1;36m==>\033[0m %s\n" "$*"; }
ok()   { printf "    \033[1;32m[OK]\033[0m %s\n" "$*"; }
warn() { printf "    \033[1;33m[!]\033[0m  %s\n" "$*"; }
err()  { printf "    \033[1;31m[ERR]\033[0m %s\n" "$*" >&2; }

ask() {
  local prompt="$1" default="$2" ans=""
  if [ -r /dev/tty ]; then
    printf "%s " "$prompt" > /dev/tty
    IFS= read -r ans < /dev/tty || true
  fi
  printf "%s" "${ans:-$default}"
}

printf "\n==============================================\n"
printf "          Cashline - Easy Installer           \n"
printf "==============================================\n"
printf "Private self-hosted household budget register.\n"
printf "Zero third-party packages — pure Python 3.\n"

say "Checking for Python 3..."
if ! command -v python3 >/dev/null 2>&1; then
  err "Python 3 is required but not installed."
  printf "    Ubuntu/Debian: sudo apt update && sudo apt install -y python3\n"
  printf "    Fedora:        sudo dnf install -y python3\n"
  printf "    macOS:         brew install python3\n"
  exit 1
fi
PY_BIN="$(command -v python3)"
PY_VER="$("$PY_BIN" -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"
ok "Found Python $PY_VER ($PY_BIN)"

say "Network access preference"
printf "    Allow other devices (phones, tablets, other PCs) on your home network to open Cashline?\n"
LAN_ANS="$(ask "    Allow home network access? [Y/n]:" "Y")"
if [[ "$LAN_ANS" =~ ^[Nn] ]]; then
  BIND_HOST="127.0.0.1"
else
  BIND_HOST="0.0.0.0"
fi

say "Installing Cashline into $INSTALL_ROOT..."
mkdir -p "$APP_DIR" "$DATA_DIR"

SCRIPT_DIR=""
if [ -n "${BASH_SOURCE[0]:-}" ] && [ -f "${BASH_SOURCE[0]}" ]; then
  CAND="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  if [ -f "$CAND/ledger-server.py" ] && [ -f "$CAND/register.html" ]; then
    SCRIPT_DIR="$CAND"
  fi
fi

for f in ledger-server.py register.html retirement.html; do
  if [ -n "$SCRIPT_DIR" ]; then
    cp "$SCRIPT_DIR/$f" "$APP_DIR/$f"
  else
    printf "    Downloading %s...\n" "$f"
    if command -v curl >/dev/null 2>&1; then
      curl -fsSL "$REPO_RAW/$f" -o "$APP_DIR/$f"
    elif command -v wget >/dev/null 2>&1; then
      wget -qO "$APP_DIR/$f" "$REPO_RAW/$f"
    else
      err "Need curl or wget to download Cashline files."
      exit 1
    fi
  fi
done
chmod +x "$APP_DIR/ledger-server.py"
ok "Installed app files (existing data in $DATA_DIR is never overwritten)."

# Write clean uninstaller
cat > "$INSTALL_ROOT/uninstall.sh" <<EOF
#!/usr/bin/env bash
set -euo pipefail
echo "Stopping and removing Cashline..."
if command -v systemctl >/dev/null 2>&1; then
  systemctl --user disable --now cashline.service 2>/dev/null || true
  rm -f "\$HOME/.config/systemd/user/cashline.service"
  systemctl --user daemon-reload 2>/dev/null || true
fi
if [ -f "$INSTALL_ROOT/cashline.pid" ]; then
  kill "\$(cat "$INSTALL_ROOT/cashline.pid")" 2>/dev/null || true
  rm -f "$INSTALL_ROOT/cashline.pid"
fi
rm -rf "$APP_DIR"
read -r -p "Also delete your saved budget data in $DATA_DIR? [y/N]: " ans || true
if [[ "\${ans:-N}" =~ ^[Yy] ]]; then
  rm -rf "$DATA_DIR"
  echo "Budget data deleted."
else
  echo "Budget data kept safely at: $DATA_DIR"
fi
echo "Cashline uninstalled."
EOF
chmod +x "$INSTALL_ROOT/uninstall.sh"

SERVICE_STARTED=0
if command -v systemctl >/dev/null 2>&1 && systemctl --user show-environment >/dev/null 2>&1; then
  say "Setting up background service (systemd user service — no sudo needed)..."
  UNIT_DIR="$HOME/.config/systemd/user"
  mkdir -p "$UNIT_DIR"
  cat > "$UNIT_DIR/cashline.service" <<EOF
[Unit]
Description=Cashline Household Budget Register
After=network-online.target

[Service]
Type=simple
ExecStart=$PY_BIN $APP_DIR/ledger-server.py --dir $DATA_DIR --app-dir $APP_DIR --host $BIND_HOST --port $PORT
Restart=on-failure
RestartSec=5

[Install]
WantedBy=default.target
EOF
  systemctl --user daemon-reload
  systemctl --user enable --now cashline.service
  systemctl --user restart cashline.service
  if command -v loginctl >/dev/null 2>&1; then
    loginctl enable-linger "$USER" 2>/dev/null || true
  fi
  SERVICE_STARTED=1
  ok "Background service cashline.service enabled and running."
else
  say "Starting Cashline in the background..."
  if [ -f "$INSTALL_ROOT/cashline.pid" ]; then
    kill "$(cat "$INSTALL_ROOT/cashline.pid")" 2>/dev/null || true
  fi
  nohup "$PY_BIN" "$APP_DIR/ledger-server.py" --dir "$DATA_DIR" --app-dir "$APP_DIR" --host "$BIND_HOST" --port "$PORT" \
    > "$INSTALL_ROOT/cashline.log" 2>&1 < /dev/null &
  echo $! > "$INSTALL_ROOT/cashline.pid"
  SERVICE_STARTED=1
  ok "Started in background (log: $INSTALL_ROOT/cashline.log)."
fi

say "Verifying Cashline is responding..."
READY=0
for _ in $(seq 1 20); do
  if "$PY_BIN" -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:$PORT/api/ping', timeout=1)" >/dev/null 2>&1; then
    READY=1
    break
  fi
  sleep 0.3
done

if [ "$READY" -ne 1 ]; then
  err "Cashline did not respond on port $PORT."
  if command -v systemctl >/dev/null 2>&1; then
    systemctl --user status cashline.service --no-pager || true
  fi
  exit 1
fi

LAN_IP=""
if [ "$BIND_HOST" = "0.0.0.0" ]; then
  LAN_IP="$("$PY_BIN" -c 'import socket; s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM); s.connect(("1.1.1.1",80)); print(s.getsockname()[0]); s.close()' 2>/dev/null || true)"
fi

printf "\n==============================================\n"
printf "         Cashline is up and running!          \n"
printf "==============================================\n"
printf "  Open on this machine:  http://localhost:%s\n" "$PORT"
if [ -n "$LAN_IP" ]; then
  printf "  Open on home network:  http://%s:%s\n" "$LAN_IP" "$PORT"
fi
printf "  Your budget data:      %s\n" "$DATA_DIR"
printf "  Uninstall anytime:     %s/uninstall.sh\n\n" "$INSTALL_ROOT"
printf "Open the link above in your browser to run the Welcome Setup Wizard!\n\n"
