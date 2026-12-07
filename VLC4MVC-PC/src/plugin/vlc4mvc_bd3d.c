/*****************************************************************************
 * vlc4mvc_bd3d.c: Direct 3D Blu-ray ISO (UDF 2.50 + MPLS + SSIF MVC) Demuxer
 *
 * Reads decrypted 3D Blu-ray .iso files directly (zero external dependencies),
 * auto-selects the main 3D MVC MPLS playlist, stitches AVC (PID 0x1011) and
 * MVC dependent view (PID 0x1012) by exact PTS from interleaved .SSIF clips,
 * and exposes all chapters, audio tracks (DTS-HD MA / TrueHD / AC3 / LPCM),
 * and PGS subtitles cleanly into VLC + libvlc4mvc_plugin.
 *****************************************************************************/

#ifdef HAVE_CONFIG_H
# include "config.h"
# undef MODULE_STRING
# define MODULE_STRING "vlc4mvc_bd3d"
#endif

#include <vlc_common.h>
#include <vlc_plugin.h>
#include <vlc_demux.h>
#include <vlc_input.h>
#include <vlc_stream.h>
#include <vlc_es.h>
#include <vlc_es_out.h>
#include <vlc_url.h>
#include <vlc_meta.h>

#include <stdint.h>
#include <stdbool.h>
#include <stdlib.h>
#include <string.h>
#include <stdio.h>
#include <ctype.h>

#ifdef _WIN32
# include <windows.h>
#endif

#define SECTOR_SIZE       2048
#define BDAV_PKT_SIZE     192
#define READ_BUF_SIZE     (1024 * 1024) /* 1 MB sequential read buffer */
#define MAX_EXTENTS       4096
#define MAX_CLIPS         256
#define MAX_CHAPTERS      256
#define MAX_AUDIO_TRACKS  32
#define MAX_PG_TRACKS     32
#define VIDEO_QUEUE_MAX   256
#define PES_INIT_CAP      (256 * 1024)

/* ── Little-endian & Big-endian helpers ────────────────────────────────── */
static inline uint16_t rd_le16(const uint8_t *p) {
    return (uint16_t)p[0] | ((uint16_t)p[1] << 8);
}
static inline uint32_t rd_le32(const uint8_t *p) {
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}
static inline uint64_t rd_le64(const uint8_t *p) {
    return (uint64_t)rd_le32(p) | ((uint64_t)rd_le32(p + 4) << 32);
}
static inline uint16_t rd_be16(const uint8_t *p) {
    return ((uint16_t)p[0] << 8) | (uint16_t)p[1];
}
static inline uint32_t rd_be32(const uint8_t *p) {
    return ((uint32_t)p[0] << 24) | ((uint32_t)p[1] << 16) | ((uint32_t)p[2] << 8) | (uint32_t)p[3];
}

static bool str_ieq(const char *a, const char *b) {
    while (*a && *b) {
        if (toupper((unsigned char)*a) != toupper((unsigned char)*b))
            return false;
        a++; b++;
    }
    return *a == '\0' && *b == '\0';
}

static bool str_iendswith(const char *s, const char *suf) {
    size_t sl = strlen(s), fl = strlen(suf);
    if (sl < fl) return false;
    return str_ieq(s + sl - fl, suf);
}

/* ── ISO Random-Access I/O Abstraction (Win32 HANDLE or VLC stream_t) ──── */
typedef struct {
#ifdef _WIN32
    HANDLE   h_file;
#endif
    stream_t *s;
    uint64_t file_size;
} iso_io_t;

static bool io_open_local(iso_io_t *io, const char *utf8_path) {
    memset(io, 0, sizeof(*io));
#ifdef _WIN32
    io->h_file = INVALID_HANDLE_VALUE;
    int wlen = MultiByteToWideChar(CP_UTF8, 0, utf8_path, -1, NULL, 0);
    if (wlen <= 0) return false;
    wchar_t *wpath = (wchar_t *)malloc((size_t)wlen * sizeof(wchar_t));
    if (!wpath) return false;
    MultiByteToWideChar(CP_UTF8, 0, utf8_path, -1, wpath, wlen);
    HANDLE h = CreateFileW(wpath, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE,
                           NULL, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL | FILE_FLAG_SEQUENTIAL_SCAN, NULL);
    free(wpath);
    if (h == INVALID_HANDLE_VALUE) return false;
    LARGE_INTEGER li;
    if (!GetFileSizeEx(h, &li) || li.QuadPart < 260 * SECTOR_SIZE) {
        CloseHandle(h);
        return false;
    }
    io->h_file = h;
    io->file_size = (uint64_t)li.QuadPart;
    return true;
#else
    (void)utf8_path;
    return false;
#endif
}

static bool io_open_stream(iso_io_t *io, stream_t *s) {
    memset(io, 0, sizeof(*io));
#ifdef _WIN32
    io->h_file = INVALID_HANDLE_VALUE;
#endif
    if (!s) return false;
    uint64_t sz = 0;
    if (vlc_stream_GetSize(s, &sz) != VLC_SUCCESS || sz < 260 * SECTOR_SIZE)
        return false;
    io->s = s;
    io->file_size = sz;
    return true;
}

static void io_close(iso_io_t *io) {
#ifdef _WIN32
    if (io->h_file != INVALID_HANDLE_VALUE && io->h_file != NULL) {
        CloseHandle(io->h_file);
        io->h_file = INVALID_HANDLE_VALUE;
    }
#endif
    io->s = NULL;
}

static ssize_t io_read_at(iso_io_t *io, uint64_t offset, void *buf, size_t len) {
    if (offset >= io->file_size || len == 0) return 0;
    if (offset + len > io->file_size)
        len = (size_t)(io->file_size - offset);
#ifdef _WIN32
    if (io->h_file != INVALID_HANDLE_VALUE && io->h_file != NULL) {
        LARGE_INTEGER li;
        li.QuadPart = (LONGLONG)offset;
        if (!SetFilePointerEx(io->h_file, li, NULL, FILE_BEGIN))
            return -1;
        size_t total = 0;
        uint8_t *dst = (uint8_t *)buf;
        while (total < len) {
            DWORD chunk = (len - total > 0x10000000U) ? 0x10000000U : (DWORD)(len - total);
            DWORD got = 0;
            if (!ReadFile(io->h_file, dst + total, chunk, &got, NULL))
                return (total > 0) ? (ssize_t)total : -1;
            if (got == 0) break;
            total += got;
        }
        return (ssize_t)total;
    }
#endif
    if (io->s) {
        if (vlc_stream_Seek(io->s, offset) != VLC_SUCCESS)
            return -1;
        return vlc_stream_Read(io->s, buf, len);
    }
    return -1;
}

/* ── Minimal Self-Contained UDF 2.50 Reader ────────────────────────────── */
typedef struct {
    uint64_t file_off;
    uint64_t disk_off;
    uint64_t len;
} udf_extent_t;

typedef struct {
    uint16_t part_ref;
    uint32_t lbn;
} udf_icb_t;

typedef struct {
    char      name[128];
    bool      is_dir;
    udf_icb_t icb;
} udf_dirent_t;

typedef struct {
    iso_io_t     *io;
    uint32_t      part_start;
    udf_extent_t *meta_exts;
    int           n_meta_exts;
    udf_icb_t     root_icb;
} udf_fs_t;

static void udf_free(udf_fs_t *u) {
    free(u->meta_exts);
    u->meta_exts = NULL;
    u->n_meta_exts = 0;
}

static bool udf_read_part(udf_fs_t *u, uint16_t part_ref, uint32_t lbn, void *buf, size_t len) {
    if (part_ref == 0) {
        uint64_t off = ((uint64_t)u->part_start + (uint64_t)lbn) * SECTOR_SIZE;
        return io_read_at(u->io, off, buf, len) == (ssize_t)len;
    }
    uint64_t pos = (uint64_t)lbn * SECTOR_SIZE;
    uint8_t *dst = (uint8_t *)buf;
    size_t rem = len;
    for (int i = 0; i < u->n_meta_exts && rem > 0; i++) {
        uint64_t f0 = u->meta_exts[i].file_off;
        uint64_t fl = u->meta_exts[i].len;
        if (pos >= f0 + fl) continue;
        if (pos + rem <= f0) break;
        uint64_t start_in = (pos > f0) ? (pos - f0) : 0;
        size_t take = (size_t)((fl - start_in < rem) ? (fl - start_in) : rem);
        if (io_read_at(u->io, u->meta_exts[i].disk_off + start_in, dst, take) != (ssize_t)take)
            return false;
        dst += take;
        pos += take;
        rem -= take;
    }
    return rem == 0;
}

typedef struct {
    uint16_t part_ref;
    uint32_t lbn;
    uint32_t len;
} udf_raw_ext_t;

