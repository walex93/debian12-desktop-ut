#!/bin/bash
set -e
ROOT="/home/phablet/debian12"
APP_DIR="/home/phablet/xfce-gui"
VNC_PASS="$1"
OPT_THEME="$2"
OPT_STORE="$3"
EXTRA_PKGS="$4"

export PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"

echo "[10%] Подготовка папок и загрузка Debian 12 (arm64)..."
if [ ! -f "$ROOT/etc/debian_version" ]; then
  rm -f /tmp/debian12-rootfs.tar.xz
  if [ -d "$ROOT" ] && ! grep -q " $ROOT/" /proc/mounts 2>/dev/null; then
    rm -rf "$ROOT"
  fi
  mkdir -p "$ROOT"

  python3 - << 'PY'
import re, urllib.request
base = "https://images.linuxcontainers.org/images/debian/bookworm/arm64/default/"
html = urllib.request.urlopen(base, timeout=30).read().decode("utf-8", errors="ignore")
builds = sorted(set(re.findall(r"\d{8}_\d{2}:\d{2}", html)))
if not builds:
  raise SystemExit("Ошибка: не удалось найти образ Debian 12")
url = f"{base}{builds[-1]}/rootfs.tar.xz"
print("Загрузка:", url, flush=True)
urllib.request.urlretrieve(url, "/tmp/debian12-rootfs.tar.xz")
PY

  echo "[25%] Распаковка образа Debian 12 (через Python lzma)..."
  python3 -c 'import lzma, shutil, sys
