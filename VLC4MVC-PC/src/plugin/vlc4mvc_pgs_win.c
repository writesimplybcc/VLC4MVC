/*****************************************************************************
 * vlc4mvc_pgs_win.c : Native Windows 3D Stereoscopic Blu-ray PGS/SUP Decoder
 *****************************************************************************
 * Decodes HDMV PGS (VLC_CODEC_BD_PG) bitmap subtitles for VLC4MVC-PC and
 * renders them cleanly into BOTH eyes across all 3D output modes:
 *   - Full-SBS / Half-SBS (4K & 1080p)
 *   - Full-TAB / Half-TAB (4K & 1080p)
 *   - HDMI 1.4a Frame Packing (1920x2205 with 45-line black blanking gap)
 *   - 2D / Anaglyph (single eye)
 *
 * Uses a subpicture_updater_t that checks VLC4MVC_SUB_SCALE, VLC4MVC_ACTIVE,
 * VLC4MVC_ACTIVE_MODE, and VLC4MVC_SWAP_EYES live on every frame so resizing
 * subtitles in the Quick Settings bar takes effect immediately without reload.
 *****************************************************************************/

#ifdef HAVE_CONFIG_H
# include "config.h"
# undef MODULE_STRING
# define MODULE_STRING "vlc4mvc_pgs"
#endif

#ifdef _WIN32
# include <windows.h>
#endif

#include <stdint.h>
#include <stdbool.h>
#include <stdlib.h>
#include <string.h>

#include <vlc_common.h>
#include <vlc_plugin.h>
#include <vlc_codec.h>
#include <vlc_subpicture.h>
#include <vlc_picture.h>
#include <vlc_atomic.h>

#define PGS_MAX_PALETTES   8
#define PGS_MAX_OBJECTS    64
#define PGS_MAX_COMP_OBJS  16
#define PGS_DEFAULT_PARALLAX 8

/* ── Live Environment Readers (Windows process env) ─────────────────────── */

static int read_env_int(const char *name, int fallback)
{
#ifdef _WIN32
    char buf[64];
    DWORD n = GetEnvironmentVariableA(name, buf, (DWORD)sizeof(buf));
    if (n > 0 && n < sizeof(buf))
        return atoi(buf);
#endif
    const char *v = getenv(name);
    if (v && v[0] != '\0')
        return atoi(v);
    return fallback;
}

static int get_active_stereo_mode(void)
{
    if (read_env_int("VLC4MVC_ACTIVE", 0) == 1)
        return read_env_int("VLC4MVC_ACTIVE_MODE", -1);
    return -1;
}

static int get_live_sub_scale(void)
{
    int s = read_env_int("VLC4MVC_SUB_SCALE", 100);
    if (s < 20 || s > 300)
        return 100;
    return s;
}

static bool get_live_swap_eyes(void)
{
    return read_env_int("VLC4MVC_SWAP_EYES", 0) != 0;
}

/* ── PGS Decoder State Structures ───────────────────────────────────────── */

typedef struct {
    uint8_t r, g, b, a;
} pgs_rgba_t;

typedef struct {
    bool      valid;
    uint16_t  id;
    uint16_t  width;
    uint16_t  height;
    uint8_t  *rle_buf;
    size_t    rle_expected;
    size_t    rle_len;
    uint8_t  *indices; /* width * height palette indices */
} pgs_object_t;

typedef struct {
    uint16_t obj_id;
    uint16_t x;
    uint16_t y;
    bool     cropped;
    uint16_t crop_x, crop_y, crop_w, crop_h;
} pgs_comp_obj_t;

typedef struct {
    uint16_t      video_w;
    uint16_t      video_h;
    uint8_t       palette_id;
    int           num_objs;
    pgs_comp_obj_t objs[PGS_MAX_COMP_OBJS];
    vlc_tick_t    pts;
    bool          valid;
} pgs_pcs_t;