static bool udf_parse_fe(udf_fs_t *u, udf_icb_t icb, uint64_t *p_info_len,
                         udf_raw_ext_t **p_exts, int *p_nexts,
                         uint8_t **p_inline, size_t *p_inline_len)
{
    uint8_t fe[SECTOR_SIZE];
    if (!udf_read_part(u, icb.part_ref, icb.lbn, fe, SECTOR_SIZE))
        return false;
    uint16_t tag = rd_le16(fe);
    uint16_t icb_flags = rd_le16(fe + 34);
    int ad_type = icb_flags & 7;
    uint64_t info_len = rd_le64(fe + 56);
    uint32_t l_ea = 0, l_ad = 0;
    size_t ad_off = 0;

    if (tag == 261) {
        l_ea = rd_le32(fe + 168);
        l_ad = rd_le32(fe + 172);
        ad_off = 176 + l_ea;
    } else if (tag == 266) {
        l_ea = rd_le32(fe + 208);
        l_ad = rd_le32(fe + 212);
        ad_off = 216 + l_ea;
    } else {
        return false;
    }
    if (ad_off > SECTOR_SIZE || ad_off + l_ad > SECTOR_SIZE)
        return false;

    *p_info_len = info_len;
    *p_exts = NULL;
    *p_nexts = 0;
    *p_inline = NULL;
    *p_inline_len = 0;

    if (ad_type == 3) {
        *p_inline = (uint8_t *)malloc(l_ad ? l_ad : 1);
        if (!*p_inline) return false;
        memcpy(*p_inline, fe + ad_off, l_ad);
        *p_inline_len = l_ad;
        return true;
    }

    int cap = 32, cnt = 0;
    udf_raw_ext_t *exts = (udf_raw_ext_t *)malloc((size_t)cap * sizeof(udf_raw_ext_t));
    if (!exts) return false;

    uint8_t aed_buf[SECTOR_SIZE];
    const uint8_t *ad = fe + ad_off;
    size_t ad_len = l_ad;
    size_t p = 0;
    int guard = 0;

    while (guard++ < 65536) {
        if (ad_type == 0) {
            if (p + 8 > ad_len) break;
            uint32_t eraw = rd_le32(ad + p);
            uint32_t epos = rd_le32(ad + p + 4);
            p += 8;
            int etype = (eraw >> 30) & 3;
            uint32_t elen = eraw & 0x3FFFFFFFU;
            if (elen == 0) continue;
            if (etype == 3) {
                if (elen > SECTOR_SIZE || !udf_read_part(u, icb.part_ref, epos, aed_buf, elen))
                    break;
                uint32_t laed = rd_le32(aed_buf + 20);
                if (24 + laed > SECTOR_SIZE) break;
                ad = aed_buf + 24;
                ad_len = laed;
                p = 0;
                continue;
            }
            if (etype == 0) {
                if (cnt >= cap) {
                    cap *= 2;
                    udf_raw_ext_t *tmp = (udf_raw_ext_t *)realloc(exts, (size_t)cap * sizeof(udf_raw_ext_t));
                    if (!tmp) { free(exts); return false; }
                    exts = tmp;
                }
                exts[cnt].part_ref = icb.part_ref;
                exts[cnt].lbn = epos;
                exts[cnt].len = elen;
                cnt++;
            }
        } else if (ad_type == 1) {
            if (p + 16 > ad_len) break;
            uint32_t eraw = rd_le32(ad + p);
            uint32_t epos = rd_le32(ad + p + 4);
            uint16_t pref = rd_le16(ad + p + 8);
            p += 16;
            int etype = (eraw >> 30) & 3;
            uint32_t elen = eraw & 0x3FFFFFFFU;
            if (elen == 0) continue;
            if (etype == 3) {
                if (elen > SECTOR_SIZE || !udf_read_part(u, pref, epos, aed_buf, elen))
                    break;
                uint32_t laed = rd_le32(aed_buf + 20);
                if (24 + laed > SECTOR_SIZE) break;
                ad = aed_buf + 24;
                ad_len = laed;
                p = 0;
                continue;
            }
            if (etype == 0) {
                if (cnt >= cap) {
                    cap *= 2;
                    udf_raw_ext_t *tmp = (udf_raw_ext_t *)realloc(exts, (size_t)cap * sizeof(udf_raw_ext_t));
                    if (!tmp) { free(exts); return false; }
                    exts = tmp;
                }
                exts[cnt].part_ref = pref;
                exts[cnt].lbn = epos;
                exts[cnt].len = elen;
                cnt++;
            }
        } else {
            break;
        }
    }

    *p_exts = exts;
    *p_nexts = cnt;
    return true;
}

static uint8_t *udf_read_file_all(udf_fs_t *u, udf_icb_t icb, size_t *p_size, size_t max_bytes) {
    uint64_t info_len = 0;
    udf_raw_ext_t *exts = NULL;
    int nexts = 0;
    uint8_t *inl = NULL;
    size_t inl_len = 0;
    if (!udf_parse_fe(u, icb, &info_len, &exts, &nexts, &inl, &inl_len))
        return NULL;
    size_t want = (info_len > max_bytes) ? max_bytes : (size_t)info_len;
    if (inl) {
        free(exts);
        if (want > inl_len) want = inl_len;
        *p_size = want;
        return inl;
    }
    uint8_t *buf = (uint8_t *)malloc(want ? want : 1);
    if (!buf) { free(exts); return NULL; }
    size_t got = 0;
    for (int i = 0; i < nexts && got < want; i++) {
        size_t take = (exts[i].len < want - got) ? exts[i].len : (want - got);
        if (!udf_read_part(u, exts[i].part_ref, exts[i].lbn, buf + got, take)) {
            free(buf); free(exts); return NULL;
        }
        got += take;
    }
    free(exts);
    *p_size = got;
    return buf;
}

static bool udf_get_disk_extents(udf_fs_t *u, udf_icb_t icb, uint64_t *p_total_size,
                                 udf_extent_t **p_exts, int *p_cnt)
{
    uint64_t info_len = 0;
    udf_raw_ext_t *raw = NULL;
    int nraw = 0;
    uint8_t *inl = NULL;
    size_t inl_len = 0;
    if (!udf_parse_fe(u, icb, &info_len, &raw, &nraw, &inl, &inl_len))
        return false;
    free(inl);
    if (nraw <= 0) { free(raw); return false; }

    udf_extent_t *out = (udf_extent_t *)malloc((size_t)nraw * sizeof(udf_extent_t));
    if (!out) { free(raw); return false; }

    uint64_t foff = 0, rem = info_len;
    int cnt = 0;
    for (int i = 0; i < nraw && rem > 0; i++) {
        uint64_t take = (raw[i].len < rem) ? raw[i].len : rem;
        if (raw[i].part_ref == 0) {
            out[cnt].file_off = foff;
            out[cnt].disk_off = ((uint64_t)u->part_start + (uint64_t)raw[i].lbn) * SECTOR_SIZE;
            out[cnt].len = take;
            cnt++;
        }
        foff += take;
        rem -= take;
    }
    free(raw);
    *p_total_size = foff;
    *p_exts = out;
    *p_cnt = cnt;
    return cnt > 0;
}

static bool udf_mount(udf_fs_t *u, iso_io_t *io) {
    memset(u, 0, sizeof(*u));
    u->io = io;

    uint8_t sec[SECTOR_SIZE];
    if (io_read_at(io, 256ULL * SECTOR_SIZE, sec, SECTOR_SIZE) != SECTOR_SIZE)
        return false;
    if (rd_le16(sec) != 2) /* AVDP */
        return false;

    uint32_t mvds_len = rd_le32(sec + 16);
    uint32_t mvds_loc = rd_le32(sec + 20);
    uint32_t mvds_secs = mvds_len / SECTOR_SIZE;
    if (mvds_secs == 0 || mvds_secs > 128) mvds_secs = 16;

    bool have_part = false, have_lvd = false, have_meta = false;
    uint32_t fsd_lbn = 0, meta_file_loc = 0;
    uint16_t fsd_part = 0;

    for (uint32_t i = 0; i < mvds_secs; i++) {
        if (io_read_at(io, ((uint64_t)mvds_loc + i) * SECTOR_SIZE, sec, SECTOR_SIZE) != SECTOR_SIZE)
            break;
        uint16_t tag = rd_le16(sec);
        if (tag == 8) break;
        if (tag == 5) {
            u->part_start = rd_le32(sec + 188);
            have_part = true;
        } else if (tag == 6) {
            fsd_lbn = rd_le32(sec + 252);
            fsd_part = rd_le16(sec + 256);
            uint32_t n_maps = rd_le32(sec + 268);
            size_t p = 440;
            for (uint32_t m = 0; m < n_maps && p + 2 <= SECTOR_SIZE; m++) {
                uint8_t mtype = sec[p];
                uint8_t mlen = sec[p + 1];
                if (mlen == 0 || p + mlen > SECTOR_SIZE) break;
                if (mtype == 2 && mlen == 64 && memcmp(sec + p + 5, "*UDF Metadata Partition", 23) == 0) {
                    meta_file_loc = rd_le32(sec + p + 40);
                    have_meta = true;
                }
                p += mlen;
            }
            have_lvd = true;
        }
    }
    if (!have_part || !have_lvd) return false;

    if (have_meta) {
        udf_icb_t micb = { 0, meta_file_loc };
        uint64_t msz = 0;
        if (!udf_get_disk_extents(u, micb, &msz, &u->meta_exts, &u->n_meta_exts))
            return false;
    }

    if (!udf_read_part(u, fsd_part, fsd_lbn, sec, SECTOR_SIZE))
        return false;
    if (rd_le16(sec) != 256) /* File Set Descriptor */
        return false;

    u->root_icb.lbn = rd_le32(sec + 404);
    u->root_icb.part_ref = rd_le16(sec + 408);
    return true;
}

