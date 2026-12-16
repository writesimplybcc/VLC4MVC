/*****************************************************************************
 * vlc4mvc.c: H.264 MVC 3D stereoscopic decoder for VLC (Nvidia Shield / Android TV)
 * Powered by edge264-mvc
 *****************************************************************************/

#ifdef HAVE_CONFIG_H
# include "config.h"
#endif

#include <vlc_common.h>
#include <vlc_plugin.h>
#include <vlc_codec.h>
#include <vlc_picture.h>

#include <sched.h>
#include <unistd.h>
#if defined(__ARM_NEON) || defined(__aarch64__)
# include <arm_neon.h>
#endif
#include <edge264mvc.h>
#ifdef __ANDROID__
# include <dlfcn.h>
#endif

/*****************************************************************************
 * Android NDK AMediaCodec dynamic bindings (Tier 2 Hybrid NVDEC Base View)
 *****************************************************************************/
#ifdef __ANDROID__
typedef struct AMediaCodec AMediaCodec;
typedef struct AMediaFormat AMediaFormat;
typedef struct ANativeWindow ANativeWindow;
typedef struct AMediaCrypto AMediaCrypto;

typedef struct {
    int32_t offset;
    int32_t size;
    int64_t presentationTimeUs;
    uint32_t flags;
} HwMediaCodecBufferInfo;

enum {
    HW_AMEDIACODEC_INFO_TRY_AGAIN_LATER        = -1,
    HW_AMEDIACODEC_INFO_OUTPUT_FORMAT_CHANGED  = -2,
    HW_AMEDIACODEC_INFO_OUTPUT_BUFFERS_CHANGED = -3,
    HW_AMEDIACODEC_BUFFER_FLAG_CODEC_CONFIG    = 2,
    HW_AMEDIACODEC_BUFFER_FLAG_END_OF_STREAM   = 4,
    HW_COLOR_FORMAT_YUV420_PLANAR              = 19,
    HW_COLOR_FORMAT_YUV420_SEMIPLANAR          = 21,
    HW_COLOR_FORMAT_YUV420_FLEXIBLE            = 2135033992,
};

typedef AMediaCodec* (*fn_AMediaCodec_createDecoderByType)(const char *mime_type);
typedef int32_t (*fn_AMediaCodec_delete)(AMediaCodec*);
typedef int32_t (*fn_AMediaCodec_configure)(AMediaCodec*, const AMediaFormat*, ANativeWindow*, AMediaCrypto*, uint32_t);
typedef int32_t (*fn_AMediaCodec_start)(AMediaCodec*);
typedef int32_t (*fn_AMediaCodec_stop)(AMediaCodec*);
typedef int32_t (*fn_AMediaCodec_flush)(AMediaCodec*);
typedef ssize_t (*fn_AMediaCodec_dequeueInputBuffer)(AMediaCodec*, int64_t);
typedef uint8_t* (*fn_AMediaCodec_getInputBuffer)(AMediaCodec*, size_t, size_t*);
typedef int32_t (*fn_AMediaCodec_queueInputBuffer)(AMediaCodec*, size_t, size_t, size_t, uint64_t, uint32_t);
typedef ssize_t (*fn_AMediaCodec_dequeueOutputBuffer)(AMediaCodec*, HwMediaCodecBufferInfo*, int64_t);
typedef uint8_t* (*fn_AMediaCodec_getOutputBuffer)(AMediaCodec*, size_t, size_t*);
typedef int32_t (*fn_AMediaCodec_releaseOutputBuffer)(AMediaCodec*, size_t, bool);
typedef AMediaFormat* (*fn_AMediaCodec_getOutputFormat)(AMediaCodec*);
typedef AMediaFormat* (*fn_AMediaFormat_new)(void);
typedef int32_t (*fn_AMediaFormat_delete)(AMediaFormat*);
typedef void (*fn_AMediaFormat_setString)(AMediaFormat*, const char*, const char*);
typedef void (*fn_AMediaFormat_setInt32)(AMediaFormat*, const char*, int32_t);
typedef bool (*fn_AMediaFormat_getInt32)(AMediaFormat*, const char*, int32_t*);

typedef struct {
    void *lib;
    fn_AMediaCodec_createDecoderByType createDecoderByType;
    fn_AMediaCodec_delete deleteCodec;
    fn_AMediaCodec_configure configure;
    fn_AMediaCodec_start start;
    fn_AMediaCodec_stop stop;
    fn_AMediaCodec_flush flush;
    fn_AMediaCodec_dequeueInputBuffer dequeueInputBuffer;
    fn_AMediaCodec_getInputBuffer getInputBuffer;
    fn_AMediaCodec_queueInputBuffer queueInputBuffer;
    fn_AMediaCodec_dequeueOutputBuffer dequeueOutputBuffer;
    fn_AMediaCodec_getOutputBuffer getOutputBuffer;
    fn_AMediaCodec_releaseOutputBuffer releaseOutputBuffer;
    fn_AMediaCodec_getOutputFormat getOutputFormat;
    fn_AMediaFormat_new formatNew;
    fn_AMediaFormat_delete formatDelete;
    fn_AMediaFormat_setString formatSetString;
    fn_AMediaFormat_setInt32 formatSetInt32;
    fn_AMediaFormat_getInt32 formatGetInt32;
} HwMediaNdkApi;

#define HW_FIFO_CAP      28
#define HW_FIFO_MAX_WAIT 22
#define HW_CACHE_CAP     32

typedef struct {
    block_t   *p_block;
    vlc_tick_t pts;
    int64_t    hw_key;
    bool       has_base_vcl;
} HwFifoEntry;

typedef struct {
    bool     valid;
    int64_t  hw_key;
    uint64_t seq;
    int      w, h;
    int      stride_y, stride_c;
    int      is_nv12;
    size_t   y_off, u_off, v_off;
    uint8_t *buf;
    size_t   buf_cap;
} HwCachedBase;
#endif

/*****************************************************************************
 * Module descriptor
 *****************************************************************************/
#define VLC4MVC_OUTPUT_TEXT N_("3D Output Format")
#define VLC4MVC_OUTPUT_LONGTEXT N_("Output format for 3D MVC: 0=Full-SBS (3840x1080), 1=Full-TAB (1920x2160), 2=Half-SBS (3840x2160), 3=Half-TAB (3840x2160), 4=Half-SBS (1920x1080), 5=Half-TAB (1920x1080), 6=2D Only")

#define VLC4MVC_SWAP_TEXT N_("Swap 3D Eyes (Right/Left)")
#define VLC4MVC_SWAP_LONGTEXT N_("Swap left and right eye views for inverted sync")

#define VLC4MVC_THREADS_TEXT N_("MVC Decoding Threads")
#define VLC4MVC_THREADS_LONGTEXT N_("Number of worker threads used for decoding (0=auto)")

#define VLC4MVC_HW_BASE_TEXT N_("Hardware Base-View Acceleration (Hybrid NVDEC)")
#define VLC4MVC_HW_BASE_LONGTEXT N_("Use Android MediaCodec hardware decoder for H.264 Base View (View 0) while decoding MVC Dependent View on CPU")

static const int pi_output_values[] = { 0, 1, 2, 3, 4, 5, 6 };
static const char * const ppsz_output_descriptions[] = {
    N_("Full-SBS (3840x1080 - Custom 3D resolution)"),
    N_("Full-TAB (1920x2160 - Custom 3D resolution)"),
    N_("Half-SBS (3840x2160 - 4K 3D TV / Projector)"),
    N_("Half-TAB (3840x2160 - 4K 3D TV / Projector)"),
    N_("Half-SBS (1920x1080 - Standard 3D TV / Projector)"),
    N_("Half-TAB (1920x1080 - Standard 3D TV / Projector)"),
    N_("2D Base View (1920x1080)")
};

static int OpenDecoder(vlc_object_t *);
static void CloseDecoder(vlc_object_t *);

vlc_module_begin ()
    set_shortname("vlc4mvc")
    set_description(N_("VLC4MVC H.264 MVC 3D decoder"))
    set_capability("video decoder", 10005)
    set_callbacks(OpenDecoder, CloseDecoder)
    set_category(CAT_INPUT)
    set_subcategory(SUBCAT_INPUT_VCODEC)

    add_integer("vlc4mvc-output", 0, VLC4MVC_OUTPUT_TEXT, VLC4MVC_OUTPUT_LONGTEXT, false)
        change_integer_list(pi_output_values, ppsz_output_descriptions)
    add_bool("vlc4mvc-swap-eyes", false, VLC4MVC_SWAP_TEXT, VLC4MVC_SWAP_LONGTEXT, false)
    add_integer("vlc4mvc-threads", 0, VLC4MVC_THREADS_TEXT, VLC4MVC_THREADS_LONGTEXT, false)
    add_bool("vlc4mvc-hw-base", true, VLC4MVC_HW_BASE_TEXT, VLC4MVC_HW_BASE_LONGTEXT, false)