with lzma.open("/tmp/debian12-rootfs.tar.xz", "rb") as f:
    shutil.copyfileobj(f, sys.stdout.buffer, 1024 * 1024)' | tar --numeric-owner -xf - -C "$ROOT" --exclude='dev/*'
  rm -f /tmp/debian12-rootfs.tar.xz
fi

echo "[35%] Настройка сети, монтирования и пользователя phablet..."
rm -f "$ROOT/etc/resolv.conf"
printf "nameserver 1.1.1.1\nnameserver 8.8.8.8\n" > "$ROOT/etc/resolv.conf"
grep -q "ubuntu-phablet" "$ROOT/etc/hosts" 2>/dev/null || echo "127.0.0.1 localhost ubuntu-phablet" >> "$ROOT/etc/hosts"

for d in proc sys dev dev/pts; do mkdir -p "$ROOT/$d"; done
mountpoint -q "$ROOT/proc" || mount -t proc proc "$ROOT/proc"
mountpoint -q "$ROOT/sys" || mount -t sysfs sysfs "$ROOT/sys"
mountpoint -q "$ROOT/dev" || mount --bind /dev "$ROOT/dev"
mountpoint -q "$ROOT/dev/pts" || mount --bind /dev/pts "$ROOT/dev/pts"
chmod 1777 "$ROOT/tmp" "$ROOT/dev/shm" 2>/dev/null || true

chroot "$ROOT" /bin/bash -c "
set -e
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
export DEBIAN_FRONTEND=noninteractive
apt-get update
echo '[50%] Установка XFCE, TigerVNC, noVNC, аудио-моста и локалей...'
apt-get install -y xfce4 xfce4-terminal tigervnc-standalone-server dbus-x11 sudo curl git locales pulseaudio-utils socat novnc websockify
sed -i 's/^# *ru_RU.UTF-8/ru_RU.UTF-8/' /etc/locale.gen && locale-gen
update-locale LANG=ru_RU.UTF-8
getent group phablet >/dev/null 2>&1 || groupadd -g 32011 phablet
id -u phablet >/dev/null 2>&1 || useradd -m -u 32011 -g phablet -s /bin/bash phablet
usermod -aG sudo phablet
echo 'phablet ALL=(ALL) NOPASSWD: SETENV: /usr/bin/apt-get' > /etc/sudoers.d/debian-store-apt
chmod 440 /etc/sudoers.d/debian-store-apt
"

echo "[68%] Настройка VNC и аудио-сервера (порт 5905)..."
mkdir -p "$ROOT/home/phablet/.vnc" "$ROOT/home/phablet/.config/pulse"
chroot "$ROOT" chown -R 32011:32011 /home/phablet
chroot "$ROOT" /bin/su - phablet -c "printf '%s\n%s\nn\n' '$VNC_PASS' '$VNC_PASS' | tigervncpasswd >/dev/null"
echo "1920x1080" > "$ROOT/home/phablet/.vnc/resolution"
echo "pc" > "$ROOT/home/phablet/.vnc/audio_mode"

cat << 'CONF' > "$ROOT/home/phablet/.config/pulse/client.conf"
default-server = unix:/run/user/32011/pulse/native
default-sink = pc_audio
autospawn = no
CONF

cat << 'AUD' > "$ROOT/usr/local/bin/audio-worker.sh"
#!/bin/sh
exec su - phablet -c "PULSE_SERVER=unix:/run/user/32011/pulse/native parec -d pc_audio.monitor --format=s16le --rate=44100 --channels=2 --latency-msec=40"
AUD
chmod +x "$ROOT/usr/local/bin/audio-worker.sh"

cat << 'AUD' > "$ROOT/usr/local/bin/debian-audio-server.sh"
#!/bin/sh
pkill -f "socat.*5905" 2>/dev/null || true
nohup socat TCP-LISTEN:5905,reuseaddr,fork EXEC:/usr/local/bin/audio-worker.sh >/tmp/audio-server.log 2>&1 &
AUD
chmod +x "$ROOT/usr/local/bin/debian-audio-server.sh"

if [ "$OPT_THEME" = "1" ]; then
  echo "[80%] Установка темы Orchis, иконок Papirus, дока Plank и Launchpad..."
  chroot "$ROOT" /bin/bash -c "export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin; DEBIAN_FRONTEND=noninteractive apt-get install -y papirus-icon-theme fonts-cantarell xfce4-whiskermenu-plugin xfce4-xkb-plugin plank gtk2-engines-murrine" || true
  if [ -f "$APP_DIR/profile.tar.gz" ]; then
    tar -xzf "$APP_DIR/profile.tar.gz" -C "$ROOT/home/phablet"
    touch "$ROOT/home/phablet/.vnc/.profile_applied"
  fi
fi

if [ "$OPT_STORE" = "1" ] && [ -f "$APP_DIR/store_app.py" ]; then
  echo "[88%] Установка Магазина приложений 2.0..."
  chroot "$ROOT" /bin/bash -c "export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin; DEBIAN_FRONTEND=noninteractive apt-get install -y python3-gi gir1.2-gtk-3.0 gir1.2-gdkpixbuf-2.0"
  mkdir -p "$ROOT/home/phablet/debian-store" "$ROOT/home/phablet/.local/share/applications"
  cp "$APP_DIR/store_app.py" "$ROOT/home/phablet/debian-store/app.py"
  chmod +x "$ROOT/home/phablet/debian-store/app.py"
  cat << 'DESK' > "$ROOT/home/phablet/.local/share/applications/debian-store.desktop"
[Desktop Entry]
Name=Магазин приложений
Exec=/usr/bin/python3 /home/phablet/debian-store/app.py
Icon=system-software-install
Terminal=false
Type=Application
Categories=System;
DESK
fi

if [ -n "$EXTRA_PKGS" ]; then
  echo "[93%] Установка выбранных программ: $EXTRA_PKGS..."
  chroot "$ROOT" /bin/bash -c "export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin; DEBIAN_FRONTEND=noninteractive apt-get install -y $EXTRA_PKGS" || true
fi

chroot "$ROOT" /bin/bash -c "apt-get clean && chown -R 32011:32011 /home/phablet"
echo "[100%] ГОТОВО! Debian 12 успешно установлен."