static int udf_list_dir(udf_fs_t *u, udf_icb_t dir_icb, udf_dirent_t **p_list) {
    *p_list = NULL;
    size_t dsz = 0;
    uint8_t *data = udf_read_file_all(u, dir_icb, &dsz, 4 * 1024 * 1024);
    if (!data) return -1;

    int cap = 32, cnt = 0;
    udf_dirent_t *list = (udf_dirent_t *)malloc((size_t)cap * sizeof(udf_dirent_t));
    if (!list) { free(data); return -1; }

    size_t p = 0;
    while (p + 38 <= dsz) {
        uint16_t tag = rd_le16(data + p);
        if (tag != 257) break;
        uint8_t fchar = data[p + 18];
        uint8_t l_fi = data[p + 19];
        uint32_t icb_lbn = rd_le32(data + p + 24);
        uint16_t icb_part = rd_le16(data + p + 28);
        uint16_t l_iu = rd_le16(data + p + 36);
        size_t name_off = p + 38 + l_iu;
        size_t rec_len = ((38 + l_iu + l_fi) + 3) & ~((size_t)3);
        if (name_off + l_fi > dsz || rec_len == 0) break;

        if (!(fchar & 0x04) && !(fchar & 0x08) && l_fi > 1) {
            if (cnt >= cap) {
                cap *= 2;
                udf_dirent_t *tmp = (udf_dirent_t *)realloc(list, (size_t)cap * sizeof(udf_dirent_t));
                if (!tmp) break;
                list = tmp;
            }
            udf_dirent_t *de = &list[cnt];
            memset(de, 0, sizeof(*de));
            uint8_t comp = data[name_off];
            size_t out_i = 0;
            if (comp == 8) {
                for (size_t k = 1; k < l_fi && out_i + 1 < sizeof(de->name); k++)
                    de->name[out_i++] = (char)data[name_off + k];
            } else if (comp == 16) {
                for (size_t k = 1; k + 1 < l_fi && out_i + 1 < sizeof(de->name); k += 2)
                    de->name[out_i++] = (char)data[name_off + k + 1];
            }
            de->name[out_i] = '\0';
            de->is_dir = (fchar & 0x02) != 0;
            de->icb.part_ref = icb_part;
            de->icb.lbn = icb_lbn;
            cnt++;
        }
        p += rec_len;
    }

    free(data);
    *p_list = list;
    return cnt;
}

static bool udf_find_path(udf_fs_t *u, const char *rel_path, udf_icb_t *p_out) {
    udf_icb_t cur = u->root_icb;
    char tmp[256];
    strncpy(tmp, rel_path, sizeof(tmp) - 1);
    tmp[sizeof(tmp) - 1] = '\0';

    char *tok = tmp;
    while (*tok == '/') tok++;
    while (*tok) {
        char *slash = strchr(tok, '/');
        if (slash) *slash = '\0';
        udf_dirent_t *ents = NULL;
        int n = udf_list_dir(u, cur, &ents);
        if (n < 0) return false;
        bool found = false;
        for (int i = 0; i < n; i++) {
            if (str_ieq(ents[i].name, tok)) {
                cur = ents[i].icb;
                found = true;
                break;
            }
        }
        free(ents);
        if (!found) return false;
        if (!slash) break;
        tok = slash + 1;
        while (*tok == '/') tok++;
    }
    *p_out = cur;
    return true;
}

/* ── MPLS 3D Playlist Structures ───────────────────────────────────────── */
typedef struct {
    char          clip_name[8];
    uint32_t      in_45k;
    uint32_t      out_45k;
    int64_t       start_us;
    int64_t       dur_us;
    uint64_t      ssif_size;
    udf_extent_t *ssif_exts;
    int           n_ssif_exts;
    bool          has_ssif;
} bd_clip_t;

typedef struct {
    uint16_t pid;
    uint8_t  coding;
    char     lang[4];
} bd_stream_info_t;

typedef struct {
    int64_t time_us;
    char    name[32];
} bd_chapter_t;

typedef struct {
    char             mpls_name[32];
    int              mpls_num;
    bool             has_mvc;
    int64_t          total_dur_us;
    int              max_clip_repeat;
    bd_clip_t        clips[MAX_CLIPS];
    int              n_clips;
    bd_chapter_t     chapters[MAX_CHAPTERS];
    int              n_chapters;
    bd_stream_info_t audio[MAX_AUDIO_TRACKS];
    int              n_audio;
    bd_stream_info_t pg[MAX_PG_TRACKS];
    int              n_pg;
} bd_playlist_t;

