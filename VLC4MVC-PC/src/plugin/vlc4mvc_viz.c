/*****************************************************************************
 * vlc4mvc_viz.c: Zero-latency real-time PCM FFT audio visualizer tap for VLC
 * Shared between VLC4MVC-PC (Windows x64 DLL) and VLC4MVC (Android TV ARM64)
 *
 * Passes audio blocks straight through bit-for-bit unmodified while publishing
 * a lock-free 48-band log spectrum + 64-sample waveform + 4-band RMS energy.
 *****************************************************************************/

#ifdef HAVE_CONFIG_H
# include "config.h"
#endif

#include <vlc_common.h>
#include <vlc_aout.h>
#include <vlc_filter.h>
#include <vlc_plugin.h>

#include <math.h>
#include <stdint.h>
#include <string.h>

#ifdef __ANDROID__
# include <jni.h>
#endif

#ifndef M_PI
# define M_PI 3.14159265358979323846
#endif

#define VIZ_FFT_N   512
#define VIZ_BANDS   48
#define VIZ_WAVE    64
#define VIZ_LEVELS  4

typedef struct {
    float    bands[VIZ_BANDS];
    float    wave[VIZ_WAVE];
    float    levels[VIZ_LEVELS]; /* [rms, bass, mid, high] */
    uint32_t sample_rate;
    uint32_t channels;
    uint32_t seq;
} VizSnapshot;

/* Double-buffered lock-free snapshot shared across audio & UI threads */
static VizSnapshot g_snaps[2];
static volatile int g_active_idx = 0;
static volatile uint32_t g_seq = 0;
static volatile int g_filter_open = 0;

struct filter_sys_t {
    float    ring[VIZ_FFT_N];
    int      ring_pos;
    int      samples_since_fft;
    float    hann[VIZ_FFT_N];
    float    re[VIZ_FFT_N];
    float    im[VIZ_FFT_N];
    float    smooth_bands[VIZ_BANDS];
    float    smooth_levels[VIZ_LEVELS];
    int      band_lo[VIZ_BANDS];
    int      band_hi[VIZ_BANDS];
    unsigned rate;
    unsigned channels;
};

static int      OpenViz(vlc_object_t *);
static void     CloseViz(vlc_object_t *);
static block_t *ProcessViz(filter_t *, block_t *);

vlc_module_begin()
    set_shortname("vlc4mvc_viz")
    set_description(N_("VLC4MVC Real-Time Audio FFT Visualizer Tap"))
    set_category(CAT_AUDIO)
    set_subcategory(SUBCAT_AUDIO_VISUAL)
    set_capability("visualization", 0)
    add_shortcut("vlc4mvc_viz")
    set_callbacks(OpenViz, CloseViz)
vlc_module_end()

static void BuildBandEdges(filter_sys_t *sys, unsigned rate)
{
    if (rate < 8000) rate = 44100;
    const float f_min = 32.0f;
    float f_max = (float)rate * 0.44f;
    if (f_max > 16500.0f) f_max = 16500.0f;
    const float bin_hz = (float)rate / (float)VIZ_FFT_N;
    const int max_bin = (VIZ_FFT_N / 2) - 1;

    for (int b = 0; b < VIZ_BANDS; b++)
    {
        float t0 = (float)b / (float)VIZ_BANDS;
        float t1 = (float)(b + 1) / (float)VIZ_BANDS;
        float f0 = f_min * powf(f_max / f_min, t0);
        float f1 = f_min * powf(f_max / f_min, t1);
        int lo = (int)floorf(f0 / bin_hz);
        int hi = (int)ceilf(f1 / bin_hz);
        if (lo < 1) lo = 1;
        if (hi < lo) hi = lo;
        if (lo > max_bin) lo = max_bin;
        if (hi > max_bin) hi = max_bin;
        sys->band_lo[b] = lo;
        sys->band_hi[b] = hi;
    }
}

