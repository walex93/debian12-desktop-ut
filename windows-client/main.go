package main

import (
  "bytes"
  "context"
  _ "embed"
  "encoding/binary"
  "encoding/json"
  "fmt"
  "io"
  "net"
  "net/http"
  "os"
  "os/exec"
  "path/filepath"
  "strconv"
  "strings"
  "sync"
  "sync/atomic"
  "syscall"
  "time"
  "unsafe"
)

//go:embed vncviewer.exe
var vncExeBytes []byte

//go:embed ui.html
var uiHTML []byte

//go:embed icon.png
var iconPNG []byte

var (
  winmm                 = syscall.NewLazyDLL("winmm.dll")
  pWaveOutOpen          = winmm.NewProc("waveOutOpen")
  pWaveOutPrepareHeader = winmm.NewProc("waveOutPrepareHeader")
  pWaveOutWrite         = winmm.NewProc("waveOutWrite")
  pWaveOutUnprepareHdr  = winmm.NewProc("waveOutUnprepareHeader")
  pWaveOutReset         = winmm.NewProc("waveOutReset")
  pWaveOutClose         = winmm.NewProc("waveOutClose")
)

const WHDR_DONE = 0x00000001

type WAVEFORMATEX struct {
  FormatTag      uint16
  Channels       uint16
  SamplesPerSec  uint32
  AvgBytesPerSec uint32
  BlockAlign     uint16
  BitsPerSample  uint16
  Size           uint16
}

type WAVEHDR struct {
  Data          uintptr
  BufferLength  uint32
  BytesRecorded uint32
  User          uintptr
  Flags         uint32
  Loops         uint32
  Next          uintptr
  Reserved      uintptr
}

type Config struct {
  IP               string `json:"ip"`
  WifiIP           string `json:"wifi_ip"`
  Mode             string `json:"mode"`
  Resolution       string `json:"resolution"`
  Preset           string `json:"preset"`
  Fullscreen       bool   `json:"fullscreen"`
  AutoStart        bool   `json:"auto_start"`
  StopAudioOnClose bool   `json:"stop_audio_on_close"`
  Audio            bool   `json:"audio"`
  Volume           int    `json:"volume"`
  AudioBuf         int    `json:"audio_buf"`
}

type audioCtrl struct {
  mu     sync.Mutex
  cancel context.CancelFunc
  conn   net.Conn
  done   chan struct{}
  status string
}

var (
  cfgMu  sync.RWMutex
  curCfg = Config{
    IP: "192.168.0.113", WifiIP: "192.168.0.113", Mode: "wifi",
    Resolution: "1920x1080", Preset: "balanced",
    Fullscreen: true, AutoStart: true, StopAudioOnClose: true,
    Audio: true, Volume: 100, AudioBuf: 8192,
  }

  audio        = audioCtrl{status: "Звук: выкл"}
  audioRunning int32
  audioVol     int32 = 100
  audioLevel   int32

  vncMu     sync.Mutex
  vncCmd    *exec.Cmd
  vncActive int32

  activeClients  int32
  hadClient      int32
  lastDisconnect int64

  httpClient = &http.Client{Timeout: 8 * time.Second}
)

func setAudioStatus(s string) {
  audio.mu.Lock()
  audio.status = s
  audio.mu.Unlock()
}

func getAudioStatus() string {
  audio.mu.Lock()
  defer audio.mu.Unlock()
  return audio.status
}

func cfgPath() string {
  exe, _ := os.Executable()
  return filepath.Join(filepath.Dir(exe), "debian_desktop.json")
}

func loadConfig() {
  b, err := os.ReadFile(cfgPath())
  if err == nil {
    cfgMu.Lock()
    _ = json.Unmarshal(b, &curCfg)
    if curCfg.Volume < 0 || curCfg.Volume > 150 {
      curCfg.Volume = 100
    }
    if curCfg.AudioBuf < 2048 {
      curCfg.AudioBuf = 8192
    }
    atomic.StoreInt32(&audioVol, int32(curCfg.Volume))
    cfgMu.Unlock()
  }
}

func saveConfig(c Config) {
  cfgMu.Lock()
  curCfg = c
  atomic.StoreInt32(&audioVol, int32(c.Volume))
  b, _ := json.MarshalIndent(c, "", "  ")
  cfgMu.Unlock()
  _ = os.WriteFile(cfgPath(), b, 0644)
}

