# VLC4MVC-PC: 3D Frame Packing Guide for Projectors

This guide explains how to force 3D projectors (BenQ, Optoma, Epson, JVC, Sony) to automatically lock into **Hardware 3D Frame Packing** using a PC connected over HDMI.

---

## 1. The Physics: Why 1920×2205 @ 24Hz Triggers 3D

In the official **HDMI 1.4 / 1.4a Stereoscopic 3D Specification**, Full HD 1080p 3D is defined as **Frame Packing**:

| Region | Vertical Lines | Content |
| :--- | :--- | :--- |
| **Top Field** | 1080 lines | Left Eye Video |
| **Active Space** | 45 lines | Black Blanking Guard Band |
| **Bottom Field** | 1080 lines | Right Eye Video |
| **Active Video** | **2205 lines** | **Full 1920×2205 Raster** |
| Total Raster | 2250 lines | Including standard V-sync / porches |
| Pixel Clock | **148.500 MHz** | Exactly 2× standard 1080p24 (74.25 MHz) |

### Why Projectors Auto-Detect It
Standard 2D and Top-and-Bottom (Half-OU) video are sent at standard 1080p (1125 total lines, 74.25 MHz clock). 
When a projector's HDMI receiver detects a pixel clock of **148.5 MHz** and an active line count of **2205 lines**, it knows that only one video standard in existence matches that timing: **HDMI 1.4a 3D Frame Packing**. 

Even without an HDMI 3D InfoFrame packet, many projectors immediately lock their DLP or 3LCD engine into hardware 3D and turn on the 3D glasses emitter.

---

## 2. PC Setup: Adding the 1920×2205 Mode

Because Windows allows custom modelines, you can configure your PC GPU to output this exact timing.

### Method A: Using CRU (Custom Resolution Utility) - Recommended
1. Download and run **CRU.exe** as Administrator.
2. Select your connected Projector from the top dropdown list.
3. Under **Detailed resolutions**, click **Add...**.
4. Set timing to **Manual** and enter:
   * **Active:** `1920` Horizontal, `2205` Vertical
   * **Front Porch:** `638` H, `4` V
   * **Sync Width:** `44` H, `5` V
   * **Back Porch:** `148` H, `36` V
   * **Total:** `2750` H, `2250` V
   * **Refresh Rate:** `23.976 Hz` (or `24.000 Hz`)
   * **Pixel Clock:** `148.35 MHz` (or `148.50 MHz`)
5. Click **OK**, then run `restart64.exe` to reload your graphics driver.

### Method B: NVIDIA Control Panel
1. Open **NVIDIA Control Panel** &rarr; **Change resolution**.
2. Click **Customize...** &rarr; **Create Custom Resolution**.
3. Set:
   * Horizontal pixels: `1920`
   * Vertical lines: `2205`
   * Refresh rate: `24` (or `23.976`)
4. Switch Timing to **Manual**:
   * Total Horizontal: `2750`
   * Total Vertical: `2250`
   * Pixel clock: `148.500 MHz`
5. Click **Test** and confirm.

---

## 3. Testing with MPC-BE & DirectX 11 Shaders

You can immediately test whether your projector responds to this format:

1. Install **MPC-BE (64-bit)** with **MPC Video Renderer (MPC-VR)**.
2. In MPC-VR Settings, ensure the renderer is using **DirectX 11**.
3. Copy `F:\MVC Encoder\VLC4MVC-PC\shaders\FramePacking_TAB_45.hlsl` into:
   `%APPDATA%\MPC-BE\Shaders11\` (or MPC-BE's `Shaders11` folder).
4. In MPC-BE:
   * Right-click video &rarr; **Shaders** &rarr; Select `FramePacking_TAB_45`.
   * Set display resolution to `1920x2205 @ 24Hz` and switch to fullscreen.
5. Your projector will detect the 2205-line raster and switch into hardware 3D mode.

---

## 4. Native VLC4MVC-PC Architecture

In native VLC4MVC for PC, the workflow is integrated into a single application:
1. **Demuxer:** Ported `modules/demux/mkv/` detects MVC 3D MKVs and demuxes both Base (Left) and Dependent (Right) H.264 streams.
2. **Decoder:** Decodes both 1080p streams simultaneously.
3. **Renderer:** Direct3D 11 video output (`modules/video_output/win32/direct3d11.c`) executes the 45-line gap shader directly on the GPU.
4. **Auto-Display Switcher:** Calls Windows `ChangeDisplaySettingsEx()` to automatically engage `1920x2205 @ 23.976Hz` on movie start and revert to your desktop resolution when playback stops.