vlc_module_end ()

/*****************************************************************************
 * Internal state
 *****************************************************************************/
struct decoder_sys_t
{
    Edge264MvcDecoder  *decoder;
    int                 i_output_mode;
    bool                b_swap_eyes;
    int                 i_out_width;
    int                 i_out_height;
    video_multiview_mode_t i_out_mv_mode;
    bool                b_seen_mvc;
    bool                b_draining;
    bool                b_extradata_fed;
#ifdef __ANDROID__
    bool                b_hw_base_req;
    bool                b_hw_active;
    bool                b_hw_fmt_ready;
    HwMediaNdkApi       hw_api;
    AMediaCodec        *hw_codec;
    int                 hw_w, hw_h;
    int                 hw_stride, hw_slice_h, hw_color_fmt;
    int                 hw_crop_l, hw_crop_t, hw_crop_w, hw_crop_h;
    int64_t             hw_key_seq;
    uint64_t            hw_cache_seq;
    uint64_t            hw_injected_cnt;
    uint64_t            hw_fallback_cnt;
    uint8_t            *hw_annexb_buf;
    size_t              hw_annexb_cap;
    HwFifoEntry         hw_fifo[HW_FIFO_CAP];
    int                 hw_fifo_head;
    int                 hw_fifo_tail;
    int                 hw_fifo_count;
    HwCachedBase        hw_cache[HW_CACHE_CAP];
#endif
};

#ifdef __ANDROID__
static void HwClearQueues(decoder_sys_t *p_sys)
{
    while (p_sys->hw_fifo_count > 0)
    {
        HwFifoEntry *e = &p_sys->hw_fifo[p_sys->hw_fifo_head];
        if (e->p_block)
        {
            block_Release(e->p_block);
            e->p_block = NULL;
        }
        p_sys->hw_fifo_head = (p_sys->hw_fifo_head + 1) % HW_FIFO_CAP;
        p_sys->hw_fifo_count--;
    }
    p_sys->hw_fifo_head = 0;
    p_sys->hw_fifo_tail = 0;
    for (int i = 0; i < HW_CACHE_CAP; i++)
        p_sys->hw_cache[i].valid = false;
}
#endif

static void FlushDecoder(decoder_t *p_dec)
{
    decoder_sys_t *p_sys = p_dec ? p_dec->p_sys : NULL;
    if (p_sys)
    {
        p_sys->b_draining = false;
#ifdef __ANDROID__
        if (p_sys->b_hw_active)
        {
            HwClearQueues(p_sys);
            if (p_sys->hw_codec)
                p_sys->hw_api.flush(p_sys->hw_codec);
        }
#endif
        if (p_sys->decoder)
        {
            edge264mvc_set_external_base_frame(p_sys->decoder, NULL, NULL, NULL, 0, 0, 0, 0, 0);
            edge264mvc_flush(p_sys->decoder);
        }
    }
}

/*****************************************************************************
 * Output decoded frames
 *****************************************************************************/
