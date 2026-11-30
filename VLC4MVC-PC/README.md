# VLC4MVC-PC: 3D Frame Packing for PC & Projectors

*Imagined by writesimplybcc*

**VLC4MVC-PC** is the desktop companion to VLC4MVC (Android). It brings full stereoscopic 3D MVC (MakeMKV / 3D Blu-ray) playback to Windows PCs, specifically designed to output native **HDMI 1.4a 3D Frame Packing (1920×2205 @ 23.976Hz / 24Hz)** to force home theater 3D projectors into automatic hardware 3D lock.

---

## Directory Structure

```
F:\MVC Encoder\VLC4MVC-PC\
├── docs\
│   └── PROJECTOR_SETUP_GUIDE.md      Detailed HDMI 1.4a 3D hardware guide
├── shaders\
│   ├── FramePacking_TAB_45.hlsl      DirectX 11 HLSL shader for Top-and-Bottom (45-line gap)
│   └── FramePacking_SBS_45.hlsl      DirectX 11 HLSL shader for Side-by-Side (45-line gap)
├── tools\
│   └── HDMI_1.4a_1920x2205_Timings.txt Exact CRU / GPU manual modeline parameters
└── src\                              Desktop LibVLC C++ demuxer & D3D11 render pipeline
```

---

## Quick Reference: HDMI 1.4a Frame Packing (1080p24)

$$\begin{aligned}
\text{Top (Left Eye)}  &= 1920 \times 1080 \\
\text{Active Blanking Gap} &= 1920 \times 45 \\
\text{Bottom (Right Eye)} &= 1920 \times 1080 \\
\hline
\mathbf{Total\ Active} &= \mathbf{1920 \times 2205} \quad (\text{Total: } 2750 \times 2250 \text{ @ 148.5 MHz})
\end{aligned}$$

---

## Roadmap

1. [x] **Shader Suite:** DirectX 11 HLSL shaders for 45-line gap Frame Packing.
2. [x] **Timing Profile:** Full CEA/HDMI 1.4a manual modelines for CRU and NVIDIA Control Panel.
3. [ ] **LibVLC Desktop Demuxer:** Integrate MVC MKV slice stitching from Android repo into Desktop LibVLC.
4. [ ] **Direct3D 11 Video Filter:** Build native VLC Windows video filter for seamless 3D mode output.
5. [ ] **Automatic Mode Switcher:** Windows display API integration to switch projector resolution dynamically.