static bool parse_mpls(const char *mpls_name, const uint8_t *data, size_t len, bd_playlist_t *pl) {
    memset(pl, 0, sizeof(*pl));
    strncpy(pl->mpls_name, mpls_name, sizeof(pl->mpls_name) - 1);
    pl->mpls_num = atoi(mpls_name);
    if (len < 40 || memcmp(data, "MPLS", 4) != 0)
        return false;

    uint32_t pl_off = rd_be32(data + 8);
    uint32_t mk_off = rd_be32(data + 12);
    uint32_t ext_off = rd_be32(data + 16);
    if (pl_off + 10 > len) return false;

    uint16_t n_items = rd_be16(data + pl_off + 6);
    uint16_t n_subpaths = rd_be16(data + pl_off + 8);
    size_t p = pl_off + 10;
    int64_t acc_us = 0;

    for (uint16_t i = 0; i < n_items && p + 2 <= len; i++) {
        uint16_t ilen = rd_be16(data + p);
        if (p + 2 + ilen > len || ilen < 32) break;
        if (pl->n_clips < MAX_CLIPS) {
            bd_clip_t *c = &pl->clips[pl->n_clips];
            memcpy(c->clip_name, data + p + 2, 5);
            c->clip_name[5] = '\0';
            c->in_45k = rd_be32(data + p + 14);
            c->out_45k = rd_be32(data + p + 18);
            uint32_t diff = (c->out_45k > c->in_45k) ? (c->out_45k - c->in_45k) : 0;
            c->start_us = acc_us;
            c->dur_us = (int64_t)diff * 1000000LL / 45000LL;
            acc_us += c->dur_us;
            pl->n_clips++;

            /* Parse STN_table from PlayItem 0 for Audio & PGS streams */
            if (i == 0) {
                int is_multi_angle = (data[p + 12] >> 4) & 1;
                size_t stn_p = p + 2 + 32;
                if (is_multi_angle && stn_p + 2 <= p + 2 + ilen) {
                    uint8_t n_ang = data[stn_p];
                    stn_p += 2 + (size_t)(n_ang > 0 ? n_ang - 1 : 0) * 10;
                }
                if (stn_p + 16 <= p + 2 + ilen) {
                    uint8_t n_vid = data[stn_p + 4];
                    uint8_t n_aud = data[stn_p + 5];
                    uint8_t n_pg  = data[stn_p + 6];
                    size_t sp = stn_p + 16;
                    size_t stn_end = p + 2 + ilen;

                    /* Skip Video entries */
                    for (int k = 0; k < n_vid && sp + 2 <= stn_end; k++) {
                        sp += 1 + data[sp];
                        if (sp < stn_end) sp += 1 + data[sp];
                    }
                    /* Audio entries */
                    for (int k = 0; k < n_aud && sp + 2 <= stn_end; k++) {
                        uint8_t elen = data[sp];
                        uint16_t pid = (elen >= 3 && data[sp + 1] == 1) ? rd_be16(data + sp + 2) : 0;
                        sp += 1 + elen;
                        if (sp >= stn_end) break;
                        uint8_t alen = data[sp];
                        uint8_t coding = (alen >= 1) ? data[sp + 1] : 0;
                        if (pid != 0 && pl->n_audio < MAX_AUDIO_TRACKS) {
                            bd_stream_info_t *st = &pl->audio[pl->n_audio++];
                            st->pid = pid;
                            st->coding = coding;
                            if (alen >= 5) {
                                memcpy(st->lang, data + sp + 3, 3);
                                st->lang[3] = '\0';
                            } else {
                                strcpy(st->lang, "und");
                            }
                        }
                        sp += 1 + alen;
                    }
                    /* PGS Subtitle entries */
                    for (int k = 0; k < n_pg && sp + 2 <= stn_end; k++) {
                        uint8_t elen = data[sp];
                        uint16_t pid = (elen >= 3 && data[sp + 1] == 1) ? rd_be16(data + sp + 2) : 0;
                        sp += 1 + elen;
                        if (sp >= stn_end) break;
                        uint8_t alen = data[sp];
                        uint8_t coding = (alen >= 1) ? data[sp + 1] : 0;
                        if (pid != 0 && pl->n_pg < MAX_PG_TRACKS) {
                            bd_stream_info_t *st = &pl->pg[pl->n_pg++];
                            st->pid = pid;
                            st->coding = coding;
                            if (alen >= 4) {
                                memcpy(st->lang, data + sp + 2, 3);
                                st->lang[3] = '\0';
                            } else {
                                strcpy(st->lang, "und");
                            }
                        }
                        sp += 1 + alen;
                    }
                }
            }
        }
        p += 2 + ilen;
    }
    pl->total_dur_us = acc_us;

    /* Count max repetition of any clip to filter out menu loop playlists */
    int max_rep = 0;
    for (int i = 0; i < pl->n_clips; i++) {
        int r = 0;
        for (int j = 0; j < pl->n_clips; j++) {
            if (strcmp(pl->clips[i].clip_name, pl->clips[j].clip_name) == 0)
                r++;
        }
        if (r > max_rep) max_rep = r;
    }
    pl->max_clip_repeat = max_rep;

    /* Check standard SubPaths for type 8 (MVC) */
    for (uint16_t s = 0; s < n_subpaths && p + 6 <= len; s++) {
        uint32_t spl = rd_be32(data + p);
        if (data[p + 5] == 8) pl->has_mvc = true;
        p += 4 + spl;
    }

    /* Check ExtensionData for SubPath_entries_extension (id1=2, id2=2 -> BD-3D MVC!) */
    if (ext_off > 0 && ext_off + 12 <= len) {
        uint8_t n_ext = data[ext_off + 11];
        size_t ep = ext_off + 12;
        for (uint8_t e = 0; e < n_ext && ep + 12 <= len; e++) {
            uint16_t id1 = rd_be16(data + ep);
            uint16_t id2 = rd_be16(data + ep + 2);
            ep += 12;
            if (id1 == 2 && id2 == 2) {
                pl->has_mvc = true;
                break;
            }
        }
    }

    /* Parse PlayListMarks (Chapters) */
    if (mk_off > 0 && mk_off + 6 <= len) {
        uint16_t n_marks = rd_be16(data + mk_off + 4);
        size_t mp = mk_off + 6;
        for (uint16_t m = 0; m < n_marks && mp + 14 <= len; m++, mp += 14) {
            uint8_t mtype = data[mp + 1];
            uint16_t ref = rd_be16(data + mp + 2);
            uint32_t mts = rd_be32(data + mp + 4);
            if (mtype == 1 && ref < (uint16_t)pl->n_clips && pl->n_chapters < MAX_CHAPTERS) {
                const bd_clip_t *c = &pl->clips[ref];
                int64_t rel = (mts > c->in_45k) ? (int64_t)(mts - c->in_45k) : 0;
                int64_t t_us = c->start_us + rel * 1000000LL / 45000LL;
                if (pl->n_chapters == 0 || t_us > pl->chapters[pl->n_chapters - 1].time_us + 500000LL) {
                    bd_chapter_t *ch = &pl->chapters[pl->n_chapters];
                    ch->time_us = t_us;
                    snprintf(ch->name, sizeof(ch->name), "Chapter %02d", pl->n_chapters + 1);
                    pl->n_chapters++;
                }
            }
        }
    }

    return pl->n_clips > 0;
}

/* ── PES Accumulator & Paired Video AU Queues ──────────────────────────── */
typedef struct {
    uint8_t *buf;
    size_t   len;
    size_t   cap;
    bool     active;
} pes_acc_t;

static void pes_reset(pes_acc_t *a) {
    a->len = 0;
    a->active = false;
}

static void pes_free(pes_acc_t *a) {
    free(a->buf);
    a->buf = NULL;
    a->len = a->cap = 0;
    a->active = false;
}

static bool pes_append(pes_acc_t *a, const uint8_t *src, size_t n) {
    if (a->len + n > a->cap) {
        size_t ncap = a->cap ? a->cap * 2 : PES_INIT_CAP;
        while (ncap < a->len + n) ncap *= 2;
        if (ncap > 16 * 1024 * 1024) return false;
        uint8_t *tmp = (uint8_t *)realloc(a->buf, ncap);
        if (!tmp) return false;
        a->buf = tmp;
        a->cap = ncap;
    }
    memcpy(a->buf + a->len, src, n);
    a->len += n;
    return true;
}

typedef struct {
    int64_t  pts_90k;
    int64_t  dts_90k;
    uint8_t *data;
    size_t   len;
} video_au_t;

typedef struct {
    video_au_t items[VIDEO_QUEUE_MAX];
    int        head;
    int        count;
} video_queue_t;

static void vq_clear(video_queue_t *q) {
    for (int i = 0; i < q->count; i++) {
        int idx = (q->head + i) % VIDEO_QUEUE_MAX;
        free(q->items[idx].data);
        q->items[idx].data = NULL;
    }
    q->head = q->count = 0;
}

static bool vq_push(video_queue_t *q, int64_t pts_90k, int64_t dts_90k, const uint8_t *data, size_t len) {
    if (q->count >= VIDEO_QUEUE_MAX) {
        free(q->items[q->head].data);
        q->items[q->head].data = NULL;
        q->head = (q->head + 1) % VIDEO_QUEUE_MAX;
        q->count--;
    }
    uint8_t *cp = (uint8_t *)malloc(len);
    if (!cp) return false;
    memcpy(cp, data, len);
    int tail = (q->head + q->count) % VIDEO_QUEUE_MAX;
    q->items[tail].pts_90k = pts_90k;
    q->items[tail].dts_90k = dts_90k;
    q->items[tail].data = cp;
    q->items[tail].len = len;
    q->count++;
    return true;
}

static int vq_find_pts(const video_queue_t *q, int64_t pts_90k) {
    for (int i = 0; i < q->count; i++) {
        int idx = (q->head + i) % VIDEO_QUEUE_MAX;
        int64_t diff = q->items[idx].pts_90k - pts_90k;
        if (diff >= -12 && diff <= 12)
            return i;
    }
    return -1;
}

static void vq_remove_at(video_queue_t *q, int rel_idx, video_au_t *out) {
    int idx = (q->head + rel_idx) % VIDEO_QUEUE_MAX;
    if (out) *out = q->items[idx];
    else free(q->items[idx].data);
    /* Shift remaining items */
    for (int i = rel_idx; i + 1 < q->count; i++) {
        int a = (q->head + i) % VIDEO_QUEUE_MAX;
        int b = (q->head + i + 1) % VIDEO_QUEUE_MAX;
        q->items[a] = q->items[b];
    }
    q->count--;
}

static int64_t parse_pes_ts(const uint8_t *p) {
    return (((int64_t)(p[0] & 0x0E)) << 29) |
           ((int64_t)p[1] << 22) |
           (((int64_t)(p[2] & 0xFE)) << 14) |
           ((int64_t)p[3] << 7) |
           ((int64_t)(p[4] >> 1));
}

typedef struct {
    const uint8_t *payload;
    size_t         payload_len;
    int64_t        pts_90k;
    int64_t        dts_90k;
    bool           has_pts;
    bool           has_dts;
    uint8_t        stream_id;
    uint8_t        sub_stream_id;
} pes_parsed_t;

