# VLC4MVC-PC: Native Windows 3D MVC Cinema Player

*Imagined by writesimplybcc*

**VLC4MVC-PC** is the standalone Windows desktop companion to **VLC4MVC (Android TV)**. It pairs a native 64-bit Windows `edge264-mvc` LibVLC codec plugin (`plugins/codec/libvlc4mvc_plugin.dll`) with the exact same **Obsidian Cinema Wall** UI and **Full-App 3D Interface** (`TAB`, `SBS`, and native **HDMI 1.4a 1920×2205 Frame Packing** with a 45-line black active blanking gap) plus WASAPI Dolby Atmos / TrueHD / DTS-HD MA bitstream passthrough.

---

## Quick Launch

- Double-click **`VLC4MVC-PC.vbs`** (silent windowless launch) or run **`VLC4MVC-PC.bat`**.
- Drag-and-drop any 3D MVC `.mkv` / `.mp4` / `.m2ts` or **decrypted 3D Blu-ray `.iso`** onto the window, or pass a file path via CLI / Emby External Player:
  ```powershell
  VLC4MVC-PC.bat "F:\Working Copy\AVATAR_THE_WAY_OF_WATER_3D_DISC_1.iso"
  ```

### Requirements
- 64-bit Windows **VideoLAN VLC 3.0.x** installed in `C:\Program Files\VideoLAN\VLC`
- **Python 3.12+** with **PySide6** (`pip install PySide6`)
- *(Optional)* `C:\ffmpeg\bin\ffmpeg.exe` & `ffprobe.exe` for automatic movie thumbnails and Atmos/chapter metadata probing.

---

## Features

1. **Obsidian Cinema Wall Home UI**
   - Floating top pill navigation (`3D Library`, `Folders / NAS`, `History`, `Settings`) + one-click **`3D UI`** toggle button.
   - Hero Spotlight with contextual **`▶ Play in 3D`** + **`▶ Play in 2D`** (when MVC 3D is detected) + **`Resume`** + chapter/audio badges.
   - Responsive **6-cards-across** horizontal bottom movie shelf with background thumbnail & metadata caching.
2. **Full-App Auto-Detect 3D UI State Machine**
   - Launches in standard **2D UI** (`OFF`).
   - Automatically enables **3D UI** (`TAB`, `SBS`, or `FP 1920×2205`) the instant an MVC 3D stream starts decoding (`VLC4MVC_ACTIVE=1`).
   - Stays locked in **3D UI** when returning to the Home menu between 3D movies so your projector stays synced.
   - Automatically reverts to **2D UI** whenever a 2D movie plays (or when toggled manually).
3. **Playback Controls & Overlays**
   - **`▲ Up`** — **Chapter-Notched Timeline HUD** (`ChapterSeekSlider` with vertical chapter notches, live `CH X / N` hover/callout pill, and dedicated **`■ Stop`** button alongside Pause and Prev/Next Chapter).
   - **`▼ Down`** — **1/6-Height Horizontal Quick Dock** (`Audio`, `Subtitles`, `Chapters`, `3D & Display`, `⚙ More`, `■ Stop`, live `3D UI` toggle pill).
   - **`⚙ More` (`M`)** — **Lower-Middle Quick Settings Popup** anchored directly on top of the 1/6 horizontal dock (`Subtitles`, `3D UI`, `TAB 4K`, `SBS 4K`, `FP 1920×2205`, `2D Only`, `Swap Eyes`, `Passthrough`, `Audio Sync ±50ms`, `■ Stop & Exit`).

4. **Direct 3D Blu-ray `.iso` Playback — Full Disc Menu (BD-J / HDMV) OR Instant Main Feature**
   - **Full Disc Menu Mode (Default for `.iso`):** Uses our patched `libbluray 1.4.1` + FreeType + portable Temurin JRE 11 plugin (`plugins/access/liblibbluray_plugin.dll`) so decrypted 3D BD ISOs boot from **First-Play through animated 3D BD-J/HDMV disc menus** with interactive mouse & arrow-key navigation, **Pop-Up Menu (`P`)**, stereoscopic BD-J menu overlays (duplicated cleanly for TAB, SBS, and HDMI 1.4a Frame Packing), and live `PID 0x1011 + 0x1012` MVC 3D stitching straight into `libvlc4mvc_plugin.dll`.
   - **Direct Main Feature Mode (Instant 3D):** Built-in native UDF 2.50 + MPLS + `.SSIF` demuxer (`plugins/access/libvlc4mvc_bd3d_plugin.dll`) that skips menus and jumps straight into the main 3D MVC feature (single-clip or multi-clip seamless branching) with zero Java startup.
   - Switch anytime via the **Obsidian Hero Spotlight** (`▶ Play Disc Menu (3D)` / `▶ Direct Feature (3D)`) or in **Settings**.
   - Automatic Obsidian Cinema Wall metadata & widescreen poster thumbnail extraction for `.iso` files (`src/bd3d_iso_probe.py`).

