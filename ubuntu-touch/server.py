#!/usr/bin/env python3
import json
import os
import shutil
import socket
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HOME = os.path.expanduser("~")
ROOT = os.path.join(HOME, "debian12")
CONT_HOME = os.path.join(ROOT, "home", "phablet")
VNC_DIR = os.path.join(CONT_HOME, ".vnc")
RES_FILE = os.path.join(VNC_DIR, "resolution")
PASS_FILE = os.path.join(HOME, ".vnc", ".sudo_pass")
SETUP_SH = os.path.join(HOME, "xfce-gui", "setup_debian.sh")
SERVICE = "xfce-desktop.service"

install_lock = threading.Lock()
install_state = {"running": False, "progress": 0, "done": False, "error": "", "log": []}

pc_audio_lock = threading.Lock()
pc_proc_mu = threading.Lock()
pc_proc = None
pc_conn = None
pc_stop_ev = threading.Event()

phone_audio_mu = threading.Lock()
phone_rec = None
phone_play = None


def is_installed():
  return os.path.isfile(os.path.join(ROOT, "home", "phablet", ".vnc", "passwd"))


def is_vnc_active():
  r = subprocess.run(["pgrep", "-x", "Xtigervnc"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
  return r.returncode == 0


def is_novnc_ready():
  s = socket.socket()
  s.settimeout(0.25)
  try:
    s.connect(("127.0.0.1", 6080))
    return True
  except Exception:
    return False
  finally:
    s.close()


def get_ip():
  try:
    out = subprocess.check_output(["hostname", "-I"], text=True).strip()
    for part in out.split():
      if "." in part and not part.startswith("127."):
        return part
  except Exception:
    pass
  return "127.0.0.1"


def get_free_gb():
  try:
    st = os.statvfs(HOME)
    return round((st.f_bavail * st.f_frsize) / (1024 ** 3), 1)
  except Exception:
    return 0.0


def read_text(path, default=""):
  try:
    with open(path, "r", encoding="utf-8") as f:
      return f.read().strip() or default
  except Exception:
    return default


def tail_file(path, n=35):
  try:
    with open(path, "r", encoding="utf-8", errors="replace") as f:
      return "".join(f.readlines()[-n:])
  except Exception:
    return "(пусто)\n"


def run_sudo(cmd_list):
  if not os.path.isfile(PASS_FILE):
    return False, "Не сохранён пароль sudo"
  with open(PASS_FILE, "rb") as pf:
    p = subprocess.run(["sudo", "-S", "-p", ""] + cmd_list, stdin=pf, capture_output=True, text=True)
  return p.returncode == 0, (p.stdout + p.stderr).strip()


def ensure_pc_sink():
  try:
    out = subprocess.check_output(["pactl", "list", "short", "sinks"], text=True, stderr=subprocess.DEVNULL)
    if "pc_audio" not in out:
      subprocess.run(
        ["pactl", "load-module", "module-null-sink", "sink_name=pc_audio", "rate=44100", "sink_properties=device.description=PC_Audio"],
        stderr=subprocess.DEVNULL,
      )
    subprocess.run(["pactl", "set-sink-mute", "pc_audio", "0"], stderr=subprocess.DEVNULL)
  except Exception:
    pass


def is_phone_audio_on():
  with phone_audio_mu:
    return phone_rec is not None and phone_rec.poll() is None and phone_play is not None and phone_play.poll() is None


def set_phone_audio(enabled):
  global phone_rec, phone_play
  with phone_audio_mu:
    for p in (phone_rec, phone_play):
      if p is not None:
        try:
          p.kill()
          p.wait(timeout=1)
        except Exception:
          pass
    phone_rec = None
    phone_play = None
    if not enabled:
      return False

    ensure_pc_sink()
    parec_bin = shutil.which("parec") or "/usr/bin/parec"
    pacat_bin = shutil.which("pacat") or "/usr/bin/pacat"
    try:
      rec = subprocess.Popen(
        [parec_bin, "-d", "pc_audio.monitor", "--format=s16le", "--rate=44100", "--channels=2", "--latency-msec=60"],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
      )
      play = subprocess.Popen(
        [pacat_bin, "--playback", "-d", "sink.primary_output", "--format=s16le", "--rate=44100", "--channels=2", "--latency-msec=60", "--property=media.role=multimedia"],
        stdin=rec.stdout,
        stderr=subprocess.DEVNULL,
      )
      rec.stdout.close()
      phone_rec = rec
      phone_play = play
      return True
    except Exception:
      return False


def is_pc_audio_connected():
  with pc_proc_mu:
    return pc_conn is not None


def kill_pc_audio():
  global pc_proc, pc_conn
  pc_stop_ev.set()
  with pc_proc_mu:
    if pc_proc is not None:
      try:
        pc_proc.kill()
      except Exception:
        pass
      pc_proc = None
    if pc_conn is not None:
      try:
        pc_conn.close()
      except Exception:
        pass
      pc_conn = None


def handle_audio_client(conn):
  global pc_proc, pc_conn
  kill_pc_audio()
  with pc_audio_lock:
    pc_stop_ev.clear()
    ensure_pc_sink()
    proc = None
    try:
      parec_bin = shutil.which("parec") or "/usr/bin/parec"
      proc = subprocess.Popen(
        [parec_bin, "-d", "pc_audio.monitor", "--format=s16le", "--rate=44100", "--channels=2", "--latency-msec=80"],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
      )
      with pc_proc_mu:
        pc_proc = proc
        pc_conn = conn
      while not pc_stop_ev.is_set():
        chunk = proc.stdout.read(4096)
        if not chunk:
          break
        conn.sendall(chunk)
    except Exception:
      pass
    finally:
      with pc_proc_mu:
        if pc_proc is proc:
          pc_proc = None
        if pc_conn is conn:
          pc_conn = None
      if proc is not None:
        try:
          proc.kill()
          proc.wait(timeout=1)
        except Exception:
          pass
      try:
        conn.close()
      except Exception:
        pass


def start_audio_tcp_server():
  def loop():
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("0.0.0.0", 5905))
    srv.listen(4)
    while True:
      try:
        conn, _ = srv.accept()
        threading.Thread(target=handle_audio_client, args=(conn,), daemon=True).start()
      except Exception:
        time.sleep(0.5)
  threading.Thread(target=loop, daemon=True).start()


def do_install(sudo_pass, vnc_pass, opt_theme, opt_store, extra_pkgs):
  with install_lock:
    install_state.update({"running": True, "progress": 3, "done": False, "error": "", "log": ["Проверка пароля sudo..."]})
  os.makedirs(os.path.dirname(PASS_FILE), exist_ok=True)
  with open(PASS_FILE, "w", encoding="utf-8") as f:
    f.write(sudo_pass + "\n")
  os.chmod(PASS_FILE, 0o600)

  ok, _ = run_sudo(["id"])
  if not ok:
    with install_lock:
      install_state.update({"running": False, "error": "Неверный пароль телефона (sudo)"})
    return

  cmd = ["sudo", "-S", "-p", "", "bash", SETUP_SH, vnc_pass, "1" if opt_theme else "0", "1" if opt_store else "0", extra_pkgs]
  with open(PASS_FILE, "rb") as pf:
    proc = subprocess.Popen(cmd, stdin=pf, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
    for line in proc.stdout:
      line = line.rstrip()
      with install_lock:
        install_state["log"].append(line)
        if len(install_state["log"]) > 250:
          install_state["log"] = install_state["log"][-250:]
        if line.startswith("[") and "%]" in line:
          try:
            install_state["progress"] = int(line[1:line.index("%]")])
          except Exception:
            pass
    rc = proc.wait()

  with install_lock:
    install_state["running"] = False
    if rc == 0:
      install_state["progress"] = 100
      install_state["done"] = True
    else:
      install_state["error"] = f"Установка завершилась с кодом {rc}"


HTML = r"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no">
<title>Debian 12 Desktop</title>
<style>
  :root{--bg:#0b1120;--card:#111827;--card2:#1e293b;--border:rgba(255,255,255,.09);--text:#f1f5f9;--muted:#94a3b8;--accent:#38bdf8;--green:#22c55e;--red:#ef4444;}
  *{box-sizing:border-box;-webkit-tap-highlight-color:transparent;}
  body{margin:0;padding:16px;background:radial-gradient(circle at top right,#172554 0%,var(--bg) 55%);color:var(--text);font-family:system-ui,-apple-system,sans-serif;font-size:15px;min-height:100vh;}
  .top{display:flex;justify-content:space-between;align-items:center;margin-bottom:14px;}
  .title h1{margin:0;font-size:20px;font-weight:700;}
  .title span{font-size:12px;color:var(--muted);}
  .pill{display:inline-flex;align-items:center;gap:6px;padding:6px 12px;border-radius:999px;background:rgba(255,255,255,.06);border:1px solid var(--border);font-size:12.5px;font-weight:600;}
  .dot{width:9px;height:9px;border-radius:50%;background:var(--muted);}
  .dot.on{background:var(--green);box-shadow:0 0 8px var(--green);}
  .dot.off{background:var(--red);}
  .tabs{display:grid;grid-template-columns:repeat(3,1fr);gap:6px;background:rgba(17,24,39,.85);padding:4px;border-radius:12px;border:1px solid var(--border);margin-bottom:14px;}
  .tab{border:none;background:transparent;color:var(--muted);padding:10px;border-radius:9px;font-size:14px;font-weight:600;}
  .tab.active{background:var(--card2);color:var(--text);}
  .panel{display:none;flex-direction:column;gap:12px;}
  .panel.active{display:flex;}
  .card{background:rgba(17,24,39,.88);border:1px solid var(--border);border-radius:16px;padding:15px;}
  .ct{font-size:11.5px;text-transform:uppercase;letter-spacing:.7px;color:var(--muted);margin-bottom:10px;font-weight:700;}
  .btn{width:100%;border:1px solid var(--border);background:var(--card2);color:var(--text);padding:13px;border-radius:12px;font-size:15px;font-weight:600;cursor:pointer;}
  .btn:disabled{opacity:.5;}
  .btn-start{background:linear-gradient(135deg,#16a34a,#22c55e);border:none;color:#fff;}
  .btn-stop{background:linear-gradient(135deg,#dc2626,#ef4444);border:none;color:#fff;}
  .btn-open{background:linear-gradient(135deg,#0ea5e9,#6366f1);border:none;color:#fff;box-shadow:0 6px 18px rgba(14,165,233,.25);}
  .btn-audio-on{background:rgba(34,197,94,.18);border-color:rgba(34,197,94,.5);color:#4ade80;}
  .btn-danger{background:rgba(239,68,68,.15);border-color:rgba(239,68,68,.4);color:#f87171;}
  input,select{width:100%;padding:11px 12px;border-radius:10px;border:1px solid var(--border);background:#0f172a;color:var(--text);font-size:15px;margin-bottom:8px;}
  .kv{display:flex;justify-content:space-between;padding:7px 0;border-bottom:1px solid rgba(255,255,255,.05);font-size:14px;}
  .kv:last-child{border-bottom:none;}
  .chk{display:flex;align-items:center;gap:10px;padding:7px 0;font-size:14.5px;}
  .chk input{width:20px;height:20px;margin:0;accent-color:var(--accent);}
  .bar-bg{height:10px;background:#0f172a;border-radius:10px;overflow:hidden;margin:10px 0;}
  .bar{height:100%;width:0%;background:linear-gradient(90deg,#0ea5e9,#22c55e);transition:width .3s;}
  pre{margin:0;background:#090d16;border:1px solid var(--border);border-radius:10px;padding:10px;font-size:11.5px;color:#cbd5e1;white-space:pre-wrap;max-height:280px;overflow:auto;}
  .msg{text-align:center;font-size:13px;color:var(--accent);min-height:18px;}
</style>
</head>
<body>
  <div class="top">
    <div class="title">
      <h1>Debian 12 Desktop</h1>
      <span>v2.1 • Ubuntu Touch</span>
    </div>
    <div class="pill"><span class="dot" id="dot"></span><span id="badge">...</span></div>
  </div>

  <div id="wizard" style="display:none;">
    <div class="card">
      <div class="ct">Первичная установка Debian 12</div>
      <div class="kv"><span>Свободно на диске</span><b id="wFree">—</b></div>
      <div style="height:10px"></div>
      <input type="password" id="wSudo" placeholder="Пароль от телефона (sudo)">
      <input type="password" id="wVnc" placeholder="Придумайте пароль для VNC (от 6 симв.)">
      <label class="chk"><input type="checkbox" id="wTheme" checked> Тема Orchis + иконки Papirus + док Plank</label>
      <label class="chk"><input type="checkbox" id="wStore" checked> Магазин приложений 2.0</label>
      <label class="chk"><input type="checkbox" id="wFirefox" checked> Браузер Firefox ESR</label>
      <label class="chk"><input type="checkbox" id="wOffice"> Офисный пакет LibreOffice</label>
      <div style="height:8px"></div>
      <button class="btn btn-open" id="btnInst" onclick="startInstall()">Установить Debian 12</button>
      <div class="bar-bg"><div class="bar" id="wBar"></div></div>
      <div class="msg" id="wMsg"></div>
      <pre id="wLog" style="margin-top:8px;display:none;"></pre>
    </div>
  </div>

  <div id="dash" style="display:none;">
    <div class="tabs">
      <button class="tab active" onclick="openTab('main',this)">Главная</button>
      <button class="tab" onclick="openTab('cfg',this)">Настройки</button>
      <button class="tab" onclick="openTab('logs',this)">Логи</button>
    </div>

    <div id="tab-main" class="panel active">
      <button class="btn btn-start" id="btnPower" onclick="togglePower()">Включить рабочий стол</button>
      <button class="btn btn-open" onclick="openOnPhone()">Открыть рабочий стол на телефоне</button>

      <div class="card">
        <div class="ct">Звук Debian 12 (виртуальный драйвер)</div>
        <div class="kv"><span>Вывод на ПК (порт 5905)</span><b id="vPcAudio">Ожидание ПК</b></div>
        <div style="height:8px"></div>
        <button class="btn" id="btnPhoneAudio" onclick="togglePhoneAudio()">Звук на телефоне: ВЫКЛ</button>
      </div>

      <div class="card">
        <div class="ct">Данные для подключения с ПК</div>
        <div class="kv"><span>IP телефона (Wi-Fi)</span><b id="vIp">—</b></div>
        <div class="kv"><span>Порты (VNC / Звук / API)</span><b>5901 / 5905 / 8765</b></div>
        <div class="kv"><span>Разрешение</span><b id="vRes">—</b></div>
        <div class="kv"><span>Свободно места</span><b id="vFree">—</b></div>
      </div>
      <div class="msg" id="mMsg"></div>
    </div>

    <div id="tab-cfg" class="panel">
      <div class="card">
        <div class="ct">Разрешение экрана</div>
        <select id="selRes" onchange="saveRes()">
          <option value="1920x1080">1920 × 1080 (Full HD — ПК)</option>
          <option value="1600x900">1600 × 900 (HD+ — ПК)</option>
          <option value="1366x768">1366 × 768 (Ноутбук)</option>
          <option value="1280x720">1280 × 720 (HD — ПК / телефон)</option>
          <option value="960x540">960 × 540 (Крупно для экрана телефона)</option>
          <option value="2560x1440">2560 × 1440 (2K QHD)</option>
        </select>
      </div>

      <div class="card">
        <div class="ct">Сменить пароль VNC</div>
        <input type="password" id="newVncPass" placeholder="Новый пароль (минимум 6 символов)">
        <button class="btn" onclick="changeVncPass()">Сохранить пароль VNC</button>
      </div>

      <div class="card">
        <div class="ct">Обслуживание</div>
        <button class="btn" style="margin-bottom:8px;" onclick="cleanApt()">Очистить кэш APT</button>
        <button class="btn btn-danger" onclick="removeDebian()">Удалить Debian 12 полностью</button>
      </div>
      <div class="msg" id="cMsg"></div>
    </div>

    <div id="tab-logs" class="panel">
      <div class="card">
        <div class="ct">Журналы служб</div>
        <button class="btn" style="margin-bottom:10px;" onclick="loadLogs()">Обновить логи</button>
        <pre id="logBox">Нажмите «Обновить логи»</pre>
      </div>
    </div>
  </div>

  <div id="vncWrap" style="display:none;position:fixed;inset:0;z-index:9999;background:#000;">
    <button onclick="closeVncOverlay()" style="position:fixed;top:8px;right:8px;z-index:10000;padding:6px 12px;border-radius:10px;border:1px solid rgba(255,255,255,.25);background:rgba(15,23,42,.82);color:#f1f5f9;font-size:12px;font-weight:600;">← Панель</button>
    <iframe id="vncFrame" allow="fullscreen; clipboard-read; clipboard-write" allowfullscreen style="width:100%;height:100%;border:none;"></iframe>
  </div>

<script>
let st = {state:"inactive", installed:false, novnc:false, phone_audio:false, pc_audio:false};

function openTab(name, el){
  document.querySelectorAll(".tab").forEach(t=>t.classList.remove("active"));
  document.querySelectorAll(".panel").forEach(p=>p.classList.remove("active"));
  el.classList.add("active");
  document.getElementById("tab-"+name).classList.add("active");
  if(name==="logs") loadLogs();
}

function openVncOverlay(){
  document.getElementById("vncFrame").src="http://127.0.0.1:6080/vnc.html?autoconnect=true&resize=scale&reconnect=true";
  document.getElementById("vncWrap").style.display="block";
  document.getElementById("mMsg").textContent="";
}

function closeVncOverlay(){
  document.getElementById("vncWrap").style.display="none";
  document.getElementById("vncFrame").src="about:blank";
  pollStatus();
}

async function pollStatus(){
  try{
    const r = await fetch("/api/status");
    st = await r.json();
    document.getElementById("wizard").style.display = st.installed ? "none" : "block";
    document.getElementById("dash").style.display = st.installed ? "block" : "none";
    document.getElementById("wFree").textContent = st.free_gb + " ГБ";
    const dot = document.getElementById("dot");
    const badge = document.getElementById("badge");
    const bp = document.getElementById("btnPower");
    if(!st.installed){
      dot.className="dot"; badge.textContent="Не установлен"; return;
    }
    const on = st.state === "active";
    dot.className = "dot " + (on ? "on" : "off");
    badge.textContent = on ? "Активен" : "Выключен";
    bp.className = "btn " + (on ? "btn-stop" : "btn-start");
    bp.textContent = on ? "Выключить рабочий стол" : "Включить рабочий стол";
    document.getElementById("vIp").textContent = st.ip;
    document.getElementById("vRes").textContent = st.resolution;
    document.getElementById("vFree").textContent = st.free_gb + " ГБ";
    document.getElementById("selRes").value = st.resolution;
    document.getElementById("vPcAudio").textContent = st.pc_audio ? "Подключён (идёт звук)" : "Готов (по умолчанию)";
    const bpa = document.getElementById("btnPhoneAudio");
    bpa.className = "btn" + (st.phone_audio ? " btn-audio-on" : "");
    bpa.textContent = st.phone_audio ? "Звук на телефоне: ВКЛ (выключить)" : "Звук на телефоне: ВЫКЛ (включить)";
  }catch(e){}
}

async function togglePower(){
  const act = st.state === "active" ? "stop" : "start";
  document.getElementById("mMsg").textContent = act==="start" ? "Запуск Debian 12..." : "Выключение...";
  await fetch("/api/"+act, {method:"POST"});
  setTimeout(()=>{ document.getElementById("mMsg").textContent=""; pollStatus(); }, 1800);
}

async function togglePhoneAudio(){
  const next = !st.phone_audio;
  await fetch("/api/phone_audio", {method:"POST", body:JSON.stringify({enabled:next})});
  document.getElementById("mMsg").textContent = next ? "Звук Debian включён на телефоне" : "Звук на телефоне выключен";
  pollStatus();
}

async function openOnPhone(){
  const msg = document.getElementById("mMsg");
  if(st.state !== "active"){
    msg.textContent = "Включаем Debian 12...";
    await fetch("/api/start", {method:"POST"});
  }
  msg.textContent = "Подготовка экрана (noVNC)...";
  for(let i=0;i<15;i++){
    const r = await fetch("/api/status");
    const d = await r.json();
    if(d.novnc){
      openVncOverlay();
      return;
    }
    await new Promise(res=>setTimeout(res, 500));
  }
  msg.textContent = "noVNC не ответил — перезапустите рабочий стол";
}

async function saveRes(){
  const resolution = document.getElementById("selRes").value;
  await fetch("/api/resolution", {method:"POST", body:JSON.stringify({resolution})});
  document.getElementById("cMsg").textContent = "Сохранено: " + resolution + " (применится при перезапуске)";
  pollStatus();
}

async function changeVncPass(){
  const p = document.getElementById("newVncPass").value;
  if(p.length < 6){ document.getElementById("cMsg").textContent = "Минимум 6 символов"; return; }
  const r = await fetch("/api/vncpass", {method:"POST", body:JSON.stringify({password:p})});
  const d = await r.json();
  document.getElementById("cMsg").textContent = d.message || "Готово";
  document.getElementById("newVncPass").value = "";
}

async function cleanApt(){
  document.getElementById("cMsg").textContent = "Очистка кэша APT...";
  const r = await fetch("/api/clean", {method:"POST"});
  const d = await r.json();
  document.getElementById("cMsg").textContent = d.message || "Очищено";
  pollStatus();
}

async function removeDebian(){
  if(!confirm("Удалить папку ~/debian12 со всеми программами?")) return;
  document.getElementById("cMsg").textContent = "Удаление Debian 12...";
  await fetch("/api/uninstall", {method:"POST"});
  pollStatus();
}

async function loadLogs(){
  const r = await fetch("/api/logs");
  const d = await r.json();
  document.getElementById("logBox").textContent = d.logs;
}

async function startInstall(){
  const sudo_pass = document.getElementById("wSudo").value;
  const vnc_pass = document.getElementById("wVnc").value;
  if(!sudo_pass || vnc_pass.length < 6){
    document.getElementById("wMsg").textContent = "Введите пароль телефона и пароль VNC (от 6 симв.)";
    return;
  }
  const extra = [];
  if(document.getElementById("wFirefox").checked) extra.push("firefox-esr");
  if(document.getElementById("wOffice").checked) extra.push("libreoffice");
  document.getElementById("btnInst").disabled = true;
  document.getElementById("wLog").style.display = "block";
  await fetch("/api/install", {method:"POST", body:JSON.stringify({
    sudo_pass, vnc_pass,
    theme: document.getElementById("wTheme").checked,
    store: document.getElementById("wStore").checked,
    extra: extra.join(" ")
  })});
  const t = setInterval(async ()=>{
    const r = await fetch("/api/install_status");
    const d = await r.json();
    document.getElementById("wBar").style.width = d.progress + "%";
    document.getElementById("wLog").textContent = d.log.join("\n");
    document.getElementById("wLog").scrollTop = 99999;
    if(d.error){
      clearInterval(t);
      document.getElementById("wMsg").textContent = d.error;
      document.getElementById("btnInst").disabled = false;
    } else if(d.done){
      clearInterval(t);
      document.getElementById("wMsg").textContent = "Установка завершена!";
      setTimeout(pollStatus, 1000);
    }
  }, 1200);
}

pollStatus();
setInterval(pollStatus, 4000);
</script>
</body>
</html>"""


class Handler(BaseHTTPRequestHandler):
  def log_message(self, fmt, *args):
    pass

  def send_json(self, data, code=200):
    raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
    self.send_response(code)
    self.send_header("Content-Type", "application/json; charset=utf-8")
    self.send_header("Cache-Control", "no-store")
    self.send_header("Content-Length", str(len(raw)))
    self.end_headers()
    self.wfile.write(raw)

  def read_json(self):
    ln = int(self.headers.get("Content-Length", "0") or "0")
    if ln <= 0:
      return {}
    try:
      return json.loads(self.rfile.read(ln).decode("utf-8"))
    except Exception:
      return {}

  def do_GET(self):
    if self.path == "/":
      raw = HTML.encode("utf-8")
      self.send_response(200)
      self.send_header("Content-Type", "text/html; charset=utf-8")
      self.send_header("Cache-Control", "no-store")
      self.send_header("Content-Length", str(len(raw)))
      self.end_headers()
      self.wfile.write(raw)
    elif self.path == "/api/status":
      self.send_json({
        "installed": is_installed(),
        "state": "active" if is_vnc_active() else "inactive",
        "novnc": is_novnc_ready(),
        "ip": get_ip(),
        "resolution": read_text(RES_FILE, "1920x1080"),
        "phone_audio": is_phone_audio_on(),
        "pc_audio": is_pc_audio_connected(),
        "free_gb": get_free_gb(),
      })
    elif self.path == "/api/install_status":
      with install_lock:
        self.send_json(dict(install_state))
    elif self.path == "/api/logs":
      txt = (
        "=== SERVICE ===\n" + tail_file(os.path.join(HOME, ".vnc", "service.log")) +
        "\n=== VNC ===\n" + tail_file(os.path.join(VNC_DIR, "vnc.log")) +
        "\n=== NOVNC ===\n" + tail_file(os.path.join(VNC_DIR, "novnc.log"))
      )
      self.send_json({"logs": txt})
    else:
      self.send_response(404)
      self.end_headers()

  def do_POST(self):
    data = self.read_json()
    if self.path == "/api/start":
      ensure_pc_sink()
      subprocess.run(["systemctl", "--user", "reset-failed", SERVICE], stderr=subprocess.DEVNULL)
      subprocess.run(["systemctl", "--user", "start", SERVICE], stderr=subprocess.DEVNULL)
      time.sleep(1.5)
      self.send_json({"state": "active" if is_vnc_active() else "inactive"})
    elif self.path == "/api/stop":
      set_phone_audio(False)
      subprocess.run(["systemctl", "--user", "stop", SERVICE], stderr=subprocess.DEVNULL)
      subprocess.run(["pkill", "-x", "Xtigervnc"], stderr=subprocess.DEVNULL)
      subprocess.run(["pkill", "-x", "websockify"], stderr=subprocess.DEVNULL)
      self.send_json({"state": "inactive"})
    elif self.path == "/api/phone_audio":
      on = set_phone_audio(bool(data.get("enabled", False)))
      self.send_json({"ok": True, "phone_audio": on})
    elif self.path == "/api/resolution":
      res = data.get("resolution", "1920x1080")
      os.makedirs(VNC_DIR, exist_ok=True)
      with open(RES_FILE, "w", encoding="utf-8") as f:
        f.write(res + "\n")
      self.send_json({"ok": True, "resolution": res})
    elif self.path == "/api/vncpass":
      pw = data.get("password", "")
      if len(pw) < 6:
        self.send_json({"ok": False, "message": "Минимум 6 символов"})
        return
      ok, _ = run_sudo(["chroot", ROOT, "/bin/su", "-", "phablet", "-c", f"printf '%s\\n%s\\nn\\n' '{pw}' '{pw}' | tigervncpasswd"])
      self.send_json({"ok": ok, "message": "Пароль VNC обновлён" if ok else "Ошибка смены пароля"})
    elif self.path == "/api/clean":
      ok, _ = run_sudo(["chroot", ROOT, "apt-get", "clean"])
      self.send_json({"ok": ok, "message": "Кэш APT очищен" if ok else "Ошибка очистки"})
    elif self.path == "/api/uninstall":
      set_phone_audio(False)
      subprocess.run(["systemctl", "--user", "stop", SERVICE], stderr=subprocess.DEVNULL)
      for sub in ("dev/pts", "dev", "proc", "sys", "run/user/32011", "home/phablet/Downloads"):
        run_sudo(["umount", "-l", os.path.join(ROOT, sub)])
      run_sudo(["rm", "-rf", ROOT])
      self.send_json({"ok": True})
    elif self.path == "/api/install":
      with install_lock:
        if install_state["running"]:
          self.send_json({"ok": False})
          return
      t = threading.Thread(target=do_install, args=(
        data.get("sudo_pass", ""),
        data.get("vnc_pass", ""),
        bool(data.get("theme", True)),
        bool(data.get("store", True)),
        data.get("extra", ""),
      ), daemon=True)
      t.start()
      self.send_json({"ok": True})
    else:
      self.send_response(404)
      self.end_headers()


if __name__ == "__main__":
  ensure_pc_sink()
  start_audio_tcp_server()
  ThreadingHTTPServer(("0.0.0.0", 8765), Handler).serve_forever()