struct decoder_sys_t {
    pgs_rgba_t   palettes[PGS_MAX_PALETTES][256];
    bool         palette_valid[PGS_MAX_PALETTES];
    pgs_object_t objects[PGS_MAX_OBJECTS];
    pgs_pcs_t    pcs;
};

/* ── Immutable Snapshot for Subpicture Updater ──────────────────────────── */

typedef struct {
    int       x, y;
    int       w, h;
    uint8_t  *rgba; /* w * h * 4 bytes (R, G, B, A) */
} snap_item_t;

struct subpicture_updater_sys_t {
    int          video_w;
    int          video_h;
    int          count;
    snap_item_t *items;

    bool         rendered;
    int          last_mode;
    int          last_scale;
    bool         last_swap;
};

/* ── Helpers ────────────────────────────────────────────────────────────── */

static inline uint16_t rd16(const uint8_t *p)
{
    return (uint16_t)(((uint16_t)p[0] << 8) | p[1]);
}

static inline uint32_t rd24(const uint8_t *p)
{
    return ((uint32_t)p[0] << 16) | ((uint32_t)p[1] << 8) | p[2];
}

static inline uint8_t clamp_u8(int v)
{
    return (uint8_t)(v < 0 ? 0 : (v > 255 ? 255 : v));
}

static void pgs_reset_epoch(decoder_sys_t *sys)
{
    for (int i = 0; i < PGS_MAX_OBJECTS; i++) {
        free(sys->objects[i].rle_buf);
        free(sys->objects[i].indices);
        memset(&sys->objects[i], 0, sizeof(sys->objects[i]));
    }
    memset(sys->palettes, 0, sizeof(sys->palettes));
    memset(sys->palette_valid, 0, sizeof(sys->palette_valid));
}

static pgs_object_t *pgs_find_or_alloc_obj(decoder_sys_t *sys, uint16_t id, bool create)
{
    for (int i = 0; i < PGS_MAX_OBJECTS; i++) {
        if (sys->objects[i].valid && sys->objects[i].id == id)
            return &sys->objects[i];
    }
    if (!create)
        return NULL;
    for (int i = 0; i < PGS_MAX_OBJECTS; i++) {
        if (!sys->objects[i].valid) {
            sys->objects[i].valid = true;
            sys->objects[i].id = id;
            return &sys->objects[i];
        }
    }
    /* Evict slot 0 if table is completely full */
    free(sys->objects[0].rle_buf);
    free(sys->objects[0].indices);
    memset(&sys->objects[0], 0, sizeof(sys->objects[0]));
    sys->objects[0].valid = true;
    sys->objects[0].id = id;
    return &sys->objects[0];
}

static void pgs_decode_rle(pgs_object_t *obj)
{
    if (!obj->rle_buf || obj->width == 0 || obj->height == 0)
        return;

    size_t total_px = (size_t)obj->width * (size_t)obj->height;
    if (total_px > 4096u * 2160u)
        return;

    free(obj->indices);
    obj->indices = (uint8_t *)calloc(total_px, 1);
    if (!obj->indices)
        return;

    const uint8_t *p = obj->rle_buf;
    const uint8_t *end = obj->rle_buf + obj->rle_len;
    int x = 0, y = 0;
    int w = obj->width, h = obj->height;

    while (p < end && y < h) {
        uint8_t c = *p++;
        if (c != 0) {
            if (x < w)
                obj->indices[(size_t)y * w + x] = c;
            x++;
        } else {
            if (p >= end)
                break;
            uint8_t flags = *p++;
            if (flags == 0) {
                /* End of line */
                x = 0;
                y++;
                continue;
            }
            int run = flags & 0x3F;
            if (flags & 0x40) {
                if (p >= end)
                    break;
                run = (run << 8) | (*p++);
            }
            uint8_t color = 0;
            if (flags & 0x80) {
                if (p >= end)
                    break;
                color = *p++;
            }
            if (run > 0 && x < w) {
                int avail = w - x;
                int n = (run < avail) ? run : avail;
                memset(&obj->indices[(size_t)y * w + x], color, (size_t)n);
            }
            x += run;
        }
    }
}