---

## Keyboard & Remote Shortcuts

| Key | Action |
|---|---|
| `▲ Up` | Toggle Chapter-Notched Timeline HUD |
| `▼ Down` | Toggle 1/6-Height Horizontal Quick Dock |
| `M` | Toggle Lower-Middle Quick Settings Popup (`⚙ More`) |
| `Space` | Play / Pause |
| `S` / `Media Stop` | **Stop** playback, save resume time, return to Cinema Wall |
| `◀ Left` / `▶ Right` | Seek `-10s` / `+10s` (or browse cards on Home) |
| `PageUp` / `PageDown` | Previous / Next Chapter |
| `F` / `F11` / Double-Click | Toggle Fullscreen |
| `3` | Toggle 3D UI manually (`OFF` ↔ `TAB` / `SBS` / `FP`) |
| `Arrows` + `Enter` / Click *(Disc Menu)* | Navigate interactive Blu-ray BD-J / HDMV disc menu buttons |
| `P` *(Disc Menu)* | Toggle Blu-ray Pop-Up Menu |
| `Tab` *(Disc Menu)* | Toggle Timeline HUD while in Disc Menu mode |
| `Esc` | Close Popup → Hide Overlay → Exit Fullscreen → Stop |

---

## Directory Structure

```text
F:\MVC Encoder\VLC4MVC-PC\
├── VLC4MVC-PC.vbs                    Silent double-click Windows launcher
├── VLC4MVC-PC.bat                    CLI / Emby External Player launcher
├── jre\                                    Portable 64-bit Eclipse Temurin JRE 11 (for BD-J Java disc menus)
├── plugins\
│   ├── access\liblibbluray_plugin.dll      Patched 64-bit libbluray 1.4.1 + FreeType + live 3D MVC & stereo BD-J overlays
│   ├── access\libbluray-*-1.4.1.jar        BD-J runtime JARs
│   ├── access\libvlc4mvc_bd3d_plugin.dll   Native 64-bit Windows 3D BD ISO Direct Main Feature demuxer
│   └── codec\libvlc4mvc_plugin.dll         Native 64-bit Windows VLC 3.0.x edge264-mvc decoder (Modes 0..8 incl. 1920x2205 FP)
├── src\
│   ├── main.py                       VLC4MVCMainWindow, HWND video surface & auto-3D state machine
│   ├── libvlc_backend.py             Zero-dependency ctypes LibVLC 3.0.x, JRE 11 bootstrap & WASAPI passthrough wrapper
│   ├── library_manager.py            Library scanner, resume history & background FFprobe/thumbnail cache
│   ├── bd3d_iso_probe.py             Zero-dependency UDF 2.50 / MPLS metadata & thumbnail prober for 3D ISOs
│   ├── stereo_ui.py                  StereoUiController & Native HiDPI/4K StereoViewport (TAB/SBS/FP)
│   ├── obsidian_home.py              Obsidian Cinema Wall Home UI & Settings
│   ├── playback_overlay.py           Frameless translucent 3D HUD, ChapterSeekSlider, 1/6 Dock & Lower-Middle Popup
│   └── plugin\
│       ├── vlc4mvc_win.c             C source for native Windows libvlc4mvc_plugin.dll
│       ├── vlc4mvc_bd3d.c            C source for native Windows libvlc4mvc_bd3d_plugin.dll
│       └── bluray_mvc_win.c          C source for patched 3D MVC + Stereo BD-J liblibbluray_plugin.dll
├── docs\PROJECTOR_SETUP_GUIDE.md     Detailed HDMI 1.4a 3D hardware guide
├── shaders\                          DirectX 11 HLSL Frame Packing shaders
└── tools\                            CEA/HDMI 1.4a 1920x2205 modelines
```
