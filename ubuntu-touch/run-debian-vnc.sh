#!/bin/bash
ROOT="/home/phablet/debian12"
UID_NUM=32011

mountpoint -q "$ROOT/proc"    || mount -t proc proc "$ROOT/proc"
mountpoint -q "$ROOT/sys"     || mount -t sysfs sysfs "$ROOT/sys"
mountpoint -q "$ROOT/dev"     || mount --bind /dev "$ROOT/dev"
mountpoint -q "$ROOT/dev/pts" || mount --bind /dev/pts "$ROOT/dev/pts"

mkdir -p "$ROOT/run/user/$UID_NUM"
mountpoint -q "$ROOT/run/user/$UID_NUM" || mount --bind "/run/user/$UID_NUM" "$ROOT/run/user/$UID_NUM"

mkdir -p "$ROOT/home/phablet/Downloads"
mountpoint -q "$ROOT/home/phablet/Downloads" || mount --bind "/home/phablet/Downloads" "$ROOT/home/phablet/Downloads"

chmod 1777 "$ROOT/tmp" "$ROOT/dev/shm" 2>/dev/null

if [ -f /home/phablet/xfce-gui/profile.tar.gz ] && [ ! -f "$ROOT/home/phablet/.vnc/.profile_applied" ] && [ ! -f "$ROOT/home/phablet/.local/bin/macos-launchpad" ]; then
  tar -xzf /home/phablet/xfce-gui/profile.tar.gz -C "$ROOT/home/phablet"
  chroot "$ROOT" chown -R 32011:32011 /home/phablet
  touch "$ROOT/home/phablet/.vnc/.profile_applied"
fi

exec chroot "$ROOT" /bin/su - phablet -c '
RES=$(cat ~/.vnc/resolution 2>/dev/null)
[ -z "$RES" ] && RES="1920x1080"

pkill -x Xtigervnc 2>/dev/null
pkill -x websockify 2>/dev/null
sleep 1
rm -f /tmp/.X1-lock /tmp/.X11-unix/X1 2>/dev/null

unset DBUS_SESSION_BUS_ADDRESS SESSION_MANAGER WAYLAND_DISPLAY XDG_SESSION_TYPE
export DISPLAY=:1
export GDK_BACKEND=x11
export XDG_SESSION_TYPE=x11
export XDG_RUNTIME_DIR=/tmp/runtime-phablet
mkdir -p "$XDG_RUNTIME_DIR" && chmod 700 "$XDG_RUNTIME_DIR"

export PULSE_SERVER=unix:/run/user/32011/pulse/native
export PULSE_SINK=pc_audio
pactl list short sinks 2>/dev/null | grep -q pc_audio || \
  pactl load-module module-null-sink sink_name=pc_audio rate=44100 sink_properties=device.description=PC_Audio >/dev/null 2>&1

export LIBGL_ALWAYS_SOFTWARE=1
export GSK_RENDERER=cairo
export WEBKIT_DISABLE_SANDBOX_THIS_IS_DANGEROUS=1
export WEBKIT_DISABLE_DMABUF_RENDERER=1
export QTWEBENGINE_DISABLE_SANDBOX=1
export NO_AT_BRIDGE=1

Xtigervnc :1 -RawKeyboard -geometry "$RES" -depth 24 -rfbauth ~/.vnc/passwd -SecurityTypes VncAuth > ~/.vnc/vnc.log 2>&1 &
VNC_PID=$!
sleep 2
kill -0 "$VNC_PID" 2>/dev/null || exit 1

if command -v websockify >/dev/null 2>&1 && [ -d /usr/share/novnc ]; then
  websockify --web=/usr/share/novnc 6080 127.0.0.1:5901 > ~/.vnc/novnc.log 2>&1 &
fi

dbus-launch --exit-with-session startxfce4 > ~/.vnc/xfce.log 2>&1 &
wait "$VNC_PID"
'