static void pgs_parse_pds(decoder_sys_t *sys, const uint8_t *p, size_t len)
{
    if (len < 2)
        return;
    uint8_t pal_id = p[0];
    if (pal_id >= PGS_MAX_PALETTES)
        return;
    /* p[1] is version */
    bool bt709 = (sys->pcs.video_h == 0 || sys->pcs.video_h >= 720);
    for (size_t off = 2; off + 5 <= len; off += 5) {
        uint8_t idx = p[off];
        int Y  = p[off + 1];
        int Cr = p[off + 2];
        int Cb = p[off + 3];
        uint8_t A = p[off + 4];

        double y  = 1.164383 * (Y - 16);
        double cb = Cb - 128;
        double cr = Cr - 128;
        int r, g, b;
        if (bt709) {
            r = (int)(y + 1.792741 * cr + 0.5);
            g = (int)(y - 0.213249 * cb - 0.532909 * cr + 0.5);
            b = (int)(y + 2.112402 * cb + 0.5);
        } else {
            r = (int)(y + 1.596027 * cr + 0.5);
            g = (int)(y - 0.391762 * cb - 0.812968 * cr + 0.5);
            b = (int)(y + 2.017232 * cb + 0.5);
        }
        sys->palettes[pal_id][idx].r = clamp_u8(r);
        sys->palettes[pal_id][idx].g = clamp_u8(g);
        sys->palettes[pal_id][idx].b = clamp_u8(b);
        sys->palettes[pal_id][idx].a = A;
    }
    sys->palette_valid[pal_id] = true;
}

static void pgs_parse_ods(decoder_sys_t *sys, const uint8_t *p, size_t len)
{
    if (len < 4)
        return;
    uint16_t obj_id = rd16(p);
    /* p[2] is version */
    uint8_t seq = p[3];
    bool is_first = (seq & 0x80) != 0;
    bool is_last  = (seq & 0x40) != 0;

    pgs_object_t *obj = pgs_find_or_alloc_obj(sys, obj_id, is_first);
    if (!obj)
        return;

    if (is_first) {
        if (len < 11)
            return;
        uint32_t data_len = rd24(p + 4);
        if (data_len < 4)
            return;
        uint16_t w = rd16(p + 7);
        uint16_t h = rd16(p + 9);
        size_t rle_total = (size_t)(data_len - 4);
        if (w == 0 || h == 0 || rle_total > 4u * 1024u * 1024u)
            return;

        free(obj->rle_buf);
        obj->rle_buf = (uint8_t *)malloc(rle_total);
        if (!obj->rle_buf) {
            obj->rle_expected = 0;
            obj->rle_len = 0;
            return;
        }
        obj->width = w;
        obj->height = h;
        obj->rle_expected = rle_total;
        obj->rle_len = 0;

        size_t chunk = len - 11;
        if (chunk > rle_total)
            chunk = rle_total;
        if (chunk > 0) {
            memcpy(obj->rle_buf, p + 11, chunk);
            obj->rle_len = chunk;
        }
    } else {
        if (!obj->rle_buf || obj->rle_len >= obj->rle_expected)
            return;
        size_t chunk = len - 4;
        size_t remain = obj->rle_expected - obj->rle_len;
        if (chunk > remain)
            chunk = remain;
        if (chunk > 0) {
            memcpy(obj->rle_buf + obj->rle_len, p + 4, chunk);
            obj->rle_len += chunk;
        }
    }

    if (is_last || obj->rle_len >= obj->rle_expected) {
        pgs_decode_rle(obj);
        free(obj->rle_buf);
        obj->rle_buf = NULL;
        obj->rle_len = 0;
        obj->rle_expected = 0;
    }
}

