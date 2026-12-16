package org.videolan.television.ui.audioplayer

import android.content.Context
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.LinearGradient
import android.graphics.Paint
import android.graphics.Path
import android.graphics.RadialGradient
import android.graphics.Rect
import android.graphics.RectF
import android.graphics.Shader
import android.graphics.Typeface
import android.util.AttributeSet
import android.view.View
import org.videolan.libvlc.LibVLC
import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.max
import kotlin.math.min
import kotlin.math.sin

/**
 * 60fps real-time Obsidian Cinema FFT Audio Visualizer for Android TV.
 * - For PCM tracks (FLAC, MP3, WAV, AAC, DSF, etc.): renders live 48-band Spectrum,
 *   64-pt Waveform, or Orbital FFT from native libvlc vlc4mvc_viz via JNI.
 * - For HDMI Bitstream Passthrough tracks (Dolby TrueHD Atmos / DTS-HD MA .mka):
 *   automatically renders the centered album art centerpiece with a slow-breathing
 *   cyan/indigo aura and an HDMI BITSTREAM PASSTHROUGH status pill.
 */
class ObsidianVisualizerView @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null,
    defStyleAttr: Int = 0
) : View(context, attrs, defStyleAttr) {

    enum class Style(val label: String) {
        SPECTRUM("Spectrum"),
        WAVEFORM("Waveform"),
        ORBITAL("Orbital"),
        OFF("Off");

        fun next(): Style = values()[(ordinal + 1) % values().size]
    }

    var style: Style = Style.SPECTRUM
        set(value) {
            field = value
            invalidate()
        }

    var isPlayingAudio: Boolean = false
        set(value) {
            field = value
            if (!value) staleFrames = 0
            if (value && isAttachedToWindow) postInvalidateOnAnimation()
        }

    var coverBitmap: Bitmap? = null
        set(value) {
            field = value
            invalidate()
        }

    var bitstreamLabel: String = "HDMI BITSTREAM PASSTHROUGH"
        set(value) {
            field = value
            invalidate()
        }

    var onBitstreamModeChanged: ((Boolean) -> Unit)? = null

    var isBitstreamActive: Boolean = false
        private set

    fun resetStreamState() {
        lastSeq = -1
        staleFrames = 0
        setBitstreamActive(false)
        invalidate()
    }

    private fun setBitstreamActive(active: Boolean) {
        if (isBitstreamActive != active) {
            isBitstreamActive = active
            onBitstreamModeChanged?.invoke(active)
        }
    }

    private val rawBands = FloatArray(BAND_COUNT)
    private val rawWave = FloatArray(WAVE_COUNT)
    private val rawLevels = FloatArray(LEVEL_COUNT)

    private val dispBands = FloatArray(BAND_COUNT)
    private val peakBands = FloatArray(BAND_COUNT)
    private val dispWave = FloatArray(WAVE_COUNT)
    private var smoothBass = 0f
    private var smoothRms = 0f
    private var lastSeq = -1
    private var staleFrames = 0
    private var phase = 0f

    private val bgPaint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val glowPaint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val barPaint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val reflPaint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val peakPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.argb(235, 224, 242, 254)
        style = Paint.Style.FILL
    }
    private val gridPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.argb(24, 148, 163, 184)
        strokeWidth = 1.2f
        style = Paint.Style.STROKE
    }
    private val wavePaintPrimary = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.rgb(56, 189, 248)
        strokeWidth = 4.0f
        style = Paint.Style.STROKE
        strokeCap = Paint.Cap.ROUND
        strokeJoin = Paint.Join.ROUND
    }
    private val wavePaintGlow = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.argb(72, 99, 102, 241)
        strokeWidth = 12.0f
        style = Paint.Style.STROKE
        strokeCap = Paint.Cap.ROUND
        strokeJoin = Paint.Join.ROUND
    }
    private val waveFillPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.FILL
    }
    private val orbitalPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        strokeCap = Paint.Cap.ROUND
        style = Paint.Style.STROKE
    }
    private val orbitalRingPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeWidth = 2.5f
    }
    private val artPaint = Paint(Paint.ANTI_ALIAS_FLAG or Paint.FILTER_BITMAP_FLAG)
    private val artBgPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.rgb(15, 23, 42)
        style = Paint.Style.FILL
    }
    private val artBorderPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.argb(105, 125, 211, 252)
        style = Paint.Style.STROKE
        strokeWidth = 2.0f
    }
    private val pillBgPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.argb(195, 12, 42, 66)
        style = Paint.Style.FILL
    }
    private val pillBorderPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.argb(155, 56, 189, 248)
        style = Paint.Style.STROKE
        strokeWidth = 1.6f
    }
    private val pillTextPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.rgb(125, 211, 252)
        typeface = Typeface.create(Typeface.SANS_SERIF, Typeface.BOLD)
        textAlign = Paint.Align.CENTER
    }
    private val noteTextPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.rgb(125, 211, 252)
        typeface = Typeface.create(Typeface.SANS_SERIF, Typeface.BOLD)
        textAlign = Paint.Align.CENTER
    }

    private val barRect = RectF()
    private val artRect = RectF()
    private val artSrcRect = Rect()
    private val artClipPath = Path()
    private val pillRect = RectF()
    private val wavePath = Path()
    private val fillPath = Path()
    private var cachedW = 0
    private var cachedH = 0
    private var barShader: LinearGradient? = null
    private var reflShader: LinearGradient? = null
    private var waveFillShader: LinearGradient? = null

    private fun ensureShaders(w: Int, h: Int) {
        if (w == cachedW && h == cachedH && barShader != null) return
        cachedW = w
        cachedH = h
        val horizon = h * 0.78f
        barShader = LinearGradient(
            0f, horizon, 0f, h * 0.14f,
            intArrayOf(
                Color.rgb(14, 165, 233),
                Color.rgb(56, 189, 248),
                Color.rgb(129, 140, 248),
                Color.rgb(245, 158, 11)
            ),
            floatArrayOf(0f, 0.45f, 0.78f, 1f),
            Shader.TileMode.CLAMP
        )
        reflShader = LinearGradient(
            0f, horizon, 0f, h.toFloat(),
            Color.argb(85, 56, 189, 248),
            Color.argb(0, 14, 165, 233),
            Shader.TileMode.CLAMP
        )
        waveFillShader = LinearGradient(
            0f, h * 0.25f, 0f, h * 0.85f,
            Color.argb(90, 56, 189, 248),
            Color.argb(6, 99, 102, 241),
            Shader.TileMode.CLAMP
        )
        barPaint.shader = barShader
        reflPaint.shader = reflShader
        waveFillPaint.shader = waveFillShader
    }

    private fun pollAudio() {
        val seq = if (nativeReady) {
            try {
                nativeGetVizSnapshot(rawBands, rawWave, rawLevels)
            } catch (_: Throwable) {
                0
            }
        } else {
            0
        }

        val fresh = seq > 0 && seq != lastSeq
        if (fresh) {
            lastSeq = seq
            staleFrames = 0
            setBitstreamActive(false)
        } else if (isPlayingAudio) {
            staleFrames++
            if (staleFrames >= 32) {
                setBitstreamActive(true)
            }
        } else {
            staleFrames = 0
        }

        val activePcm = isPlayingAudio && seq > 0 && !isBitstreamActive && staleFrames < 20
        if (activePcm) {
            val targetBass = rawLevels[1].coerceIn(0f, 1.2f)
            val targetRms = rawLevels[0].coerceIn(0f, 1.2f)
            smoothBass += (targetBass - smoothBass) * 0.28f
            smoothRms += (targetRms - smoothRms) * 0.22f
            for (i in 0 until BAND_COUNT) {
                val target = rawBands[i].coerceIn(0f, 1f)
                val cur = dispBands[i]
                dispBands[i] = if (target > cur) cur + (target - cur) * 0.55f else cur * 0.86f
                if (dispBands[i] > peakBands[i]) {
                    peakBands[i] = dispBands[i]
                } else {
                    peakBands[i] = max(0f, peakBands[i] - 0.012f)
                }
            }
            for (i in 0 until WAVE_COUNT) {
                val target = rawWave[i].coerceIn(-1f, 1f)
                dispWave[i] += (target - dispWave[i]) * 0.50f
            }
            phase += 0.025f + smoothBass * 0.045f
        } else {
            smoothBass *= 0.88f
            smoothRms *= 0.88f
            for (i in 0 until BAND_COUNT) {
                dispBands[i] *= 0.86f
                peakBands[i] = max(0f, peakBands[i] - 0.018f)
            }
            for (i in 0 until WAVE_COUNT) {
                dispWave[i] *= 0.84f
            }
            phase += if (isBitstreamActive && isPlayingAudio) 0.022f else 0.008f
        }
    }

    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        val w = width
        val h = height
        if (w <= 0 || h <= 0) return

        ensureShaders(w, h)
        pollAudio()

        bgPaint.color = Color.rgb(10, 15, 25)
        canvas.drawRect(0f, 0f, w.toFloat(), h.toFloat(), bgPaint)

        val glowRadius = max(w, h) * (0.38f + smoothBass * 0.24f)
        val glowAlpha = (28 + (smoothBass * 68f).toInt()).coerceIn(18, 110)
        glowPaint.shader = RadialGradient(
            w * 0.5f, h * 0.56f, max(10f, glowRadius),
            intArrayOf(
                Color.argb(glowAlpha, 56, 189, 248),
                Color.argb(glowAlpha / 2, 99, 102, 241),
                Color.TRANSPARENT
            ),
            floatArrayOf(0f, 0.5f, 1f),
            Shader.TileMode.CLAMP
        )
        canvas.drawRect(0f, 0f, w.toFloat(), h.toFloat(), glowPaint)

        if (isBitstreamActive) {
            drawBitstreamCenterpiece(canvas, w.toFloat(), h.toFloat())
        } else {
            when (style) {
                Style.SPECTRUM -> drawSpectrum(canvas, w.toFloat(), h.toFloat())
                Style.WAVEFORM -> drawWaveform(canvas, w.toFloat(), h.toFloat())
                Style.ORBITAL -> drawOrbital(canvas, w.toFloat(), h.toFloat())
                Style.OFF -> drawMinimalIdle(canvas, w.toFloat(), h.toFloat())
            }
        }

        val stillDecaying = smoothRms > 0.005f || peakBands.any { it > 0.005f }
        if (isAttachedToWindow && (isPlayingAudio || stillDecaying) && (isBitstreamActive || style != Style.OFF)) {
            postInvalidateOnAnimation()
        }
    }

    private fun drawBitstreamCenterpiece(canvas: Canvas, w: Float, h: Float) {
        val cx = w * 0.5f
        val density = resources.displayMetrics.density
        val topReserve = max(h * 0.16f, 64f * density)
        val pillH = 24f * density
        val pillGap = 12f * density
        val padBot = 14f * density
        val maxW = w * 0.82f
        val maxH = max(120f, h - topReserve - padBot - pillH - pillGap)

        val bmp = coverBitmap
        val drawW: Float
        val drawH: Float
        if (bmp != null && !bmp.isRecycled && bmp.width > 0 && bmp.height > 0) {
            val bw = bmp.width.toFloat()
            val bh = bmp.height.toFloat()
            // Preserve native aspect ratio without cropping; shrink to fit panel or upscale gently (<= 1.35x)
            val fitScale = min(maxW / bw, maxH / bh)
            val scale = min(fitScale, 1.35f)
            drawW = bw * scale
            drawH = bh * scale
        } else {
            val side = min(maxW, maxH) * 0.72f
            drawW = side
            drawH = side
        }

        val totalH = drawH + pillGap + pillH
        val topY = topReserve + max(0f, (h - topReserve - padBot - totalH) * 0.5f)
        val cy = topY + drawH * 0.5f

        // Slow-breathing cyan/indigo circular halo behind album art
        val pulse = (0.5f + 0.5f * sin(phase)).coerceIn(0f, 1f)
        val haloR = max(drawW, drawH) * (0.68f + pulse * 0.08f)
        glowPaint.shader = RadialGradient(
            cx, cy, max(12f, haloR),
            intArrayOf(
                Color.argb((72 + (pulse * 48).toInt()), 56, 189, 248),
                Color.argb((42 + (pulse * 30).toInt()), 99, 102, 241),
                Color.TRANSPARENT
            ),
            floatArrayOf(0f, 0.58f, 1f),
            Shader.TileMode.CLAMP
        )
        canvas.drawCircle(cx, cy, haloR, glowPaint)

        // Aspect-preserving uncropped album art
        artRect.set(cx - drawW * 0.5f, topY, cx + drawW * 0.5f, topY + drawH)
        val corner = min(18f * density, min(drawW, drawH) * 0.06f)
        artClipPath.reset()
        artClipPath.addRoundRect(artRect, corner, corner, Path.Direction.CW)

        canvas.save()
        canvas.clipPath(artClipPath)
        if (bmp != null && !bmp.isRecycled && bmp.width > 0 && bmp.height > 0) {
            artSrcRect.set(0, 0, bmp.width, bmp.height)
            canvas.drawBitmap(bmp, artSrcRect, artRect, artPaint)
        } else {
            canvas.drawRect(artRect, artBgPaint)
            noteTextPaint.textSize = min(drawW, drawH) * 0.34f
            val fm = noteTextPaint.fontMetrics
            val textY = cy - (fm.ascent + fm.descent) * 0.5f
            canvas.drawText("♪", cx, textY, noteTextPaint)
        }
        canvas.restore()
        canvas.drawRoundRect(artRect, corner, corner, artBorderPaint)

        // Status pill underneath album art
        pillTextPaint.textSize = 10.5f * density
        val label = bitstreamLabel
        val textW = pillTextPaint.measureText(label)
        val pillW = min(w - 28f * density, textW + 26f * density)
        val pillTop = min(h - pillH - 8f * density, artRect.bottom + pillGap)
        pillRect.set(cx - pillW * 0.5f, pillTop, cx + pillW * 0.5f, pillTop + pillH)
        canvas.drawRoundRect(pillRect, pillH * 0.5f, pillH * 0.5f, pillBgPaint)
        canvas.drawRoundRect(pillRect, pillH * 0.5f, pillH * 0.5f, pillBorderPaint)
        val pfm = pillTextPaint.fontMetrics
        val pillTextY = pillRect.centerY() - (pfm.ascent + pfm.descent) * 0.5f
        canvas.drawText(label, cx, pillTextY, pillTextPaint)
    }

    private fun drawSpectrum(canvas: Canvas, w: Float, h: Float) {
        val padX = w * 0.045f
        val horizon = h * 0.78f
        val maxBarH = h * 0.58f
        val reflMaxH = h * 0.16f

        for (g in 1..3) {
            val gy = horizon - maxBarH * (g / 3.5f)
            canvas.drawLine(padX, gy, w - padX, gy, gridPaint)
        }
        gridPaint.color = Color.argb(55, 56, 189, 248)
        canvas.drawLine(padX, horizon, w - padX, horizon, gridPaint)
        gridPaint.color = Color.argb(24, 148, 163, 184)

        val usableW = w - padX * 2f
        val step = usableW / BAND_COUNT
        val barW = max(3f, step * 0.68f)
        val radius = min(barW * 0.45f, 6f)

        for (i in 0 until BAND_COUNT) {
            val v = dispBands[i]
            val bh = max(3f, v * maxBarH)
            val x = padX + i * step + (step - barW) * 0.5f

            barRect.set(x, horizon - bh, x + barW, horizon)
            canvas.drawRoundRect(barRect, radius, radius, barPaint)

            val pv = peakBands[i]
            if (pv > 0.02f) {
                val py = horizon - pv * maxBarH - 5f
                barRect.set(x, py - 3.5f, x + barW, py)
                canvas.drawRoundRect(barRect, 2f, 2f, peakPaint)
            }

            val rh = min(reflMaxH, bh * 0.30f)
            if (rh > 2f) {
                barRect.set(x, horizon + 2f, x + barW, horizon + 2f + rh)
                canvas.drawRoundRect(barRect, radius, radius, reflPaint)
            }
        }
    }

    private fun drawWaveform(canvas: Canvas, w: Float, h: Float) {
        val padX = w * 0.04f
        val midY = h * 0.56f
        val amp = h * 0.32f

        gridPaint.color = Color.argb(40, 56, 189, 248)
        canvas.drawLine(padX, midY, w - padX, midY, gridPaint)
        gridPaint.color = Color.argb(24, 148, 163, 184)

        wavePath.reset()
        fillPath.reset()

        val usableW = w - padX * 2f
        val dx = usableW / (WAVE_COUNT - 1)
        var prevX = padX
        var prevY = midY - dispWave[0] * amp
        wavePath.moveTo(prevX, prevY)
        fillPath.moveTo(padX, midY)
        fillPath.lineTo(prevX, prevY)

        for (i in 1 until WAVE_COUNT) {
            val x = padX + i * dx
            val y = midY - dispWave[i] * amp
            val cx = (prevX + x) * 0.5f
            wavePath.quadTo(prevX, prevY, cx, (prevY + y) * 0.5f)
            fillPath.quadTo(prevX, prevY, cx, (prevY + y) * 0.5f)
            prevX = x
            prevY = y
        }
        wavePath.lineTo(prevX, prevY)
        fillPath.lineTo(prevX, prevY)
        fillPath.lineTo(w - padX, midY)
        fillPath.close()

        canvas.drawPath(fillPath, waveFillPaint)
        canvas.drawPath(wavePath, wavePaintGlow)
        canvas.drawPath(wavePath, wavePaintPrimary)
    }

    private fun drawOrbital(canvas: Canvas, w: Float, h: Float) {
        val cx = w * 0.5f
        val cy = h * 0.55f
        val baseR = min(w, h) * 0.21f * (1f + smoothBass * 0.22f)
        val maxSpike = min(w, h) * 0.20f

        orbitalRingPaint.color = Color.argb(65, 56, 189, 248)
        canvas.drawCircle(cx, cy, baseR, orbitalRingPaint)
        orbitalRingPaint.color = Color.argb(40, 129, 140, 248)
        canvas.drawCircle(cx, cy, baseR * 0.74f, orbitalRingPaint)

        orbitalPaint.strokeWidth = max(4f, min(w, h) * 0.0085f)
        for (i in 0 until BAND_COUNT) {
            val angle = (i.toFloat() / BAND_COUNT.toFloat()) * (2.0 * PI) + phase * 0.35
            val v = dispBands[i]
            val r0 = baseR + 4f
            val r1 = r0 + 6f + v * maxSpike
            val cosA = cos(angle).toFloat()
            val sinA = sin(angle).toFloat()

            val t = i.toFloat() / BAND_COUNT.toFloat()
            val rCol = (56 + t * 140).toInt().coerceIn(0, 255)
            val gCol = (189 - t * 65).toInt().coerceIn(0, 255)
            val bCol = (248 - t * 30).toInt().coerceIn(0, 255)
            orbitalPaint.color = Color.argb(230, rCol, gCol, bCol)
            canvas.drawLine(cx + cosA * r0, cy + sinA * r0, cx + cosA * r1, cy + sinA * r1, orbitalPaint)
        }
    }

    private fun drawMinimalIdle(canvas: Canvas, w: Float, h: Float) {
        gridPaint.color = Color.argb(30, 56, 189, 248)
        canvas.drawLine(w * 0.1f, h * 0.55f, w * 0.9f, h * 0.55f, gridPaint)
    }

    override fun onAttachedToWindow() {
        super.onAttachedToWindow()
        if (style != Style.OFF || isBitstreamActive) postInvalidateOnAnimation()
    }

    companion object {
        private const val BAND_COUNT = 48
        private const val WAVE_COUNT = 64
        private const val LEVEL_COUNT = 4

        private var nativeReady = false

        init {
            nativeReady = try {
                LibVLC.loadLibraries()
                true
            } catch (_: Throwable) {
                try {
                    System.loadLibrary("vlc")
                    true
                } catch (_: Throwable) {
                    false
                }
            }
        }

        @JvmStatic
        private external fun nativeGetVizSnapshot(
            bandsOut: FloatArray,
            waveOut: FloatArray,
            levelsOut: FloatArray
        ): Int
    }
}