/* In-place Radix-2 Cooley-Tukey FFT (N = 512) */
static void ComputeFft512(float *re, float *im)
{
    const int n = VIZ_FFT_N;
    int j = 0;
    for (int i = 1; i < n; i++)
    {
        int bit = n >> 1;
        for (; j & bit; bit >>= 1)
            j ^= bit;
        j ^= bit;
        if (i < j)
        {
            float tr = re[i]; re[i] = re[j]; re[j] = tr;
            float ti = im[i]; im[i] = im[j]; im[j] = ti;
        }
    }

    for (int len = 2; len <= n; len <<= 1)
    {
        float ang = -2.0f * (float)M_PI / (float)len;
        float wlen_r = cosf(ang);
        float wlen_i = sinf(ang);
        int half = len >> 1;
        for (int i = 0; i < n; i += len)
        {
            float wr = 1.0f, wi = 0.0f;
            for (int k = 0; k < half; k++)
            {
                int u = i + k;
                int v = u + half;
                float vr = re[v] * wr - im[v] * wi;
                float vi = re[v] * wi + im[v] * wr;
                re[v] = re[u] - vr;
                im[v] = im[u] - vi;
                re[u] += vr;
                im[u] += vi;
                float nwr = wr * wlen_r - wi * wlen_i;
                wi = wr * wlen_i + wi * wlen_r;
                wr = nwr;
            }
        }
    }
}

static void PublishFrame(filter_sys_t *sys)
{
    /* Copy ordered ring buffer into Hann-windowed FFT input */
    float sum_sq = 0.0f;
    int pos = sys->ring_pos;
    for (int i = 0; i < VIZ_FFT_N; i++)
    {
        float s = sys->ring[(pos + i) & (VIZ_FFT_N - 1)];
        sum_sq += s * s;
        sys->re[i] = s * sys->hann[i];
        sys->im[i] = 0.0f;
    }

    ComputeFft512(sys->re, sys->im);

    float mag[VIZ_FFT_N / 2];
    const float norm = 2.0f / (float)VIZ_FFT_N;
    for (int k = 0; k < VIZ_FFT_N / 2; k++)
    {
        float m = sqrtf(sys->re[k] * sys->re[k] + sys->im[k] * sys->im[k]) * norm;
        mag[k] = m;
    }

    int write_idx = 1 - g_active_idx;
    VizSnapshot *dst = &g_snaps[write_idx];

    float bass = 0.0f, mid = 0.0f, high = 0.0f;
    int nb = 0, nm = 0, nh = 0;

    for (int b = 0; b < VIZ_BANDS; b++)
    {
        float peak = 0.0f;
        for (int k = sys->band_lo[b]; k <= sys->band_hi[b]; k++)
        {
            if (mag[k] > peak) peak = mag[k];
        }
        /* Gentle high-frequency tilt so treble stays visually lively like cinema analyzers */
        float tilt = 1.0f + 0.85f * ((float)b / (float)(VIZ_BANDS - 1));
        float db = 20.0f * log10f(peak * tilt + 1e-6f);
        float val = (db + 58.0f) / 54.0f;
        if (val < 0.0f) val = 0.0f;
        if (val > 1.0f) val = 1.0f;

        /* Fast attack, smooth decay */
        float prev = sys->smooth_bands[b];
        float sm = (val > prev) ? (prev * 0.25f + val * 0.75f) : (prev * 0.78f + val * 0.22f);
        sys->smooth_bands[b] = sm;
        dst->bands[b] = sm;

        if (b < 10)      { bass += sm; nb++; }
        else if (b < 30) { mid  += sm; nm++; }
        else             { high += sm; nh++; }
    }

    float rms = sqrtf(sum_sq / (float)VIZ_FFT_N);
    float rms_norm = rms * 2.8f;
    if (rms_norm > 1.0f) rms_norm = 1.0f;

    float lv[4] = {
        rms_norm,
        nb ? (bass / (float)nb) : 0.0f,
        nm ? (mid  / (float)nm) : 0.0f,
        nh ? (high / (float)nh) : 0.0f
    };
    for (int i = 0; i < 4; i++)
    {
        float prev = sys->smooth_levels[i];
        float sm = (lv[i] > prev) ? (prev * 0.30f + lv[i] * 0.70f) : (prev * 0.80f + lv[i] * 0.20f);
        sys->smooth_levels[i] = sm;
        dst->levels[i] = sm;
    }

    /* Downsample 512 ring -> 64 waveform samples */
    for (int w = 0; w < VIZ_WAVE; w++)
    {
        int idx = (pos + w * (VIZ_FFT_N / VIZ_WAVE)) & (VIZ_FFT_N - 1);
        float s = sys->ring[idx];
        if (s > 1.0f) s = 1.0f;
        if (s < -1.0f) s = -1.0f;
        dst->wave[w] = s;
    }

    dst->sample_rate = sys->rate;
    dst->channels = sys->channels;
    uint32_t next_seq = g_seq + 1;
    dst->seq = next_seq;

    __sync_synchronize();
    g_active_idx = write_idx;
    g_seq = next_seq;
}