static void pgs_parse_pcs(decoder_sys_t *sys, const uint8_t *p, size_t len, vlc_tick_t pts)
{
    if (len < 11)
        return;
    uint16_t vw = rd16(p);
    uint16_t vh = rd16(p + 2);
    /* p[4] frame rate, p[5..6] composition number */
    uint8_t state = p[7];
    /* p[8] palette update flag */
    uint8_t pal_id = p[9];
    uint8_t num_objs = p[10];

    if (state == 0x80)
        pgs_reset_epoch(sys);

    sys->pcs.video_w = vw ? vw : 1920;
    sys->pcs.video_h = vh ? vh : 1080;
    sys->pcs.palette_id = (pal_id < PGS_MAX_PALETTES) ? pal_id : 0;
    sys->pcs.pts = pts;
    sys->pcs.num_objs = 0;
    sys->pcs.valid = true;

    size_t off = 11;
    for (int i = 0; i < num_objs && sys->pcs.num_objs < PGS_MAX_COMP_OBJS; i++) {
        if (off + 8 > len)
            break;
        pgs_comp_obj_t *co = &sys->pcs.objs[sys->pcs.num_objs];
        co->obj_id = rd16(p + off);
        /* p[off + 2] window_id */
        uint8_t flags = p[off + 3];
        co->x = rd16(p + off + 4);
        co->y = rd16(p + off + 6);
        off += 8;
        co->cropped = (flags & 0x80) != 0;
        if (co->cropped) {
            if (off + 8 > len)
                break;
            co->crop_x = rd16(p + off);
            co->crop_y = rd16(p + off + 2);
            co->crop_w = rd16(p + off + 4);
            co->crop_h = rd16(p + off + 6);
            off += 8;
        }
        sys->pcs.num_objs++;
    }
}

/* ── Bilinear RGBA Resampler ────────────────────────────────────────────── */

static subpicture_region_t *create_scaled_rgba_region(const snap_item_t *it, int dst_w, int dst_h)
{
    if (dst_w <= 0 || dst_h <= 0 || !it->rgba || it->w <= 0 || it->h <= 0)
        return NULL;

    video_format_t fmt;
    video_format_Init(&fmt, VLC_CODEC_RGBA);
    fmt.i_width = fmt.i_visible_width = (unsigned)dst_w;
    fmt.i_height = fmt.i_visible_height = (unsigned)dst_h;
    fmt.i_sar_num = 0;
    fmt.i_sar_den = 0;
    fmt.i_rmask = 0x000000ff;
    fmt.i_gmask = 0x0000ff00;
    fmt.i_bmask = 0x00ff0000;
    video_format_FixRgb(&fmt);

    subpicture_region_t *reg = subpicture_region_New(&fmt);
    if (!reg || !reg->p_picture) {
        if (reg) subpicture_region_Delete(reg);
        return NULL;
    }

    uint8_t *dst_base = reg->p_picture->p[0].p_pixels;
    int dst_pitch = reg->p_picture->p[0].i_pitch;

    if (dst_w == it->w && dst_h == it->h) {
        for (int y = 0; y < dst_h; y++) {
            memcpy(dst_base + y * dst_pitch,
                   it->rgba + (size_t)y * it->w * 4,
                   (size_t)dst_w * 4);
        }
        return reg;
    }

    const int sw = it->w, sh = it->h;
    const uint8_t *src = it->rgba;

    for (int y = 0; y < dst_h; y++) {
        double fy = ((y + 0.5) * sh / (double)dst_h) - 0.5;
        int y0 = (int)fy;
        if (fy < 0.0) y0 = 0;
        int y1 = y0 + 1;
        if (y0 >= sh) y0 = sh - 1;
        if (y1 >= sh) y1 = sh - 1;
        double wy = fy - y0;
        if (wy < 0.0) wy = 0.0;
        if (wy > 1.0) wy = 1.0;

        uint8_t *out = dst_base + y * dst_pitch;
        const uint8_t *row0 = src + (size_t)y0 * sw * 4;
        const uint8_t *row1 = src + (size_t)y1 * sw * 4;

        for (int x = 0; x < dst_w; x++) {
            double fx = ((x + 0.5) * sw / (double)dst_w) - 0.5;
            int x0 = (int)fx;
            if (fx < 0.0) x0 = 0;
            int x1 = x0 + 1;
            if (x0 >= sw) x0 = sw - 1;
            if (x1 >= sw) x1 = sw - 1;
            double wx = fx - x0;
            if (wx < 0.0) wx = 0.0;
            if (wx > 1.0) wx = 1.0;

            const uint8_t *p00 = row0 + (size_t)x0 * 4;
            const uint8_t *p10 = row0 + (size_t)x1 * 4;
            const uint8_t *p01 = row1 + (size_t)x0 * 4;
            const uint8_t *p11 = row1 + (size_t)x1 * 4;

            double w00 = (1.0 - wx) * (1.0 - wy);
            double w10 = wx * (1.0 - wy);
            double w01 = (1.0 - wx) * wy;
            double w11 = wx * wy;

            /* Alpha-weighted interpolation avoids dark fringes around transparent edges */
            double a = w00 * p00[3] + w10 * p10[3] + w01 * p01[3] + w11 * p11[3];
            if (a < 0.5) {
                out[x * 4 + 0] = 0;
                out[x * 4 + 1] = 0;
                out[x * 4 + 2] = 0;
                out[x * 4 + 3] = 0;
            } else {
                double a00 = w00 * p00[3], a10 = w10 * p10[3], a01 = w01 * p01[3], a11 = w11 * p11[3];
                double r = (a00 * p00[0] + a10 * p10[0] + a01 * p01[0] + a11 * p11[0]) / a;
                double g = (a00 * p00[1] + a10 * p10[1] + a01 * p01[1] + a11 * p11[1]) / a;
                double b = (a00 * p00[2] + a10 * p10[2] + a01 * p01[2] + a11 * p11[2]) / a;
                out[x * 4 + 0] = clamp_u8((int)(r + 0.5));
                out[x * 4 + 1] = clamp_u8((int)(g + 0.5));
                out[x * 4 + 2] = clamp_u8((int)(b + 0.5));
                out[x * 4 + 3] = clamp_u8((int)(a + 0.5));
            }
        }
    }
    return reg;
}

