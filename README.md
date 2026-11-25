# Live Balance v2

Reads tablet-weighing balances from an RTSP camera, logs each switch press, and serves a
batch-report web page (with PDF export) on port **8086**.

## Setup

The original deployment scripts (`setup.bat`, `live-balance-start.bat`, `stop.bat`) are for
Windows. On Linux/macOS:

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m pip install torch torchvision --index-url https://download.pytorch.org/whl/cpu
.venv/bin/python -m pip install --no-deps easyocr==1.7.2
.venv/bin/python -m pip install scipy scikit-image python-bidi PyYAML Shapely pyclipper ninja
cp .env.example .env
```

`opencv-python` (with GUI support) is required by `tools/select_crop.py`; do not install
`opencv-python-headless`.

Edit `.env` and set `LIVE_BALANCE_RTSP_URL` to your camera before running the recorder.
The optional `LB_ALERT_*` keys configure Telegram/email alerts; empty means log only.
EasyOCR downloads its model files on first use (needs internet); on an offline machine copy
`~/.EasyOCR/model` from a machine where batch reading works.

## Run

```bash
# Web page only (works without a camera, using the press logs in data/):
PYTHONPATH=app .venv/bin/python app/web.py      # http://localhost:8086/

# Camera recorder (needs the RTSP URL in .env):
PYTHONPATH=app .venv/bin/python app/recorder.py

# Both, with crash restart + monitoring (Windows-oriented; taskkill is used to stop parts):
PYTHONPATH=app .venv/bin/python app/run.py
```

The web page binds `0.0.0.0:8086`. On a plain Linux PC that is enough: open
`http://<PC-IP>:8086/` or `http://<hostname>:8086/` from another device. `app/web.py` logs the
addresses at startup ("on the network" lines in `data/logs/web.log`).

### This machine is WSL2 — use the Windows host's IP

`172.29.93.x` is WSL's private NAT network; other physical PCs cannot reach it. To expose the
page on the real LAN, WSL must use **mirrored networking** and Windows Firewall must allow
port 8086:

1. In WSL, create `C:\Users\yashg\.wslconfig` with:
   ```bash
   printf '[wsl2]\nnetworkingMode=mirrored\n' > /mnt/c/Users/yashg/.wslconfig
   ```
2. In an **elevated PowerShell** on Windows, allow the port:
   ```powershell
   powershell -ExecutionPolicy Bypass -File "\\wsl.localhost\Ubuntu-24.04\home\devforsure\projects\live-balance\deploy\windows_firewall.ps1"
   ```
3. On Windows run `wsl --shutdown`, then reopen WSL. The systemd service starts again by itself.

After that `ip -br addr` in WSL shows the Windows LAN addresses, and other PCs can open:

- `http://192.168.29.146:8086/` (Windows Ethernet)
- `http://192.168.29.211:8086/` (Windows Wi-Fi)

Use whichever interface that PC shares with the camera. There is no Linux firewall to configure
(no ufw/firewalld/nftables).

### Start automatically on Linux (systemd)

Matches the existing `adr-backend` / `adr-devforsure` services:

```bash
./deploy/install_service.sh install     # install + enable + start (asks for sudo)
./deploy/install_service.sh status
./deploy/install_service.sh restart
./deploy/install_service.sh remove
```

The installer stops any copy you started by hand first (only one instance can hold port 8089).
After that it starts at every boot, just like the `adr-*` services. Logs still go to
`data/logs/*.log`.

WSL uses UTC by default while the Windows host is IST, so the unit sets `TZ=Asia/Kolkata` for
the app. To make the whole WSL instance show local time too:
`sudo timedatectl set-timezone Asia/Kolkata`.

### Start automatically on Windows

Right-click `install_autostart.bat` and choose **Run as administrator**. This creates a Task
Scheduler task named **Live Balance v2** with an *At startup* trigger, so the app starts when
the PC boots, before anybody logs in (no password is stored). The generated
`live-balance-boot.cmd` points the task at this folder and at your user's EasyOCR models, since
the task itself runs as SYSTEM.

- `install_autostart.bat logon` switches back to starting at logon (Startup folder) instead;
  this does not need administrator rights.
- `install_autostart.bat remove` removes both the boot task and the logon shortcut.
- `stop.bat` asks for administrator rights when needed to stop the SYSTEM-owned processes.
- Only one copy runs at a time (single-instance lock on port 8089), so starting by hand while
  the boot task is running is harmless.

The batch page is available at `http://localhost:8086/` once Windows has finished booting;
the boot task deliberately does not open a browser.

To check after a reboot: `schtasks /query /tn "Live Balance v2"` should show *Ready* or
*Running*, and `data/logs/run.log` should contain a "Live Balance started" line.

## Layout

- `app/` — recorder, display/batch reading, web page, PDF reports, alerts, launcher
- `config/` — per-balance calibration (crop, LED, reference frames)
- `data/` — press logs, live camera snapshots/status, logs, generated PDFs
- `tools/select_crop.py` — one-off crop/LED calibration tool
- `deploy/` — systemd unit and its install/remove script (Linux autostart)