static bool parse_pes_header(const uint8_t *buf, size_t len, pes_parsed_t *out) {
    memset(out, 0, sizeof(*out));
    if (len < 9 || buf[0] != 0 || buf[1] != 0 || buf[2] != 1)
        return false;
    out->stream_id = buf[3];
    uint8_t flags = buf[7];
    uint8_t hlen = buf[8];
    if ((size_t)(9 + hlen) > len) return false;

    size_t pos = 9;
    if ((flags & 0x80) && pos + 5 <= (size_t)(9 + hlen)) {
        out->pts_90k = parse_pes_ts(buf + pos);
        out->has_pts = true;
        pos += 5;
        if ((flags & 0x40) && pos + 5 <= (size_t)(9 + hlen)) {
            out->dts_90k = parse_pes_ts(buf + pos);
            out->has_dts = true;
            pos += 5;
        }
    }
    /* Parse PES extension flag for Blu-ray 0xFD sub_stream_id (TrueHD 0x72 vs AC3 0x76, DTS-HD 0x71/0x72) */
    if (out->stream_id == 0xFD && (flags & 0x01)) {
        size_t ep = 9;
        if (flags & 0x80) ep += 5;
        if (flags & 0x40) ep += 5;
        if (flags & 0x20) ep += 6;
        if (flags & 0x10) ep += 3;
        if (flags & 0x08) ep += 1;
        if (flags & 0x04) ep += 1;
        if (flags & 0x02) ep += 2;
        if (ep < (size_t)(9 + hlen)) {
            uint8_t ext_flags = buf[ep++];
            if (ext_flags & 0x80) ep += 16;
            if (ext_flags & 0x40) ep += 1;
            if (ext_flags & 0x20) ep += 2;
            if (ext_flags & 0x10) ep += 2;
            if ((ext_flags & 0x01) && ep + 2 <= (size_t)(9 + hlen)) {
                /* PES extension field length + sub_stream_id */
                out->sub_stream_id = buf[ep + 1];
            }
        }
    }

    out->payload = buf + 9 + hlen;
    out->payload_len = len - (9 + hlen);
    return out->payload_len > 0;
}

/* Strip Blu-ray MVC sub-AU delimiter (NAL 24) while copying MVC Annex-B payload */
static size_t copy_mvc_nals_clean(uint8_t *dst, const uint8_t *src, size_t len) {
    size_t out_n = 0;
    size_t pos = 0;
    while (pos + 4 <= len) {
        /* Find start code */
        size_t sc = pos;
        while (sc + 3 <= len) {
            if (src[sc] == 0 && src[sc + 1] == 0 &&
                (src[sc + 2] == 1 || (sc + 3 < len && src[sc + 2] == 0 && src[sc + 3] == 1)))
                break;
            sc++;
        }
        if (sc + 3 > len) break;
        size_t sc_len = (src[sc + 2] == 1) ? 3 : 4;
        size_t nal_start = sc + sc_len;
        if (nal_start >= len) break;

        size_t next = nal_start;
        while (next + 3 <= len) {
            if (src[next] == 0 && src[next + 1] == 0 &&
                (src[next + 2] == 1 || (next + 3 < len && src[next + 2] == 0 && src[next + 3] == 1)))
                break;
            next++;
        }
        if (next + 3 > len) next = len;

        uint8_t ntype = src[nal_start] & 0x1F;
        if (ntype != 24 && ntype != 9) { /* Skip Sub-AUD (24) & duplicate AUD (9) */
            size_t chunk = next - sc;
            memcpy(dst + out_n, src + sc, chunk);
            out_n += chunk;
        }
        pos = next;
    }
    return out_n;
}

/* ── Demux Instance State ──────────────────────────────────────────────── */
struct demux_sys_t {
    iso_io_t      io;
    udf_fs_t      udf;
    bd_playlist_t pl;

    es_out_id_t  *es_video;
    es_out_id_t  *es_audio[MAX_AUDIO_TRACKS];
    es_out_id_t  *es_pg[MAX_PG_TRACKS];

    pes_acc_t     pes_avc;
    pes_acc_t     pes_mvc;
    pes_acc_t     pes_audio[MAX_AUDIO_TRACKS];
    pes_acc_t     pes_pg[MAX_PG_TRACKS];

    video_queue_t q_avc;
    video_queue_t q_mvc;

    /* Current playback position across PlayItems */
    int           cur_clip;
    uint64_t      clip_pos;         /* logical byte offset inside current clip's SSIF */
    uint8_t      *read_buf;
    size_t        read_buf_len;
    size_t        read_buf_pos;

    int64_t       cur_time_us;
    int64_t       last_pcr_us;
    bool          wait_idr_after_seek;
    int           cur_chapter;
};

static int64_t clip_90k_to_timeline_us(const bd_clip_t *c, int64_t pts_90k) {
    int64_t in_90k = (int64_t)c->in_45k * 2LL;
    int64_t rel_90k = pts_90k - in_90k;
    return c->start_us + (rel_90k * 1000000LL) / 90000LL;
}

static bool has_idr_nal(const uint8_t *buf, size_t len) {
    for (size_t i = 0; i + 4 < len; i++) {
        if (buf[i] == 0 && buf[i + 1] == 0) {
            if (buf[i + 2] == 1 && (buf[i + 3] & 0x1F) == 5) return true;
            if (buf[i + 2] == 0 && buf[i + 3] == 1 && (buf[i + 4] & 0x1F) == 5) return true;
        }
    }
    return false;
}

static void flush_matched_video(demux_t *p_demux, bool force_drain) {
    demux_sys_t *s = p_demux->p_sys;
    if (s->cur_clip >= s->pl.n_clips) return;
    const bd_clip_t *c = &s->pl.clips[s->cur_clip];
    int64_t in_90k  = (int64_t)c->in_45k * 2LL;
    int64_t out_90k = (int64_t)c->out_45k * 2LL;

    while (s->q_avc.count > 0) {
        video_au_t *avc = &s->q_avc.items[s->q_avc.head];

        /* After seeking, wait for a clean IDR keyframe on AVC */
        if (s->wait_idr_after_seek) {
            if (!has_idr_nal(avc->data, avc->len)) {
                int mi = vq_find_pts(&s->q_mvc, avc->pts_90k);
                if (mi >= 0) vq_remove_at(&s->q_mvc, mi, NULL);
                vq_remove_at(&s->q_avc, 0, NULL);
                continue;
            }
            s->wait_idr_after_seek = false;
        }

        /* Skip frames outside PlayItem [IN_time, OUT_time] window */
        if (avc->pts_90k < in_90k - 18000 || avc->pts_90k > out_90k + 3750) {
            int mi = vq_find_pts(&s->q_mvc, avc->pts_90k);
            if (mi >= 0) vq_remove_at(&s->q_mvc, mi, NULL);
            vq_remove_at(&s->q_avc, 0, NULL);
            continue;
        }

        int mvc_rel = vq_find_pts(&s->q_mvc, avc->pts_90k);
        if (mvc_rel < 0) {
            /* Wait for matching MVC extent unless forcing drain or queue very full */
            if (!force_drain && c->has_ssif && s->q_avc.count < 160)
                break;
        }

        video_au_t avc_au, mvc_au;
        memset(&mvc_au, 0, sizeof(mvc_au));
        vq_remove_at(&s->q_avc, 0, &avc_au);
        bool have_mvc = false;
        if (mvc_rel >= 0) {
            vq_remove_at(&s->q_mvc, mvc_rel, &mvc_au);
            have_mvc = true;
        }

        size_t total_cap = avc_au.len + (have_mvc ? mvc_au.len : 0);
        block_t *blk = block_Alloc(total_cap);
        if (blk) {
            memcpy(blk->p_buffer, avc_au.data, avc_au.len);
            size_t out_len = avc_au.len;
            if (have_mvc) {
                out_len += copy_mvc_nals_clean(blk->p_buffer + out_len, mvc_au.data, mvc_au.len);
            }
            blk->i_buffer = out_len;

            int64_t pts_us = clip_90k_to_timeline_us(c, avc_au.pts_90k);
            int64_t dts_us = (avc_au.dts_90k > 0) ? clip_90k_to_timeline_us(c, avc_au.dts_90k) : pts_us;
            if (pts_us < 0) pts_us = 0;
            if (dts_us < 0) dts_us = 0;
            blk->i_pts = VLC_TS_0 + pts_us;
            blk->i_dts = VLC_TS_0 + dts_us;

            if (dts_us > s->last_pcr_us || s->last_pcr_us < 0) {
                s->last_pcr_us = dts_us;
                es_out_SetPCR(p_demux->out, VLC_TS_0 + dts_us);
            }
            if (pts_us > s->cur_time_us)
                s->cur_time_us = pts_us;

            es_out_Send(p_demux->out, s->es_video, blk);
        }

        free(avc_au.data);
        free(mvc_au.data);
    }
}

static void emit_pes_avc(demux_t *p_demux) {
    demux_sys_t *s = p_demux->p_sys;
    if (!s->pes_avc.active || s->pes_avc.len < 14) {
        pes_reset(&s->pes_avc);
        return;
    }
    pes_parsed_t pp;
    if (parse_pes_header(s->pes_avc.buf, s->pes_avc.len, &pp) && pp.has_pts) {
        int64_t dts = pp.has_dts ? pp.dts_90k : pp.pts_90k;
        vq_push(&s->q_avc, pp.pts_90k, dts, pp.payload, pp.payload_len);
    }
    pes_reset(&s->pes_avc);
}

