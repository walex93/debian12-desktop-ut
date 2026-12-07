#!/bin/bash
DIR="$(cd "$(dirname "$0")" && pwd)"
mkdir -p "$HOME/xfce-gui" "$HOME/.vnc" "$HOME/.config/systemd/user"

CHANGED=0
cmp -s "$DIR/server.py" "$HOME/xfce-gui/server.py" || CHANGED=1

cp -f "$DIR/server.py" "$DIR/run-debian-vnc.sh" "$DIR/setup_debian.sh" "$HOME/xfce-gui/"
[ -f "$DIR/store_app.py" ] && cp -f "$DIR/store_app.py" "$HOME/xfce-gui/store_app.py"
[ -f "$DIR/icon.svg" ] && cp -f "$DIR/icon.svg" "$HOME/xfce-gui/icon.svg"
[ -f "$DIR/profile.tar.gz" ] && cp -f "$DIR/profile.tar.gz" "$HOME/xfce-gui/profile.tar.gz"
chmod +x "$HOME/xfce-gui/server.py" "$HOME/xfce-gui/run-debian-vnc.sh" "$HOME/xfce-gui/setup_debian.sh"

cat << 'SVC' > "$HOME/.config/systemd/user/xfce-gui.service"
[Unit]
Description=Debian 12 Desktop GUI
[Service]
Type=simple
ExecStart=/usr/bin/python3 /home/phablet/xfce-gui/server.py
Restart=on-failure
RestartSec=2
[Install]
WantedBy=default.target
SVC

cat << 'SVC' > "$HOME/.config/systemd/user/xfce-desktop.service"
[Unit]
Description=Debian 12 XFCE Desktop via VNC
[Service]
Type=simple
ExecStart=/bin/bash -c 'exec /usr/bin/sudo -S -p "" /home/phablet/xfce-gui/run-debian-vnc.sh < /home/phablet/.vnc/.sudo_pass'
ExecStop=-/usr/bin/pkill -x Xtigervnc
ExecStop=-/usr/bin/pkill -x websockify
StandardOutput=append:/home/phablet/.vnc/service.log
StandardError=append:/home/phablet/.vnc/service.log
KillMode=process
TimeoutStopSec=5
[Install]
WantedBy=default.target
SVC

systemctl --user daemon-reload
if [ "$CHANGED" = "1" ]; then
  systemctl --user enable xfce-gui.service 2>/dev/null || true
  systemctl --user restart xfce-gui.service
else
  systemctl --user is-active -q xfce-gui.service || systemctl --user enable --now xfce-gui.service
fi
sleep 1

if command -v webapp-container >/dev/null 2>&1; then
  exec webapp-container --app-id="debian12-desktop.walex93_debian12-desktop_2.1.4" http://127.0.0.1:8765
else
  exec morph-browser http://127.0.0.1:8765
fi
