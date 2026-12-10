#!/usr/bin/env bash
# Set up the Alpha 4200C controller on Raspberry Pi OS.
#   ./scripts/setup_pi.sh                    venv + dependencies + config files
#   ./scripts/setup_pi.sh --install-service  ...and install/enable the systemd unit
# Uses a project .venv: Raspberry Pi OS blocks global pip installs (PEP 668).
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RUN_USER="${SUDO_USER:-$(id -un)}"
INSTALL_SERVICE=0
for arg in "$@"; do
  case "$arg" in
    --install-service) INSTALL_SERVICE=1 ;;
    -h|--help) sed -n '2,5p' "$0"; exit 0 ;;
    *) echo "unknown option: $arg" >&2; exit 2 ;;
  esac
done

cd "$APP_DIR"
echo "==> App directory: $APP_DIR (user: $RUN_USER)"

if command -v apt-get >/dev/null 2>&1 && ! python3 -c "import ensurepip, venv" >/dev/null 2>&1; then
  echo "==> Installing python3-venv via apt"
  sudo apt-get update
  sudo apt-get install -y python3-venv
fi

if [ ! -x .venv/bin/python ]; then
  echo "==> Creating .venv"
  python3 -m venv .venv
fi
echo "==> Installing Python dependencies into .venv"
.venv/bin/pip install --upgrade pip >/dev/null
.venv/bin/pip install -r requirements.txt

[ -f config.yaml ] || { cp config.example.yaml config.yaml; echo "==> Created config.yaml"; }
[ -f .env ] || { cp .env.example .env; chmod 600 .env; echo "==> Created .env (edit MQTT settings)"; }
mkdir -p data

if ! id -nG "$RUN_USER" | grep -qw dialout; then
  echo "==> Adding $RUN_USER to the dialout group (log out/in, or reboot, to take effect)"
  sudo usermod -aG dialout "$RUN_USER"
fi

if [ -e /dev/ttyUSB0 ]; then
  echo "==> /dev/ttyUSB0 present: $(ls -l /dev/ttyUSB0)"
else
  echo "==> WARNING: /dev/ttyUSB0 not found. The service will run in mock mode until the adapter appears."
fi

if [ "$INSTALL_SERVICE" = 1 ]; then
  echo "==> Installing systemd unit"
  tmp="$(mktemp)"
  sed -e "s|@USER@|$RUN_USER|g" -e "s|@APP_DIR@|$APP_DIR|g" deploy/alpha4200c.service > "$tmp"
  sudo install -m 0644 "$tmp" /etc/systemd/system/alpha4200c.service
  rm -f "$tmp"
  sudo systemctl daemon-reload
  sudo systemctl enable --now alpha4200c.service
  sleep 2
  systemctl --no-pager --lines=5 status alpha4200c.service || true
  echo "==> Logs: journalctl -u alpha4200c -f"
fi

PORT="$(.venv/bin/python - <<'EOF'
from alpha4200c.config import load_config
print(load_config("config.yaml").web.port)
EOF
)"
echo "==> Done. Dashboard: http://$(hostname -I 2>/dev/null | awk '{print $1}'):${PORT}/"
[ "$INSTALL_SERVICE" = 1 ] || echo "    Run now with: .venv/bin/python -m alpha4200c"