static void OutputFrames(decoder_t *p_dec)
{
    decoder_sys_t *p_sys = p_dec ? p_dec->p_sys : NULL;
    if (!p_sys || !p_sys->decoder)
        return;

    Edge264MvcFrame mvc_frame;

    while (edge264mvc_receive_frame(p_sys->decoder, &mvc_frame) == EDGE264MVC_OK)
    {
        if (!p_sys->b_seen_mvc && mvc_frame.views[1].planes[0] != NULL)
        {
            p_sys->b_seen_mvc = true;
#ifdef __ANDROID__
            setenv("VLC4MVC_ACTIVE", (p_sys->i_output_mode >= 0 && p_sys->i_output_mode <= 5) ? "1" : "0", 1);
#endif
#ifdef _WIN32
            SetEnvironmentVariableA("VLC4MVC_ACTIVE", (p_sys->i_output_mode != 6 && p_sys->i_output_mode != 7) ? "1" : "0");
#endif
            msg_Info(p_dec, "VLC4MVC: MVC dependent view detected -> activating 3D output mode %d", p_sys->i_output_mode);
        }

        bool b_is_3d = (p_sys->i_output_mode != 6 && p_sys->b_seen_mvc);
        int out_w = mvc_frame.width_Y;
        int out_h = mvc_frame.height_Y;
        video_multiview_mode_t mv_mode = MULTIVIEW_2D;

        unsigned sar_num = 1, sar_den = 1;
        if (b_is_3d)
        {
            switch (p_sys->i_output_mode)
            {
                case 0: // Full-SBS (3840x1080 - Custom 3D resolution)
                    out_w = mvc_frame.width_Y * 2;
                    out_h = mvc_frame.height_Y;
                    sar_num = 1;
                    sar_den = 1;
                    mv_mode = MULTIVIEW_STEREO_SBS;
                    break;
                case 1: // Full-TAB (1920x2160 - Custom 3D resolution)
                    out_w = mvc_frame.width_Y;
                    out_h = mvc_frame.height_Y * 2;
                    sar_num = 1;
                    sar_den = 1;
                    mv_mode = MULTIVIEW_STEREO_TB;
                    break;
                case 2: // Half-SBS (4K 3D TV / Projector - 3840x1080 sar 1:2, GPU scales to 3840x2160)
                    out_w = mvc_frame.width_Y * 2;
                    out_h = mvc_frame.height_Y;
                    sar_num = 1;
                    sar_den = 2;
                    mv_mode = MULTIVIEW_STEREO_SBS;
                    break;
                case 3: // Half-TAB (4K 3D TV / Projector - 1920x2160 sar 2:1, GPU scales to 3840x2160)
                    out_w = mvc_frame.width_Y;
                    out_h = mvc_frame.height_Y * 2;
                    sar_num = 2;
                    sar_den = 1;
                    mv_mode = MULTIVIEW_STEREO_TB;
                    break;
                case 4: // Half-SBS (1920x1080 - Standard 3D TV / Projector)
                    out_w = mvc_frame.width_Y;
                    out_h = mvc_frame.height_Y;
                    sar_num = 1;
                    sar_den = 1;
                    mv_mode = MULTIVIEW_STEREO_SBS;
                    break;
                case 5: // Half-TAB (1920x1080 - Standard 3D TV / Projector)
                    out_w = mvc_frame.width_Y;
                    out_h = mvc_frame.height_Y;
                    sar_num = 1;
                    sar_den = 1;
                    mv_mode = MULTIVIEW_STEREO_TB;
                    break;
                case 7: // Anaglyph Red/Cyan 3D (Standard 3D Glasses / Any Phone Screen)
                    out_w = mvc_frame.width_Y;
                    out_h = mvc_frame.height_Y;
                    sar_num = 1;
                    sar_den = 1;
                    mv_mode = MULTIVIEW_2D;
                    break;
                case 8: // HDMI 1.4a 3D Frame Packing (1920x2205 with 45-line active blanking gap)
                    out_w = mvc_frame.width_Y;
                    out_h = mvc_frame.height_Y * 2 + 45;
                    sar_num = 1;
                    sar_den = 1;
                    mv_mode = MULTIVIEW_STEREO_TB;
                    break;
                default:
                    break;
            }
        }

        // Update format if dimensions or multiview mode changed
        if (p_sys->i_out_width != out_w || p_sys->i_out_height != out_h || p_sys->i_out_mv_mode != mv_mode)
        {
            p_dec->fmt_out.video.i_visible_width  = out_w;
            p_dec->fmt_out.video.i_visible_height = out_h;
            p_dec->fmt_out.video.i_width  = (out_w + 15) & ~15;
            p_dec->fmt_out.video.i_height = (out_h + 15) & ~15;
            p_dec->fmt_out.video.i_sar_num = sar_num;
            p_dec->fmt_out.video.i_sar_den = sar_den;
            p_dec->fmt_out.video.multiview_mode = mv_mode;
            p_dec->fmt_out.video.i_chroma = p_dec->fmt_out.i_codec = VLC_CODEC_I420;

            if (decoder_UpdateVideoFormat(p_dec) != VLC_SUCCESS)
            {
                edge264mvc_release_frame(p_sys->decoder, &mvc_frame);
                continue;
            }
            p_sys->i_out_width = out_w;
            p_sys->i_out_height = out_h;
            p_sys->i_out_mv_mode = mv_mode;
        }

        picture_t *p_pic = decoder_NewPicture(p_dec);
        if (!p_pic)
        {
            edge264mvc_release_frame(p_sys->decoder, &mvc_frame);
            continue;
        }

        vlc_tick_t pts = mvc_frame.views[0].pts;
        p_pic->date = pts;
        p_pic->b_progressive = true;

        const Edge264MvcView *v_l = p_sys->b_swap_eyes ? &mvc_frame.views[1] : &mvc_frame.views[0];
        const Edge264MvcView *v_r = p_sys->b_swap_eyes ? &mvc_frame.views[0] : &mvc_frame.views[1];

        /* If one view is missing (e.g. 2D intro/leader or unpaired frame), fallback so both eyes show the available view */
        if (!v_r || !v_r->planes[0])
            v_r = v_l;
        if (!v_l || !v_l->planes[0])
            v_l = v_r;

        if (!b_is_3d)
        {
            // 2D Blit (either user chose 2D mode=6 or stream is 2D H.264 with no MVC dependent view)
            for (int p = 0; p < 3; p++)
            {
                int h = (p == 0) ? mvc_frame.height_Y : mvc_frame.height_C;
                int w = (p == 0) ? mvc_frame.width_Y : mvc_frame.width_C;
                int s_stride = (p == 0) ? mvc_frame.stride_Y : mvc_frame.stride_C;
                int d_pitch = p_pic->p[p].i_pitch;
                uint8_t *dst = p_pic->p[p].p_pixels;
                const uint8_t *src = v_l->planes[p];
                if (s_stride == w && d_pitch == w)
                {
                    memcpy(dst, src, (size_t)w * (size_t)h);
                }
                else
                {
                    for (int y = 0; y < h; y++)
                        memcpy(dst + y * d_pitch, src + y * s_stride, w);
                }
            }
        }
        else if (p_sys->i_output_mode == 0 || p_sys->i_output_mode == 2)
        {
            // Full-SBS (3840x1080) & 4K Half-SBS (3840x1080 sar 1:2 -> GPU scales to 3840x2160)
            for (int p = 0; p < 3; p++)
            {
                int h = (p == 0) ? mvc_frame.height_Y : mvc_frame.height_C;
                int w = (p == 0) ? mvc_frame.width_Y : mvc_frame.width_C;
                int s_stride = (p == 0) ? mvc_frame.stride_Y : mvc_frame.stride_C;
                int d_pitch = p_pic->p[p].i_pitch;
                uint8_t *dst = p_pic->p[p].p_pixels;
                const uint8_t *src_l = v_l->planes[p];
                const uint8_t *src_r = v_r->planes[p];
                for (int y = 0; y < h; y++)
                {
                    memcpy(dst + y * d_pitch, src_l + y * s_stride, w);
                    memcpy(dst + y * d_pitch + w, src_r + y * s_stride, w);
                }
            }
        }
        else if (p_sys->i_output_mode == 8)
        {
            // HDMI 1.4a 3D Frame Packing: Top (1080) + 45-line black gap + Bottom (1080) = 2205
            for (int p = 0; p < 3; p++)
            {
                int h = (p == 0) ? mvc_frame.height_Y : mvc_frame.height_C;
                int w = (p == 0) ? mvc_frame.width_Y : mvc_frame.width_C;
                int gap = (p == 0) ? 45 : 22;
                uint8_t blank_val = (p == 0) ? 16 : 128;
                int s_stride = (p == 0) ? mvc_frame.stride_Y : mvc_frame.stride_C;
                int d_pitch = p_pic->p[p].i_pitch;
                uint8_t *dst = p_pic->p[p].p_pixels;
                const uint8_t *src_l = v_l->planes[p];
                const uint8_t *src_r = v_r->planes[p];
                for (int y = 0; y < h; y++)
                    memcpy(dst + y * d_pitch, src_l + y * s_stride, w);
                for (int y = 0; y < gap; y++)
                    memset(dst + (h + y) * d_pitch, blank_val, w);
                for (int y = 0; y < h; y++)
                    memcpy(dst + (h + gap + y) * d_pitch, src_r + y * s_stride, w);
            }
        }
                else if (p_sys->i_output_mode == 1 || p_sys->i_output_mode == 3)
        {
            // Full-TAB (1920x2160) & 4K Half-TAB (1920x2160 sar 2:1 -> GPU scales to 3840x2160)
            for (int p = 0; p < 3; p++)
            {
                int h = (p == 0) ? mvc_frame.height_Y : mvc_frame.height_C;
                int w = (p == 0) ? mvc_frame.width_Y : mvc_frame.width_C;
                int s_stride = (p == 0) ? mvc_frame.stride_Y : mvc_frame.stride_C;
                int d_pitch = p_pic->p[p].i_pitch;
                uint8_t *dst = p_pic->p[p].p_pixels;
                const uint8_t *src_l = v_l->planes[p];
                const uint8_t *src_r = v_r->planes[p];
                if (s_stride == w && d_pitch == w)
                {
                    size_t plane_bytes = (size_t)w * (size_t)h;
                    memcpy(dst, src_l, plane_bytes);
                    memcpy(dst + plane_bytes, src_r, plane_bytes);
                }
                else
                {
                    for (int y = 0; y < h; y++)
                        memcpy(dst + y * d_pitch, src_l + y * s_stride, w);
                    for (int y = 0; y < h; y++)
                        memcpy(dst + (h + y) * d_pitch, src_r + y * s_stride, w);
                }
            }
        }
        else if (p_sys->i_output_mode == 4)
        {
            // Half-SBS (1920x1080)
            for (int p = 0; p < 3; p++)
            {
                int h = (p == 0) ? mvc_frame.height_Y : mvc_frame.height_C;
                int w_half = (p == 0) ? mvc_frame.width_Y / 2 : mvc_frame.width_C / 2;
                int s_stride = (p == 0) ? mvc_frame.stride_Y : mvc_frame.stride_C;
                int d_pitch = p_pic->p[p].i_pitch;
                uint8_t *dst = p_pic->p[p].p_pixels;
                const uint8_t *src_l = v_l->planes[p];
                const uint8_t *src_r = v_r->planes[p];
                for (int y = 0; y < h; y++)
                {
                    uint8_t *row_dst = dst + y * d_pitch;
                    const uint8_t *row_l = src_l + y * s_stride;
                    const uint8_t *row_r = src_r + y * s_stride;
#if defined(__ARM_NEON) || defined(__aarch64__)
                    int x = 0;
                    for (; x + 16 <= w_half; x += 16)
                    {
                        uint8x16_t vl0 = vld1q_u8(row_l + x * 2);
                        uint8x16_t vl1 = vld1q_u8(row_l + x * 2 + 16);
                        uint8x16_t subl = vuzp1q_u8(vl0, vl1);
                        vst1q_u8(row_dst + x, subl);

                        uint8x16_t vr0 = vld1q_u8(row_r + x * 2);
                        uint8x16_t vr1 = vld1q_u8(row_r + x * 2 + 16);
                        uint8x16_t subr = vuzp1q_u8(vr0, vr1);
                        vst1q_u8(row_dst + w_half + x, subr);
                    }
                    for (; x < w_half; x++)
                    {
                        row_dst[x] = row_l[x * 2];
                        row_dst[w_half + x] = row_r[x * 2];
                    }
#else
                    for (int x = 0; x < w_half; x++)
                    {
                        row_dst[x] = row_l[x * 2];
                        row_dst[w_half + x] = row_r[x * 2];
                    }
#endif
                }
            }
        }
        else if (p_sys->i_output_mode == 5)
        {
            // Half-TAB (1920x1080)
            for (int p = 0; p < 3; p++)
            {
                int h_half = (p == 0) ? mvc_frame.height_Y / 2 : mvc_frame.height_C / 2;
                int w = (p == 0) ? mvc_frame.width_Y : mvc_frame.width_C;
                int s_stride = (p == 0) ? mvc_frame.stride_Y : mvc_frame.stride_C;
                int d_pitch = p_pic->p[p].i_pitch;
                uint8_t *dst = p_pic->p[p].p_pixels;
                const uint8_t *src_l = v_l->planes[p];
                const uint8_t *src_r = v_r->planes[p];
                for (int y = 0; y < h_half; y++)
                    memcpy(dst + y * d_pitch, src_l + (y * 2) * s_stride, w);
                for (int y = 0; y < h_half; y++)
                    memcpy(dst + (h_half + y) * d_pitch, src_r + (y * 2) * s_stride, w);
            }
        }
        else if (p_sys->i_output_mode == 7)
        {
            // Anaglyph Red/Cyan 3D (Left eye = Red, Right eye = Green+Blue)
            int w = mvc_frame.width_Y;
            int h = mvc_frame.height_Y;
            int s_stride_y = mvc_frame.stride_Y;
            int s_stride_c = mvc_frame.stride_C;
            int d_pitch_y = p_pic->p[0].i_pitch;
            int d_pitch_u = p_pic->p[1].i_pitch;
            int d_pitch_v = p_pic->p[2].i_pitch;

            uint8_t *dst_y = p_pic->p[0].p_pixels;
            uint8_t *dst_u = p_pic->p[1].p_pixels;
            uint8_t *dst_v = p_pic->p[2].p_pixels;

            const uint8_t *src_yl = v_l->planes[0];
            const uint8_t *src_yr = v_r->planes[0];
            const uint8_t *src_ur = v_r->planes[1];
            const uint8_t *src_vl = v_l->planes[2];
            const uint8_t *src_vr = v_r->planes[2];

            #define CLAMP255(v) ((v) < 0 ? 0 : ((v) > 255 ? 255 : (v)))

            for (int y2 = 0; y2 < h / 2; y2++)
            {
                int y0 = y2 * 2;
                int y1 = y0 + 1;

                const uint8_t *s_yl0 = src_yl + y0 * s_stride_y;
                const uint8_t *s_yl1 = src_yl + y1 * s_stride_y;
                const uint8_t *s_yr0 = src_yr + y0 * s_stride_y;
                const uint8_t *s_yr1 = src_yr + y1 * s_stride_y;

                const uint8_t *s_ur = src_ur + y2 * s_stride_c;
                const uint8_t *s_vl = src_vl + y2 * s_stride_c;
                const uint8_t *s_vr = src_vr + y2 * s_stride_c;

                uint8_t *d_y0 = dst_y + y0 * d_pitch_y;
                uint8_t *d_y1 = dst_y + y1 * d_pitch_y;
                uint8_t *d_u = dst_u + y2 * d_pitch_u;
                uint8_t *d_v = dst_v + y2 * d_pitch_v;

                for (int x2 = 0; x2 < w / 2; x2++)
                {
                    int dvL = (int)s_vl[x2] - 128;
                    int duR = (int)s_ur[x2] - 128;
                    int dvR = (int)s_vr[x2] - 128;

                    int r_coeff = (1436 * dvL) >> 10;
                    int g_coeff = (352 * duR + 731 * dvR) >> 10;
                    int b_coeff = (1815 * duR) >> 10;

                    int x0 = x2 * 2;
                    int x1 = x0 + 1;

                    // (y0, x0)
                    int rl00 = CLAMP255((int)s_yl0[x0] + r_coeff);
                    int gr00 = CLAMP255((int)s_yr0[x0] - g_coeff);
                    int br00 = CLAMP255((int)s_yr0[x0] + b_coeff);
                    d_y0[x0] = CLAMP255((306 * rl00 + 601 * gr00 + 117 * br00) >> 10);

                    // (y0, x1)
                    int rl01 = CLAMP255((int)s_yl0[x1] + r_coeff);
                    int gr01 = CLAMP255((int)s_yr0[x1] - g_coeff);
                    int br01 = CLAMP255((int)s_yr0[x1] + b_coeff);
                    d_y0[x1] = CLAMP255((306 * rl01 + 601 * gr01 + 117 * br01) >> 10);

                    // (y1, x0)
                    int rl10 = CLAMP255((int)s_yl1[x0] + r_coeff);
                    int gr10 = CLAMP255((int)s_yr1[x0] - g_coeff);
                    int br10 = CLAMP255((int)s_yr1[x0] + b_coeff);
                    d_y1[x0] = CLAMP255((306 * rl10 + 601 * gr10 + 117 * br10) >> 10);

                    // (y1, x1)
                    int rl11 = CLAMP255((int)s_yl1[x1] + r_coeff);
                    int gr11 = CLAMP255((int)s_yr1[x1] - g_coeff);
                    int br11 = CLAMP255((int)s_yr1[x1] + b_coeff);
                    d_y1[x1] = CLAMP255((306 * rl11 + 601 * gr11 + 117 * br11) >> 10);

                    // Average 2x2 RGB for chroma
                    int r_avg = (rl00 + rl01 + rl10 + rl11) >> 2;
                    int g_avg = (gr00 + gr01 + gr10 + gr11) >> 2;
                    int b_avg = (br00 + br01 + br10 + br11) >> 2;

                    d_u[x2] = CLAMP255(((-173 * r_avg - 339 * g_avg + 512 * b_avg) >> 10) + 128);
                    d_v[x2] = CLAMP255(((512 * r_avg - 429 * g_avg - 83 * b_avg) >> 10) + 128);
                }
            }
            #undef CLAMP255
        }

        decoder_QueueVideo(p_dec, p_pic);
        edge264mvc_release_frame(p_sys->decoder, &mvc_frame);
    }
}