static void emit_pes_mvc(demux_t *p_demux) {
    demux_sys_t *s = p_demux->p_sys;
    if (!s->pes_mvc.active || s->pes_mvc.len < 14) {
        pes_reset(&s->pes_mvc);
        return;
    }
    pes_parsed_t pp;
    if (parse_pes_header(s->pes_mvc.buf, s->pes_mvc.len, &pp) && pp.has_pts) {
        vq_push(&s->q_mvc, pp.pts_90k, pp.has_dts ? pp.dts_90k : pp.pts_90k, pp.payload, pp.payload_len);
    }
    pes_reset(&s->pes_mvc);
}

static void emit_pes_audio(demux_t *p_demux, int idx) {
    demux_sys_t *s = p_demux->p_sys;
    pes_acc_t *acc = &s->pes_audio[idx];
    if (!acc->active || acc->len < 14 || !s->es_audio[idx] || s->wait_idr_after_seek) {
        pes_reset(acc);
        return;
    }
    pes_parsed_t pp;
    if (parse_pes_header(acc->buf, acc->len, &pp) && pp.has_pts) {
        /* For Blu-ray TrueHD (0x83), skip embedded AC-3 core (sub_stream_id 0x76) */
        if (s->pl.audio[idx].coding == 0x83 && pp.sub_stream_id == 0x76) {
            pes_reset(acc);
            return;
        }
        const bd_clip_t *c = &s->pl.clips[s->cur_clip];
        int64_t in_90k  = (int64_t)c->in_45k * 2LL;
        int64_t out_90k = (int64_t)c->out_45k * 2LL;
        if (pp.pts_90k >= in_90k - 18000 && pp.pts_90k <= out_90k + 9000) {
            int64_t pts_us = clip_90k_to_timeline_us(c, pp.pts_90k);
            if (pts_us < 0) pts_us = 0;
            block_t *blk = block_Alloc(pp.payload_len);
            if (blk) {
                memcpy(blk->p_buffer, pp.payload, pp.payload_len);
                blk->i_pts = VLC_TS_0 + pts_us;
                blk->i_dts = VLC_TS_0 + pts_us;
                es_out_Send(p_demux->out, s->es_audio[idx], blk);
            }
        }
    }
    pes_reset(acc);
}

static void emit_pes_pg(demux_t *p_demux, int idx) {
    demux_sys_t *s = p_demux->p_sys;
    pes_acc_t *acc = &s->pes_pg[idx];
    if (!acc->active || acc->len < 14 || !s->es_pg[idx] || s->wait_idr_after_seek) {
        pes_reset(acc);
        return;
    }
    pes_parsed_t pp;
    if (parse_pes_header(acc->buf, acc->len, &pp) && pp.has_pts) {
        const bd_clip_t *c = &s->pl.clips[s->cur_clip];
        int64_t pts_us = clip_90k_to_timeline_us(c, pp.pts_90k);
        if (pts_us >= 0) {
            block_t *blk = block_Alloc(pp.payload_len);
            if (blk) {
                memcpy(blk->p_buffer, pp.payload, pp.payload_len);
                blk->i_pts = VLC_TS_0 + pts_us;
                blk->i_dts = VLC_TS_0 + pts_us;
                es_out_Send(p_demux->out, s->es_pg[idx], blk);
            }
        }
    }
    pes_reset(acc);
}

static void reset_clip_pes_and_queues(demux_sys_t *s) {
    pes_reset(&s->pes_avc);
    pes_reset(&s->pes_mvc);
    for (int i = 0; i < s->pl.n_audio; i++) pes_reset(&s->pes_audio[i]);
    for (int i = 0; i < s->pl.n_pg; i++) pes_reset(&s->pes_pg[i]);
    vq_clear(&s->q_avc);
    vq_clear(&s->q_mvc);
}

static ssize_t read_clip_bytes(demux_sys_t *s, const bd_clip_t *c, uint64_t clip_off, uint8_t *dst, size_t want) {
    if (clip_off >= c->ssif_size || want == 0) return 0;
    if (clip_off + want > c->ssif_size)
        want = (size_t)(c->ssif_size - clip_off);
    size_t got = 0;
    uint64_t pos = clip_off;
    for (int i = 0; i < c->n_ssif_exts && got < want; i++) {
        uint64_t f0 = c->ssif_exts[i].file_off;
        uint64_t fl = c->ssif_exts[i].len;
        if (pos >= f0 + fl) continue;
        if (pos + (want - got) <= f0) break;
        uint64_t start_in = (pos > f0) ? (pos - f0) : 0;
        size_t take = (size_t)((fl - start_in < want - got) ? (fl - start_in) : (want - got));
        ssize_t r = io_read_at(&s->io, c->ssif_exts[i].disk_off + start_in, dst + got, take);
        if (r <= 0) break;
        got += (size_t)r;
        pos += (uint64_t)r;
    }
    return (ssize_t)got;
}

static void process_bdav_packet(demux_t *p_demux, const uint8_t *pkt) {
    demux_sys_t *s = p_demux->p_sys;
    if (pkt[4] != 0x47) return;
    uint8_t b1 = pkt[5], b2 = pkt[6], b3 = pkt[7];
    if (b1 & 0x80) return; /* transport error */
    int pusi = (b1 >> 6) & 1;
    uint16_t pid = ((uint16_t)(b1 & 0x1F) << 8) | b2;
    int afc = (b3 >> 4) & 3;
    if (afc == 0 || afc == 2) return;

    size_t pay = 8;
    if (afc == 3) {
        uint8_t afl = pkt[8];
        pay = 9 + afl;
    }
    if (pay >= BDAV_PKT_SIZE) return;
    const uint8_t *p = pkt + pay;
    size_t plen = BDAV_PKT_SIZE - pay;

    if (pid == 0x1011) {
        if (pusi) {
            emit_pes_avc(p_demux);
            s->pes_avc.active = true;
        }
        if (s->pes_avc.active) pes_append(&s->pes_avc, p, plen);
        return;
    }
    if (pid == 0x1012) {
        if (pusi) {
            emit_pes_mvc(p_demux);
            s->pes_mvc.active = true;
        }
        if (s->pes_mvc.active) pes_append(&s->pes_mvc, p, plen);
        return;
    }
    for (int i = 0; i < s->pl.n_audio; i++) {
        if (s->pl.audio[i].pid == pid) {
            if (pusi) {
                emit_pes_audio(p_demux, i);
                s->pes_audio[i].active = true;
            }
            if (s->pes_audio[i].active) pes_append(&s->pes_audio[i], p, plen);
            return;
        }
    }
    for (int i = 0; i < s->pl.n_pg; i++) {
        if (s->pl.pg[i].pid == pid) {
            if (pusi) {
                emit_pes_pg(p_demux, i);
                s->pes_pg[i].active = true;
            }
            if (s->pes_pg[i].active) pes_append(&s->pes_pg[i], p, plen);
            return;
        }
    }
}

/* ── Demux Loop & Control ──────────────────────────────────────────────── */
static int Demux(demux_t *p_demux) {
    demux_sys_t *s = p_demux->p_sys;

    if (s->cur_clip >= s->pl.n_clips)
        return VLC_DEMUXER_EOF;

    int pkts_processed = 0;
    const int MAX_PKTS_PER_CALL = s->wait_idr_after_seek ? 65536 : 2048;

    while (pkts_processed < MAX_PKTS_PER_CALL) {
        if (s->read_buf_pos + BDAV_PKT_SIZE > s->read_buf_len) {
            /* Refill sequential buffer from current clip */
            size_t rem = s->read_buf_len - s->read_buf_pos;
            if (rem > 0) memmove(s->read_buf, s->read_buf + s->read_buf_pos, rem);
            s->read_buf_len = rem;
            s->read_buf_pos = 0;

            const bd_clip_t *c = &s->pl.clips[s->cur_clip];
            ssize_t r = read_clip_bytes(s, c, s->clip_pos, s->read_buf + rem, READ_BUF_SIZE - rem);
            if (r <= 0) {
                /* End of current PlayItem -> flush remaining PES/video & advance seamlessly */
                emit_pes_avc(p_demux);
                emit_pes_mvc(p_demux);
                for (int i = 0; i < s->pl.n_audio; i++) emit_pes_audio(p_demux, i);
                for (int i = 0; i < s->pl.n_pg; i++) emit_pes_pg(p_demux, i);
                flush_matched_video(p_demux, true);
                reset_clip_pes_and_queues(s);

                s->cur_clip++;
                s->clip_pos = 0;
                s->read_buf_len = s->read_buf_pos = 0;
                if (s->cur_clip >= s->pl.n_clips)
                    return VLC_DEMUXER_EOF;
                continue;
            }
            s->clip_pos += (uint64_t)r;
            s->read_buf_len += (size_t)r;
        }

        /* Ensure sync byte at offset +4 */
        if (s->read_buf[s->read_buf_pos + 4] != 0x47) {
            s->read_buf_pos++;
            continue;
        }

        process_bdav_packet(p_demux, s->read_buf + s->read_buf_pos);
        s->read_buf_pos += BDAV_PKT_SIZE;
        pkts_processed++;

        if (s->wait_idr_after_seek && (pkts_processed & 511) == 0) {
            flush_matched_video(p_demux, false);
            if (!s->wait_idr_after_seek)
                break;
        }
    }

    flush_matched_video(p_demux, false);

    /* Keep active chapter index updated */
    for (int i = s->pl.n_chapters - 1; i >= 0; i--) {
        if (s->cur_time_us >= s->pl.chapters[i].time_us) {
            if (s->cur_chapter != i) {
                s->cur_chapter = i;
                p_demux->info.i_seekpoint = i;
                p_demux->info.i_update |= INPUT_UPDATE_SEEKPOINT;
            }
            break;
        }
    }

    return VLC_DEMUXER_SUCCESS;
}

