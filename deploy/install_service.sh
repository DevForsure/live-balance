#!/usr/bin/env bash
# Install/remove the live-balance systemd service (same pattern as adr-backend / adr-devforsure).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SRC="$ROOT/deploy/live-balance.service"
DST=/etc/systemd/system/live-balance.service
NAME=live-balance.service

case "${1:-install}" in
    install)
        # Check for sudo before stopping anything, so a failed install leaves the app running.
        sudo -v
        # A copy started by hand holds the single-instance lock on port 8089.
        # Stop it so the service can take over.
        if [[ -f "$ROOT/data/run.pid" ]]; then
            pid="$(cat "$ROOT/data/run.pid")"
            if [[ "$pid" =~ ^[0-9]+$ ]] && kill -0 "$pid" 2>/dev/null; then
                echo "Stopping manually started Live Balance (pid $pid)..."
                "$ROOT/.venv/bin/python" "$ROOT/app/run.py" --stop || true
                sleep 2
            fi
        fi
        sudo install -m 644 "$SRC" "$DST"
        sudo systemctl daemon-reload
        sudo systemctl enable --now "$NAME"
        sudo systemctl status "$NAME" --no-pager
        ;;
    status)
        systemctl status "$NAME" --no-pager
        ;;
    restart)
        sudo systemctl restart "$NAME"
        sudo systemctl status "$NAME" --no-pager
        ;;
    remove)
        sudo systemctl disable --now "$NAME" || true
        sudo rm -f "$DST"
        sudo systemctl daemon-reload
        echo "Service removed."
        ;;
    *)
        echo "Usage: $0 {install|status|restart|remove}" >&2
        exit 2
        ;;
esac