/*****************************************************************************
 * Send NAL with flow control
 *****************************************************************************/
static inline bool is_annexb_nal(const uint8_t *p, size_t sz)
{
    if (sz >= 4 && p[0] == 0 && p[1] == 0 && p[2] == 1)
    {
        uint8_t nh = p[3];
        uint8_t t = nh & 0x1f;
        return ((nh & 0x80) == 0 && t >= 1 && t <= 31);
    }
    if (sz >= 5 && p[0] == 0 && p[1] == 0 && p[2] == 0 && p[3] == 1)
    {
        uint8_t nh = p[4];
        uint8_t t = nh & 0x1f;
        return ((nh & 0x80) == 0 && t >= 1 && t <= 31);
    }
    return false;
}

static void SendNalWithRetry(decoder_t *p_dec, const uint8_t *nal, size_t size, vlc_tick_t pts)
{
    decoder_sys_t *p_sys = p_dec ? p_dec->p_sys : NULL;
    if (!p_sys || !p_sys->decoder || !nal || size == 0)
        return;

    int res;
    int retry = 0;
    while ((res = edge264mvc_send_nal(p_sys->decoder, nal, size, pts, 0)) == EDGE264MVC_AGAIN)
    {
        OutputFrames(p_dec);
        retry++;
        if (retry > 8)
        {
            usleep(500); // 500us yield to let worker threads complete slices
        }
        if (retry > 64)
        {
            msg_Warn(p_dec, "VLC4MVC: deadlock breaking on NAL size %zu (retry %d), forcing flush", size, retry);
            edge264mvc_send_end(p_sys->decoder);
            OutputFrames(p_dec);
            break;
        }
        sched_yield();
    }
}

/*****************************************************************************
 * Parse and feed NALs from buffer (handles Annex-B and AVCC)
 *****************************************************************************/
static void FeedBuffer(decoder_t *p_dec, const uint8_t *p_buf, size_t i_buf, vlc_tick_t pts)
{
    if (!p_buf || i_buf == 0)
        return;

    bool b_annexb = is_annexb_nal(p_buf, i_buf);

    if (b_annexb)
    {
        size_t pos = 0;
        while (pos < i_buf)
        {
            size_t sc_offset = edge264mvc_find_start_code(p_buf + pos, i_buf - pos);
            if (sc_offset == i_buf - pos) break;
            pos += sc_offset;
            size_t sc_len = (pos + 2 < i_buf && p_buf[pos+2] == 1) ? 3 : 4;
            size_t nal_start = pos + sc_len;
            pos = nal_start;
            size_t next_sc = edge264mvc_find_start_code(p_buf + pos, i_buf - pos);
            size_t nal_len = next_sc;
            while (nal_len > 0 && p_buf[nal_start + nal_len - 1] == 0)
                nal_len--;
            if (nal_len > 0)
                SendNalWithRetry(p_dec, p_buf + nal_start, nal_len, pts);
        }
    }
    else
    {
        // AVCC length-prefixed
        size_t pos = 0;
        while (pos + 4 <= i_buf)
        {
            uint32_t nal_len = ((uint32_t)p_buf[pos] << 24) |
                               ((uint32_t)p_buf[pos+1] << 16) |
                               ((uint32_t)p_buf[pos+2] << 8) |
                               (uint32_t)p_buf[pos+3];
            pos += 4;
            if (pos + nal_len > i_buf) break;
            if (nal_len > 0)
                SendNalWithRetry(p_dec, p_buf + pos, nal_len, pts);
            pos += nal_len;
        }
    }
}

#ifdef __ANDROID__
/*****************************************************************************
 * Hybrid NVDEC (AMediaCodec) helpers
 *****************************************************************************/
static bool HwEnsureAnnexbCap(decoder_sys_t *p_sys, size_t need)
{
    if (p_sys->hw_annexb_cap >= need)
        return true;
    size_t new_cap = (need < 512 * 1024) ? 512 * 1024 : (need + 256 * 1024);
    uint8_t *p = realloc(p_sys->hw_annexb_buf, new_cap);
    if (!p)
        return false;
    p_sys->hw_annexb_buf = p;
    p_sys->hw_annexb_cap = new_cap;
    return true;
}