/* ── Subpicture Updater Callbacks (Live 3D Layout + Live Scale) ─────────── */

static int updater_validate(subpicture_t *p_subpic,
                            bool has_src_changed, const video_format_t *p_fmt_src,
                            bool has_dst_changed, const video_format_t *p_fmt_dst,
                            vlc_tick_t ts)
{
    VLC_UNUSED(has_src_changed);
    VLC_UNUSED(p_fmt_src);
    VLC_UNUSED(has_dst_changed);
    VLC_UNUSED(p_fmt_dst);
    VLC_UNUSED(ts);

    subpicture_updater_sys_t *u = p_subpic->updater.p_sys;
    if (!u || u->count == 0)
        return VLC_SUCCESS;

    int  mode  = get_active_stereo_mode();
    int  scale = get_live_sub_scale();
    bool swap  = get_live_swap_eyes();

    if (!u->rendered || mode != u->last_mode || scale != u->last_scale || swap != u->last_swap)
        return VLC_EGENERIC; /* Trigger immediate live re-render */

    return VLC_SUCCESS;
}

static void updater_update(subpicture_t *p_subpic,
                           const video_format_t *p_fmt_src,
                           const video_format_t *p_fmt_dst,
                           vlc_tick_t ts)
{
    VLC_UNUSED(p_fmt_src);
    VLC_UNUSED(p_fmt_dst);
    VLC_UNUSED(ts);

    subpicture_updater_sys_t *u = p_subpic->updater.p_sys;
    if (!u)
        return;

    int  s_mode = get_active_stereo_mode();
    int  scale  = get_live_sub_scale();
    bool swap   = get_live_swap_eyes();

    u->rendered   = true;
    u->last_mode  = s_mode;
    u->last_scale = scale;
    u->last_swap  = swap;

    int vw = u->video_w > 0 ? u->video_w : 1920;
    int vh = u->video_h > 0 ? u->video_h : 1080;

    int dup_dx = 0, dup_dy = 0;
    if (s_mode == 8) { /* HDMI 1.4a 1920x2205 Frame Packing (45-line black gap) */
        p_subpic->i_original_picture_width  = vw;
        p_subpic->i_original_picture_height = vh * 2 + 45;
        dup_dy = vh + 45;
    } else if (s_mode == 1 || s_mode == 3 || s_mode == 5) { /* TAB */
        p_subpic->i_original_picture_width  = vw;
        p_subpic->i_original_picture_height = vh * 2;
        dup_dy = vh;
    } else if (s_mode == 0 || s_mode == 2 || s_mode == 4) { /* SBS */
        p_subpic->i_original_picture_width  = vw * 2;
        p_subpic->i_original_picture_height = vh;
        dup_dx = vw;
    } else { /* 2D / Anaglyph */
        p_subpic->i_original_picture_width  = vw;
        p_subpic->i_original_picture_height = vh;
    }

    int parallax = (dup_dx > 0 || dup_dy > 0) ? (swap ? -PGS_DEFAULT_PARALLAX : PGS_DEFAULT_PARALLAX) : 0;

    subpicture_region_t **tail = &p_subpic->p_region;

    for (int i = 0; i < u->count; i++) {
        const snap_item_t *it = &u->items[i];

        int dst_w = (it->w * scale + 50) / 100;
        int dst_h = (it->h * scale + 50) / 100;
        if (dst_w > vw) {
            dst_h = (int)((int64_t)dst_h * vw / dst_w);
            dst_w = vw;
        }
        if (dst_h > vh) {
            dst_w = (int)((int64_t)dst_w * vh / dst_h);
            dst_h = vh;
        }
        if (dst_w <= 0 || dst_h <= 0)
            continue;

        subpicture_region_t *reg1 = create_scaled_rgba_region(it, dst_w, dst_h);
        if (!reg1)
            continue;

        /* Re-anchor horizontally around 100% center and vertically from bottom (or top) edge */
        int base_x = it->x + (it->w - dst_w) / 2;
        int base_y;
        if (scale == 100) {
            base_y = it->y;
        } else if (it->y + it->h / 2 >= vh / 2) {
            int dist_from_bottom = vh - it->y;
            base_y = vh - (dist_from_bottom * scale + 50) / 100;
        } else {
            base_y = (it->y * scale + 50) / 100;
        }

        if (base_x + dst_w > vw) base_x = vw - dst_w;
        if (base_x < 0) base_x = 0;
        if (base_y + dst_h > vh) base_y = vh - dst_h;
        if (base_y < 0) base_y = 0;

        int eye1_x = base_x - parallax;
        if (eye1_x < 0) eye1_x = 0;
        if (eye1_x + dst_w > vw) eye1_x = vw - dst_w;
        if (eye1_x < 0) eye1_x = 0;

        reg1->i_x = eye1_x;
        reg1->i_y = base_y;
        reg1->i_align = 0;
        reg1->i_alpha = 255;
        reg1->p_next = NULL;

        *tail = reg1;
        tail = &reg1->p_next;

        if (dup_dx > 0 || dup_dy > 0) {
            subpicture_region_t *reg2 = subpicture_region_Copy(reg1);
            if (reg2) {
                int eye2_x = base_x + parallax;
                if (eye2_x < 0) eye2_x = 0;
                if (eye2_x + dst_w > vw) eye2_x = vw - dst_w;
                if (eye2_x < 0) eye2_x = 0;

                reg2->i_x = eye2_x + dup_dx;
                reg2->i_y = base_y + dup_dy;
                reg2->p_next = NULL;
                *tail = reg2;
                tail = &reg2->p_next;
            }
        }
    }
}