func extractVNC() (string, error) {
  p := filepath.Join(os.TempDir(), "debian12_vncviewer.exe")
  if info, err := os.Stat(p); err == nil && info.Size() == int64(len(vncExeBytes)) {
    return p, nil
  }
  if err := os.WriteFile(p, vncExeBytes, 0755); err != nil {
    return "", err
  }
  return p, nil
}

func disconnectVNC() {
  vncMu.Lock()
  cmd := vncCmd
  vncCmd = nil
  atomic.StoreInt32(&vncActive, 0)
  vncMu.Unlock()
  if cmd != nil && cmd.Process != nil {
    _ = cmd.Process.Kill()
  }
}

func stopAudioStream() {
  audio.mu.Lock()
  cancel := audio.cancel
  conn := audio.conn
  done := audio.done
  audio.mu.Unlock()

  if cancel != nil {
    cancel()
  }
  if conn != nil {
    _ = conn.Close()
  }
  if done != nil {
    select {
    case <-done:
    case <-time.After(1500 * time.Millisecond):
    }
  }
  atomic.StoreInt32(&audioRunning, 0)
  atomic.StoreInt32(&audioLevel, 0)
  setAudioStatus("Звук: выкл")
}

func startAudioStream(ip string, bufSize int) {
  if bufSize < 2048 {
    bufSize = 8192
  }
  stopAudioStream()

  ctx, cancel := context.WithCancel(context.Background())
  done := make(chan struct{})

  audio.mu.Lock()
  audio.cancel = cancel
  audio.done = done
  audio.conn = nil
  audio.mu.Unlock()
  atomic.StoreInt32(&audioRunning, 1)

  go func() {
    defer func() {
      audio.mu.Lock()
      if audio.conn != nil {
        _ = audio.conn.Close()
        audio.conn = nil
      }
      audio.mu.Unlock()
      atomic.StoreInt32(&audioRunning, 0)
      atomic.StoreInt32(&audioLevel, 0)
      setAudioStatus("Звук: выкл")
      close(done)
    }()

    wfx := WAVEFORMATEX{
      FormatTag: 1, Channels: 2, SamplesPerSec: 44100,
      BitsPerSample: 16, BlockAlign: 4, AvgBytesPerSec: 176400,
    }
    var hWave uintptr
    r, _, _ := pWaveOutOpen.Call(uintptr(unsafe.Pointer(&hWave)), ^uintptr(0), uintptr(unsafe.Pointer(&wfx)), 0, 0, 0)
    if r != 0 {
      setAudioStatus("Ошибка аудио Windows")
      return
    }
    defer func() {
      pWaveOutReset.Call(hWave)
      pWaveOutClose.Call(hWave)
    }()

    const numBuf = 4
    bufs := make([][]byte, numBuf)
    hdrs := make([]WAVEHDR, numBuf)
    used := make([]bool, numBuf)
    for i := 0; i < numBuf; i++ {
      bufs[i] = make([]byte, bufSize)
    }

    dialer := &net.Dialer{Timeout: 3 * time.Second}
    for ctx.Err() == nil {
      setAudioStatus("Звук: подключение...")
      conn, err := dialer.DialContext(ctx, "tcp", ip+":5905")
      if err != nil {
        if ctx.Err() != nil {
          break
        }
        setAudioStatus("Звук: ожидание (" + ip + ")")
        select {
        case <-ctx.Done():
          return
        case <-time.After(2 * time.Second):
          continue
        }
      }
      audio.mu.Lock()
      if ctx.Err() != nil {
        audio.mu.Unlock()
        _ = conn.Close()
        break
      }
      audio.conn = conn
      audio.mu.Unlock()

      setAudioStatus("Звук: активен")
      idx := 0
      for ctx.Err() == nil {
        if used[idx] {
          for (hdrs[idx].Flags&WHDR_DONE) == 0 && ctx.Err() == nil {
            time.Sleep(4 * time.Millisecond)
          }
          pWaveOutUnprepareHdr.Call(hWave, uintptr(unsafe.Pointer(&hdrs[idx])), unsafe.Sizeof(hdrs[idx]))
          used[idx] = false
        }
        n, err := io.ReadFull(conn, bufs[idx])
        if err != nil && n == 0 {
          break
        }
        vol := atomic.LoadInt32(&audioVol)
        var peak int32
        for i := 0; i+1 < n; i += 2 {
          s := int32(int16(binary.LittleEndian.Uint16(bufs[idx][i : i+2])))
          s = (s * vol) / 100
          if s > 32767 {
            s = 32767
          } else if s < -32768 {
            s = -32768
          }
          a := s
          if a < 0 {
            a = -a
          }
          if a > peak {
            peak = a
          }
          binary.LittleEndian.PutUint16(bufs[idx][i:i+2], uint16(int16(s)))
        }
        lvl := (peak * 100) / 32767
        if lvl > 100 {
          lvl = 100
        }
        atomic.StoreInt32(&audioLevel, lvl)

        hdrs[idx] = WAVEHDR{Data: uintptr(unsafe.Pointer(&bufs[idx][0])), BufferLength: uint32(n)}
        pWaveOutPrepareHeader.Call(hWave, uintptr(unsafe.Pointer(&hdrs[idx])), unsafe.Sizeof(hdrs[idx]))
        pWaveOutWrite.Call(hWave, uintptr(unsafe.Pointer(&hdrs[idx])), unsafe.Sizeof(hdrs[idx]))
        used[idx] = true
        idx = (idx + 1) % numBuf
      }
      _ = conn.Close()
      audio.mu.Lock()
      if audio.conn == conn {
        audio.conn = nil
      }
      audio.mu.Unlock()
      atomic.StoreInt32(&audioLevel, 0)
    }
  }()
}