static bool HwLoadMediaNdk(HwMediaNdkApi *api)
{
    memset(api, 0, sizeof(*api));
    api->lib = dlopen("libmediandk.so", RTLD_LAZY);
    if (!api->lib)
        return false;

    #define LOAD_SYM(field, sym) do {         api->field = dlsym(api->lib, sym);         if (!api->field) { dlclose(api->lib); api->lib = NULL; return false; }     } while (0)

    LOAD_SYM(createDecoderByType, "AMediaCodec_createDecoderByType");
    LOAD_SYM(deleteCodec,         "AMediaCodec_delete");
    LOAD_SYM(configure,           "AMediaCodec_configure");
    LOAD_SYM(start,               "AMediaCodec_start");
    LOAD_SYM(stop,                "AMediaCodec_stop");
    LOAD_SYM(flush,               "AMediaCodec_flush");
    LOAD_SYM(dequeueInputBuffer,  "AMediaCodec_dequeueInputBuffer");
    LOAD_SYM(getInputBuffer,      "AMediaCodec_getInputBuffer");
    LOAD_SYM(queueInputBuffer,    "AMediaCodec_queueInputBuffer");
    LOAD_SYM(dequeueOutputBuffer, "AMediaCodec_dequeueOutputBuffer");
    LOAD_SYM(getOutputBuffer,     "AMediaCodec_getOutputBuffer");
    LOAD_SYM(releaseOutputBuffer, "AMediaCodec_releaseOutputBuffer");
    LOAD_SYM(getOutputFormat,     "AMediaCodec_getOutputFormat");
    LOAD_SYM(formatNew,           "AMediaFormat_new");
    LOAD_SYM(formatDelete,        "AMediaFormat_delete");
    LOAD_SYM(formatSetString,     "AMediaFormat_setString");
    LOAD_SYM(formatSetInt32,      "AMediaFormat_setInt32");
    LOAD_SYM(formatGetInt32,      "AMediaFormat_getInt32");
    #undef LOAD_SYM
    return true;
}

static void HwDestroy(decoder_t *p_dec)
{
    decoder_sys_t *p_sys = p_dec->p_sys;
    if (!p_sys)
        return;

    HwClearQueues(p_sys);

    if (p_sys->hw_codec)
    {
        p_sys->hw_api.stop(p_sys->hw_codec);
        p_sys->hw_api.deleteCodec(p_sys->hw_codec);
        p_sys->hw_codec = NULL;
    }
    for (int i = 0; i < HW_CACHE_CAP; i++)
    {
        free(p_sys->hw_cache[i].buf);
        p_sys->hw_cache[i].buf = NULL;
        p_sys->hw_cache[i].buf_cap = 0;
        p_sys->hw_cache[i].valid = false;
    }
    free(p_sys->hw_annexb_buf);
    p_sys->hw_annexb_buf = NULL;
    p_sys->hw_annexb_cap = 0;
    if (p_sys->hw_api.lib)
    {
        dlclose(p_sys->hw_api.lib);
        p_sys->hw_api.lib = NULL;
    }
    p_sys->b_hw_active = false;
    p_sys->b_hw_fmt_ready = false;
}

static bool HwInit(decoder_t *p_dec)
{
    decoder_sys_t *p_sys = p_dec->p_sys;
    if (!p_sys->b_hw_base_req)
        return false;

    if (!HwLoadMediaNdk(&p_sys->hw_api))
    {
        msg_Warn(p_dec, "VLC4MVC: libmediandk.so unavailable, using pure-CPU edge264-mvc");
        return false;
    }

    int init_w = p_dec->fmt_in.video.i_visible_width ? (int)p_dec->fmt_in.video.i_visible_width
                                                     : (int)p_dec->fmt_in.video.i_width;
    int init_h = p_dec->fmt_in.video.i_visible_height ? (int)p_dec->fmt_in.video.i_visible_height
                                                      : (int)p_dec->fmt_in.video.i_height;
    if (init_w <= 0 || init_h <= 0)
    {
        init_w = 1920;
        init_h = 1080;
    }

    p_sys->hw_codec = p_sys->hw_api.createDecoderByType("video/avc");
    if (!p_sys->hw_codec)
    {
        msg_Warn(p_dec, "VLC4MVC: AMediaCodec_createDecoderByType(video/avc) failed, using CPU");
        HwDestroy(p_dec);
        return false;
    }

    AMediaFormat *fmt = p_sys->hw_api.formatNew();
    if (!fmt)
    {
        HwDestroy(p_dec);
        return false;
    }
    p_sys->hw_api.formatSetString(fmt, "mime", "video/avc");
    p_sys->hw_api.formatSetInt32(fmt, "width", init_w);
    p_sys->hw_api.formatSetInt32(fmt, "height", init_h);
    p_sys->hw_api.formatSetInt32(fmt, "color-format", HW_COLOR_FORMAT_YUV420_FLEXIBLE);

    int32_t st = p_sys->hw_api.configure(p_sys->hw_codec, fmt, NULL, NULL, 0);
    p_sys->hw_api.formatDelete(fmt);
    if (st != 0)
    {
        msg_Warn(p_dec, "VLC4MVC: AMediaCodec_configure failed (%d), using CPU", st);
        HwDestroy(p_dec);
        return false;
    }

    st = p_sys->hw_api.start(p_sys->hw_codec);
    if (st != 0)
    {
        msg_Warn(p_dec, "VLC4MVC: AMediaCodec_start failed (%d), using CPU", st);
        HwDestroy(p_dec);
        return false;
    }

    p_sys->b_hw_active = true;
    p_sys->b_hw_fmt_ready = false;
    p_sys->hw_key_seq = 0;
    p_sys->hw_cache_seq = 0;
    msg_Info(p_dec, "VLC4MVC: Tier-2 Hybrid Hardware NVDEC Base-View enabled (%dx%d)", init_w, init_h);
    return true;
}

static void HwDisableWithFallback(decoder_t *p_dec, const char *reason)
{
    decoder_sys_t *p_sys = p_dec->p_sys;
    msg_Warn(p_dec, "VLC4MVC: Hybrid NVDEC disabled (%s) -> seamless CPU fallback", reason);
    // Flush any queued blocks in FIFO through CPU before tearing down
    while (p_sys->hw_fifo_count > 0)
    {
        HwFifoEntry *e = &p_sys->hw_fifo[p_sys->hw_fifo_head];
        edge264mvc_set_external_base_frame(p_sys->decoder, NULL, NULL, NULL, 0, 0, 0, 0, 0);
        if (e->p_block)
        {
            FeedBuffer(p_dec, e->p_block->p_buffer, e->p_block->i_buffer, e->pts);
            block_Release(e->p_block);
            e->p_block = NULL;
        }
        p_sys->hw_fifo_head = (p_sys->hw_fifo_head + 1) % HW_FIFO_CAP;
        p_sys->hw_fifo_count--;
        OutputFrames(p_dec);
    }
    HwDestroy(p_dec);
}

