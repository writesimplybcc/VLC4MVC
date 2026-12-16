"""
Library, Config, Resume History, and FFprobe/Thumbnail Cache for VLC4MVC-PC.
"""
import hashlib
import json
import os
import subprocess
from dataclasses import dataclass, field
from typing import Dict, List, Optional

VIDEO_EXTS = {".mkv", ".mp4", ".m2ts", ".ts", ".mov", ".avi", ".iso", ".webm"}
AUDIO_EXTS = {
    ".mp3", ".flac", ".wav", ".m4a", ".aac", ".ogg", ".opus", ".wma",
    ".alac", ".aiff", ".aif", ".ape", ".wv", ".dsf", ".dff",
    ".mka", ".ac3", ".eac3", ".dts", ".thd", ".pcm",
}
MEDIA_EXTS = VIDEO_EXTS | AUDIO_EXTS
FFPROBE = r"C:\ffmpeg\bin\ffprobe.exe"
FFMPEG = r"C:\ffmpeg\bin\ffmpeg.exe"


def is_audio_file(path: str) -> bool:
    return os.path.splitext(path)[1].lower() in AUDIO_EXTS


def list_folder_audio(path: str) -> List[str]:
    folder = os.path.dirname(os.path.abspath(path))
    if not os.path.isdir(folder):
        return [path] if os.path.isfile(path) else []
    tracks = []
    try:
        for name in sorted(os.listdir(folder), key=lambda s: s.lower()):
            full = os.path.join(folder, name)
            if os.path.isfile(full) and is_audio_file(full):
                tracks.append(full)
    except Exception:
        pass
    if not tracks and os.path.isfile(path):
        tracks = [path]
    return tracks


def format_ms(ms: int) -> str:
    if ms <= 0:
        return "00:00"
    sec = ms // 1000
    h = sec // 3600
    m = (sec % 3600) // 60
    s = sec % 60
    if h > 0:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def format_size(num_bytes: int) -> str:
    if num_bytes <= 0:
        return ""
    gb = num_bytes / (1024 ** 3)
    if gb >= 1.0:
        return f"{gb:.1f} GB"
    mb = num_bytes / (1024 ** 2)
    return f"{mb:.0f} MB"


def is_likely_3d_name(path: str) -> bool:
    u = path.upper()
    return any(tok in u for tok in ("3D", "MVC", "BLU-RAY DISC", "HSBS", "HTAB", "HALF-SBS", "HALF-TAB"))


@dataclass
class MediaItem:
    path: str
    title: str
    size_bytes: int = 0
    duration_ms: int = 0
    is_mvc_3d: bool = False
    audio_summary: str = ""
    audio_badge: str = ""
    chapters_count: int = 0
    resolution: str = ""
    thumb_path: str = ""
    resume_ms: int = 0
    folder_label: str = ""
    is_audio: bool = False