static int SeekToTimeUs(demux_t *p_demux, int64_t target_us) {
    demux_sys_t *s = p_demux->p_sys;
    if (target_us < 0) target_us = 0;
    if (target_us > s->pl.total_dur_us) target_us = s->pl.total_dur_us;

    int clip_idx = 0;
    for (int i = 0; i < s->pl.n_clips; i++) {
        if (target_us < s->pl.clips[i].start_us + s->pl.clips[i].dur_us || i + 1 == s->pl.n_clips) {
            clip_idx = i;
            break;
        }
    }

    const bd_clip_t *c = &s->pl.clips[clip_idx];
    double frac = 0.0;
    if (c->dur_us > 0) {
        frac = (double)(target_us - c->start_us) / (double)c->dur_us;
        if (frac < 0.0) frac = 0.0;
        if (frac > 0.995) frac = 0.995;
    }

    uint64_t byte_off = (uint64_t)(frac * (double)c->ssif_size);
    byte_off = (byte_off / BDAV_PKT_SIZE) * BDAV_PKT_SIZE;

    reset_clip_pes_and_queues(s);
    s->cur_clip = clip_idx;
    s->clip_pos = byte_off;
    s->read_buf_len = s->read_buf_pos = 0;
    s->cur_time_us = target_us;
    s->last_pcr_us = -1;
    s->wait_idr_after_seek = (byte_off > 0);
    es_out_Control(p_demux->out, ES_OUT_RESET_PCR);
    return VLC_SUCCESS;
}

static int Control(demux_t *p_demux, int i_query, va_list args) {
    demux_sys_t *s = p_demux->p_sys;

    switch (i_query) {
        case DEMUX_CAN_SEEK:
        case DEMUX_CAN_PAUSE:
        case DEMUX_CAN_CONTROL_PACE:
            *va_arg(args, bool *) = true;
            return VLC_SUCCESS;

        case DEMUX_SET_PAUSE_STATE:
            return VLC_SUCCESS;

        case DEMUX_GET_PTS_DELAY:
            *va_arg(args, int64_t *) = INT64_C(300000);
            return VLC_SUCCESS;

        case DEMUX_GET_LENGTH:
            *va_arg(args, int64_t *) = s->pl.total_dur_us;
            return VLC_SUCCESS;

        case DEMUX_GET_TIME:
            *va_arg(args, int64_t *) = s->cur_time_us;
            return VLC_SUCCESS;

        case DEMUX_SET_TIME: {
            int64_t t = va_arg(args, int64_t);
            return SeekToTimeUs(p_demux, t);
        }

        case DEMUX_GET_POSITION: {
            double *p_pos = va_arg(args, double *);
            *p_pos = (s->pl.total_dur_us > 0)
                ? ((double)s->cur_time_us / (double)s->pl.total_dur_us) : 0.0;
            return VLC_SUCCESS;
        }

        case DEMUX_SET_POSITION: {
            double pos = va_arg(args, double);
            if (pos < 0.0) pos = 0.0;
            if (pos > 1.0) pos = 1.0;
            return SeekToTimeUs(p_demux, (int64_t)(pos * (double)s->pl.total_dur_us));
        }

        case DEMUX_GET_TITLE_INFO: {
            input_title_t ***ppp_title = va_arg(args, input_title_t ***);
            int *pi_int = va_arg(args, int *);
            int *pi_title_offset = va_arg(args, int *);
            int *pi_seekpoint_offset = va_arg(args, int *);

            input_title_t *t = vlc_input_title_New();
            if (!t) return VLC_ENOMEM;
            t->psz_name = strdup("3D Blu-ray Main Feature");
            t->i_length = s->pl.total_dur_us;
            t->i_seekpoint = s->pl.n_chapters;
            if (s->pl.n_chapters > 0) {
                t->seekpoint = (seekpoint_t **)malloc((size_t)s->pl.n_chapters * sizeof(seekpoint_t *));
                for (int i = 0; i < s->pl.n_chapters; i++) {
                    seekpoint_t *sp = vlc_seekpoint_New();
                    sp->psz_name = strdup(s->pl.chapters[i].name);
                    sp->i_time_offset = s->pl.chapters[i].time_us;
                    t->seekpoint[i] = sp;
                }
            }
            *ppp_title = (input_title_t **)malloc(sizeof(input_title_t *));
            (*ppp_title)[0] = t;
            *pi_int = 1;
            *pi_title_offset = 0;
            *pi_seekpoint_offset = 0;
            return VLC_SUCCESS;
        }

        case DEMUX_SET_TITLE:
            return VLC_SUCCESS;

        case DEMUX_SET_SEEKPOINT: {
            int idx = va_arg(args, int);
            if (idx < 0 || idx >= s->pl.n_chapters)
                return VLC_EGENERIC;
            s->cur_chapter = idx;
            p_demux->info.i_seekpoint = idx;
            p_demux->info.i_update |= INPUT_UPDATE_SEEKPOINT;
            return SeekToTimeUs(p_demux, s->pl.chapters[idx].time_us);
        }

        default:
            return VLC_EGENERIC;
    }
}

/* ── Map Blu-ray STN Coding Byte -> VLC Codec FourCC & Label ───────────── */
static vlc_fourcc_t bd_audio_fourcc(uint8_t coding, const char **p_desc) {
    switch (coding) {
        case 0x80: *p_desc = "LPCM";        return VLC_CODEC_BD_LPCM;
        case 0x81: *p_desc = "Dolby AC-3";  return VLC_CODEC_A52;
        case 0x82: *p_desc = "DTS";         return VLC_CODEC_DTS;
        case 0x83: *p_desc = "Dolby TrueHD";return VLC_CODEC_TRUEHD;
        case 0x84: *p_desc = "Dolby E-AC3"; return VLC_CODEC_EAC3;
        case 0x85: *p_desc = "DTS-HD HR";   return VLC_CODEC_DTS;
        case 0x86: *p_desc = "DTS-HD MA";   return VLC_CODEC_DTS;
        default:   *p_desc = "Audio";       return VLC_CODEC_A52;
    }
}

static void CleanupSys(demux_sys_t *s) {
    if (!s) return;
    for (int i = 0; i < s->pl.n_clips; i++) {
        free(s->pl.clips[i].ssif_exts);
        s->pl.clips[i].ssif_exts = NULL;
    }
    pes_free(&s->pes_avc);
    pes_free(&s->pes_mvc);
    for (int i = 0; i < MAX_AUDIO_TRACKS; i++) pes_free(&s->pes_audio[i]);
    for (int i = 0; i < MAX_PG_TRACKS; i++) pes_free(&s->pes_pg[i]);
    vq_clear(&s->q_avc);
    vq_clear(&s->q_mvc);
    free(s->read_buf);
    udf_free(&s->udf);
    io_close(&s->io);
    free(s);
}