static void HwDrainOutputs(decoder_t *p_dec, int64_t timeout_us)
{
    decoder_sys_t *p_sys = p_dec->p_sys;
    if (!p_sys->b_hw_active || !p_sys->hw_codec)
        return;

    HwMediaCodecBufferInfo info;
    ssize_t oidx;
    while ((oidx = p_sys->hw_api.dequeueOutputBuffer(p_sys->hw_codec, &info, timeout_us)) >= 0 ||
           oidx == HW_AMEDIACODEC_INFO_OUTPUT_FORMAT_CHANGED)
    {
        timeout_us = 0;
        if (oidx == HW_AMEDIACODEC_INFO_OUTPUT_FORMAT_CHANGED)
        {
            AMediaFormat *ofmt = p_sys->hw_api.getOutputFormat(p_sys->hw_codec);
            if (ofmt)
            {
                int32_t w = 0, h = 0, stride = 0, slice_h = 0, cfmt = 0;
                int32_t cl = 0, ct = 0, cr = 0, cb = 0;
                p_sys->hw_api.formatGetInt32(ofmt, "width", &w);
                p_sys->hw_api.formatGetInt32(ofmt, "height", &h);
                p_sys->hw_api.formatGetInt32(ofmt, "stride", &stride);
                p_sys->hw_api.formatGetInt32(ofmt, "slice-height", &slice_h);
                p_sys->hw_api.formatGetInt32(ofmt, "color-format", &cfmt);
                if (stride <= 0) stride = w;
                if (slice_h <= 0) slice_h = h;

                int crop_w = w, crop_h = h;
                if (p_sys->hw_api.formatGetInt32(ofmt, "crop-left", &cl) &&
                    p_sys->hw_api.formatGetInt32(ofmt, "crop-top", &ct) &&
                    p_sys->hw_api.formatGetInt32(ofmt, "crop-right", &cr) &&
                    p_sys->hw_api.formatGetInt32(ofmt, "crop-bottom", &cb) &&
                    cr >= cl && cb >= ct)
                {
                    crop_w = cr - cl + 1;
                    crop_h = cb - ct + 1;
                }
                else
                {
                    cl = 0;
                    ct = 0;
                }

                p_sys->hw_w = w;
                p_sys->hw_h = h;
                p_sys->hw_stride = stride;
                p_sys->hw_slice_h = slice_h;
                p_sys->hw_color_fmt = cfmt;
                p_sys->hw_crop_l = cl;
                p_sys->hw_crop_t = ct;
                p_sys->hw_crop_w = crop_w;
                p_sys->hw_crop_h = crop_h;
                p_sys->hw_api.formatDelete(ofmt);

                if (cfmt != HW_COLOR_FORMAT_YUV420_SEMIPLANAR &&
                    cfmt != HW_COLOR_FORMAT_YUV420_PLANAR &&
                    cfmt != HW_COLOR_FORMAT_YUV420_FLEXIBLE)
                {
                    msg_Warn(p_dec, "VLC4MVC: unsupported NVDEC color_format=%d", cfmt);
                    HwDisableWithFallback(p_dec, "unsupported color format");
                    return;
                }
                p_sys->b_hw_fmt_ready = true;
                msg_Info(p_dec, "VLC4MVC: NVDEC format %dx%d (crop %dx%d+%d+%d) stride=%d slice_h=%d fmt=%d",
                         w, h, crop_w, crop_h, cl, ct, stride, slice_h, cfmt);
            }
        }
        else if (oidx >= 0)
        {
            if (info.size > 0 && p_sys->b_hw_fmt_ready)
            {
                size_t bsz = 0;
                uint8_t *obuf = p_sys->hw_api.getOutputBuffer(p_sys->hw_codec, (size_t)oidx, &bsz);
                if (obuf && (size_t)info.offset + (size_t)info.size <= bsz)
                {
                    int is_nv12 = (p_sys->hw_color_fmt == HW_COLOR_FORMAT_YUV420_PLANAR) ? 0 : 1;
                    int stride_y = p_sys->hw_stride;
                    int stride_c = is_nv12 ? stride_y : (stride_y / 2);
                    size_t plane_y_sz = (size_t)stride_y * (size_t)p_sys->hw_slice_h;
                    size_t need_sz = is_nv12
                        ? plane_y_sz + (size_t)stride_c * (size_t)((p_sys->hw_crop_t + p_sys->hw_crop_h + 1) / 2)
                        : plane_y_sz + (size_t)stride_c * (size_t)(p_sys->hw_slice_h / 2) * 2;

                    if ((size_t)info.size >= need_sz)
                    {
                        int slot = -1;
                        uint64_t oldest_seq = UINT64_MAX;
                        int oldest_slot = 0;
                        for (int i = 0; i < HW_CACHE_CAP; i++)
                        {
                            if (!p_sys->hw_cache[i].valid)
                            {
                                slot = i;
                                break;
                            }
                            if (p_sys->hw_cache[i].seq < oldest_seq)
                            {
                                oldest_seq = p_sys->hw_cache[i].seq;
                                oldest_slot = i;
                            }
                        }
                        if (slot < 0)
                            slot = oldest_slot;

                        HwCachedBase *cb = &p_sys->hw_cache[slot];
                        size_t copy_sz = (size_t)info.size;
                        if (cb->buf_cap < copy_sz)
                        {
                            uint8_t *nb = realloc(cb->buf, copy_sz);
                            if (nb)
                            {
                                cb->buf = nb;
                                cb->buf_cap = copy_sz;
                            }
                        }
                        if (cb->buf && cb->buf_cap >= copy_sz)
                        {
                            memcpy(cb->buf, obuf + info.offset, copy_sz);
                            cb->valid = true;
                            cb->hw_key = info.presentationTimeUs;
                            cb->seq = ++p_sys->hw_cache_seq;
                            cb->w = p_sys->hw_crop_w;
                            cb->h = p_sys->hw_crop_h;
                            cb->stride_y = stride_y;
                            cb->stride_c = stride_c;
                            cb->is_nv12 = is_nv12;
                            cb->y_off = (size_t)p_sys->hw_crop_t * (size_t)stride_y + (size_t)p_sys->hw_crop_l;
                            if (is_nv12)
                            {
                                cb->u_off = plane_y_sz + (size_t)(p_sys->hw_crop_t / 2) * (size_t)stride_c + (size_t)(p_sys->hw_crop_l & ~1);
                                cb->v_off = 0;
                            }
                            else
                            {
                                size_t c_plane = (size_t)stride_c * (size_t)(p_sys->hw_slice_h / 2);
                                cb->u_off = plane_y_sz + (size_t)(p_sys->hw_crop_t / 2) * (size_t)stride_c + (size_t)(p_sys->hw_crop_l / 2);
                                cb->v_off = plane_y_sz + c_plane + (size_t)(p_sys->hw_crop_t / 2) * (size_t)stride_c + (size_t)(p_sys->hw_crop_l / 2);
                            }
                        }
                    }
                }
            }
            p_sys->hw_api.releaseOutputBuffer(p_sys->hw_codec, (size_t)oidx, false);
            if (info.flags & HW_AMEDIACODEC_BUFFER_FLAG_END_OF_STREAM)
                break;
        }
    }
}

static int HwFindCachedBase(const decoder_sys_t *p_sys, int64_t hw_key)
{
    for (int i = 0; i < HW_CACHE_CAP; i++)
    {
        if (p_sys->hw_cache[i].valid && p_sys->hw_cache[i].hw_key == hw_key)
            return i;
    }
    return -1;
}

static bool HwIsKeyInFifo(const decoder_sys_t *p_sys, int64_t hw_key)
{
    for (int i = 0; i < p_sys->hw_fifo_count; i++)
    {
        int idx = (p_sys->hw_fifo_head + i) % HW_FIFO_CAP;
        if (p_sys->hw_fifo[idx].has_base_vcl && p_sys->hw_fifo[idx].hw_key == hw_key)
            return true;
    }
    return false;
}

static void HwPumpFifo(decoder_t *p_dec, bool force_flush)
{
    decoder_sys_t *p_sys = p_dec->p_sys;
    while (p_sys->hw_fifo_count > 0)
    {
        HwFifoEntry *front = &p_sys->hw_fifo[p_sys->hw_fifo_head];
        int slot = front->has_base_vcl ? HwFindCachedBase(p_sys, front->hw_key) : -1;

        if (front->has_base_vcl && slot < 0 && !force_flush && p_sys->hw_fifo_count < HW_FIFO_MAX_WAIT)
            break;

        if (slot >= 0)
        {
            HwCachedBase *cb = &p_sys->hw_cache[slot];
            const uint8_t *y = cb->buf + cb->y_off;
            const uint8_t *u = cb->buf + cb->u_off;
            const uint8_t *v = cb->is_nv12 ? NULL : (cb->buf + cb->v_off);
            edge264mvc_set_external_base_frame(p_sys->decoder, y, u, v,
                                               cb->w, cb->h, cb->stride_y, cb->stride_c, cb->is_nv12);
            p_sys->hw_injected_cnt++;
        }
        else
        {
            edge264mvc_set_external_base_frame(p_sys->decoder, NULL, NULL, NULL, 0, 0, 0, 0, 0);
            if (front->has_base_vcl)
                p_sys->hw_fallback_cnt++;
        }

        if (front->p_block)
        {
            FeedBuffer(p_dec, front->p_block->p_buffer, front->p_block->i_buffer, front->pts);
            block_Release(front->p_block);
            front->p_block = NULL;
        }
        edge264mvc_set_external_base_frame(p_sys->decoder, NULL, NULL, NULL, 0, 0, 0, 0, 0);
        if (slot >= 0)
            p_sys->hw_cache[slot].valid = false;

        p_sys->hw_fifo_head = (p_sys->hw_fifo_head + 1) % HW_FIFO_CAP;
        p_sys->hw_fifo_count--;

        OutputFrames(p_dec);
    }
}

static bool HwQueueAnnexB(decoder_t *p_dec, const uint8_t *data, size_t len, int64_t hw_key, uint32_t flags)
{
    decoder_sys_t *p_sys = p_dec->p_sys;
    if (!p_sys->b_hw_active || !p_sys->hw_codec)
        return false;

    for (int attempt = 0; attempt < 40; attempt++)
    {
        /* Fast path on attempt 0: feed NVDEC immediately BEFORE pumping FIFO so
         * NVDEC decodes the new Base frame in parallel with CPU View-1 work! */
        if (attempt > 0)
        {
            HwDrainOutputs(p_dec, 0);
            if (!p_sys->b_hw_active)
                return false;
            HwPumpFifo(p_dec, false);
        }

        ssize_t idx = p_sys->hw_api.dequeueInputBuffer(p_sys->hw_codec, (attempt == 0) ? 0 : 1000);
        if (idx >= 0)
        {
            size_t bsz = 0;
            uint8_t *ibuf = p_sys->hw_api.getInputBuffer(p_sys->hw_codec, (size_t)idx, &bsz);
            if (len > 0 && (!ibuf || len > bsz))
            {
                p_sys->hw_api.queueInputBuffer(p_sys->hw_codec, (size_t)idx, 0, 0, (uint64_t)hw_key, 0);
                return false;
            }
            if (len > 0)
                memcpy(ibuf, data, len);
            int32_t st = p_sys->hw_api.queueInputBuffer(p_sys->hw_codec, (size_t)idx, 0, len, (uint64_t)hw_key, flags);
            return (st == 0);
        }
    }
    return false;
}