static int OpenViz(vlc_object_t *p_this)
{
    filter_t *p_filter = (filter_t *)p_this;
    vlc_fourcc_t fmt = p_filter->fmt_in.audio.i_format;

    if (fmt != VLC_CODEC_FL32 && fmt != VLC_CODEC_S16N &&
        fmt != VLC_CODEC_S32N && fmt != VLC_CODEC_FL64)
    {
        /* Request float32 PCM if format isn't one of our supported PCM layouts */
        if (!AOUT_FMT_LINEAR(&p_filter->fmt_in.audio))
            return VLC_EGENERIC;
        p_filter->fmt_in.audio.i_format = VLC_CODEC_FL32;
        p_filter->fmt_out.audio = p_filter->fmt_in.audio;
    }
    else
    {
        p_filter->fmt_out.audio = p_filter->fmt_in.audio;
    }

    filter_sys_t *sys = (filter_sys_t *)calloc(1, sizeof(*sys));
    if (!sys)
        return VLC_ENOMEM;

    sys->rate = p_filter->fmt_in.audio.i_rate ? p_filter->fmt_in.audio.i_rate : 48000;
    sys->channels = aout_FormatNbChannels(&p_filter->fmt_in.audio);
    if (sys->channels == 0) sys->channels = 2;

    for (int i = 0; i < VIZ_FFT_N; i++)
        sys->hann[i] = 0.5f * (1.0f - cosf(2.0f * (float)M_PI * (float)i / (float)(VIZ_FFT_N - 1)));
    BuildBandEdges(sys, sys->rate);

    p_filter->p_sys = sys;
    p_filter->pf_audio_filter = ProcessViz;
    g_filter_open = 1;
    msg_Info(p_filter, "VLC4MVC Viz FFT tap active (%u Hz, %u ch, fmt=%4.4s)",
             sys->rate, sys->channels, (const char *)&p_filter->fmt_in.audio.i_format);
    return VLC_SUCCESS;
}

static void CloseViz(vlc_object_t *p_this)
{
    filter_t *p_filter = (filter_t *)p_this;
    g_filter_open = 0;
    if (p_filter && p_filter->p_sys)
    {
        free(p_filter->p_sys);
        p_filter->p_sys = NULL;
    }
}