func scanSubnets() []string {
  var found []string
  var mu sync.Mutex
  var wg sync.WaitGroup
  sem := make(chan struct{}, 64)

  addrs, _ := net.InterfaceAddrs()
  seen := map[string]bool{}
  for _, a := range addrs {
    ipnet, ok := a.(*net.IPNet)
    if !ok || ipnet.IP.IsLoopback() {
      continue
    }
    ip4 := ipnet.IP.To4()
    if ip4 == nil {
      continue
    }
    prefix := fmt.Sprintf("%d.%d.%d.", ip4[0], ip4[1], ip4[2])
    if seen[prefix] {
      continue
    }
    seen[prefix] = true
    for i := 1; i <= 254; i++ {
      target := fmt.Sprintf("%s%d", prefix, i)
      wg.Add(1)
      sem <- struct{}{}
      go func(ip string) {
        defer wg.Done()
        defer func() { <-sem }()
        c, err := net.DialTimeout("tcp", ip+":8765", 280*time.Millisecond)
        if err == nil {
          c.Close()
          mu.Lock()
          found = append(found, ip)
          mu.Unlock()
        }
      }(target)
    }
  }
  wg.Wait()
  return found
}

func findAppBrowser() string {
  localApp := os.Getenv("LOCALAPPDATA")
  candidates := []string{
    `C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe`,
    `C:\Program Files\Microsoft\Edge\Application\msedge.exe`,
    filepath.Join(localApp, `Microsoft\Edge\Application\msedge.exe`),
    `C:\Program Files\Google\Chrome\Application\chrome.exe`,
    `C:\Program Files (x86)\Google\Chrome\Application\chrome.exe`,
  }
  for _, p := range candidates {
    if _, err := os.Stat(p); err == nil {
      return p
    }
  }
  for _, name := range []string{"msedge.exe", "chrome.exe"} {
    if p, err := exec.LookPath(name); err == nil {
      return p
    }
  }
  return ""
}