/* Extract Base View NALs (types 1, 5, 7, 8) into Annex-B scratch buffer.
 * Returns total Annex-B bytes written; sets *p_has_vcl if type 1 or 5 found. */
static size_t HwExtractBaseAnnexB(decoder_sys_t *p_sys, const uint8_t *p_buf, size_t i_buf, bool *p_has_vcl)
{
    *p_has_vcl = false;
    if (!p_buf || i_buf == 0)
        return 0;

    if (!HwEnsureAnnexbCap(p_sys, i_buf + 4096))
        return 0;

    size_t out_pos = 0;
    bool b_annexb = is_annexb_nal(p_buf, i_buf);

    if (b_annexb)
    {
        size_t pos = 0;
        while (pos < i_buf)
        {
            size_t sc_off = edge264mvc_find_start_code(p_buf + pos, i_buf - pos);
            if (sc_off == i_buf - pos) break;
            pos += sc_off;
            size_t sc_len = (pos + 2 < i_buf && p_buf[pos+2] == 1) ? 3 : 4;
            size_t nal_start = pos + sc_len;
            pos = nal_start;
            size_t next_sc = edge264mvc_find_start_code(p_buf + pos, i_buf - pos);
            size_t nal_len = next_sc;
            while (nal_len > 0 && p_buf[nal_start + nal_len - 1] == 0)
                nal_len--;
            if (nal_len > 0)
            {
                uint8_t nt = p_buf[nal_start] & 0x1f;
                if (nt == 1 || nt == 5 || nt == 7 || nt == 8)
                {
                    if (nt == 1 || nt == 5) *p_has_vcl = true;
                    if (!HwEnsureAnnexbCap(p_sys, out_pos + 4 + nal_len))
                        return 0;
                    p_sys->hw_annexb_buf[out_pos++] = 0;
                    p_sys->hw_annexb_buf[out_pos++] = 0;
                    p_sys->hw_annexb_buf[out_pos++] = 0;
                    p_sys->hw_annexb_buf[out_pos++] = 1;
                    memcpy(p_sys->hw_annexb_buf + out_pos, p_buf + nal_start, nal_len);
                    out_pos += nal_len;
                }
            }
        }
    }
    else
    {
        size_t pos = 0;
        while (pos + 4 <= i_buf)
        {
            uint32_t nal_len = ((uint32_t)p_buf[pos] << 24) |
                               ((uint32_t)p_buf[pos+1] << 16) |
                               ((uint32_t)p_buf[pos+2] << 8) |
                               (uint32_t)p_buf[pos+3];
            pos += 4;
            if (pos + nal_len > i_buf) break;
            if (nal_len > 0)
            {
                uint8_t nt = p_buf[pos] & 0x1f;
                if (nt == 1 || nt == 5 || nt == 7 || nt == 8)
                {
                    if (nt == 1 || nt == 5) *p_has_vcl = true;
                    if (!HwEnsureAnnexbCap(p_sys, out_pos + 4 + nal_len))
                        return 0;
                    p_sys->hw_annexb_buf[out_pos++] = 0;
                    p_sys->hw_annexb_buf[out_pos++] = 0;
                    p_sys->hw_annexb_buf[out_pos++] = 0;
                    p_sys->hw_annexb_buf[out_pos++] = 1;
                    memcpy(p_sys->hw_annexb_buf + out_pos, p_buf + pos, nal_len);
                    out_pos += nal_len;
                }
            }
            pos += nal_len;
        }
    }
    return out_pos;
}
#endif

/*****************************************************************************
 * Feed extradata (AVCDecoderConfigurationRecord / SPS / PPS / Subset SPS)
 *****************************************************************************/
static void FeedExtraData(decoder_t *p_dec, const uint8_t *extra, size_t extra_sz)
{
    if (!extra || extra_sz == 0)
        return;

#ifdef __ANDROID__
    decoder_sys_t *p_sys = p_dec->p_sys;
    size_t hw_csd_len = 0;
    if (p_sys && p_sys->b_hw_active)
        HwEnsureAnnexbCap(p_sys, extra_sz + 1024);
#endif

    size_t off = 0;
    if (extra_sz >= 7 && extra[0] == 1) // AVCDecoderConfigurationRecord
    {
        off = 5;
        if (off < extra_sz)
        {
            int num_sps = extra[off++] & 0x1f;
            for (int i = 0; i < num_sps && off + 2 <= extra_sz; i++)
            {
                uint16_t len = ((uint16_t)extra[off] << 8) | extra[off+1];
                off += 2;
                if (off + len <= extra_sz)
                {
                    SendNalWithRetry(p_dec, extra + off, len, VLC_TICK_INVALID);
#ifdef __ANDROID__
                    if (p_sys && p_sys->b_hw_active && HwEnsureAnnexbCap(p_sys, hw_csd_len + 4 + len))
                    {
                        p_sys->hw_annexb_buf[hw_csd_len++] = 0;
                        p_sys->hw_annexb_buf[hw_csd_len++] = 0;
                        p_sys->hw_annexb_buf[hw_csd_len++] = 0;
                        p_sys->hw_annexb_buf[hw_csd_len++] = 1;
                        memcpy(p_sys->hw_annexb_buf + hw_csd_len, extra + off, len);
                        hw_csd_len += len;
                    }
#endif
                }
                off += len;
            }
        }
        if (off < extra_sz)
        {
            int num_pps = extra[off++];
            for (int i = 0; i < num_pps && off + 2 <= extra_sz; i++)
            {
                uint16_t len = ((uint16_t)extra[off] << 8) | extra[off+1];
                off += 2;
                if (off + len <= extra_sz)
                {
                    SendNalWithRetry(p_dec, extra + off, len, VLC_TICK_INVALID);
#ifdef __ANDROID__
                    if (p_sys && p_sys->b_hw_active && HwEnsureAnnexbCap(p_sys, hw_csd_len + 4 + len))
                    {
                        p_sys->hw_annexb_buf[hw_csd_len++] = 0;
                        p_sys->hw_annexb_buf[hw_csd_len++] = 0;
                        p_sys->hw_annexb_buf[hw_csd_len++] = 0;
                        p_sys->hw_annexb_buf[hw_csd_len++] = 1;
                        memcpy(p_sys->hw_annexb_buf + hw_csd_len, extra + off, len);
                        hw_csd_len += len;
                    }
#endif
                }
                off += len;
            }
        }
    }

#ifdef __ANDROID__
    if (p_sys && p_sys->b_hw_active && hw_csd_len > 0)
    {
        if (!HwQueueAnnexB(p_dec, p_sys->hw_annexb_buf, hw_csd_len, 0, HW_AMEDIACODEC_BUFFER_FLAG_CODEC_CONFIG))
            HwDisableWithFallback(p_dec, "CSD queue failed");
    }
#endif

    // Scan for mvcC box in extradata to send Subset SPS (NAL 15) and Dependent PPS
    while (off + 8 <= extra_sz)
    {
        if (extra[off] == 'm' && extra[off+1] == 'v' && extra[off+2] == 'c' && extra[off+3] == 'C')
        {
            off += 4;
            if (off + 6 <= extra_sz)
            {
                off += 5; // move to numOfSequenceParameterSetExt
                int num_sps_ext = extra[off++] & 0x3f;
                for (int i = 0; i < num_sps_ext && off + 2 <= extra_sz; i++)
                {
                    uint16_t len = ((uint16_t)extra[off] << 8) | extra[off+1];
                    off += 2;
                    if (off + len <= extra_sz)
                        SendNalWithRetry(p_dec, extra + off, len, VLC_TICK_INVALID);
                    off += len;
                }
                if (off < extra_sz)
                {
                    int num_pps_ext = extra[off++];
                    for (int i = 0; i < num_pps_ext && off + 2 <= extra_sz; i++)
                    {
                        uint16_t len = ((uint16_t)extra[off] << 8) | extra[off+1];
                        off += 2;
                        if (off + len <= extra_sz)
                            SendNalWithRetry(p_dec, extra + off, len, VLC_TICK_INVALID);
                        off += len;
                    }
                }
            }
            break;
        }
        off++;
    }
}

/*****************************************************************************
 * Decode: process an incoming block
 *****************************************************************************/