static void updater_destroy(subpicture_t *p_subpic)
{
    subpicture_updater_sys_t *u = p_subpic->updater.p_sys;
    if (!u)
        return;
    for (int i = 0; i < u->count; i++)
        free(u->items[i].rgba);
    free(u->items);
    free(u);
}

/* ── Emit Composed Display Set ──────────────────────────────────────────── */

static void pgs_emit_display_set(decoder_t *p_dec, vlc_tick_t fallback_pts)
{
    decoder_sys_t *sys = p_dec->p_sys;
    if (!sys->pcs.valid)
        return;

    vlc_tick_t pts = (sys->pcs.pts > VLC_TS_INVALID) ? sys->pcs.pts : fallback_pts;
    if (pts <= VLC_TS_INVALID)
        return;

    subpicture_updater_sys_t *u = (subpicture_updater_sys_t *)calloc(1, sizeof(*u));
    if (!u)
        return;

    u->video_w = sys->pcs.video_w ? sys->pcs.video_w : 1920;
    u->video_h = sys->pcs.video_h ? sys->pcs.video_h : 1080;

    if (sys->pcs.num_objs > 0) {
        u->items = (snap_item_t *)calloc((size_t)sys->pcs.num_objs, sizeof(snap_item_t));
        if (u->items) {
            const pgs_rgba_t *pal = sys->palettes[sys->pcs.palette_id];
            for (int i = 0; i < sys->pcs.num_objs; i++) {
                const pgs_comp_obj_t *co = &sys->pcs.objs[i];
                pgs_object_t *obj = pgs_find_or_alloc_obj(sys, co->obj_id, false);
                if (!obj || !obj->indices || obj->width == 0 || obj->height == 0)
                    continue;

                int sx = co->cropped ? co->crop_x : 0;
                int sy = co->cropped ? co->crop_y : 0;
                int sw = co->cropped ? co->crop_w : obj->width;
                int sh = co->cropped ? co->crop_h : obj->height;
                if (sx >= obj->width || sy >= obj->height)
                    continue;
                if (sx + sw > obj->width)  sw = obj->width - sx;
                if (sy + sh > obj->height) sh = obj->height - sy;
                if (sw <= 0 || sh <= 0)
                    continue;

                uint8_t *rgba = (uint8_t *)malloc((size_t)sw * (size_t)sh * 4);
                if (!rgba)
                    continue;

                for (int y = 0; y < sh; y++) {
                    const uint8_t *src_row = obj->indices + (size_t)(sy + y) * obj->width + sx;
                    uint8_t *dst_row = rgba + (size_t)y * sw * 4;
                    for (int x = 0; x < sw; x++) {
                        pgs_rgba_t c = pal[src_row[x]];
                        dst_row[x * 4 + 0] = c.r;
                        dst_row[x * 4 + 1] = c.g;
                        dst_row[x * 4 + 2] = c.b;
                        dst_row[x * 4 + 3] = c.a;
                    }
                }

                snap_item_t *it = &u->items[u->count++];
                it->x = co->x;
                it->y = co->y;
                it->w = sw;
                it->h = sh;
                it->rgba = rgba;
            }
        }
    }

    subpicture_updater_t updater = {
        .pf_validate = updater_validate,
        .pf_update   = updater_update,
        .pf_destroy  = updater_destroy,
        .p_sys       = u,
    };

    subpicture_t *p_spu = decoder_NewSubpicture(p_dec, &updater);
    if (!p_spu) {
        for (int i = 0; i < u->count; i++)
            free(u->items[i].rgba);
        free(u->items);
        free(u);
        return;
    }

    p_spu->i_start    = pts;
    p_spu->i_stop     = 0;
    p_spu->b_ephemer  = true;
    p_spu->b_subtitle = true;
    p_spu->b_absolute = true;
    p_spu->i_original_picture_width  = u->video_w;
    p_spu->i_original_picture_height = u->video_h;

    decoder_QueueSub(p_dec, p_spu);
}

