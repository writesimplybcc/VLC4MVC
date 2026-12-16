"""
VLC4MVC-PC LibVLC 3.0.x Windows Backend (ctypes, zero external pip deps).
Loads our native 64-bit libvlc4mvc_plugin.dll alongside Windows VideoLAN VLC
and exposes MVC 3D playback, WASAPI passthrough, chapters, audio/sub tracks.
"""
import ctypes
import os
from dataclasses import dataclass
from typing import List, Optional, Tuple


class _TrackDescription(ctypes.Structure):
    pass


_TrackDescription._fields_ = [
    ("i_id", ctypes.c_int),
    ("psz_name", ctypes.c_char_p),
    ("p_next", ctypes.POINTER(_TrackDescription)),
]


class _ChapterDescription(ctypes.Structure):
    _fields_ = [
        ("i_time_offset", ctypes.c_int64),
        ("i_duration", ctypes.c_int64),
        ("psz_name", ctypes.c_char_p),
    ]


@dataclass
class TrackInfo:
    track_id: int
    name: str


@dataclass
class ChapterInfo:
    index: int
    name: str
    time_ms: int
    duration_ms: int


OUTPUT_MODES = [
    (3, "Half-TAB (4K)", "3840×2160 Top/Bottom", "TAB"),
    (2, "Half-SBS (4K)", "3840×2160 Side-by-Side", "SBS"),
    (8, "Frame Packing (HDMI 1.4a)", "1920×2205 · 45-line Gap", "FP"),
    (1, "Full-TAB", "1920×2160 Top/Bottom", "TAB"),
    (0, "Full-SBS", "3840×1080 Side-by-Side", "SBS"),
    (5, "Half-TAB (1080p)", "1920×1080 Top/Bottom", "TAB"),
    (4, "Half-SBS (1080p)", "1920×1080 Side-by-Side", "SBS"),
    (6, "2D Base View Only", "Standard 2D Playback", "OFF"),
    (7, "Anaglyph Red/Cyan", "Standard Red/Cyan Glasses", "OFF"),
]


def output_mode_to_stereo(mode_id: int) -> str:
    for m, _, _, stereo in OUTPUT_MODES:
        if m == mode_id:
            return stereo
    return "OFF"


def find_vlc_dir() -> str:
    candidates = [
        r"C:\Program Files\VideoLAN\VLC",
        r"C:\Program Files (x86)\VideoLAN\VLC",
    ]
    for c in candidates:
        if os.path.isfile(os.path.join(c, "libvlc.dll")):
            return c
    raise FileNotFoundError(
        "64-bit VideoLAN VLC (libvlc.dll) not found in C:\\Program Files\\VideoLAN\\VLC."
    )


def get_native_mvc_active() -> bool:
    buf = ctypes.create_unicode_buffer(32)
    n = ctypes.windll.kernel32.GetEnvironmentVariableW("VLC4MVC_ACTIVE", buf, 32)
    return n > 0 and buf.value == "1"


def get_native_mvc_mode() -> int:
    buf = ctypes.create_unicode_buffer(32)
    n = ctypes.windll.kernel32.GetEnvironmentVariableW("VLC4MVC_ACTIVE_MODE", buf, 32)
    if n > 0:
        try:
            return int(buf.value)
        except ValueError:
            pass
    return -1