class AppConfig:
    def __init__(self):
        base = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "VLC4MVC-PC")
        os.makedirs(base, exist_ok=True)
        self.base_dir = base
        self.cache_dir = os.path.join(base, "thumbs")
        os.makedirs(self.cache_dir, exist_ok=True)
        self.meta_cache_path = os.path.join(base, "meta_cache.json")
        self.config_path = os.path.join(base, "config.json")

        self.data = self._load_json(self.config_path, {
            "library_folders": self._default_folders(),
            "output_mode": 3,       # Default: Half-TAB (4K)
            "swap_eyes": False,
            "passthrough": True,    # Default: ON
            "fullscreen_on_play": True,
            "bd_iso_menu": True,    # Start decrypted 3D BD ISOs from Full Disc Menu (BD-J/HDMV)
            "sub_scale": 100,       # Live subtitle size percentage (50–200)
            "resume": {},           # path -> ms
            "history": [],          # list of paths (most recent first)
        })
        self.meta_cache: Dict[str, dict] = self._load_json(self.meta_cache_path, {})

    def _default_folders(self) -> List[str]:
        folders = []
        for p in (r"Z:\Movie\3D movies", r"D:\WORKING\Shared\Movies", r"F:\Movie"):
            if os.path.isdir(p):
                folders.append(p)
        return folders

    def _load_json(self, path: str, default):
        try:
            if os.path.isfile(path):
                with open(path, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                    if isinstance(default, dict) and isinstance(loaded, dict):
                        merged = dict(default)
                        merged.update(loaded)
                        return merged
                    return loaded
        except Exception:
            pass
        return default

    def save(self):
        try:
            with open(self.config_path, "w", encoding="utf-8") as f:
                json.dump(self.data, f, indent=2)
        except Exception:
            pass

    def save_meta_cache(self):
        try:
            with open(self.meta_cache_path, "w", encoding="utf-8") as f:
                json.dump(self.meta_cache, f, indent=2)
        except Exception:
            pass

    @property
    def library_folders(self) -> List[str]:
        return list(self.data.get("library_folders", []))

    def add_folder(self, folder: str):
        norm = os.path.normpath(folder)
        folders = self.library_folders
        if norm not in folders and os.path.isdir(norm):
            folders.insert(0, norm)
            self.data["library_folders"] = folders
            self.save()

    def remove_folder(self, folder: str):
        folders = [f for f in self.library_folders if f != folder]
        self.data["library_folders"] = folders
        self.save()

    @property
    def output_mode(self) -> int:
        return int(self.data.get("output_mode", 3))

    @output_mode.setter
    def output_mode(self, val: int):
        self.data["output_mode"] = int(val)
        self.save()

    @property
    def swap_eyes(self) -> bool:
        return bool(self.data.get("swap_eyes", False))

    @swap_eyes.setter
    def swap_eyes(self, val: bool):
        self.data["swap_eyes"] = bool(val)
        self.save()

    @property
    def passthrough(self) -> bool:
        return bool(self.data.get("passthrough", True))

    @passthrough.setter
    def passthrough(self, val: bool):
        self.data["passthrough"] = bool(val)
        self.save()

    @property
    def bd_iso_menu(self) -> bool:
        return bool(self.data.get("bd_iso_menu", True))

    @bd_iso_menu.setter
    def bd_iso_menu(self, val: bool):
        self.data["bd_iso_menu"] = bool(val)
        self.save()

    @property
    def sub_scale(self) -> int:
        val = int(self.data.get("sub_scale", 100))
        return max(50, min(200, val))

    @sub_scale.setter
    def sub_scale(self, val: int):
        self.data["sub_scale"] = max(50, min(200, int(val)))
        self.save()

    def record_playback(self, path: str, pos_ms: int, length_ms: int):
        hist: List[str] = self.data.get("history", [])
        if path in hist:
            hist.remove(path)
        hist.insert(0, path)
        self.data["history"] = hist[:40]
        res = self.data.get("resume", {})
        if length_ms > 0 and pos_ms > 5000 and pos_ms < length_ms - 30000:
            res[path] = int(pos_ms)
        elif pos_ms >= max(1, length_ms - 30000):
            res.pop(path, None)
        self.data["resume"] = res
        self.save()

    def get_resume(self, path: str) -> int:
        return int(self.data.get("resume", {}).get(path, 0))

    def scan_folder(self, folder: str) -> List[MediaItem]:
        items: List[MediaItem] = []
        if not os.path.isdir(folder):
            return items
        try:
            entries = sorted(os.listdir(folder))
        except Exception:
            return items
        for name in entries:
            full = os.path.join(folder, name)
            if not os.path.isfile(full):
                continue
            ext = os.path.splitext(name)[1].lower()
            if ext not in MEDIA_EXTS:
                continue
            items.append(self.build_media_item(full))
        return items

    def scan_all_library(self) -> List[MediaItem]:
        seen = set()
        items: List[MediaItem] = []
        # History items first if they still exist
        for p in self.data.get("history", []):
            if os.path.isfile(p) and p not in seen:
                seen.add(p)
                items.append(self.build_media_item(p))
        for folder in self.library_folders:
            for item in self.scan_folder(folder):
                if item.path not in seen:
                    seen.add(item.path)
                    items.append(item)
        return items

    def get_history_items(self) -> List[MediaItem]:
        items = []
        for p in self.data.get("history", []):
            if os.path.isfile(p):
                items.append(self.build_media_item(p))
        return items

    def _clean_title(self, path: str) -> str:
        stem = os.path.splitext(os.path.basename(path))[0]
        for suffix in (" - BLU-RAY 3D (Atmos)", " - BLU-RAY 3D", "_t00", "_t01"):
            if stem.endswith(suffix):
                stem = stem[: -len(suffix)]
        return stem.replace("- ", ": ").strip()

    def thumb_path_for(self, path: str) -> str:
        h = hashlib.md5(path.lower().encode("utf-8")).hexdigest()
        return os.path.join(self.cache_dir, f"{h}.jpg")

    def build_media_item(self, path: str) -> MediaItem:
        try:
            sz = os.path.getsize(path)
        except OSError:
            sz = 0
        cached = self.meta_cache.get(path, {})
        tpath = self.thumb_path_for(path)
        has_thumb = tpath if os.path.isfile(tpath) else ""
        is_aud = is_audio_file(path)
        return MediaItem(
            path=path,
            title=cached.get("title") or self._clean_title(path),
            size_bytes=sz,
            duration_ms=int(cached.get("duration_ms", 0)),
            is_mvc_3d=False if is_aud else bool(cached.get("is_mvc_3d", is_likely_3d_name(path))),
            audio_summary=cached.get("audio_summary", ""),
            audio_badge=cached.get("audio_badge", os.path.splitext(path)[1].lstrip(".").upper() if is_aud else ("ATMOS" if "atmos" in path.lower() else "")),
            chapters_count=int(cached.get("chapters_count", 0)),
            resolution=cached.get("resolution", "AUDIO" if is_aud else ""),
            thumb_path=has_thumb,
            resume_ms=self.get_resume(path),
            folder_label=os.path.basename(os.path.dirname(path)) or os.path.dirname(path),
            is_audio=is_aud,
        )

    def probe_and_cache(self, item: MediaItem) -> MediaItem:
        """Run fast ffprobe + single-frame thumbnail extraction (called on background worker)."""
        changed = False
        cached = dict(self.meta_cache.get(item.path, {}))
        tpath = self.thumb_path_for(item.path)

        if item.path.lower().endswith(".iso"):
            if not cached.get("probed") or not os.path.isfile(tpath):
                try:
                    from bd3d_iso_probe import probe_bd3d_iso
                    bd = probe_bd3d_iso(item.path, tpath, FFMPEG)
                    if bd:
                        cached.update(bd)
                        self.meta_cache[item.path] = cached
                        changed = True
                except Exception:
                    pass
            if changed:
                self.save_meta_cache()
            return self.build_media_item(item.path)

        if not cached.get("probed") and os.path.isfile(FFPROBE):
            try:
                cmd = [
                    FFPROBE, "-v", "error", "-show_format", "-show_streams", "-show_chapters",
                    "-of", "json", item.path
                ]
                out = subprocess.check_output(
                    cmd, creationflags=0x08000000, timeout=10
                ).decode("utf-8", errors="replace")
                info = json.loads(out)
                fmt = info.get("format", {})
                dur = float(fmt.get("duration", 0) or 0)
                cached["duration_ms"] = int(dur * 1000)
                cached["chapters_count"] = len(info.get("chapters", []))
                fmt_title = fmt.get("tags", {}).get("title")
                if fmt_title and len(fmt_title) > 2:
                    cached["title"] = fmt_title

                is_3d = is_likely_3d_name(item.path)
                audio_badge = ""
                audio_summary = ""
                res = ""
                for s in info.get("streams", []):
                    ctype = s.get("codec_type")
                    if ctype == "video" and not res:
                        w = s.get("width", 0)
                        h = s.get("height", 0)
                        res = f"{h}p" if h else ""
                        sm = (s.get("tags", {}).get("stereo_mode") or "").lower()
                        if sm in ("block_lr", "block_rl", "top_bottom", "left_right"):
                            is_3d = True
                    elif ctype == "audio" and not audio_summary:
                        cname = (s.get("codec_name") or "").upper()
                        prof = s.get("profile") or ""
                        ch = s.get("channel_layout") or f"{s.get('channels', '')}ch"
                        if "Atmos" in prof:
                            audio_badge = "ATMOS"
                            audio_summary = f"Dolby Atmos ({cname})"
                        elif "DTS-HD MA" in prof:
                            audio_badge = "DTS-HD"
                            audio_summary = f"DTS-HD MA {ch}"
                        elif cname == "TRUEHD":
                            audio_badge = "TRUEHD"
                            audio_summary = f"Dolby TrueHD {ch}"
                        elif cname == "DTS":
                            audio_badge = "DTS"
                            audio_summary = f"DTS {ch}"
                        elif cname:
                            audio_summary = f"{cname} {ch}"

                cached["is_mvc_3d"] = is_3d
                cached["audio_badge"] = audio_badge
                cached["audio_summary"] = audio_summary
                cached["resolution"] = res
                cached["probed"] = True
                self.meta_cache[item.path] = cached
                changed = True
            except Exception:
                pass

        tpath = self.thumb_path_for(item.path)
        if not os.path.isfile(tpath) and os.path.isfile(FFMPEG):
            try:
                seek_sec = max(30, min(600, int((cached.get("duration_ms", 0) / 1000) * 0.12)))
                cmd = [
                    FFMPEG, "-v", "error", "-y", "-ss", str(seek_sec), "-i", item.path,
                    "-frames:v", "1", "-vf", "scale=640:-2", "-q:v", "4", tpath
                ]
                subprocess.run(cmd, creationflags=0x08000000, timeout=12, check=False)
            except Exception:
                pass

        if changed:
            self.save_meta_cache()
        return self.build_media_item(item.path)