func startHTTPServer() string {
  mux := http.NewServeMux()
  mux.HandleFunc("/", func(w http.ResponseWriter, r *http.Request) {
    w.Header().Set("Content-Type", "text/html; charset=utf-8")
    _, _ = w.Write(uiHTML)
  })
  mux.HandleFunc("/icon.png", func(w http.ResponseWriter, r *http.Request) {
    w.Header().Set("Content-Type", "image/png")
    _, _ = w.Write(iconPNG)
  })
  mux.HandleFunc("/api/events", func(w http.ResponseWriter, r *http.Request) {
    flusher, ok := w.(http.Flusher)
    if !ok {
      http.Error(w, "no stream", 500)
      return
    }
    w.Header().Set("Content-Type", "text/event-stream")
    w.Header().Set("Cache-Control", "no-cache")
    w.Header().Set("Connection", "keep-alive")

    atomic.AddInt32(&activeClients, 1)
    atomic.StoreInt32(&hadClient, 1)
    defer func() {
      atomic.AddInt32(&activeClients, -1)
      atomic.StoreInt64(&lastDisconnect, time.Now().UnixNano())
    }()

    ticker := time.NewTicker(300 * time.Millisecond)
    defer ticker.Stop()

    send := func() bool {
      payload, _ := json.Marshal(map[string]interface{}{
        "audio_active": atomic.LoadInt32(&audioRunning) == 1,
        "audio_level":  atomic.LoadInt32(&audioLevel),
        "audio_status": getAudioStatus(),
        "vnc_active":   atomic.LoadInt32(&vncActive) == 1,
      })
      if _, err := fmt.Fprintf(w, "data: %s\n\n", payload); err != nil {
        return false
      }
      flusher.Flush()
      return true
    }

    if !send() {
      return
    }
    for {
      select {
      case <-r.Context().Done():
        return
      case <-ticker.C:
        if !send() {
          return
        }
      }
    }
  })
  mux.HandleFunc("/api/config", func(w http.ResponseWriter, r *http.Request) {
    w.Header().Set("Content-Type", "application/json")
    if r.Method == "POST" {
      var c Config
      if err := json.NewDecoder(r.Body).Decode(&c); err == nil {
        saveConfig(c)
      }
    }
    cfgMu.RLock()
    _ = json.NewEncoder(w).Encode(curCfg)
    cfgMu.RUnlock()
  })
  mux.HandleFunc("/api/volume", func(w http.ResponseWriter, r *http.Request) {
    if v, err := strconv.Atoi(r.URL.Query().Get("v")); err == nil && v >= 0 && v <= 150 {
      atomic.StoreInt32(&audioVol, int32(v))
      cfgMu.Lock()
      curCfg.Volume = v
      cfgMu.Unlock()
    }
    w.WriteHeader(200)
  })
  mux.HandleFunc("/api/audio", func(w http.ResponseWriter, r *http.Request) {
    if r.URL.Query().Get("on") == "1" {
      cfgMu.RLock()
      ip, buf := curCfg.IP, curCfg.AudioBuf
      cfgMu.RUnlock()
      startAudioStream(ip, buf)
    } else {
      stopAudioStream()
    }
    w.WriteHeader(200)
  })
  mux.HandleFunc("/api/scan", func(w http.ResponseWriter, r *http.Request) {
    w.Header().Set("Content-Type", "application/json")
    _ = json.NewEncoder(w).Encode(map[string]interface{}{"ips": scanSubnets()})
  })
  mux.HandleFunc("/api/resolution", func(w http.ResponseWriter, r *http.Request) {
    var c Config
    _ = json.NewDecoder(r.Body).Decode(&c)
    payload := fmt.Sprintf(`{"resolution":"%s"}`, c.Resolution)
    if resp, err := httpClient.Post("http://"+c.IP+":8765/api/resolution", "application/json", bytes.NewBufferString(payload)); err == nil {
      resp.Body.Close()
    }
    w.WriteHeader(200)
  })
  mux.HandleFunc("/api/remote/status", func(w http.ResponseWriter, r *http.Request) {
    w.Header().Set("Content-Type", "application/json")
    ip := r.URL.Query().Get("ip")
    resp, err := httpClient.Get("http://" + ip + ":8765/api/status")
    if err != nil {
      _ = json.NewEncoder(w).Encode(map[string]interface{}{"ok": false})
      return
    }
    defer resp.Body.Close()
    var data map[string]interface{}
    _ = json.NewDecoder(resp.Body).Decode(&data)
    if data == nil {
      data = map[string]interface{}{}
    }
    data["ok"] = true
    _ = json.NewEncoder(w).Encode(data)
  })
  mux.HandleFunc("/api/remote/", func(w http.ResponseWriter, r *http.Request) {
    w.Header().Set("Content-Type", "application/json")
    act := strings.TrimPrefix(r.URL.Path, "/api/remote/")
    var c Config
    _ = json.NewDecoder(r.Body).Decode(&c)
    if act == "start" {
      payload := fmt.Sprintf(`{"resolution":"%s"}`, c.Resolution)
      if r2, err := httpClient.Post("http://"+c.IP+":8765/api/resolution", "application/json", bytes.NewBufferString(payload)); err == nil {
        r2.Body.Close()
      }
    } else if act == "stop" {
      disconnectVNC()
      stopAudioStream()
    }
    resp, err := httpClient.Post("http://"+c.IP+":8765/api/"+act, "application/json", nil)
    if err != nil {
      _ = json.NewEncoder(w).Encode(map[string]string{"message": "Ошибка связи с телефоном"})
      return
    }
    resp.Body.Close()
    msg := "Debian 12 выключен"
    if act == "start" {
      msg = "Debian 12 включён"
    }
    _ = json.NewEncoder(w).Encode(map[string]string{"message": msg})
  })
  mux.HandleFunc("/api/disconnect", func(w http.ResponseWriter, r *http.Request) {
    disconnectVNC()
    stopAudioStream()
    w.Header().Set("Content-Type", "application/json")
    _ = json.NewEncoder(w).Encode(map[string]string{"message": "Отключено"})
  })
  mux.HandleFunc("/api/connect", func(w http.ResponseWriter, r *http.Request) {
    w.Header().Set("Content-Type", "application/json")
    var c Config
    _ = json.NewDecoder(r.Body).Decode(&c)
    saveConfig(c)

    disconnectVNC()

    if c.AutoStart {
      if conn, err := net.DialTimeout("tcp", c.IP+":5901", 600*time.Millisecond); err != nil {
        payload := fmt.Sprintf(`{"resolution":"%s"}`, c.Resolution)
        if r1, err := httpClient.Post("http://"+c.IP+":8765/api/resolution", "application/json", bytes.NewBufferString(payload)); err == nil {
          r1.Body.Close()
        }
        if r2, err := httpClient.Post("http://"+c.IP+":8765/api/start", "application/json", nil); err == nil {
          r2.Body.Close()
        }
        for i := 0; i < 14; i++ {
          if c2, err := net.DialTimeout("tcp", c.IP+":5901", 500*time.Millisecond); err == nil {
            c2.Close()
            break
          }
          time.Sleep(500 * time.Millisecond)
        }
      } else {
        conn.Close()
      }
    }

    if c.Audio {
      startAudioStream(c.IP, c.AudioBuf)
    }

    vncPath, err := extractVNC()
    if err != nil {
      _ = json.NewEncoder(w).Encode(map[string]string{"message": "Ошибка клиента: " + err.Error()})
      return
    }
    args := []string{c.IP + ":5901", "Shared=1"}
    if c.Fullscreen {
      args = append(args, "FullScreen=1", "FullScreenSystemKeys=1")
    }
    switch c.Preset {
    case "high":
      args = append(args, "QualityLevel=8", "CompressLevel=2")
    case "fast":
      args = append(args, "QualityLevel=4", "CompressLevel=6")
    default:
      args = append(args, "QualityLevel=6", "CompressLevel=4")
    }

    cmd := exec.Command(vncPath, args...)
    if err := cmd.Start(); err != nil {
      _ = json.NewEncoder(w).Encode(map[string]string{"message": "Не удалось запустить VNC"})
      return
    }
    vncMu.Lock()
    vncCmd = cmd
    atomic.StoreInt32(&vncActive, 1)
    vncMu.Unlock()

    go func(proc *exec.Cmd) {
      _ = proc.Wait()
      vncMu.Lock()
      if vncCmd == proc {
        vncCmd = nil
        atomic.StoreInt32(&vncActive, 0)
      }
      vncMu.Unlock()
      cfgMu.RLock()
      autoStop := curCfg.StopAudioOnClose
      cfgMu.RUnlock()
      if autoStop {
        stopAudioStream()
      }
    }(cmd)

    _ = json.NewEncoder(w).Encode(map[string]string{"message": "Подключено к " + c.IP + ":5901"})
  })

  ln, err := net.Listen("tcp", "127.0.0.1:0")
  if err != nil {
    os.Exit(1)
  }
  go func() { _ = http.Serve(ln, mux) }()
  return "http://" + ln.Addr().String()
}

func main() {
  loadConfig()
  url := startHTTPServer()

  browser := findAppBrowser()
  if browser != "" {
    profileDir := filepath.Join(os.TempDir(), "DebianDesktopUI_v2")
    cmd := exec.Command(browser,
      "--app="+url,
      "--window-size=440,740",
      "--user-data-dir="+profileDir,
      "--no-first-run",
      "--no-default-browser-check",
    )
    _ = cmd.Start()
  } else {
    _ = exec.Command("rundll32", "url.dll,FileProtocolHandler", url).Start()
  }

  start := time.Now()
  for {
    time.Sleep(500 * time.Millisecond)
    if atomic.LoadInt32(&hadClient) == 0 {
      if time.Since(start) > 30*time.Second {
        break
      }
      continue
    }
    if atomic.LoadInt32(&activeClients) <= 0 {
      ld := atomic.LoadInt64(&lastDisconnect)
      if ld > 0 && time.Since(time.Unix(0, ld)) > 2*time.Second {
        break
      }
    }
  }
  disconnectVNC()
  stopAudioStream()
}