/* ── Open / Close Entry Points ─────────────────────────────────────────── */
static int OpenCommon(demux_t *p_demux, bool is_access_demux) {
    if (!var_InheritBool(p_demux, "vlc4mvc-bd3d-auto"))
        return VLC_EGENERIC;

    demux_sys_t *s = (demux_sys_t *)calloc(1, sizeof(demux_sys_t));
    if (!s) return VLC_ENOMEM;
    s->last_pcr_us = -1;

    if (is_access_demux) {
        const char *path = (p_demux->psz_file && p_demux->psz_file[0])
            ? p_demux->psz_file : p_demux->psz_location;
        if (!path || !str_iendswith(path, ".iso")) {
            free(s);
            return VLC_EGENERIC;
        }
        bool ok = io_open_local(&s->io, path);
        if (!ok) {
            free(s);
            return VLC_EGENERIC;
        }
    } else {
        if (!p_demux->s || !io_open_stream(&s->io, p_demux->s)) {
            free(s);
            return VLC_EGENERIC;
        }
    }

    if (!udf_mount(&s->udf, &s->io)) {
        CleanupSys(s);
        return VLC_EGENERIC;
    }

    /* Require BDMV/PLAYLIST and BDMV/STREAM/SSIF (3D Blu-ray marker!) */
    udf_icb_t pl_dir, ssif_dir;
    if (!udf_find_path(&s->udf, "BDMV/PLAYLIST", &pl_dir) ||
        !udf_find_path(&s->udf, "BDMV/STREAM/SSIF", &ssif_dir)) {
        CleanupSys(s);
        return VLC_EGENERIC;
    }

    /* Scan playlists and select main 3D MVC feature */
    udf_dirent_t *pl_ents = NULL;
    int n_pl = udf_list_dir(&s->udf, pl_dir, &pl_ents);
    if (n_pl <= 0) {
        free(pl_ents);
        CleanupSys(s);
        return VLC_EGENERIC;
    }

    int forced_pl = (int)var_InheritInteger(p_demux, "vlc4mvc-bd-playlist");
    bool have_best = false;
    bd_playlist_t best;
    memset(&best, 0, sizeof(best));

    for (int i = 0; i < n_pl; i++) {
        if (pl_ents[i].is_dir || !str_iendswith(pl_ents[i].name, ".mpls"))
            continue;
        size_t rsz = 0;
        uint8_t *raw = udf_read_file_all(&s->udf, pl_ents[i].icb, &rsz, 2 * 1024 * 1024);
        if (!raw) continue;
        bd_playlist_t cand;
        if (parse_mpls(pl_ents[i].name, raw, rsz, &cand)) {
            if (forced_pl >= 0) {
                if (cand.mpls_num == forced_pl) {
                    best = cand;
                    have_best = true;
                    free(raw);
                    break;
                }
            } else if (cand.has_mvc && cand.max_clip_repeat <= 8 && cand.total_dur_us > 60000000LL) {
                bool better = false;
                if (!have_best) {
                    better = true;
                } else if (cand.total_dur_us > best.total_dur_us + 2000000LL) {
                    better = true;
                } else if (llabs(cand.total_dur_us - best.total_dur_us) <= 2000000LL) {
                    /* Tie-break: strongly prefer 00800.mpls (standard English 3D feature), else lower num */
                    if (cand.mpls_num == 800) better = true;
                    else if (best.mpls_num != 800 && cand.mpls_num < best.mpls_num) better = true;
                }
                if (better) {
                    best = cand;
                    have_best = true;
                }
            }
        }
        free(raw);
    }
    free(pl_ents);

    if (!have_best) {
        CleanupSys(s);
        return VLC_EGENERIC;
    }
    s->pl = best;

    /* Resolve disk extents for every PlayItem's .SSIF (fallback to .M2TS if 2D transition clip) */
    for (int i = 0; i < s->pl.n_clips; i++) {
        char path_buf[64];
        udf_icb_t icb;
        snprintf(path_buf, sizeof(path_buf), "BDMV/STREAM/SSIF/%s.SSIF", s->pl.clips[i].clip_name);
        if (udf_find_path(&s->udf, path_buf, &icb) &&
            udf_get_disk_extents(&s->udf, icb, &s->pl.clips[i].ssif_size,
                                 &s->pl.clips[i].ssif_exts, &s->pl.clips[i].n_ssif_exts)) {
            s->pl.clips[i].has_ssif = true;
        } else {
            snprintf(path_buf, sizeof(path_buf), "BDMV/STREAM/%s.M2TS", s->pl.clips[i].clip_name);
            if (udf_find_path(&s->udf, path_buf, &icb)) {
                udf_get_disk_extents(&s->udf, icb, &s->pl.clips[i].ssif_size,
                                     &s->pl.clips[i].ssif_exts, &s->pl.clips[i].n_ssif_exts);
            }
            s->pl.clips[i].has_ssif = false;
        }
    }

    s->read_buf = (uint8_t *)malloc(READ_BUF_SIZE);
    if (!s->read_buf) {
        CleanupSys(s);
        return VLC_ENOMEM;
    }

    /* Register Video ES (packetized Annex-B AVC+MVC -> bypasses h264 packetizer straight into vlc4mvc!) */
    es_format_t vfmt;
    es_format_Init(&vfmt, VIDEO_ES, VLC_CODEC_H264);
    vfmt.i_id = 0x1011;
    vfmt.i_profile = 128; /* Stereo High MVC */
    vfmt.b_packetized = true;
    vfmt.video.i_width = 1920;
    vfmt.video.i_height = 1080;
    vfmt.video.i_visible_width = 1920;
    vfmt.video.i_visible_height = 1080;
    vfmt.video.i_frame_rate = 24000;
    vfmt.video.i_frame_rate_base = 1001;
    s->es_video = es_out_Add(p_demux->out, &vfmt);
    es_format_Clean(&vfmt);

    /* Register Audio ESs */
    for (int i = 0; i < s->pl.n_audio; i++) {
        const char *desc = NULL;
        vlc_fourcc_t fcc = bd_audio_fourcc(s->pl.audio[i].coding, &desc);
        es_format_t afmt;
        es_format_Init(&afmt, AUDIO_ES, fcc);
        afmt.i_id = s->pl.audio[i].pid;
        afmt.b_packetized = false;
        afmt.audio.i_rate = 48000;
        afmt.psz_language = strdup(s->pl.audio[i].lang);
        char label[64];
        snprintf(label, sizeof(label), "%s (%s)", desc, s->pl.audio[i].lang);
        afmt.psz_description = strdup(label);
        if (i == 0) afmt.i_priority = ES_PRIORITY_SELECTABLE_MIN + 10;
        s->es_audio[i] = es_out_Add(p_demux->out, &afmt);
        es_format_Clean(&afmt);
    }

    /* Register PGS Subtitle ESs */
    for (int i = 0; i < s->pl.n_pg; i++) {
        es_format_t sfmt;
        es_format_Init(&sfmt, SPU_ES, VLC_CODEC_BD_PG);
        sfmt.i_id = s->pl.pg[i].pid;
        sfmt.psz_language = strdup(s->pl.pg[i].lang);
        char label[64];
        snprintf(label, sizeof(label), "PGS (%s)", s->pl.pg[i].lang);
        sfmt.psz_description = strdup(label);
        s->es_pg[i] = es_out_Add(p_demux->out, &sfmt);
        es_format_Clean(&sfmt);
    }

    p_demux->pf_demux = Demux;
    p_demux->pf_control = Control;
    p_demux->p_sys = s;

    msg_Info(p_demux, "VLC4MVC BD3D ISO opened: %s (%.1f min, %d clips, %d chapters, %d audio, %d PGS)",
             s->pl.mpls_name, (double)s->pl.total_dur_us / 60000000.0,
             s->pl.n_clips, s->pl.n_chapters, s->pl.n_audio, s->pl.n_pg);
    return VLC_SUCCESS;
}

static int OpenAccessDemux(vlc_object_t *p_this) {
    return OpenCommon((demux_t *)p_this, true);
}

static int OpenDemux(vlc_object_t *p_this) {
    return OpenCommon((demux_t *)p_this, false);
}

static void Close(vlc_object_t *p_this) {
    demux_t *p_demux = (demux_t *)p_this;
    CleanupSys(p_demux->p_sys);
    p_demux->p_sys = NULL;
}

vlc_module_begin()
    set_shortname(N_("VLC4MVC BD3D ISO"))
    set_description(N_("VLC4MVC 3D Blu-ray ISO (UDF 2.50 + MPLS + SSIF MVC) Demuxer"))
    set_category(CAT_INPUT)
    set_subcategory(SUBCAT_INPUT_ACCESS)
    set_capability("access_demux", 300)
    add_shortcut("bd3d", "bluray", "file")
    add_bool("vlc4mvc-bd3d-auto", true, N_("Auto-Play 3D Blu-ray Main Feature"),
             N_("Skip disc menus and jump straight into the main 3D MVC feature playlist"), false)
    add_integer("vlc4mvc-bd-playlist", -1, N_("3D Blu-ray Playlist Number"),
                N_("Force a specific MPLS playlist number (-1 = auto main 3D feature)"), false)
    set_callbacks(OpenAccessDemux, Close)

    add_submodule()
        set_description(N_("VLC4MVC 3D Blu-ray ISO Stream Demuxer"))
        set_category(CAT_INPUT)
        set_subcategory(SUBCAT_INPUT_DEMUX)
        set_capability("demux", 300)
        set_callbacks(OpenDemux, Close)
vlc_module_end()