class LibVlcBackend:
    def __init__(self, plugin_root: str, passthrough: bool = True, sub_scale: int = 100):
        self.vlc_dir = find_vlc_dir()
        self.plugin_root = plugin_root
        self.passthrough = passthrough
        self.sub_scale = max(50, min(200, int(sub_scale)))

        os.add_dll_directory(self.vlc_dir)
        plugin_dirs = []
        if os.path.isdir(plugin_root):
            plugin_dirs.append(plugin_root)
        plugin_dirs.append(os.path.join(self.vlc_dir, "plugins"))
        plugin_path = ";".join(plugin_dirs)
        os.environ["VLC_PLUGIN_PATH"] = plugin_path
        # Configure bundled portable JRE 11 (for BD-J Java disc menus) if present
        app_root = os.path.dirname(os.path.abspath(plugin_root))
        jre_dir = os.path.join(app_root, "jre")
        jre_bin = os.path.join(jre_dir, "bin")
        jre_srv = os.path.join(jre_bin, "server")
        if os.path.isdir(jre_srv):
            os.add_dll_directory(jre_bin)
            os.add_dll_directory(jre_srv)
            os.environ["JAVA_HOME"] = jre_dir
            os.environ["PATH"] = f"{jre_bin};{jre_srv};" + os.environ.get("PATH", "")

        # LibVLC 3.0 on Windows is built with MinGW (msvcrt.dll), which keeps a separate
        # CRT env block from Python 3.12's ucrtbase.dll — push env vars into msvcrt too!
        try:
            ctypes.windll.kernel32.SetEnvironmentVariableW("VLC_PLUGIN_PATH", plugin_path)
            msvcrt = ctypes.CDLL("msvcrt")
            msvcrt._wputenv.argtypes = [ctypes.c_wchar_p]
            msvcrt._wputenv(f"VLC_PLUGIN_PATH={plugin_path}")
            if os.path.isdir(jre_srv):
                ctypes.windll.kernel32.SetEnvironmentVariableW("JAVA_HOME", jre_dir)
                ctypes.windll.kernel32.SetEnvironmentVariableW("PATH", os.environ["PATH"])
                msvcrt._wputenv(f"JAVA_HOME={jre_dir}")
                msvcrt._wputenv(f"PATH={os.environ['PATH']}")
        except Exception:
            pass

        self._dll = ctypes.CDLL(os.path.join(self.vlc_dir, "libvlc.dll"))
        self._bind_api()

        self._inst = None
        self._mp = None
        self._hwnd = None
        self._inst_cfg = None
        self._viz_dll = None
        self._viz_fn = None
        self._viz_bands_buf = (ctypes.c_float * 48)()
        self._viz_wave_buf = (ctypes.c_float * 64)()
        self._viz_levels_buf = (ctypes.c_float * 4)()
        self._viz_seq_buf = ctypes.c_uint32(0)
        self.set_sub_scale(self.sub_scale)
        self._ensure_instance(use_mvc=True, output_mode=3, swap_eyes=False, passthrough=passthrough, bd_menu=False, audio_viz=False)

    def _set_process_env(self, key: str, value: str):
        os.environ[key] = value
        try:
            ctypes.windll.kernel32.SetEnvironmentVariableW(key, value)
            msvcrt = ctypes.CDLL("msvcrt")
            msvcrt._wputenv.argtypes = [ctypes.c_wchar_p]
            msvcrt._wputenv(f"{key}={value}")
        except Exception:
            pass

    def set_sub_scale(self, scale_pct: int):
        self.sub_scale = max(50, min(200, int(scale_pct)))
        self._set_process_env("VLC4MVC_SUB_SCALE", str(self.sub_scale))

    def _bind_api(self):
        d = self._dll
        c_vp = ctypes.c_void_p
        c_cp = ctypes.c_char_p
        c_i = ctypes.c_int
        c_i64 = ctypes.c_int64
        c_u = ctypes.c_uint

        d.libvlc_new.argtypes = [c_i, ctypes.POINTER(c_cp)]
        d.libvlc_new.restype = c_vp
        d.libvlc_release.argtypes = [c_vp]

        d.libvlc_media_new_path.argtypes = [c_vp, c_cp]
        d.libvlc_media_new_path.restype = c_vp
        d.libvlc_media_add_option.argtypes = [c_vp, c_cp]
        d.libvlc_media_release.argtypes = [c_vp]

        d.libvlc_media_player_new.argtypes = [c_vp]
        d.libvlc_media_player_new.restype = c_vp
        d.libvlc_media_player_set_media.argtypes = [c_vp, c_vp]
        d.libvlc_media_player_set_hwnd.argtypes = [c_vp, c_vp]
        d.libvlc_media_player_play.argtypes = [c_vp]
        d.libvlc_media_player_play.restype = c_i
        d.libvlc_media_player_pause.argtypes = [c_vp]
        d.libvlc_media_player_set_pause.argtypes = [c_vp, c_i]
        d.libvlc_media_player_stop.argtypes = [c_vp]
        d.libvlc_media_player_release.argtypes = [c_vp]

        d.libvlc_media_player_is_playing.argtypes = [c_vp]
        d.libvlc_media_player_is_playing.restype = c_i
        d.libvlc_media_player_get_state.argtypes = [c_vp]
        d.libvlc_media_player_get_state.restype = c_i
        d.libvlc_media_player_get_time.argtypes = [c_vp]
        d.libvlc_media_player_get_time.restype = c_i64
        d.libvlc_media_player_set_time.argtypes = [c_vp, c_i64]
        d.libvlc_media_player_get_length.argtypes = [c_vp]
        d.libvlc_media_player_get_length.restype = c_i64

        d.libvlc_video_set_key_input.argtypes = [c_vp, c_u]
        d.libvlc_video_set_mouse_input.argtypes = [c_vp, c_u]
        d.libvlc_video_get_size.argtypes = [c_vp, c_u, ctypes.POINTER(c_u), ctypes.POINTER(c_u)]
        d.libvlc_video_get_size.restype = c_i

        d.libvlc_audio_get_track_description.argtypes = [c_vp]
        d.libvlc_audio_get_track_description.restype = ctypes.POINTER(_TrackDescription)
        d.libvlc_audio_get_track.argtypes = [c_vp]
        d.libvlc_audio_get_track.restype = c_i
        d.libvlc_audio_set_track.argtypes = [c_vp, c_i]
        d.libvlc_audio_set_track.restype = c_i
        d.libvlc_audio_get_delay.argtypes = [c_vp]
        d.libvlc_audio_get_delay.restype = c_i64
        d.libvlc_audio_set_delay.argtypes = [c_vp, c_i64]
        d.libvlc_audio_set_delay.restype = c_i

        d.libvlc_video_get_spu_description.argtypes = [c_vp]
        d.libvlc_video_get_spu_description.restype = ctypes.POINTER(_TrackDescription)
        d.libvlc_video_get_spu.argtypes = [c_vp]
        d.libvlc_video_get_spu.restype = c_i
        d.libvlc_video_set_spu.argtypes = [c_vp, c_i]
        d.libvlc_video_set_spu.restype = c_i
        d.libvlc_track_description_list_release.argtypes = [ctypes.POINTER(_TrackDescription)]

        d.libvlc_media_player_get_full_chapter_descriptions.argtypes = [
            c_vp, c_i, ctypes.POINTER(ctypes.POINTER(ctypes.POINTER(_ChapterDescription)))
        ]
        d.libvlc_media_player_get_full_chapter_descriptions.restype = c_i
        d.libvlc_chapter_descriptions_release.argtypes = [
            ctypes.POINTER(ctypes.POINTER(_ChapterDescription)), c_u
        ]
        d.libvlc_media_player_get_chapter.argtypes = [c_vp]
        d.libvlc_media_player_get_chapter.restype = c_i
        d.libvlc_media_player_set_chapter.argtypes = [c_vp, c_i]
        d.libvlc_media_player_previous_chapter.argtypes = [c_vp]
        d.libvlc_media_player_next_chapter.argtypes = [c_vp]
        d.libvlc_media_player_navigate.argtypes = [c_vp, c_u]
        d.libvlc_media_player_get_title_count.argtypes = [c_vp]
        d.libvlc_media_player_get_title_count.restype = c_i
        d.libvlc_media_player_set_title.argtypes = [c_vp, c_i]

    def _ensure_instance(
        self, use_mvc: bool, output_mode: int, swap_eyes: bool, passthrough: bool, bd_menu: bool = False, audio_viz: bool = False
    ):
        cfg = (bool(use_mvc), int(output_mode), bool(swap_eyes), bool(passthrough), bool(bd_menu), bool(audio_viz))
        if self._inst is not None and self._inst_cfg == cfg:
            return
        if self._mp:
            self._dll.libvlc_media_player_stop(self._mp)
            self._dll.libvlc_media_player_release(self._mp)
            self._mp = None
        if self._inst:
            self._dll.libvlc_release(self._inst)
            self._inst = None

        self.passthrough = passthrough
        self._inst_cfg = cfg
        # Keep HDMI bitstream passthrough intact even in audio_viz mode so
        # Dolby TrueHD Atmos / DTS-HD MA .mka tracks pass bit-perfect to AVR,
        # while PCM tracks (FLAC/MP3/WAV/AAC/DSF) automatically feed vlc4mvc_viz.
        eff_passthrough = passthrough
        args = [
            b"--no-plugins-cache",
            b"--no-video-title-show",
            b"--no-osd",
            f"--sub-text-scale={self.sub_scale}".encode("utf-8"),
            b"--aout=mmdevice",
            b"--mmdevice-passthrough=2" if eff_passthrough else b"--mmdevice-passthrough=0",
            b"--spdif" if eff_passthrough else b"--no-spdif",
        ]
        if audio_viz:
            args.append(b"--audio-visual=vlc4mvc_viz")
        if bd_menu:
            args.append(b"--no-vlc4mvc-bd3d-auto")
            args.append(b"--bluray-menu")
        else:
            args.append(b"--vlc4mvc-bd3d-auto")
            args.append(b"--no-bluray-menu")

        if use_mvc and not audio_viz:
            args.append(b"--codec=vlc4mvc,any")
            args.append(f"--vlc4mvc-output={output_mode}".encode("utf-8"))
            args.append(b"--vlc4mvc-swap-eyes" if swap_eyes else b"--no-vlc4mvc-swap-eyes")
        else:
            args.append(b"--codec=avcodec,any")

        arr = (ctypes.c_char_p * len(args))(*args)
        self._inst = self._dll.libvlc_new(len(args), arr)
        self._mp = self._dll.libvlc_media_player_new(self._inst)
        # In BD-J disc menu mode, let VLC receive mouse clicks/hover for interactive disc buttons
        self._dll.libvlc_video_set_key_input(self._mp, 0)
        self._dll.libvlc_video_set_mouse_input(self._mp, 1 if bd_menu else 0)
        if self._hwnd:
            self._dll.libvlc_media_player_set_hwnd(self._mp, ctypes.c_void_p(self._hwnd))

    def set_hwnd(self, hwnd: int):
        self._hwnd = hwnd
        if self._mp:
            self._dll.libvlc_media_player_set_hwnd(self._mp, ctypes.c_void_p(hwnd))

    def set_passthrough(self, enabled: bool):
        if enabled == self.passthrough:
            return
        use_mvc, out_m, swap, _, bd_m, viz = self._inst_cfg or (True, 3, False, enabled, False, False)
        self._ensure_instance(use_mvc, out_m, swap, enabled, bd_m, viz)

    def get_viz_snapshot(self):
        """Read lock-free 48-band FFT spectrum, 64-pt waveform, and 4-band RMS from libvlc4mvc_viz_plugin.dll."""
        if self._viz_fn is None:
            viz_dll_path = os.path.join(self.plugin_root, "audio_filter", "libvlc4mvc_viz_plugin.dll")
            if not os.path.isfile(viz_dll_path):
                return None
            try:
                self._viz_dll = ctypes.CDLL(viz_dll_path)
                fn = self._viz_dll.vlc4mvc_viz_get_snapshot
                fn.argtypes = [
                    ctypes.POINTER(ctypes.c_float),
                    ctypes.POINTER(ctypes.c_float),
                    ctypes.POINTER(ctypes.c_float),
                    ctypes.POINTER(ctypes.c_uint32),
                ]
                fn.restype = ctypes.c_int
                self._viz_fn = fn
            except Exception:
                return None
        try:
            ok = self._viz_fn(
                self._viz_bands_buf,
                self._viz_wave_buf,
                self._viz_levels_buf,
                ctypes.byref(self._viz_seq_buf),
            )
            if not ok:
                return None
            return (
                list(self._viz_bands_buf),
                list(self._viz_wave_buf),
                list(self._viz_levels_buf),
                int(self._viz_seq_buf.value),
            )
        except Exception:
            return None

    def navigate(self, action: int):
        """Send Blu-ray menu navigation: 0=Activate, 1=Up, 2=Down, 3=Left, 4=Right, 5=Pop-Up."""
        if self._mp:
            self._dll.libvlc_media_player_navigate(self._mp, int(action))

    def play(
        self,
        path: str,
        use_mvc: bool,
        output_mode: int = 3,
        swap_eyes: bool = False,
        start_ms: int = 0,
        bd_menu: bool = False,
        audio_viz: bool = False,
    ):
        self._set_process_env("VLC4MVC_ACTIVE", "0")
        self._set_process_env("VLC4MVC_ACTIVE_MODE", "-1")
        self._set_process_env("VLC4MVC_SWAP_EYES", "1" if swap_eyes else "0")
        self._set_process_env("VLC4MVC_SUB_SCALE", str(self.sub_scale))
        is_iso = path.lower().endswith(".iso")
        use_menu = bool(bd_menu and is_iso and not audio_viz)
        self._ensure_instance(use_mvc, output_mode, swap_eyes, self.passthrough, use_menu, audio_viz)
        media = self._dll.libvlc_media_new_path(self._inst, path.encode("utf-8"))
        if not media:
            return
        if start_ms > 1500 and not use_menu:
            self._dll.libvlc_media_add_option(media, f":start-time={start_ms / 1000.0:.3f}".encode("utf-8"))
        if audio_viz:
            self._dll.libvlc_media_add_option(media, b":no-video")
            self._dll.libvlc_media_add_option(media, b":audio-visual=vlc4mvc_viz")
        self._dll.libvlc_media_player_set_media(self._mp, media)
        self._dll.libvlc_media_release(media)
        self._dll.libvlc_media_player_play(self._mp)

    def toggle_pause(self):
        if self._mp:
            self._dll.libvlc_media_player_pause(self._mp)

    def stop(self):
        if self._mp:
            self._dll.libvlc_media_player_stop(self._mp)
        ctypes.windll.kernel32.SetEnvironmentVariableW("VLC4MVC_ACTIVE", "0")

    def is_playing(self) -> bool:
        return bool(self._mp and self._dll.libvlc_media_player_is_playing(self._mp))

    def get_state(self) -> int:
        return int(self._dll.libvlc_media_player_get_state(self._mp)) if self._mp else 0

    def get_time_ms(self) -> int:
        return max(0, int(self._dll.libvlc_media_player_get_time(self._mp))) if self._mp else 0

    def get_length_ms(self) -> int:
        return max(0, int(self._dll.libvlc_media_player_get_length(self._mp))) if self._mp else 0

    def seek_ms(self, ms: int):
        if self._mp:
            self._dll.libvlc_media_player_set_time(self._mp, max(0, int(ms)))

    def seek_delta_ms(self, delta_ms: int):
        length = self.get_length_ms()
        target = max(0, self.get_time_ms() + delta_ms)
        if length > 0:
            target = min(length - 500, target)
        self.seek_ms(target)

    def get_video_size(self) -> Tuple[int, int]:
        if not self._mp:
            return (0, 0)
        w, h = ctypes.c_uint(0), ctypes.c_uint(0)
        self._dll.libvlc_video_get_size(self._mp, 0, ctypes.byref(w), ctypes.byref(h))
        return (int(w.value), int(h.value))

    def get_audio_tracks(self) -> Tuple[int, List[TrackInfo]]:
        if not self._mp:
            return (-1, [])
        cur = int(self._dll.libvlc_audio_get_track(self._mp))
        head = self._dll.libvlc_audio_get_track_description(self._mp)
        tracks: List[TrackInfo] = []
        node = head
        while node:
            tid = node.contents.i_id
            name = (node.contents.psz_name or b"").decode("utf-8", errors="replace")
            if tid != -1:
                tracks.append(TrackInfo(tid, name or f"Track {tid}"))
            node = node.contents.p_next
        if head:
            self._dll.libvlc_track_description_list_release(head)
        return (cur, tracks)

    def set_audio_track(self, track_id: int):
        if self._mp:
            self._dll.libvlc_audio_set_track(self._mp, int(track_id))

    def get_spu_tracks(self) -> Tuple[int, List[TrackInfo]]:
        if not self._mp:
            return (-1, [])
        cur = int(self._dll.libvlc_video_get_spu(self._mp))
        head = self._dll.libvlc_video_get_spu_description(self._mp)
        tracks: List[TrackInfo] = []
        node = head
        while node:
            tid = node.contents.i_id
            name = (node.contents.psz_name or b"").decode("utf-8", errors="replace")
            tracks.append(TrackInfo(tid, "Off" if tid == -1 else (name or f"Subtitle {tid}")))
            node = node.contents.p_next
        if head:
            self._dll.libvlc_track_description_list_release(head)
        return (cur, tracks)

    def set_spu_track(self, track_id: int):
        if self._mp:
            self._dll.libvlc_video_set_spu(self._mp, int(track_id))

    def get_audio_delay_us(self) -> int:
        return int(self._dll.libvlc_audio_get_delay(self._mp)) if self._mp else 0

    def set_audio_delay_us(self, delay_us: int):
        if self._mp:
            self._dll.libvlc_audio_set_delay(self._mp, int(delay_us))

    def get_chapters(self) -> Tuple[int, List[ChapterInfo]]:
        if not self._mp:
            return (-1, [])
        cur = int(self._dll.libvlc_media_player_get_chapter(self._mp))
        pp = ctypes.POINTER(ctypes.POINTER(_ChapterDescription))()
        count = int(self._dll.libvlc_media_player_get_full_chapter_descriptions(self._mp, -1, ctypes.byref(pp)))
        result: List[ChapterInfo] = []
        if count > 0 and pp:
            for i in range(count):
                ch = pp[i].contents
                name = (ch.psz_name or b"").decode("utf-8", errors="replace") or f"Chapter {i + 1}"
                result.append(ChapterInfo(i, name, int(ch.i_time_offset), int(ch.i_duration)))
            self._dll.libvlc_chapter_descriptions_release(pp, count)
        return (cur, result)

    def set_chapter(self, idx: int):
        if self._mp:
            self._dll.libvlc_media_player_set_chapter(self._mp, int(idx))

    def prev_chapter(self):
        if self._mp:
            self._dll.libvlc_media_player_previous_chapter(self._mp)

    def next_chapter(self):
        if self._mp:
            self._dll.libvlc_media_player_next_chapter(self._mp)

    def shutdown(self):
        if self._mp:
            self._dll.libvlc_media_player_stop(self._mp)
            self._dll.libvlc_media_player_release(self._mp)
            self._mp = None
        if self._inst:
            self._dll.libvlc_release(self._inst)
            self._inst = None