/* ── VLC Decoder Callbacks ──────────────────────────────────────────────── */

static int Decode(decoder_t *p_dec, block_t *p_block)
{
    if (!p_block)
        return VLCDEC_SUCCESS;

    decoder_sys_t *sys = p_dec->p_sys;

    if (p_block->i_flags & (BLOCK_FLAG_DISCONTINUITY | BLOCK_FLAG_CORRUPTED)) {
        pgs_reset_epoch(sys);
        sys->pcs.valid = false;
        if (p_block->i_flags & BLOCK_FLAG_CORRUPTED) {
            block_Release(p_block);
            return VLCDEC_SUCCESS;
        }
    }

    const uint8_t *p = p_block->p_buffer;
    size_t remain = p_block->i_buffer;
    vlc_tick_t pts = (p_block->i_pts > VLC_TS_INVALID) ? p_block->i_pts : p_block->i_dts;
    int seg_count = 0;
    bool saw_pcs = false;
    bool saw_ods = false;
    bool saw_end = false;

    while (remain >= 3) {
        /* Handle optional raw .sup "PG" + 8-byte PTS/DTS header if present */
        if (remain >= 13 && p[0] == 'P' && p[1] == 'G') {
            p += 10;
            remain -= 10;
        }
        uint8_t seg_type = p[0];
        uint16_t seg_len = rd16(p + 1);
        p += 3;
        remain -= 3;

        if (seg_len > remain)
            break;

        seg_count++;
        switch (seg_type) {
            case 0x14: /* PDS */
                pgs_parse_pds(sys, p, seg_len);
                break;
            case 0x15: /* ODS */
                pgs_parse_ods(sys, p, seg_len);
                saw_ods = true;
                break;
            case 0x16: /* PCS */
                pgs_parse_pcs(sys, p, seg_len, pts);
                saw_pcs = true;
                break;
            case 0x17: /* WDS */
                break;
            case 0x80: /* END */
                pgs_emit_display_set(p_dec, pts);
                saw_end = true;
                break;
            default:
                break;
        }

        p += seg_len;
        remain -= seg_len;
    }

    /* Some Matroska muxers strip the 0x80 END segment when bundling a full display set */
    if (!saw_end && saw_pcs && seg_count >= 2 && (saw_ods || sys->pcs.num_objs == 0))
        pgs_emit_display_set(p_dec, pts);

    block_Release(p_block);
    return VLCDEC_SUCCESS;
}

