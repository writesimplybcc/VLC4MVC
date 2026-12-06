"""
Fast zero-dependency UDF 2.50 + MPLS 3D Blu-ray ISO metadata & thumbnail prober
for VLC4MVC-PC's Obsidian Cinema Wall library.
"""
import os
import struct
import subprocess
from typing import Optional

SECTOR = 2048


class _UdfIso:
    def __init__(self, path: str):
        self.f = open(path, "rb")
        self.part_start = 0
        self.meta_extents = []
        self.root_icb = None
        self._mount()

    def close(self):
        try:
            self.f.close()
        except Exception:
            pass

    def _read_sec(self, lba: int) -> bytes:
        self.f.seek(lba * SECTOR)
        return self.f.read(SECTOR)

    def _read_part(self, part_ref: int, lbn: int, length: int) -> bytes:
        if part_ref == 0:
            self.f.seek((self.part_start + lbn) * SECTOR)
            return self.f.read(length)
        pos = lbn * SECTOR
        out = bytearray()
        rem = length
        for foff, doff, elen in self.meta_extents:
            if pos >= foff + elen:
                continue
            if pos + rem <= foff:
                break
            start_in = max(0, pos - foff)
            take = min(rem, elen - start_in)
            self.f.seek(doff + start_in)
            out.extend(self.f.read(take))
            pos += take
            rem -= take
            if rem <= 0:
                break
        return bytes(out)

    def _parse_fe(self, fe: bytes, part_ref: int):
        tag_id = struct.unpack_from("<H", fe, 0)[0]
        ad_type = struct.unpack_from("<H", fe, 34)[0] & 7
        info_len = struct.unpack_from("<Q", fe, 56)[0]
        if tag_id == 261:
            l_ea, l_ad = struct.unpack_from("<II", fe, 168)
            ad_off = 176 + l_ea
        elif tag_id == 266:
            l_ea, l_ad = struct.unpack_from("<II", fe, 208)
            ad_off = 216 + l_ea
        else:
            return 0, None, None
        ad_data = fe[ad_off:ad_off + l_ad]
        if ad_type == 3:
            return info_len, None, ad_data
        exts = []
        p = 0
        guard = 0
        while guard < 65536:
            guard += 1
            if ad_type == 0:
                if p + 8 > len(ad_data):
                    break
                eraw, epos = struct.unpack_from("<II", ad_data, p)
                p += 8
                pref = part_ref
            elif ad_type == 1:
                if p + 16 > len(ad_data):
                    break
                eraw, epos, pref = struct.unpack_from("<IIH", ad_data, p)
                p += 16
            else:
                break
            etype = (eraw >> 30) & 3
            elen = eraw & 0x3FFFFFFF
            if elen == 0:
                continue
            if etype == 3:
                aed = self._read_part(pref, epos, min(elen, SECTOR))
                laed = struct.unpack_from("<I", aed, 20)[0]
                ad_data = aed[24:24 + laed]
                p = 0
                continue
            if etype == 0:
                exts.append((pref, epos, elen))
        return info_len, exts, None

    def read_file(self, part_ref: int, lbn: int, max_bytes: int = 2 * 1024 * 1024) -> bytes:
        fe = self._read_part(part_ref, lbn, SECTOR)
        info_len, exts, inline = self._parse_fe(fe, part_ref)
        want = min(info_len, max_bytes)
        if inline is not None:
            return inline[:want]
        out = bytearray()
        for pref, elbn, elen in (exts or []):
            take = min(elen, want - len(out))
            if take <= 0:
                break
            out.extend(self._read_part(pref, elbn, take))
        return bytes(out)

    def get_disk_extents(self, part_ref: int, lbn: int):
        fe = self._read_part(part_ref, lbn, SECTOR)
        info_len, exts, _ = self._parse_fe(fe, part_ref)
        res = []
        rem = info_len
        for pref, elbn, elen in (exts or []):
            take = min(elen, rem)
            if take <= 0:
                break
            if pref == 0:
                res.append(((self.part_start + elbn) * SECTOR, take))
            rem -= take
        return info_len, res

    def _mount(self):
        avdp = self._read_sec(256)
        if len(avdp) < SECTOR or struct.unpack_from("<H", avdp, 0)[0] != 2:
            raise ValueError("Not UDF")
        mvds_len, mvds_loc = struct.unpack_from("<II", avdp, 16)
        fsd_lbn = fsd_part = 0
        meta_loc = None
        for i in range(max(1, min(64, mvds_len // SECTOR))):
            sec = self._read_sec(mvds_loc + i)
            tag = struct.unpack_from("<H", sec, 0)[0]
            if tag == 8:
                break
            if tag == 5:
                self.part_start = struct.unpack_from("<I", sec, 188)[0]
            elif tag == 6:
                _, fsd_lbn, fsd_part = struct.unpack_from("<IIH", sec, 248)
                n_maps = struct.unpack_from("<I", sec, 268)[0]
                p = 440
                for _ in range(n_maps):
                    if p + 2 > len(sec):
                        break
                    mt, ml = sec[p], sec[p + 1]
                    if ml == 0 or p + ml > len(sec):
                        break
                    if mt == 2 and ml == 64 and b"Metadata Partition" in sec[p + 5:p + 28]:
                        meta_loc = struct.unpack_from("<I", sec, p + 40)[0]
                    p += ml
        if meta_loc is not None:
            _, mexts, _ = self._parse_fe(self._read_part(0, meta_loc, SECTOR), 0)
            foff = 0
            for _, elbn, elen in (mexts or []):
                self.meta_extents.append((foff, (self.part_start + elbn) * SECTOR, elen))
                foff += elen
        fsd = self._read_part(fsd_part, fsd_lbn, SECTOR)
        if struct.unpack_from("<H", fsd, 0)[0] != 256:
            raise ValueError("No FSD")
        _, rlbn, rpart = struct.unpack_from("<IIH", fsd, 400)
        self.root_icb = (rpart, rlbn)

    def list_dir(self, part_ref: int, lbn: int):
        data = self.read_file(part_ref, lbn)
        out = []
        p = 0
        while p + 38 <= len(data):
            if struct.unpack_from("<H", data, p)[0] != 257:
                break
            fc, lfi = data[p + 18], data[p + 19]
            _, ilbn, ipart = struct.unpack_from("<IIH", data, p + 20)
            liu = struct.unpack_from("<H", data, p + 36)[0]
            nr = data[p + 38 + liu:p + 38 + liu + lfi]
            rec = ((38 + liu + lfi) + 3) & ~3
            p += rec
            if (fc & 0x0C) or not nr:
                continue
            name = nr[1:].decode("latin1") if nr[0] == 8 else nr[1:].decode("utf-16-be", errors="replace")
            out.append((name, bool(fc & 2), ipart, ilbn))
        return out

    def find(self, rel: str):
        cur = self.root_icb
        for tok in [x for x in rel.strip("/").split("/") if x]:
            hit = None
            for n, is_d, ip, il in self.list_dir(*cur):
                if n.upper() == tok.upper():
                    hit = (ip, il)
                    break
            if not hit:
                return None
            cur = hit
        return cur


def _parse_mpls(name: str, data: bytes) -> Optional[dict]:
    if len(data) < 40 or data[:4] != b"MPLS":
        return None
    pl_off, mk_off, ext_off = struct.unpack_from(">III", data, 8)
    n_items, n_sub = struct.unpack_from(">HH", data, pl_off + 6)
    p = pl_off + 10
    clips = []
    total_45k = 0
    audio_badge = ""
    audio_summary = ""
    coding_map = {
        0x80: ("LPCM", "LPCM"),
        0x81: ("AC-3", "Dolby AC-3 5.1"),
        0x82: ("DTS", "DTS 5.1"),
        0x83: ("TRUEHD", "Dolby TrueHD"),
        0x84: ("EAC3", "Dolby Digital Plus"),
        0x85: ("DTS-HD", "DTS-HD HR"),
        0x86: ("DTS-HD", "DTS-HD MA 7.1"),
    }
    for idx in range(n_items):
        if p + 2 > len(data):
            break
        ilen = struct.unpack_from(">H", data, p)[0]
        if p + 2 + ilen > len(data) or ilen < 32:
            break
        cname = data[p + 2:p + 7].decode("ascii", errors="replace")
        in_t, out_t = struct.unpack_from(">II", data, p + 14)
        total_45k += max(0, out_t - in_t)
        clips.append(cname)
        if idx == 0:
            ma = (data[p + 12] >> 4) & 1
            sp = p + 34
            if ma and sp + 2 <= p + 2 + ilen:
                sp += 2 + max(0, data[sp] - 1) * 10
            if sp + 16 <= p + 2 + ilen:
                n_v, n_a = data[sp + 4], data[sp + 5]
                q = sp + 16
                end = p + 2 + ilen
                for _ in range(n_v):
                    if q >= end:
                        break
                    q += 1 + data[q]
                    if q < end:
                        q += 1 + data[q]
                if n_a > 0 and q + 4 <= end:
                    q += 1 + data[q]
                    if q + 2 <= end:
                        coding = data[q + 1]
                        lang = data[q + 3:q + 6].decode("ascii", errors="replace") if data[q] >= 5 else ""
                        b, s = coding_map.get(coding, ("", ""))
                        audio_badge = b
                        audio_summary = f"{s} ({lang})" if (s and lang) else s
        p += 2 + ilen

    if not clips:
        return None
    counts = {}
    for c in clips:
        counts[c] = counts.get(c, 0) + 1
    max_rep = max(counts.values())

    has_mvc = False
    for _ in range(n_sub):
        if p + 6 > len(data):
            break
        spl = struct.unpack_from(">I", data, p)[0]
        if data[p + 5] == 8:
            has_mvc = True
        p += 4 + spl
    if ext_off > 0 and ext_off + 12 <= len(data):
        n_ext = data[ext_off + 11]
        ep = ext_off + 12
        for _ in range(n_ext):
            if ep + 12 > len(data):
                break
            id1, id2 = struct.unpack_from(">HH", data, ep)
            ep += 12
            if id1 == 2 and id2 == 2:
                has_mvc = True
                break

    chapters = 0
    if mk_off > 0 and mk_off + 6 <= len(data):
        n_mk = struct.unpack_from(">H", data, mk_off + 4)
        mp = mk_off + 6
        for _ in range(n_mk[0]):
            if mp + 14 > len(data):
                break
            if data[mp + 1] == 1:
                chapters += 1
            mp += 14

    return {
        "num": int(name[:5]) if name[:5].isdigit() else 99999,
        "dur_ms": int(total_45k * 1000 / 45000),
        "has_mvc": has_mvc,
        "max_rep": max_rep,
        "clips": clips,
        "chapters": chapters,
        "audio_badge": audio_badge,
        "audio_summary": audio_summary,
    }


def probe_bd3d_iso(iso_path: str, thumb_out_path: str, ffmpeg_exe: str) -> Optional[dict]:
    """Return cached metadata dict for a 3D Blu-ray ISO and optionally extract a thumbnail."""
    u = None
    try:
        u = _UdfIso(iso_path)
        pl_dir = u.find("BDMV/PLAYLIST")
        ssif_dir = u.find("BDMV/STREAM/SSIF")
        if not pl_dir or not ssif_dir:
            return None

        best = None
        for name, is_d, ip, il in u.list_dir(*pl_dir):
            if is_d or not name.upper().endswith(".MPLS"):
                continue
            raw = u.read_file(ip, il)
            info = _parse_mpls(name, raw)
            if not info or not info["has_mvc"] or info["max_rep"] > 8 or info["dur_ms"] < 60000:
                continue
            if best is None or info["dur_ms"] > best["dur_ms"] + 2000:
                best = info
            elif abs(info["dur_ms"] - best["dur_ms"]) <= 2000:
                if info["num"] == 800 or (best["num"] != 800 and info["num"] < best["num"]):
                    best = info

        if not best:
            return None

        # Extract a thumbnail from ~15% into the main .M2TS clip (base 2D AVC stream, super clean for ffmpeg!)
        if thumb_out_path and not os.path.isfile(thumb_out_path) and os.path.isfile(ffmpeg_exe):
            try:
                pick_clip = best["clips"][min(len(best["clips"]) - 1, max(0, len(best["clips"]) // 4))]
                m2ts = u.find(f"BDMV/STREAM/{pick_clip}.M2TS")
                if m2ts:
                    sz, exts = u.get_disk_extents(*m2ts)
                    if sz > 192 * 1000 and exts:
                        target_off = int(sz * 0.18)
                        target_off = (target_off // 192) * 192
                        # Read 14 MB of M2TS starting from target_off so high-bitrate GOPs always hit an IDR
                        chunk = bytearray()
                        pos = target_off
                        want = min(14 * 1024 * 1024, sz - target_off)
                        cur_f = 0
                        for doff, elen in exts:
                            if pos >= cur_f + elen:
                                cur_f += elen
                                continue
                            s_in = max(0, pos - cur_f)
                            take = min(want - len(chunk), elen - s_in)
                            if take <= 0:
                                break
                            u.f.seek(doff + s_in)
                            chunk.extend(u.f.read(take))
                            pos += take
                            cur_f += elen
                            if len(chunk) >= want:
                                break
                        if chunk:
                            # Align to 192-byte BDAV packet boundary (sync byte 0x47 at +4)
                            sync = -1
                            for k in range(min(len(chunk) - 384, 2048)):
                                if chunk[k + 4] == 0x47 and chunk[k + 196] == 0x47:
                                    sync = k
                                    break
                            if sync > 0:
                                chunk = chunk[sync:]
                            subprocess.run(
                                [
                                    ffmpeg_exe, "-v", "error", "-y", "-f", "mpegts", "-i", "pipe:0",
                                    "-frames:v", "1", "-vf", "scale=640:-2", "-q:v", "4", thumb_out_path,
                                ],
                                input=bytes(chunk),
                                creationflags=0x08000000,
                                timeout=12,
                                check=False,
                            )
            except Exception:
                pass

        return {
            "duration_ms": best["dur_ms"],
            "chapters_count": best["chapters"],
            "is_mvc_3d": True,
            "audio_badge": best["audio_badge"],
            "audio_summary": best["audio_summary"],
            "resolution": "1080p",
            "probed": True,
        }
    except Exception:
        return None
    finally:
        if u:
            u.close()