static int Decode(decoder_t *p_dec, block_t *p_block)
{
    decoder_sys_t *p_sys = p_dec ? p_dec->p_sys : NULL;
    if (!p_sys || !p_sys->decoder)
    {
        if (p_block) block_Release(p_block);
        return VLCDEC_SUCCESS;
    }

    if (!p_block)
    {
        // Drain pipeline
        if (!p_sys->b_draining)
        {
            p_sys->b_draining = true;
#ifdef __ANDROID__
            if (p_sys->b_hw_active && p_sys->hw_codec)
            {
                HwQueueAnnexB(p_dec, NULL, 0, 0, HW_AMEDIACODEC_BUFFER_FLAG_END_OF_STREAM);
                for (int w = 0; w < 60 && p_sys->b_hw_active && p_sys->hw_fifo_count > 0; w++)
                {
                    HwDrainOutputs(p_dec, 5000);
                    if (p_sys->b_hw_active)
                        HwPumpFifo(p_dec, false);
                }
                if (p_sys->b_hw_active)
                    HwPumpFifo(p_dec, true);
            }
#endif
            edge264mvc_send_end(p_sys->decoder);
            OutputFrames(p_dec);
        }
        return VLCDEC_SUCCESS;
    }

    p_sys->b_draining = false;

    if (!p_sys->b_extradata_fed)
    {
        p_sys->b_extradata_fed = true;
        if (p_dec->fmt_in.i_extra > 0 && p_dec->fmt_in.p_extra)
        {
            FeedExtraData(p_dec, (const uint8_t *)p_dec->fmt_in.p_extra, p_dec->fmt_in.i_extra);
        }
    }

    if (p_block->i_flags & BLOCK_FLAG_DISCONTINUITY)
        FlushDecoder(p_dec);

    if (p_block->i_flags & BLOCK_FLAG_CORRUPTED)
    {
        block_Release(p_block);
        return VLCDEC_SUCCESS;
    }

    vlc_tick_t pts = (p_block->i_pts > VLC_TICK_INVALID) ? p_block->i_pts : p_block->i_dts;

#ifdef __ANDROID__
    if (p_sys->b_hw_active && p_sys->hw_codec)
    {
        bool has_base_vcl = false;
        size_t base_len = HwExtractBaseAnnexB(p_sys, p_block->p_buffer, p_block->i_buffer, &has_base_vcl);
        int64_t hw_key = 0;

        if (base_len > 0)
        {
            if (!has_base_vcl)
            {
                /* Inline SPS/PPS without a slice: mark CODEC_CONFIG so OMX does not push ts into reorder queue */
                HwQueueAnnexB(p_dec, p_sys->hw_annexb_buf, base_len, 0, HW_AMEDIACODEC_BUFFER_FLAG_CODEC_CONFIG);
            }
            else if (p_block->i_pts > VLC_TICK_INVALID && !HwIsKeyInFifo(p_sys, (int64_t)p_block->i_pts))
            {
                /* MUST pass real display-order PTS: OMX.Nvidia.h264.decode sorts presentationTimeUs ascending! */
                hw_key = (int64_t)p_block->i_pts;
                if (!HwQueueAnnexB(p_dec, p_sys->hw_annexb_buf, base_len, hw_key, 0))
                {
                    has_base_vcl = false;
                }
            }
            else
            {
                /* Missing or duplicate display-order PTS -> cannot safely keep OMX DPB & ts-sort in sync */
                HwDisableWithFallback(p_dec, "missing or duplicate display-order PTS");
                has_base_vcl = false;
            }
        }

        if (p_sys->b_hw_active)
        {
            if (p_sys->hw_fifo_count >= HW_FIFO_CAP)
            {
                HwDrainOutputs(p_dec, 5000);
                if (p_sys->b_hw_active)
                    HwPumpFifo(p_dec, false);
            }
        }

        if (p_sys->b_hw_active)
        {
            HwFifoEntry *e = &p_sys->hw_fifo[p_sys->hw_fifo_tail];
            e->p_block = p_block;
            e->pts = pts;
            e->hw_key = hw_key;
            e->has_base_vcl = has_base_vcl;
            p_sys->hw_fifo_tail = (p_sys->hw_fifo_tail + 1) % HW_FIFO_CAP;
            p_sys->hw_fifo_count++;

            HwDrainOutputs(p_dec, 0);
            if (p_sys->b_hw_active)
                HwPumpFifo(p_dec, false);
            return VLCDEC_SUCCESS;
        }
    }
#endif

    FeedBuffer(p_dec, p_block->p_buffer, p_block->i_buffer, pts);
    OutputFrames(p_dec);

    block_Release(p_block);
    return VLCDEC_SUCCESS;
}

/*****************************************************************************
 * OpenDecoder: initialize decoder
 *****************************************************************************/
static int OpenDecoder(vlc_object_t *p_this)
{
    decoder_t *p_dec = (decoder_t *)p_this;

    if (p_dec->fmt_in.i_codec != VLC_CODEC_H264 &&
        p_dec->fmt_in.i_codec != VLC_FOURCC('a','v','c','1'))
    {
        return VLC_EGENERIC;
    }

    decoder_sys_t *p_sys = vlc_obj_malloc(p_this, sizeof(*p_sys));
    if (!p_sys)
        return VLC_ENOMEM;

    memset(p_sys, 0, sizeof(*p_sys));
    p_sys->i_output_mode = var_InheritInteger(p_this, "vlc4mvc-output");
    p_sys->b_swap_eyes = var_InheritBool(p_this, "vlc4mvc-swap-eyes");
    p_sys->i_out_mv_mode = (video_multiview_mode_t)-1;
    p_sys->b_seen_mvc = false;
#ifdef __ANDROID__
    p_sys->b_hw_base_req = var_InheritBool(p_this, "vlc4mvc-hw-base");
#endif

    Edge264MvcSettings settings;
    edge264mvc_default_settings(&settings);
    int threads = var_InheritInteger(p_this, "vlc4mvc-threads");
    if (threads > 0)
        settings.n_threads = threads;
    else
        settings.n_threads = 0; // Auto-scale across cores

    if (edge264mvc_open(&p_sys->decoder, &settings) != EDGE264MVC_OK)
    {
        msg_Err(p_dec, "Failed to initialize edge264-mvc decoder");
        return VLC_EGENERIC;
    }

    p_dec->fmt_out.i_codec = VLC_CODEC_I420;
    p_dec->pf_decode = Decode;
    p_dec->pf_flush  = FlushDecoder;
    p_dec->p_sys     = p_sys;

#ifdef __ANDROID__
    HwInit(p_dec);
#endif

#ifdef __ANDROID__
    {
        char mode_buf[8];
        snprintf(mode_buf, sizeof(mode_buf), "%d", p_sys->i_output_mode);
        setenv("VLC4MVC_ACTIVE_MODE", mode_buf, 1);
        setenv("VLC4MVC_ACTIVE", (p_sys->b_seen_mvc && p_sys->i_output_mode >= 0 && p_sys->i_output_mode <= 5) ? "1" : "0", 1);
    }
#endif
#ifdef _WIN32
    {
        char mode_buf[8];
        snprintf(mode_buf, sizeof(mode_buf), "%d", p_sys->i_output_mode);
        SetEnvironmentVariableA("VLC4MVC_ACTIVE_MODE", mode_buf);
        SetEnvironmentVariableA("VLC4MVC_ACTIVE", (p_sys->b_seen_mvc && p_sys->i_output_mode != 6 && p_sys->i_output_mode != 7) ? "1" : "0");
    }
#endif
    msg_Info(p_dec, "VLC4MVC decoder opened (mode: %d, mvc_extradata: %s, hw_base: %s)",
             p_sys->i_output_mode,
             p_sys->b_seen_mvc ? "yes" : "pending",
#ifdef __ANDROID__
             p_sys->b_hw_active ? "NVDEC" : "CPU"
#else
             "CPU"
#endif
    );
    return VLC_SUCCESS;
}

/*****************************************************************************
 * CloseDecoder: free resources
 *****************************************************************************/
static void CloseDecoder(vlc_object_t *p_this)
{
    decoder_t *p_dec = (decoder_t *)p_this;
    decoder_sys_t *p_sys = p_dec ? p_dec->p_sys : NULL;

    if (p_sys)
    {
#ifdef __ANDROID__
        if (p_sys->b_hw_active || p_sys->hw_injected_cnt > 0)
            msg_Info(p_dec, "VLC4MVC Hybrid NVDEC stats: hw_injected=%llu sw_fallback=%llu",
                     (unsigned long long)p_sys->hw_injected_cnt,
                     (unsigned long long)p_sys->hw_fallback_cnt);
        HwDestroy(p_dec);
        setenv("VLC4MVC_ACTIVE", "0", 1);
#endif
#ifdef _WIN32
        SetEnvironmentVariableA("VLC4MVC_ACTIVE", "0");
#endif
        if (p_sys->decoder)
            edge264mvc_close(&p_sys->decoder);
        p_dec->p_sys = NULL;
    }
}
