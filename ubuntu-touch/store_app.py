#!/usr/bin/env python3
import glob
import gzip
import json
import lzma
import os
import re
import shlex
import shutil
import subprocess
import threading
import time
import urllib.parse
import urllib.request

import gi
gi.require_version("Gtk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gdk, GdkPixbuf, GLib, Gtk, Pango

DPKG_STATUS = "/var/lib/dpkg/status"
APT_LISTS = "/var/lib/apt/lists"
CACHE_DIR = os.path.expanduser("~/.cache/debian-store/shots")
os.makedirs(CACHE_DIR, exist_ok=True)

PKG_RE = re.compile(r"^[a-z0-9][a-z0-9+.\-]+$")
SHOT_SEM = threading.Semaphore(4)

CATEGORIES = [
    ("featured", "Подборка", "starred-symbolic"),
    ("internet", "Интернет", "web-browser-symbolic"),
    ("office", "Офис", "x-office-document-symbolic"),
    ("graphics", "Графика", "applications-graphics-symbolic"),
    ("media", "Медиа", "applications-multimedia-symbolic"),
    ("dev", "Разработка", "applications-engineering-symbolic"),
    ("games", "Игры", "applications-games-symbolic"),
    ("system", "Система", "emblem-system-symbolic"),
    ("installed", "Установленные", "folder-download-symbolic"),
]

CATALOG = [
    # Интернет
    {"pkg": "firefox-esr", "title": "Firefox ESR", "sub": "Полноценный браузер Mozilla", "cat": "internet", "featured": True, "icons": ["firefox-esr", "firefox", "web-browser"], "accent": ("#1e3a8a", "#0ea5e9")},
    {"pkg": "chromium", "title": "Chromium", "sub": "Быстрый браузер от Google (.deb)", "cat": "internet", "featured": True, "icons": ["chromium", "google-chrome", "web-browser"], "accent": ("#1d4ed8", "#38bdf8")},
    {"pkg": "telegram-desktop", "title": "Telegram Desktop", "sub": "Нативный клиент Telegram для Linux", "cat": "internet", "featured": True, "icons": ["telegram", "telegram-desktop", "internet-chat"], "accent": ("#0369a1", "#38bdf8")},
    {"pkg": "qbittorrent", "title": "qBittorrent", "sub": "Мощный торрент-клиент с поиском", "cat": "internet", "featured": True, "icons": ["qbittorrent", "internet-web-browser"], "accent": ("#1e40af", "#60a5fa")},
    {"pkg": "transmission-gtk", "title": "Transmission", "sub": "Лёгкий и простой торрент-клиент", "cat": "internet", "featured": False, "icons": ["transmission", "internet-web-browser"], "accent": ("#991b1b", "#ef4444")},
    {"pkg": "thunderbird", "title": "Thunderbird", "sub": "Почтовый клиент и календарь", "cat": "internet", "featured": False, "icons": ["thunderbird", "internet-mail"], "accent": ("#1e3a8a", "#3b82f6")},
    {"pkg": "filezilla", "title": "FileZilla", "sub": "FTP и SFTP файловый клиент", "cat": "internet", "featured": False, "icons": ["filezilla", "network-server"], "accent": ("#7f1d1d", "#dc2626")},
    {"pkg": "remmina", "title": "Remmina", "sub": "Удалённый рабочий стол RDP / VNC / SSH", "cat": "internet", "featured": False, "icons": ["org.remmina.Remmina", "remmina", "preferences-desktop-remote-desktop"], "accent": ("#0f766e", "#2dd4bf")},

    # Офис
    {"pkg": "libreoffice", "title": "LibreOffice", "sub": "Документы, таблицы и презентации", "cat": "office", "featured": True, "icons": ["libreoffice-startcenter", "libreoffice-writer", "x-office-document"], "accent": ("#14532d", "#22c55e")},
    {"pkg": "evince", "title": "Evince", "sub": "Быстрый просмотр PDF и DjVu", "cat": "office", "featured": True, "icons": ["org.gnome.Evince", "evince", "x-office-document"], "accent": ("#9a3412", "#f97316")},
    {"pkg": "mousepad", "title": "Mousepad", "sub": "Лёгкий текстовый редактор", "cat": "office", "featured": False, "icons": ["org.xfce.mousepad", "accessories-text-editor"], "accent": ("#334155", "#64748b")},
    {"pkg": "xournalpp", "title": "Xournal++", "sub": "Заметки и правка PDF", "cat": "office", "featured": False, "icons": ["com.github.xournalpp.xournalpp", "xournalpp", "accessories-text-editor"], "accent": ("#1e3a8a", "#6366f1")},
    {"pkg": "abiword", "title": "AbiWord", "sub": "Сверхлёгкий редактор документов", "cat": "office", "featured": False, "icons": ["abiword", "x-office-document"], "accent": ("#1e3a8a", "#3b82f6")},
    {"pkg": "gnumeric", "title": "Gnumeric", "sub": "Лёгкий редактор таблиц", "cat": "office", "featured": False, "icons": ["gnumeric", "x-office-spreadsheet"], "accent": ("#166534", "#4ade80")},
    {"pkg": "galculator", "title": "Galculator", "sub": "Инженерный калькулятор", "cat": "office", "featured": False, "icons": ["galculator", "accessories-calculator"], "accent": ("#374151", "#9ca3af")},

    # Графика
    {"pkg": "gimp", "title": "GIMP", "sub": "Редактор фото и растровой графики", "cat": "graphics", "featured": True, "icons": ["gimp", "applications-graphics"], "accent": ("#4c1d95", "#a855f7")},
    {"pkg": "inkscape", "title": "Inkscape", "sub": "Векторная графика и дизайн SVG", "cat": "graphics", "featured": True, "icons": ["org.inkscape.Inkscape", "inkscape", "applications-graphics"], "accent": ("#1f2937", "#6b7280")},
    {"pkg": "krita", "title": "Krita", "sub": "Цифровое рисование и иллюстрация", "cat": "graphics", "featured": False, "icons": ["krita", "applications-graphics"], "accent": ("#701a75", "#ec4899")},
    {"pkg": "ristretto", "title": "Ristretto", "sub": "Быстрый просмотрщик изображений", "cat": "graphics", "featured": False, "icons": ["org.xfce.ristretto", "ristretto", "image-x-generic"], "accent": ("#065f46", "#34d399")},
    {"pkg": "flameshot", "title": "Flameshot", "sub": "Скриншоты с аннотациями", "cat": "graphics", "featured": False, "icons": ["org.flameshot.Flameshot", "flameshot", "applets-screenshooter"], "accent": ("#6b21a8", "#c084fc")},

    # Медиа
    {"pkg": "vlc", "title": "VLC Media Player", "sub": "Универсальный видео- и аудиоплеер", "cat": "media", "featured": True, "icons": ["vlc", "applications-multimedia"], "accent": ("#9a3412", "#fb923c")},
    {"pkg": "audacious", "title": "Audacious", "sub": "Лёгкий музыкальный плеер", "cat": "media", "featured": False, "icons": ["audacious", "multimedia-player"], "accent": ("#1e293b", "#38bdf8")},
    {"pkg": "audacity", "title": "Audacity", "sub": "Запись и монтаж аудио", "cat": "media", "featured": False, "icons": ["audacity", "audio-x-generic"], "accent": ("#1e3a8a", "#f59e0b")},
    {"pkg": "celluloid", "title": "Celluloid", "sub": "Современный видеоплеер на базе MPV", "cat": "media", "featured": False, "icons": ["io.github.celluloid_player.Celluloid", "celluloid", "video-x-generic"], "accent": ("#312e81", "#818cf8")},

    # Разработка
    {"pkg": "geany", "title": "Geany", "sub": "Быстрый редактор кода и лёгкая IDE", "cat": "dev", "featured": True, "icons": ["geany", "applications-development"], "accent": ("#854d0e", "#eab308")},
    {"pkg": "thonny", "title": "Thonny", "sub": "Удобная IDE для Python", "cat": "dev", "featured": False, "icons": ["thonny", "text-x-python", "applications-development"], "accent": ("#1e40af", "#3b82f6")},
    {"pkg": "meld", "title": "Meld", "sub": "Визуальное сравнение файлов", "cat": "dev", "featured": False, "icons": ["org.gnome.Meld", "meld", "applications-development"], "accent": ("#065f46", "#10b981")},
    {"pkg": "sqlitebrowser", "title": "DB Browser for SQLite", "sub": "Редактор баз данных SQLite", "cat": "dev", "featured": False, "icons": ["sqlitebrowser", "applications-development"], "accent": ("#155e75", "#06b6d4")},

    # Игры
    {"pkg": "supertux", "title": "SuperTux", "sub": "Классический 2D-платформер", "cat": "games", "featured": True, "icons": ["supertux2", "supertux", "applications-games"], "accent": ("#0369a1", "#38bdf8")},
    {"pkg": "gnome-2048", "title": "2048", "sub": "Головоломка с числами", "cat": "games", "featured": False, "icons": ["org.gnome.TwentyFortyEight", "gnome-2048", "applications-games"], "accent": ("#92400e", "#f59e0b")},
    {"pkg": "gnome-mines", "title": "Сапёр", "sub": "Классическая логическая игра", "cat": "games", "featured": False, "icons": ["org.gnome.Mines", "gnome-mines", "applications-games"], "accent": ("#1e3a8a", "#60a5fa")},
    {"pkg": "gnome-sudoku", "title": "Судоку", "sub": "Числовая головоломка", "cat": "games", "featured": False, "icons": ["org.gnome.Sudoku", "gnome-sudoku", "applications-games"], "accent": ("#166534", "#4ade80")},
    {"pkg": "gnome-chess", "title": "Шахматы", "sub": "Шахматы против компьютера", "cat": "games", "featured": False, "icons": ["org.gnome.Chess", "gnome-chess", "applications-games"], "accent": ("#44403c", "#a8a29e")},

    # Система
    {"pkg": "keepassxc", "title": "KeePassXC", "sub": "Офлайн-менеджер паролей", "cat": "system", "featured": True, "icons": ["keepassxc", "dialog-password"], "accent": ("#14532d", "#16a34a")},
    {"pkg": "baobab", "title": "Анализатор дисков", "sub": "Наглядная карта занятого места", "cat": "system", "featured": False, "icons": ["org.gnome.baobab", "baobab", "drive-harddisk"], "accent": ("#7c2d12", "#f97316")},
    {"pkg": "xfce4-taskmanager", "title": "Диспетчер задач", "sub": "Мониторинг CPU и памяти", "cat": "system", "featured": False, "icons": ["org.xfce.taskmanager", "utilities-system-monitor"], "accent": ("#065f46", "#34d399")},
    {"pkg": "catfish", "title": "Catfish", "sub": "Быстрый поиск файлов", "cat": "system", "featured": False, "icons": ["org.xfce.catfish", "catfish", "system-search"], "accent": ("#1e3a8a", "#38bdf8")},
    {"pkg": "htop", "title": "htop", "sub": "Монитор процессов (CLI)", "cat": "system", "featured": False, "icons": ["htop", "utilities-terminal"], "accent": ("#111827", "#22c55e")},
]

CATALOG_MAP = {i["pkg"]: i for i in CATALOG}

SECTION_TO_CAT = {
    "web": "internet", "net": "internet", "mail": "internet", "comm": "internet", "news": "internet",
    "editors": "office", "text": "office", "doc": "office", "tex": "office", "math": "office",
    "graphics": "graphics",
    "sound": "media", "video": "media",
    "devel": "dev", "vcs": "dev", "database": "dev", "electronics": "dev",
    "games": "games",
    "utils": "system", "admin": "system", "x11": "system", "gnome": "system",
    "kde": "system", "xfce": "system", "science": "system", "education": "system", "misc": "system",
}

CAT_ACCENTS = {
    "internet": ("#1e3a8a", "#0ea5e9"),
    "office": ("#14532d", "#22c55e"),
    "graphics": ("#4c1d95", "#a855f7"),
    "media": ("#9a3412", "#fb923c"),
    "dev": ("#854d0e", "#eab308"),
    "games": ("#0369a1", "#38bdf8"),
    "system": ("#1e293b", "#475569"),
}

GUI_HINTS = ("libgtk", "libqt", "libsdl", "libwx", "libfltk", "libadwaita", "libwebkit", "python3-gi", "python3-pyqt", "python3-tk")
SKIP_PREFIXES = (
    "lib", "gir1.2-", "python3-", "python-", "perl", "ruby-", "php", "node-", "golang-",
    "fonts-", "xfonts-", "texlive-", "linux-", "firmware-", "xserver-", "gstreamer",
    "qml-module-", "qt5-", "qt6-", "kf5-", "gnome-shell-extension-", "hunspell-", "aspell-",
    "task-", "firefox-esr-l10n-", "libreoffice-l10n-", "libreoffice-help-", "fcitx", "ibus-", "xorg-"
)
SKIP_SUFFIXES = (
    "-dev", "-doc", "-docs", "-data", "-common", "-dbg", "-dbgsym", "-bin", "-plugin",
    "-plugins", "-modules", "-base", "-core", "-libs", "-runtime", "-daemon", "-server",
    "-headers", "-examples", "-test", "-tests", "-l10n", "-i18n", "-icons", "-theme", "-themes"
)

CSS = b"""
.store-sidebar {
    border-right: 1px solid alpha(@theme_fg_color, 0.12);
    background-color: alpha(@theme_fg_color, 0.02);
}
.store-card {
    background-color: alpha(@theme_fg_color, 0.05);
    border: 1px solid alpha(@theme_fg_color, 0.12);
    border-radius: 14px;
}
.store-card:hover {
    background-color: alpha(@theme_selected_bg_color, 0.10);
    border-color: alpha(@theme_selected_bg_color, 0.45);
}
.card-title { font-size: 13px; font-weight: 700; }
.card-sub { font-size: 11px; opacity: 0.72; }
.detail-box {
    background-color: alpha(@theme_fg_color, 0.04);
    border: 1px solid alpha(@theme_fg_color, 0.12);
    border-radius: 14px;
    padding: 16px;
}
.toast-ok {
    background-color: #14532d;
    color: #f0fdf4;
    border-radius: 10px;
    padding: 8px 14px;
}
.toast-err {
    background-color: #7f1d1d;
    color: #fef2f2;
    border-radius: 10px;
    padding: 8px 14px;
}
.progress-panel {
    background-color: alpha(@theme_fg_color, 0.04);
    border-top: 1px solid alpha(@theme_fg_color, 0.12);
    padding: 8px 14px;
}
progressbar trough { min-height: 10px; border-radius: 6px; }
progressbar progress { min-height: 10px; border-radius: 6px; }
"""


def get_apt_files():
    return sorted(
        p for p in glob.glob(os.path.join(APT_LISTS, "*_Packages*"))
        if os.path.isfile(p) and (p.endswith("_Packages") or p.endswith("_Packages.gz") or p.endswith("_Packages.xz"))
    )


def open_apt_file(path):
    if path.endswith(".gz"):
        return gzip.open(path, "rt", encoding="utf-8", errors="replace")
    if path.endswith(".xz"):
        return lzma.open(path, "rt", encoding="utf-8", errors="replace")
    return open(path, "rt", encoding="utf-8", errors="replace")


def get_installed():
    inst = {}
    if not os.path.isfile(DPKG_STATUS):
        return inst
    with open(DPKG_STATUS, "r", encoding="utf-8", errors="replace") as f:
        pkg = status = desc = version = size = ""
        for line in f:
            if line == "\n":
                if pkg and "install ok installed" in status:
                    inst[pkg] = {"desc": desc, "version": version, "size": size}
                pkg = status = desc = version = size = ""
            elif line.startswith("Package: "):
                pkg = line[9:].strip()
            elif line.startswith("Status: "):
                status = line[8:].strip()
            elif line.startswith("Version: "):
                version = line[9:].strip()
            elif line.startswith("Installed-Size: "):
                size = line[16:].strip()
            elif line.startswith("Description: "):
                desc = line[13:].strip()
        if pkg and "install ok installed" in status:
            inst[pkg] = {"desc": desc, "version": version, "size": size}
    return inst


def build_apt_index():
    by_cat = {c[0]: [] for c in CATEGORIES if c[0] not in ("featured", "installed")}
    seen = set(CATALOG_MAP.keys())
    for path in get_apt_files():
        try:
            with open_apt_file(path) as f:
                pkg = desc = section = deps = ""
                for line in f:
                    if line == "\n":
                        if pkg and pkg not in seen:
                            p = pkg.lower()
                            d_low = desc.lower()
                            if not p.startswith(SKIP_PREFIXES) and not p.endswith(SKIP_SUFFIXES):
                                if "transitional" not in d_low and "dummy package" not in d_low and "metapackage" not in d_low:
                                    if any(h in deps.lower() for h in GUI_HINTS):
                                        sec = section.split("/")[-1].strip().lower()
                                        cat = SECTION_TO_CAT.get(sec)
                                        if cat:
                                            seen.add(pkg)
                                            by_cat[cat].append({
                                                "pkg": pkg,
                                                "title": pkg.replace("-", " ").title() if len(pkg) <= 22 else pkg,
                                                "sub": desc or "Приложение Debian 12",
                                                "cat": cat,
                                                "icons": [pkg, pkg.split("-")[0], "package-x-generic"],
                                                "accent": CAT_ACCENTS.get(cat, ("#1e293b", "#475569")),
                                            })
                        pkg = desc = section = deps = ""
                    elif line.startswith("Package: "):
                        pkg = line[9:].strip()
                    elif line.startswith("Section: "):
                        section = line[9:].strip()
                    elif line.startswith("Depends: "):
                        deps = line[9:].strip()
                    elif line.startswith("Description: ") or line.startswith("Description-en: "):
                        if not desc:
                            desc = line.split(": ", 1)[1].strip()
        except OSError:
            continue
    for cat in by_cat:
        by_cat[cat].sort(key=lambda x: x["pkg"])
    return by_cat


def search_apt(query, installed):
    q = query.strip().lower()
    res = {}
    for item in CATALOG:
        if q in f"{item['pkg']} {item['title']} {item['sub']}".lower():
            e = dict(item)
            e["installed"] = item["pkg"] in installed
            e["rank"] = 0 if q in item["pkg"] or q in item["title"].lower() else 1
            res[item["pkg"]] = e

    for path in get_apt_files():
        try:
            with open_apt_file(path) as f:
                pkg = desc = ""
                for line in f:
                    if line == "\n":
                        if pkg and pkg not in res:
                            p_low, d_low = pkg.lower(), desc.lower()
                            if q in p_low or q in d_low:
                                rank = 2 if p_low == q else (3 if p_low.startswith(q) else (4 if q in p_low else 5))
                                res[pkg] = {
                                    "pkg": pkg, "title": pkg, "sub": desc or "Пакет Debian 12",
                                    "cat": "system", "icons": [pkg, pkg.split("-")[0], "package-x-generic"],
                                    "accent": ("#1e293b", "#475569"),
                                    "installed": pkg in installed, "rank": rank
                                }
                                if len(res) >= 120:
                                    break
                        pkg = desc = ""
                    elif line.startswith("Package: "):
                        pkg = line[9:].strip()
                    elif line.startswith("Description: ") or line.startswith("Description-en: "):
                        if not desc:
                            desc = line.split(": ", 1)[1].strip()
        except OSError:
            continue
    return sorted(res.values(), key=lambda x: (x["rank"], x["pkg"]))[:48]


def get_pkg_details(pkg, installed):
    version = installed.get(pkg, {}).get("version", "—")
    size_kb = installed.get(pkg, {}).get("size", "")
    full_desc = ""
    try:
        r = subprocess.run(["apt-cache", "show", "--", pkg], capture_output=True, text=True, timeout=6)
        in_d, lines = False, []
        for line in r.stdout.splitlines():
            if not line.strip():
                if lines:
                    break
                continue
            if in_d:
                if line.startswith(" "):
                    t = line.strip()
                    lines.append("" if t == "." else t)
                    continue
                in_d = False
            if line.startswith("Version: ") and version == "—":
                version = line[9:].strip()
            elif line.startswith("Installed-Size: ") and not size_kb:
                size_kb = line[16:].strip()
            elif line.startswith("Description: ") or line.startswith("Description-en: "):
                if not lines:
                    lines.append(line.split(": ", 1)[1].strip())
                    in_d = True
        full_desc = "\n".join(lines).strip()
    except Exception:
        pass
    size_str = "—"
    if size_kb.isdigit():
        mb = int(size_kb) / 1024.0
        size_str = f"{mb:.1f} МБ" if mb >= 1.0 else f"{size_kb} КБ"
    return version, size_str, full_desc


def get_upgradable_count():
    try:
        r = subprocess.run(["apt", "list", "--upgradable"], capture_output=True, text=True, timeout=10)
        return sum(1 for ln in r.stdout.splitlines() if "/" in ln and "Listing" not in ln)
    except Exception:
        return 0


def fetch_screenshot_bytes(pkg, size="small"):
    img_path = os.path.join(CACHE_DIR, f"{pkg}_{size}.img")
    miss_path = os.path.join(CACHE_DIR, f"{pkg}_{size}.miss")
    if os.path.isfile(img_path):
        try:
            return open(img_path, "rb").read()
        except OSError:
            pass
    if os.path.isfile(miss_path) and time.time() - os.path.getmtime(miss_path) < 86400:
        return None
    with SHOT_SEM:
        if os.path.isfile(img_path):
            try:
                return open(img_path, "rb").read()
            except OSError:
                pass
        try:
            url = f"https://screenshots.debian.net/json/package/{urllib.parse.quote(pkg)}"
            req = urllib.request.Request(url, headers={"User-Agent": "Debian12-Store/2.0"})
            with urllib.request.urlopen(req, timeout=5) as r:
                meta = json.loads(r.read().decode("utf-8", errors="replace"))
            shots = meta.get("screenshots") or []
            if not shots:
                open(miss_path, "w").close()
                return None
            key = "large_image_url" if size == "large" else "small_image_url"
            img_url = shots[0].get(key) or shots[0].get("small_image_url")
            if not img_url:
                open(miss_path, "w").close()
                return None
            req2 = urllib.request.Request(img_url, headers={"User-Agent": "Debian12-Store/2.0"})
            with urllib.request.urlopen(req2, timeout=7) as r2:
                data = r2.read()
            if len(data) > 400:
                with open(img_path, "wb") as f:
                    f.write(data)
                return data
        except Exception:
            pass
        try:
            open(miss_path, "w").close()
        except OSError:
            pass
        return None


def find_desktop_file(pkg):
    try:
        r = subprocess.run(["dpkg", "-L", pkg], capture_output=True, text=True, timeout=4)
        for line in r.stdout.splitlines():
            if line.startswith("/usr/share/applications/") and line.endswith(".desktop"):
                txt = open(line, "r", encoding="utf-8", errors="replace").read()
                if "NoDisplay=true" not in txt and "Hidden=true" not in txt:
                    return line
    except Exception:
        pass
    candidates = [pkg, pkg.split("-")[0]]
    if pkg in CATALOG_MAP:
        candidates.extend(CATALOG_MAP[pkg].get("icons", []))
    for d in (os.path.expanduser("~/.local/share/applications"), "/usr/share/applications"):
        if not os.path.isdir(d):
            continue
        for c in candidates:
            for path in glob.glob(os.path.join(d, f"*{c}*.desktop")):
                try:
                    txt = open(path, "r", encoding="utf-8", errors="replace").read()
                    if "NoDisplay=true" not in txt:
                        return path
                except OSError:
                    continue
    return None


def launch_package(pkg):
    env = os.environ.copy()
    env.update({
        "LIBGL_ALWAYS_SOFTWARE": "1",
        "GSK_RENDERER": "cairo",
        "WEBKIT_DISABLE_SANDBOX_THIS_IS_DANGEROUS": "1",
        "WEBKIT_DISABLE_DMABUF_RENDERER": "1",
        "QTWEBENGINE_DISABLE_SANDBOX": "1",
        "NO_AT_BRIDGE": "1",
    })
    df = find_desktop_file(pkg)
    exec_cmd = None
    is_term = False
    if df:
        in_main = False
        with open(df, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                s = line.strip()
                if s.startswith("["):
                    in_main = (s == "[Desktop Entry]")
                elif in_main and s.startswith("Exec=") and not exec_cmd:
                    raw = re.sub(r"%[a-zA-Z]", "", s[5:]).strip()
                    if raw:
                        exec_cmd = shlex.split(raw)
                elif in_main and s == "Terminal=true":
                    is_term = True
    if not exec_cmd:
        bin_path = shutil.which(pkg) or shutil.which(pkg.split("-")[0])
        if bin_path:
            exec_cmd = [bin_path]
            is_term = pkg in ("htop", "mc")
    if not exec_cmd:
        return False, f"Не найден ярлык для запуска {pkg}"
    try:
        if is_term:
            subprocess.Popen(["xfce4-terminal", "-e", " ".join(exec_cmd)], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        else:
            subprocess.Popen(exec_cmd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        return True, f"Запущено: {pkg}"
    except Exception as e:
        return False, f"Ошибка запуска: {e}"


def pin_to_plank(pkg):
    df = find_desktop_file(pkg)
    if not df:
        return False, "Не найден .desktop ярлык для закрепления"
    launchers = os.path.expanduser("~/.config/plank/dock1/launchers")
    os.makedirs(launchers, exist_ok=True)
    name = os.path.splitext(os.path.basename(df))[0]
    dockitem = os.path.join(launchers, f"{name}.dockitem")
    if os.path.isfile(dockitem):
        os.remove(dockitem)
        msg = "Убрано из дока Plank"
    else:
        with open(dockitem, "w", encoding="utf-8") as f:
            f.write(f"[PlankDockItemPreferences]\nLauncher=file://{df}\n")
        msg = "Закреплено в доке Plank"
    subprocess.Popen("pkill plank 2>/dev/null; sleep 0.5; nohup plank >/dev/null 2>&1 &", shell=True)
    return True, msg


def is_pinned_in_plank(pkg):
    df = find_desktop_file(pkg)
    if not df:
        return False
    name = os.path.splitext(os.path.basename(df))[0]
    return os.path.isfile(os.path.expanduser(f"~/.config/plank/dock1/launchers/{name}.dockitem"))


def apply_gradient(widget, c1, c2, radius_top=13, radius_all=0):
    prov = Gtk.CssProvider()
    if radius_all:
        rad = f"border-radius: {radius_all}px;"
    else:
        rad = f"border-top-left-radius: {radius_top}px; border-top-right-radius: {radius_top}px;"
    css = f"* {{ background-image: linear-gradient(135deg, {c1}, {c2}); {rad} }}"
    prov.load_from_data(css.encode("utf-8"))
    widget.get_style_context().add_provider(prov, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1)


def scale_cover(pixbuf, tw, th):
    w, h = pixbuf.get_width(), pixbuf.get_height()
    if w <= 0 or h <= 0:
        return pixbuf
    scale = max(tw / w, th / h)
    nw, nh = max(1, int(w * scale)), max(1, int(h * scale))
    scaled = pixbuf.scale_simple(nw, nh, GdkPixbuf.InterpType.BILINEAR)
    x, y = max(0, (nw - tw) // 2), max(0, (nh - th) // 2)
    return scaled.new_subpixbuf(x, y, min(tw, nw - x), min(th, nh - y))


def scale_contain(pixbuf, max_w, max_h):
    w, h = pixbuf.get_width(), pixbuf.get_height()
    if w <= 0 or h <= 0:
        return pixbuf
    scale = min(max_w / w, max_h / h, 1.0)
    return pixbuf.scale_simple(max(1, int(w * scale)), max(1, int(h * scale)), GdkPixbuf.InterpType.BILINEAR)


class StoreApp(Gtk.Window):
    def __init__(self):
        super().__init__(title="Магазин приложений Debian 12")
        self.set_default_size(1060, 700)
        self.set_icon_name("system-software-install")
        self.icon_theme = Gtk.IconTheme.get_default()

        self.apt_index = {}
        self.installed = get_installed()
        self.current_cat = "featured"
        self.current_query = ""
        self.current_detail_item = None
        self.render_token = 0
        self.search_timer = None
        self.toast_timer = None

        # Очередь задач
        self.busy = False
        self.current_task = None   # (action, pkg, title)
        self.queue = []            # [(action, pkg, title), ...]
        self.current_proc = None
        self.progress_frac = 0.0

        provider = Gtk.CssProvider()
        provider.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        # HeaderBar
        hb = Gtk.HeaderBar(title="Магазин приложений", subtitle="Debian 12 Bookworm")
        hb.set_show_close_button(True)
        self.set_titlebar(hb)

        self.btn_upd = Gtk.Button(label="Обновить базу")
        self.btn_upd.connect("clicked", lambda *_: self.enqueue_task("update", "", "База пакетов"))
        hb.pack_start(self.btn_upd)

        self.btn_upgrade = Gtk.Button(label="Обновления")
        self.btn_upgrade.connect("clicked", lambda *_: self.enqueue_task("upgrade", "", "Все пакеты"))
        self.btn_upgrade.set_no_show_all(True)
        hb.pack_start(self.btn_upgrade)

        self.search_entry = Gtk.SearchEntry()
        self.search_entry.set_placeholder_text("Живой поиск программ...")
        self.search_entry.set_width_chars(28)
        self.search_entry.connect("search-changed", self.on_search_changed)
        self.search_entry.connect("activate", self.on_search_now)
        hb.pack_end(self.search_entry)

        # Основной каркас
        vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.add(vbox)

        # Всплывающее уведомление (Toast)
        self.toast_revealer = Gtk.Revealer()
        self.toast_revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_DOWN)
        self.toast_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self.toast_box.set_margin_top(6)
        self.toast_box.set_margin_bottom(4)
        self.toast_box.set_margin_start(14)
        self.toast_box.set_margin_end(14)
        self.toast_lbl = Gtk.Label(xalign=0)
        self.toast_box.pack_start(self.toast_lbl, True, True, 0)
        self.toast_open_btn = Gtk.Button(label="Открыть")
        self.toast_open_btn.set_no_show_all(True)
        self.toast_box.pack_start(self.toast_open_btn, False, False, 0)
        toast_close = Gtk.Button(label="✕")
        toast_close.set_relief(Gtk.ReliefStyle.NONE)
        toast_close.connect("clicked", lambda *_: self.toast_revealer.set_reveal_child(False))
        self.toast_box.pack_end(toast_close, False, False, 0)
        self.toast_revealer.add(self.toast_box)
        vbox.pack_start(self.toast_revealer, False, False, 0)

        # Центральная часть (сайдбар + контент)
        hbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        vbox.pack_start(hbox, True, True, 0)

        self.sidebar = Gtk.ListBox()
        self.sidebar.set_size_request(198, -1)
        self.sidebar.get_style_context().add_class("store-sidebar")
        self.sidebar.connect("row-selected", self.on_cat_selected)
        for cid, cname, cicon in CATEGORIES:
            row = Gtk.ListBoxRow()
            row.cat_id = cid
            b = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            b.set_margin_top(10)
            b.set_margin_bottom(10)
            b.set_margin_start(14)
            b.set_margin_end(10)
            b.pack_start(Gtk.Image.new_from_icon_name(cicon, Gtk.IconSize.MENU), False, False, 0)
            b.pack_start(Gtk.Label(label=cname, xalign=0), True, True, 0)
            row.add(b)
            self.sidebar.add(row)
        hbox.pack_start(self.sidebar, False, False, 0)

        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.stack.set_transition_duration(130)
        hbox.pack_start(self.stack, True, True, 0)

        # Страница сетки
        grid_scroll = Gtk.ScrolledWindow()
        grid_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.flow = Gtk.FlowBox()
        self.flow.set_valign(Gtk.Align.START)
        self.flow.set_homogeneous(True)
        self.flow.set_max_children_per_line(4)
        self.flow.set_min_children_per_line(2)
        self.flow.set_selection_mode(Gtk.SelectionMode.NONE)
        self.flow.set_row_spacing(14)
        self.flow.set_column_spacing(14)
        self.flow.set_border_width(16)
        grid_scroll.add(self.flow)
        self.stack.add_named(grid_scroll, "grid")

        # Страница подробностей
        detail_scroll = Gtk.ScrolledWindow()
        detail_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.detail_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        self.detail_box.set_border_width(20)
        detail_scroll.add(self.detail_box)
        self.stack.add_named(detail_scroll, "detail")

        # Нижняя панель визуального прогресса + сворачиваемый лог
        bottom = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        bottom.get_style_context().add_class("progress-panel")
        vbox.pack_end(bottom, False, False, 0)

        # Строка активного прогресса (скрыта, когда ничего не ставится)
        self.prog_revealer = Gtk.Revealer()
        self.prog_revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_UP)
        prog_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)

        prog_top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self.spinner = Gtk.Spinner()
        self.stage_lbl = Gtk.Label(xalign=0)
        self.queue_lbl = Gtk.Label(xalign=1)
        self.queue_lbl.set_opacity(0.75)
        self.btn_cancel = Gtk.Button(label="Отменить")
        self.btn_cancel.connect("clicked", self.on_cancel_task)
        prog_top.pack_start(self.spinner, False, False, 0)
        prog_top.pack_start(self.stage_lbl, True, True, 0)
        prog_top.pack_end(self.btn_cancel, False, False, 0)
        prog_top.pack_end(self.queue_lbl, False, False, 6)
        prog_box.pack_start(prog_top, False, False, 0)

        self.progress_bar = Gtk.ProgressBar()
        self.progress_bar.set_show_text(True)
        prog_box.pack_start(self.progress_bar, False, False, 0)
        self.prog_revealer.add(prog_box)
        bottom.pack_start(self.prog_revealer, False, False, 0)

        # Строка статуса и кнопка Лог
        sbar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.status_lbl = Gtk.Label(label="Индексация репозитория Debian 12...", xalign=0)
        self.status_lbl.set_opacity(0.8)
        sbar.pack_start(self.status_lbl, True, True, 0)

        self.log_toggle = Gtk.ToggleButton(label="Лог")
        self.log_toggle.connect("toggled", lambda b: self.log_revealer.set_reveal_child(b.get_active()))
        sbar.pack_end(self.log_toggle, False, False, 0)
        bottom.pack_start(sbar, False, False, 0)

        self.log_revealer = Gtk.Revealer()
        self.log_revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_UP)
        log_scroll = Gtk.ScrolledWindow()
        log_scroll.set_min_content_height(130)
        self.log_view = Gtk.TextView()
        self.log_view.set_editable(False)
        self.log_view.set_monospace(True)
        self.log_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        log_scroll.add(self.log_view)
        self.log_revealer.add(log_scroll)
        bottom.pack_start(self.log_revealer, False, False, 0)

        self.show_all()
        self.sidebar.select_row(self.sidebar.get_row_at_index(0))
        threading.Thread(target=self._init_bg, daemon=True).start()

    def _init_bg(self):
        self.apt_index = build_apt_index()
        total = sum(len(v) for v in self.apt_index.values()) + len(CATALOG)
        GLib.idle_add(self.status_lbl.set_text, f"Готово — доступно графических приложений: {total}")
        cnt = get_upgradable_count()
        GLib.idle_add(self._set_upgrade_badge, cnt)

    def _set_upgrade_badge(self, cnt):
        if cnt > 0:
            self.btn_upgrade.set_label(f"Обновить ({cnt})")
            self.btn_upgrade.get_style_context().add_class("suggested-action")
            self.btn_upgrade.show()
        else:
            self.btn_upgrade.hide()

    def show_toast(self, text, ok=True, open_pkg=None):
        ctx = self.toast_box.get_style_context()
        ctx.remove_class("toast-ok")
        ctx.remove_class("toast-err")
        ctx.add_class("toast-ok" if ok else "toast-err")
        self.toast_lbl.set_markup(f"<b>{GLib.markup_escape_text(text)}</b>")

        if hasattr(self, "_toast_sig") and self._toast_sig:
            self.toast_open_btn.disconnect(self._toast_sig)
            self._toast_sig = None

        if open_pkg:
            self._toast_sig = self.toast_open_btn.connect("clicked", lambda *_: self.on_open_pkg(open_pkg))
            self.toast_open_btn.show()
        else:
            self.toast_open_btn.hide()

        self.toast_revealer.set_reveal_child(True)
        if self.toast_timer:
            GLib.source_remove(self.toast_timer)
        self.toast_timer = GLib.timeout_add(9000, self._hide_toast)

    def _hide_toast(self):
        self.toast_revealer.set_reveal_child(False)
        self.toast_timer = None
        return False

    def resolve_icon(self, names, size=48):
        for name in names:
            if name and self.icon_theme.has_icon(name):
                try:
                    return self.icon_theme.load_icon(name, size, Gtk.IconLookupFlags.FORCE_SIZE)
                except Exception:
                    pass
        try:
            return self.icon_theme.load_icon("package-x-generic", size, Gtk.IconLookupFlags.FORCE_SIZE)
        except Exception:
            return None

    def set_pixbuf_async(self, img_widget, pkg, size_name, max_w, max_h, token, cover=True):
        def worker():
            data = fetch_screenshot_bytes(pkg, size_name)
            if not data or token != self.render_token:
                return
            def apply_img():
                if token != self.render_token or img_widget.get_parent() is None:
                    return
                try:
                    loader = GdkPixbuf.PixbufLoader()
                    loader.write(data)
                    loader.close()
                    pb = loader.get_pixbuf()
                    if pb:
                        scaled = scale_cover(pb, max_w, max_h) if cover else scale_contain(pb, max_w, max_h)
                        img_widget.set_from_pixbuf(scaled)
                except Exception:
                    pass
            GLib.idle_add(apply_img)
        threading.Thread(target=worker, daemon=True).start()

    def pkg_state(self, pkg):
        if self.current_task and self.current_task[1] == pkg:
            return "active"
        if any(t[1] == pkg for t in self.queue):
            return "queued"
        return "idle"

    def on_cat_selected(self, _lb, row):
        if not row:
            return
        self.current_cat = row.cat_id
        self.current_query = ""
        self.search_entry.set_text("")
        self.load_current_view()

    def on_search_changed(self, entry):
        if self.search_timer:
            GLib.source_remove(self.search_timer)
        self.search_timer = GLib.timeout_add(350, self._do_live_search)

    def on_search_now(self, _entry):
        if self.search_timer:
            GLib.source_remove(self.search_timer)
            self.search_timer = None
        self._do_live_search()

    def _do_live_search(self):
        self.search_timer = None
        q = self.search_entry.get_text().strip()
        if len(q) < 2:
            if self.current_query:
                self.current_query = ""
                self.load_current_view()
            return False
        self.current_query = q
        self.installed = get_installed()
        items = search_apt(q, self.installed)
        self.render_grid(items, f"Поиск «{q}»: найдено {len(items)}")
        return False

    def load_current_view(self):
        self.installed = get_installed()
        if self.current_query:
            items = search_apt(self.current_query, self.installed)
            self.render_grid(items, f"Поиск «{self.current_query}»: найдено {len(items)}")
            return

        cat = self.current_cat
        if cat == "featured":
            items = [dict(i, installed=(i["pkg"] in self.installed)) for i in CATALOG if i.get("featured")]
        elif cat == "installed":
            items = [dict(i, installed=True) for i in CATALOG if i["pkg"] in self.installed]
            for p in sorted(self.installed):
                if p in CATALOG_MAP or p.startswith(SKIP_PREFIXES) or p.endswith(SKIP_SUFFIXES):
                    continue
                items.append({
                    "pkg": p, "title": p, "sub": self.installed[p]["desc"],
                    "cat": "system", "icons": [p, "package-x-generic"],
                    "accent": ("#1e293b", "#475569"), "installed": True
                })
                if len(items) >= 90:
                    break
        else:
            curated = [dict(i, installed=(i["pkg"] in self.installed)) for i in CATALOG if i["cat"] == cat]
            extra = [dict(i, installed=(i["pkg"] in self.installed)) for i in self.apt_index.get(cat, [])[:72]]
            items = curated + extra
        self.render_grid(items, f"Показано приложений: {len(items)}")

    def render_grid(self, items, status_text):
        self.render_token += 1
        token = self.render_token
        self.current_detail_item = None
        for ch in self.flow.get_children():
            self.flow.remove(ch)

        for idx, item in enumerate(items):
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
            card.set_size_request(230, 215)
            card.get_style_context().add_class("store-card")

            # Кликабельная область -> подробная карточка
            eb = Gtk.EventBox()
            eb.set_above_child(False)
            eb.connect("button-release-event", lambda _w, _e, it=item: self.show_detail(it))
            card.pack_start(eb, True, True, 0)

            top_v = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
            eb.add(top_v)

            banner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            banner.set_size_request(230, 108)
            c1, c2 = item.get("accent", CAT_ACCENTS.get(item.get("cat", "system"), ("#1e293b", "#475569")))
            apply_gradient(banner, c1, c2, radius_top=13)

            pb_big = self.resolve_icon(item.get("icons", [item["pkg"]]), 48)
            banner_img = Gtk.Image.new_from_pixbuf(pb_big) if pb_big else Gtk.Image.new_from_icon_name("package-x-generic", Gtk.IconSize.DIALOG)
            banner_img.set_halign(Gtk.Align.CENTER)
            banner_img.set_valign(Gtk.Align.CENTER)
            banner.pack_start(banner_img, True, True, 0)
            top_v.pack_start(banner, False, False, 0)

            if idx < 20:
                self.set_pixbuf_async(banner_img, item["pkg"], "small", 230, 108, token, cover=True)

            info_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            info_row.set_margin_top(8)
            info_row.set_margin_start(10)
            info_row.set_margin_end(10)
            top_v.pack_start(info_row, True, True, 0)

            pb_sm = self.resolve_icon(item.get("icons", [item["pkg"]]), 32)
            info_row.pack_start(Gtk.Image.new_from_pixbuf(pb_sm) if pb_sm else Gtk.Image(), False, False, 0)

            tbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
            lbl_t = Gtk.Label(label=item["title"], xalign=0)
            lbl_t.get_style_context().add_class("card-title")
            lbl_t.set_ellipsize(Pango.EllipsizeMode.END)
            tbox.pack_start(lbl_t, False, False, 0)

            lbl_s = Gtk.Label(label=item.get("sub", ""), xalign=0)
            lbl_s.get_style_context().add_class("card-sub")
            lbl_s.set_ellipsize(Pango.EllipsizeMode.END)
            tbox.pack_start(lbl_s, False, False, 0)
            info_row.pack_start(tbox, True, True, 0)

            # Кнопки действий прямо на карточке
            btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            btn_row.set_margin_top(6)
            btn_row.set_margin_bottom(9)
            btn_row.set_margin_start(10)
            btn_row.set_margin_end(10)
            card.pack_end(btn_row, False, False, 0)

            st = self.pkg_state(item["pkg"])
            if st == "active":
                b = Gtk.Button(label="Выполняется…")
                b.set_sensitive(False)
                btn_row.pack_end(b, True, True, 0)
            elif st == "queued":
                b = Gtk.Button(label="В очереди")
                b.set_sensitive(False)
                btn_row.pack_end(b, True, True, 0)
            elif item["installed"]:
                b_open = Gtk.Button(label="Открыть")
                b_open.get_style_context().add_class("suggested-action")
                b_open.connect("clicked", lambda _b, p=item["pkg"]: self.on_open_pkg(p))
                btn_row.pack_start(b_open, True, True, 0)

                b_rm = Gtk.Button(label="Удалить")
                b_rm.get_style_context().add_class("destructive-action")
                b_rm.connect("clicked", lambda _b, it=item: self.enqueue_task("remove", it["pkg"], it["title"]))
                btn_row.pack_end(b_rm, False, False, 0)
            else:
                b_in = Gtk.Button(label="Установить")
                b_in.get_style_context().add_class("suggested-action")
                b_in.connect("clicked", lambda _b, it=item: self.enqueue_task("install", it["pkg"], it["title"]))
                btn_row.pack_end(b_in, True, True, 0)

            self.flow.add(card)

        self.flow.show_all()
        self.stack.set_visible_child_name("grid")
        if not self.busy:
            self.status_lbl.set_text(status_text)

    def show_detail(self, item):
        self.render_token += 1
        token = self.render_token
        pkg = item["pkg"]
        self.current_detail_item = item
        self.installed = get_installed()
        is_inst = pkg in self.installed

        for ch in self.detail_box.get_children():
            self.detail_box.remove(ch)

        btn_back = Gtk.Button(label="← Назад к списку")
        btn_back.set_halign(Gtk.Align.START)
        btn_back.connect("clicked", lambda *_: self.load_current_view())
        self.detail_box.pack_start(btn_back, False, False, 0)

        head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
        head.get_style_context().add_class("detail-box")
        pb = self.resolve_icon(item.get("icons", [pkg]), 64)
        head.pack_start(Gtk.Image.new_from_pixbuf(pb) if pb else Gtk.Image(), False, False, 0)

        info_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        lbl_t = Gtk.Label(xalign=0)
        lbl_t.set_markup(f"<big><b>{GLib.markup_escape_text(item['title'])}</b></big>  <small>({GLib.markup_escape_text(pkg)})</small>")
        info_col.pack_start(lbl_t, False, False, 0)

        lbl_sub = Gtk.Label(label=item.get("sub", ""), xalign=0)
        lbl_sub.set_line_wrap(True)
        info_col.pack_start(lbl_sub, False, False, 0)

        meta_lbl = Gtk.Label(label="Загрузка сведений о пакете...", xalign=0)
        meta_lbl.set_opacity(0.7)
        info_col.pack_start(meta_lbl, False, False, 0)
        head.pack_start(info_col, True, True, 0)

        act_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        act_box.set_valign(Gtk.Align.CENTER)
        st = self.pkg_state(pkg)
        if st == "active":
            b = Gtk.Button(label="Выполняется…")
            b.set_sensitive(False)
            act_box.pack_start(b, False, False, 0)
        elif st == "queued":
            b = Gtk.Button(label="В очереди")
            b.set_sensitive(False)
            act_box.pack_start(b, False, False, 0)
        elif is_inst:
            b_open = Gtk.Button(label="Открыть")
            b_open.get_style_context().add_class("suggested-action")
            b_open.connect("clicked", lambda *_: self.on_open_pkg(pkg))
            act_box.pack_start(b_open, False, False, 0)

            pinned = is_pinned_in_plank(pkg)
            b_pin = Gtk.Button(label="Убрать из дока" if pinned else "В док Plank")
            b_pin.connect("clicked", lambda *_: self.on_pin_pkg(pkg))
            act_box.pack_start(b_pin, False, False, 0)

            b_rem = Gtk.Button(label="Удалить")
            b_rem.get_style_context().add_class("destructive-action")
            b_rem.connect("clicked", lambda *_: self.enqueue_task("remove", pkg, item["title"]))
            act_box.pack_start(b_rem, False, False, 0)
        else:
            b_ins = Gtk.Button(label="Установить")
            b_ins.get_style_context().add_class("suggested-action")
            b_ins.connect("clicked", lambda *_: self.enqueue_task("install", pkg, item["title"]))
            act_box.pack_start(b_ins, False, False, 0)
        head.pack_end(act_box, False, False, 0)
        self.detail_box.pack_start(head, False, False, 0)

        shot_frame = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        shot_frame.set_size_request(-1, 240)
        c1, c2 = item.get("accent", CAT_ACCENTS.get(item.get("cat", "system"), ("#1e293b", "#475569")))
        apply_gradient(shot_frame, c1, c2, radius_all=14)
        shot = Gtk.Image.new_from_pixbuf(pb) if pb else Gtk.Image()
        shot.set_halign(Gtk.Align.CENTER)
        shot.set_valign(Gtk.Align.CENTER)
        shot_frame.pack_start(shot, True, True, 12)
        self.detail_box.pack_start(shot_frame, False, False, 0)
        self.set_pixbuf_async(shot, pkg, "large", 680, 340, token, cover=False)

        desc_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        desc_card.get_style_context().add_class("detail-box")
        desc_lbl = Gtk.Label(label="", xalign=0)
        desc_lbl.set_line_wrap(True)
        desc_lbl.set_selectable(True)
        desc_card.pack_start(desc_lbl, False, False, 0)
        self.detail_box.pack_start(desc_card, False, False, 0)

        self.detail_box.show_all()
        self.stack.set_visible_child_name("detail")

        def load_meta():
            ver, sz, full_d = get_pkg_details(pkg, self.installed)
            if token != self.render_token:
                return
            GLib.idle_add(meta_lbl.set_text, f"Версия: {ver}   •   Размер: {sz}")
            GLib.idle_add(desc_lbl.set_text, full_d or item.get("sub", "Описание отсутствует."))
        threading.Thread(target=load_meta, daemon=True).start()

    def on_open_pkg(self, pkg):
        ok, msg = launch_package(pkg)
        self.status_lbl.set_text(msg)
        if not ok:
            self.show_toast(msg, ok=False)

    def on_pin_pkg(self, pkg):
        ok, msg = pin_to_plank(pkg)
        self.show_toast(msg, ok=ok)
        if self.current_detail_item:
            self.show_detail(self.current_detail_item)

    def append_log(self, text):
        buf = self.log_view.get_buffer()
        buf.insert(buf.get_end_iter(), text)
        self.log_view.scroll_to_iter(buf.get_end_iter(), 0.0, False, 0.0, 1.0)

    def update_queue_label(self):
        n = len(self.queue)
        self.queue_lbl.set_text(f"В очереди: {n}" if n > 0 else "")

    def enqueue_task(self, action, pkg, title):
        if pkg and not PKG_RE.match(pkg):
            return
        if self.current_task and self.current_task[0] == action and self.current_task[1] == pkg:
            return
        if any(t[0] == action and t[1] == pkg for t in self.queue):
            return
        self.queue.append((action, pkg, title))
        self.update_queue_label()
        if not self.busy:
            self._start_next_task()
        else:
            self._refresh_current_ui()

    def on_cancel_task(self, *_):
        self.queue.clear()
        self.update_queue_label()
        if self.current_proc and self.current_proc.poll() is None:
            # Останавливаем только если ещё не на этапе настройки dpkg
            if self.progress_frac < 0.60:
                try:
                    self.current_proc.terminate()
                    self.show_toast("Загрузка отменена, очередь очищена", ok=False)
                except Exception:
                    pass
            else:
                self.show_toast("Очередь очищена (текущая распаковка завершится безопасно)", ok=True)

    def _refresh_current_ui(self):
        if self.current_detail_item:
            self.show_detail(self.current_detail_item)
        else:
            self.load_current_view()

    def _start_next_task(self):
        if not self.queue:
            self.busy = False
            self.current_task = None
            self.spinner.stop()
            self.prog_revealer.set_reveal_child(False)
            self.btn_upd.set_sensitive(True)
            self.btn_upgrade.set_sensitive(True)
            return

        action, pkg, title = self.queue.pop(0)
        self.busy = True
        self.current_task = (action, pkg, title)
        self.progress_frac = 0.05
        self.btn_upd.set_sensitive(False)
        self.btn_upgrade.set_sensitive(False)
        self.spinner.start()
        self.prog_revealer.set_reveal_child(True)
        self.update_queue_label()
        self.log_view.get_buffer().set_text("")
        self._refresh_current_ui()

        if action == "update":
            cmd = ["sudo", "-n", "DEBIAN_FRONTEND=noninteractive", "/usr/bin/apt-get", "update"]
            head_txt = "Обновление базы пакетов Debian 12…"
        elif action == "upgrade":
            cmd = ["sudo", "-n", "DEBIAN_FRONTEND=noninteractive", "/usr/bin/apt-get", "upgrade", "-y"]
            head_txt = "Обновление установленных программ…"
        elif action == "install":
            cmd = ["sudo", "-n", "DEBIAN_FRONTEND=noninteractive", "/usr/bin/apt-get", "install", "-y", "--", pkg]
            head_txt = f"Установка {title}…"
        else:
            cmd = ["sudo", "-n", "DEBIAN_FRONTEND=noninteractive", "/usr/bin/apt-get", "remove", "-y", "--", pkg]
            head_txt = f"Удаление {title}…"

        self._set_progress(0.06, head_txt)

        def worker():
            GLib.idle_add(self.append_log, f"$ {' '.join(cmd)}\n")
            rc = 1
            dl_count = 0
            unpack_count = 0
            setup_count = 0
            try:
                proc = subprocess.Popen(
                    cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    stdin=subprocess.DEVNULL, text=True, errors="replace", bufsize=1
                )
                self.current_proc = proc
                for line in proc.stdout:
                    GLib.idle_add(self.append_log, line)
                    low = line.lower()
                    if "reading package lists" in low or "чтение списков" in low:
                        GLib.idle_add(self._set_progress, 0.10, f"{head_txt} (чтение списков)")
                    elif "building dependency tree" in low or "построение дерева" in low:
                        GLib.idle_add(self._set_progress, 0.16, f"{head_txt} (проверка зависимостей)")
                    elif "need to get" in low or "необходимо получить" in low:
                        GLib.idle_add(self._set_progress, 0.22, f"{head_txt} (подготовка загрузки)")
                    elif line.startswith(("Get:", "Пол:", "Hit:", "Сущ:")):
                        dl_count += 1
                        frac = min(0.58, 0.22 + dl_count * 0.035)
                        GLib.idle_add(self._set_progress, frac, f"{head_txt} (скачивание: {dl_count})")
                    elif "fetched" in low or "получено" in low:
                        GLib.idle_add(self._set_progress, 0.60, f"{head_txt} (загрузка завершена)")
                    elif "unpacking " in low or "распаковывается " in low:
                        unpack_count += 1
                        frac = min(0.80, 0.62 + unpack_count * 0.025)
                        GLib.idle_add(self._set_progress, frac, f"{head_txt} (распаковка: {unpack_count})")
                    elif "setting up " in low or "настраивается " in low:
                        setup_count += 1
                        frac = min(0.94, 0.81 + setup_count * 0.025)
                        GLib.idle_add(self._set_progress, frac, f"{head_txt} (настройка: {setup_count})")
                    elif "removing " in low or "удаляется " in low:
                        unpack_count += 1
                        frac = min(0.85, 0.30 + unpack_count * 0.12)
                        GLib.idle_add(self._set_progress, frac, f"{head_txt} (удаление)")
                    elif "processing triggers" in low or "обрабатываются триггеры" in low:
                        GLib.idle_add(self._set_progress, 0.96, f"{head_txt} (завершение)")
                rc = proc.wait()
            except Exception as e:
                GLib.idle_add(self.append_log, f"Ошибка: {e}\n")
            finally:
                self.current_proc = None

            if action == "update" and rc == 0:
                self.apt_index = build_apt_index()
            up_cnt = get_upgradable_count() if action in ("update", "upgrade") else None
            GLib.idle_add(self._on_task_done, action, pkg, title, rc, up_cnt)

        threading.Thread(target=worker, daemon=True).start()

    def _set_progress(self, frac, stage_text):
        self.progress_frac = max(self.progress_frac, min(1.0, frac))
        self.progress_bar.set_fraction(self.progress_frac)
        self.progress_bar.set_text(f"{int(self.progress_frac * 100)}%")
        self.stage_lbl.set_markup(f"<b>{GLib.markup_escape_text(stage_text)}</b>")

    def _on_task_done(self, action, pkg, title, rc, up_cnt):
        self.installed = get_installed()
        if up_cnt is not None:
            self._set_upgrade_badge(up_cnt)

        if rc == 0:
            self._set_progress(1.0, f"Готово: {title}")
            if action == "install":
                self.show_toast(f"✓ {title} установлено!", ok=True, open_pkg=pkg)
            elif action == "remove":
                self.show_toast(f"✓ {title} удалено", ok=True)
            elif action == "upgrade":
                self.show_toast("✓ Все программы обновлены!", ok=True)
            else:
                self.show_toast("✓ База пакетов обновлена", ok=True)
        else:
            self.log_toggle.set_active(True)
            self.show_toast(f"Ошибка при выполнении «{title}» (код {rc}) — смотрите лог", ok=False)

        if self.queue:
            self._start_next_task()
        else:
            self.busy = False
            self.current_task = None
            self.spinner.stop()
            self.btn_upd.set_sensitive(True)
            self.btn_upgrade.set_sensitive(True)
            GLib.timeout_add(1200, lambda: (self.prog_revealer.set_reveal_child(False) if not self.busy else None) or False)
            self._refresh_current_ui()


if __name__ == "__main__":
    win = StoreApp()
    win.connect("destroy", Gtk.main_quit)
    Gtk.main()
