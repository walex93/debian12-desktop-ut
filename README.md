# Debian 12 Desktop for Ubuntu Touch + Windows Client

Полноценный рабочий стол **Debian 12 (XFCE)** на смартфоне с **Ubuntu Touch** и автономный клиент для **Windows** с передачей экрана, звука и управлением контейнером.
<img width="900" height="500" alt="image" src="https://github.com/user-attachments/assets/b87494e0-412a-469c-ab22-93b22bd86523" />

<img width="900" height="500" alt="image" src="https://github.com/user-attachments/assets/d056c74a-9684-4623-acad-0954ab492272" />




## Состав репозитория
- `ubuntu-touch/` — исходники `.click`-пакета (мастер установки с нуля, панель управления, noVNC, аудио-мост, профиль оформления и Магазин 2.0).
- `windows-client/` — исходники автономного клиента `DebianDesktop.exe` для Windows (Go + WebView/HTML).

## Установка (из Releases)
1. **Ubuntu Touch:** скачайте `debian12-desktop-v*.click` из раздела **Releases**, установите через **OpenStore → Установить локально**, откройте приложение и пройдите мастер установки.
2. **Windows:** скачайте `DebianDesktop.exe` из раздела **Releases**, укажите IP телефона и нажмите **Подключиться**.

## Сборка из исходников
- **Ubuntu Touch:** `./ubuntu-touch/build.sh`
- **Windows:** сборка Go-проекта из `windows-client/` (для вшивания потребуется `vncviewer.exe` от TigerVNC).