static block_t *ProcessViz(filter_t *p_filter, block_t *p_block)
{
    if (!p_block || !p_block->p_buffer || !p_block->i_nb_samples)
        return p_block;

    filter_sys_t *sys = p_filter->p_sys;
    if (!sys)
        return p_block;

    unsigned ch = sys->channels ? sys->channels : 2;
    unsigned n = p_block->i_nb_samples;
    vlc_fourcc_t fmt = p_filter->fmt_in.audio.i_format;
    const float inv_ch = 1.0f / (float)ch;

    if (fmt == VLC_CODEC_FL32)
    {
        const float *src = (const float *)p_block->p_buffer;
        for (unsigned i = 0; i < n; i++)
        {
            float sum = 0.0f;
            for (unsigned c = 0; c < ch; c++) sum += src[i * ch + c];
            sys->ring[sys->ring_pos] = sum * inv_ch;
            sys->ring_pos = (sys->ring_pos + 1) & (VIZ_FFT_N - 1);
        }
    }
    else if (fmt == VLC_CODEC_S16N)
    {
        const int16_t *src = (const int16_t *)p_block->p_buffer;
        const float scale = inv_ch / 32768.0f;
        for (unsigned i = 0; i < n; i++)
        {
            float sum = 0.0f;
            for (unsigned c = 0; c < ch; c++) sum += (float)src[i * ch + c];
            sys->ring[sys->ring_pos] = sum * scale;
            sys->ring_pos = (sys->ring_pos + 1) & (VIZ_FFT_N - 1);
        }
    }
    else if (fmt == VLC_CODEC_S32N)
    {
        const int32_t *src = (const int32_t *)p_block->p_buffer;
        const float scale = inv_ch / 2147483648.0f;
        for (unsigned i = 0; i < n; i++)
        {
            float sum = 0.0f;
            for (unsigned c = 0; c < ch; c++) sum += (float)src[i * ch + c];
            sys->ring[sys->ring_pos] = sum * scale;
            sys->ring_pos = (sys->ring_pos + 1) & (VIZ_FFT_N - 1);
        }
    }
    else if (fmt == VLC_CODEC_FL64)
    {
        const double *src = (const double *)p_block->p_buffer;
        for (unsigned i = 0; i < n; i++)
        {
            double sum = 0.0;
            for (unsigned c = 0; c < ch; c++) sum += src[i * ch + c];
            sys->ring[sys->ring_pos] = (float)(sum * (double)inv_ch);
            sys->ring_pos = (sys->ring_pos + 1) & (VIZ_FFT_N - 1);
        }
    }

    sys->samples_since_fft += (int)n;
    if (sys->samples_since_fft >= 256)
    {
        sys->samples_since_fft = 0;
        PublishFrame(sys);
    }

    /* Pass original PCM block straight through untouched */
    return p_block;
}

/*****************************************************************************
 * Lock-free Snapshot Accessors (Windows DLL export + Android JNI export)
 *****************************************************************************/
#ifdef _WIN32
__declspec(dllexport)
#else
__attribute__((visibility("default")))
#endif
int vlc4mvc_viz_get_snapshot(float *bands48, float *wave64, float *levels4, uint32_t *seq_out);

#ifdef _WIN32
__declspec(dllexport)
#else
__attribute__((visibility("default")))
#endif
int vlc4mvc_viz_get_snapshot(float *bands48, float *wave64, float *levels4, uint32_t *seq_out)
{
    if (!g_filter_open || g_seq == 0)
        return 0;

    int idx = g_active_idx;
    __sync_synchronize();
    const VizSnapshot *src = &g_snaps[idx];
    if (bands48) memcpy(bands48, src->bands, sizeof(float) * VIZ_BANDS);
    if (wave64)  memcpy(wave64,  src->wave,  sizeof(float) * VIZ_WAVE);
    if (levels4) memcpy(levels4, src->levels, sizeof(float) * VIZ_LEVELS);
    if (seq_out) *seq_out = src->seq;
    return 1;
}

#ifdef __ANDROID__
JNIEXPORT jint JNICALL
Java_org_videolan_television_ui_audioplayer_ObsidianVisualizerView_nativeGetVizSnapshot(
    JNIEnv *env, jclass cls,
    jfloatArray bandsOut, jfloatArray waveOut, jfloatArray levelsOut);

JNIEXPORT jint JNICALL __attribute__((visibility("default"))) __attribute__((used))
Java_org_videolan_television_ui_audioplayer_ObsidianVisualizerView_nativeGetVizSnapshot(
    JNIEnv *env, jclass cls,
    jfloatArray bandsOut, jfloatArray waveOut, jfloatArray levelsOut)
{
    (void)cls;
    if (!g_filter_open || g_seq == 0)
        return 0;

    int idx = g_active_idx;
    __sync_synchronize();
    const VizSnapshot *src = &g_snaps[idx];

    if (bandsOut && (*env)->GetArrayLength(env, bandsOut) >= VIZ_BANDS)
        (*env)->SetFloatArrayRegion(env, bandsOut, 0, VIZ_BANDS, src->bands);
    if (waveOut && (*env)->GetArrayLength(env, waveOut) >= VIZ_WAVE)
        (*env)->SetFloatArrayRegion(env, waveOut, 0, VIZ_WAVE, src->wave);
    if (levelsOut && (*env)->GetArrayLength(env, levelsOut) >= VIZ_LEVELS)
        (*env)->SetFloatArrayRegion(env, levelsOut, 0, VIZ_LEVELS, src->levels);
    return (jint)src->seq;
}
#endif