static void Flush(decoder_t *p_dec)
{
    decoder_sys_t *sys = p_dec->p_sys;
    pgs_reset_epoch(sys);
    sys->pcs.valid = false;
}

static int Open(vlc_object_t *p_this)
{
    decoder_t *p_dec = (decoder_t *)p_this;
    if (p_dec->fmt_in.i_codec != VLC_CODEC_BD_PG)
        return VLC_EGENERIC;

    decoder_sys_t *sys = (decoder_sys_t *)calloc(1, sizeof(*sys));
    if (!sys)
        return VLC_ENOMEM;

    p_dec->p_sys = sys;
    p_dec->fmt_out.i_codec = VLC_CODEC_RGBA;
    p_dec->pf_decode = Decode;
    p_dec->pf_flush  = Flush;

    msg_Info(p_dec, "VLC4MVC-PC: Native 3D Stereoscopic PGS/SUP subtitle decoder active");
    return VLC_SUCCESS;
}

static void Close(vlc_object_t *p_this)
{
    decoder_t *p_dec = (decoder_t *)p_this;
    decoder_sys_t *sys = p_dec->p_sys;
    if (sys) {
        pgs_reset_epoch(sys);
        free(sys);
    }
}

vlc_module_begin ()
    set_description( N_("VLC4MVC 3D Stereoscopic Blu-ray PGS/SUP Subtitle Decoder") )
    set_shortname( N_("VLC4MVC PGS 3D") )
    set_capability( "spu decoder", 100 )
    set_category( CAT_INPUT )
    set_subcategory( SUBCAT_INPUT_SCODEC )
    set_callbacks( Open, Close )
vlc_module_end ()
