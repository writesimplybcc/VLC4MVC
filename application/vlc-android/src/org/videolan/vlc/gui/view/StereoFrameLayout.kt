package org.videolan.vlc.gui.view

import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.PixelFormat
import android.graphics.PorterDuff
import android.os.Build
import android.util.AttributeSet
import android.util.Log
import android.view.SurfaceHolder
import android.view.SurfaceView
import android.view.View
import android.widget.FrameLayout
import androidx.lifecycle.Observer

/**
 * Full-Window Native-4K Stereoscopic 3D Container.
 *
 * Android TV caps standard UI DecorViews at 1920x1080 even on a 3840x2160 HDMI output.
 * Scaling 1080p UI by 0.5x in TAB/SBS drops each eye to 540p vertical (or 960px horizontal)
 * and bilinear-blurs text glyphs before the projector stretches them 4x back to 4K.
 *
 * When 3D UI (TAB or SBS) is active, StereoFrameLayout uses a hardware-backed native 3840x2160
 * SurfaceView (lockHardwareCanvas) to render both eyes at FULL 1080p per eye with ZERO 0.5x
 * glyph downscaling:
 *   - TAB: Top & Bottom eyes each at 3840x1080 (scaleX = 2.0, scaleY = 1.0)
 *   - SBS: Left & Right eyes each at 1920x2160 (scaleX = 1.0, scaleY = 2.0)
 */
class StereoFrameLayout @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null,
    defStyleAttr: Int = 0
) : FrameLayout(context, attrs, defStyleAttr) {

    companion object {
        private const val TAG = "VLC4MVC/Stereo4K"
        private const val STEREO_SURFACE_W = 3840
        private const val STEREO_SURFACE_H = 2160
    }

    /**
     * True for standalone TV screens (Home, Browser, Settings) so background clears to black.
     * False for VideoPlayerActivity overlay layer so transparent areas reveal the 3D video & subs.
     */
    var opaqueStereoBackground: Boolean = false

    private var mode: StereoUiController.StereoMode = StereoUiController.currentMode
    private var stereoSurfaceView: SurfaceView? = null
    private var surfaceReady: Boolean = false
    private var surfaceW: Int = STEREO_SURFACE_W
    private var surfaceH: Int = STEREO_SURFACE_H
    private var renderScheduled: Boolean = false
    private var clearedTransparent: Boolean = false

    private val renderRunnable = Runnable {
        renderScheduled = false
        renderTo4KSurface()
    }

    private val modeObserver = Observer<StereoUiController.StereoMode> { newMode ->
        if (mode != newMode) {
            mode = newMode
            clearedTransparent = false
            updateSurfaceVisibility()
            invalidate()
            if (mode != StereoUiController.StereoMode.OFF) {
                schedule4KRender()
            }
        }
    }

    init {
        setWillNotDraw(false)
    }

    private fun ensureSurfaceView(): SurfaceView {
        stereoSurfaceView?.let { return it }
        val sv = SurfaceView(context).apply {
            isFocusable = false
            isFocusableInTouchMode = false
            isClickable = false
            setZOrderOnTop(true)
            holder.setFormat(PixelFormat.TRANSLUCENT)
            holder.setFixedSize(STEREO_SURFACE_W, STEREO_SURFACE_H)
            holder.addCallback(object : SurfaceHolder.Callback {
                override fun surfaceCreated(holder: SurfaceHolder) {
                    surfaceReady = true
                    clearedTransparent = false
                    schedule4KRender()
                }

                override fun surfaceChanged(holder: SurfaceHolder, format: Int, width: Int, height: Int) {
                    surfaceReady = true
                    if (width > 0 && height > 0) {
                        surfaceW = width
                        surfaceH = height
                    }
                    clearedTransparent = false
                    schedule4KRender()
                }

                override fun surfaceDestroyed(holder: SurfaceHolder) {
                    surfaceReady = false
                    removeCallbacks(renderRunnable)
                    renderScheduled = false
                }
            })
            visibility = if (mode != StereoUiController.StereoMode.OFF) View.VISIBLE else View.GONE
        }
        stereoSurfaceView = sv
        super.addView(
            sv,
            LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.MATCH_PARENT)
        )
        return sv
    }

    private fun updateSurfaceVisibility() {
        if (mode == StereoUiController.StereoMode.OFF) {
            removeCallbacks(renderRunnable)
            renderScheduled = false
            stereoSurfaceView?.visibility = View.GONE
        } else {
            val sv = ensureSurfaceView()
            if (sv.visibility != View.VISIBLE) {
                sv.visibility = View.VISIBLE
            }
            // Keep SurfaceView on top of child list so layout doesn't obscure it
            if (indexOfChild(sv) != childCount - 1) {
                sv.bringToFront()
            }
        }
    }

    override fun onAttachedToWindow() {
        super.onAttachedToWindow()
        mode = StereoUiController.currentMode
        clearedTransparent = false
        updateSurfaceVisibility()
        StereoUiController.activeMode.observeForever(modeObserver)
        invalidate()
        if (mode != StereoUiController.StereoMode.OFF) {
            schedule4KRender()
        }
    }

    override fun onDetachedFromWindow() {
        StereoUiController.activeMode.removeObserver(modeObserver)
        removeCallbacks(renderRunnable)
        renderScheduled = false
        super.onDetachedFromWindow()
    }

    override fun onDescendantInvalidated(child: View, target: View) {
        super.onDescendantInvalidated(child, target)
        if (mode != StereoUiController.StereoMode.OFF && child !== stereoSurfaceView) {
            clearedTransparent = false
            schedule4KRender()
        }
    }

    override fun onLayout(changed: Boolean, left: Int, top: Int, right: Int, bottom: Int) {
        super.onLayout(changed, left, top, right, bottom)
        if (mode != StereoUiController.StereoMode.OFF) {
            clearedTransparent = false
            schedule4KRender()
        }
    }

    private fun schedule4KRender() {
        if (mode == StereoUiController.StereoMode.OFF || !surfaceReady) return
        if (!renderScheduled) {
            renderScheduled = true
            postOnAnimation(renderRunnable)
        }
    }

    private fun hasVisibleNormalChild(): Boolean {
        for (i in 0 until childCount) {
            val child = getChildAt(i)
            if (child !== stereoSurfaceView && child.visibility == View.VISIBLE && child.alpha > 0.001f) {
                return true
            }
        }
        return false
    }

    private fun drawNormalChildren(canvas: Canvas) {
        val dt = drawingTime
        for (i in 0 until childCount) {
            val child = getChildAt(i)
            if (child !== stereoSurfaceView && child.visibility == View.VISIBLE) {
                drawChild(canvas, child, dt)
            }
        }
    }

    private fun renderTo4KSurface() {
        val currentMode = mode
        if (currentMode == StereoUiController.StereoMode.OFF) return
        val sv = stereoSurfaceView ?: return
        val surface = sv.holder?.surface ?: return
        if (!surfaceReady || !surface.isValid) return
        val vw = width.toFloat()
        val vh = height.toFloat()
        if (vw <= 0f || vh <= 0f) return

        // Zero-overhead idle path during full-screen 3D movie playback when all overlays are hidden
        val anyVisible = hasVisibleNormalChild()
        if (!opaqueStereoBackground && !anyVisible && clearedTransparent) {
            return
        }

        val hwCanvas: Canvas = try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) {
                surface.lockHardwareCanvas()
            } else {
                surface.lockCanvas(null)
            }
        } catch (t: Throwable) {
            Log.w(TAG, "lockHardwareCanvas failed, falling back to window draw", t)
            invalidate()
            return
        }

        try {
            val sw = hwCanvas.width.toFloat().takeIf { it > 0f } ?: surfaceW.toFloat()
            val sh = hwCanvas.height.toFloat().takeIf { it > 0f } ?: surfaceH.toFloat()

            if (opaqueStereoBackground) {
                hwCanvas.drawColor(Color.BLACK, PorterDuff.Mode.SRC)
            } else {
                hwCanvas.drawColor(Color.TRANSPARENT, PorterDuff.Mode.CLEAR)
            }

            if (opaqueStereoBackground || anyVisible) {
                val sx = sw / vw
                val sy = sh / vh

                when (currentMode) {
                    StereoUiController.StereoMode.TAB -> {
                        val halfH = sh * 0.5f
                        // Top Eye (3840x1080 -> scaleX=2.0, scaleY=1.0: ZERO vertical blur!)
                        hwCanvas.save()
                        hwCanvas.clipRect(0f, 0f, sw, halfH)
                        hwCanvas.scale(sx, sy * 0.5f)
                        drawNormalChildren(hwCanvas)
                        hwCanvas.restore()

                        // Bottom Eye (3840x1080)
                        hwCanvas.save()
                        hwCanvas.clipRect(0f, halfH, sw, sh)
                        hwCanvas.translate(0f, halfH)
                        hwCanvas.scale(sx, sy * 0.5f)
                        drawNormalChildren(hwCanvas)
                        hwCanvas.restore()
                    }
                    StereoUiController.StereoMode.SBS -> {
                        val halfW = sw * 0.5f
                        // Left Eye (1920x2160 -> scaleX=1.0, scaleY=2.0: ZERO horizontal blur!)
                        hwCanvas.save()
                        hwCanvas.clipRect(0f, 0f, halfW, sh)
                        hwCanvas.scale(sx * 0.5f, sy)
                        drawNormalChildren(hwCanvas)
                        hwCanvas.restore()

                        // Right Eye (1920x2160)
                        hwCanvas.save()
                        hwCanvas.clipRect(halfW, 0f, sw, sh)
                        hwCanvas.translate(halfW, 0f)
                        hwCanvas.scale(sx * 0.5f, sy)
                        drawNormalChildren(hwCanvas)
                        hwCanvas.restore()
                    }
                    StereoUiController.StereoMode.OFF -> Unit
                }
                clearedTransparent = false
            } else {
                clearedTransparent = true
            }
        } catch (t: Throwable) {
            Log.e(TAG, "Error rendering 4K stereo UI", t)
        } finally {
            try {
                surface.unlockCanvasAndPost(hwCanvas)
            } catch (_: Throwable) {
            }
        }
    }

    override fun dispatchDraw(canvas: Canvas) {
        if (mode == StereoUiController.StereoMode.OFF) {
            super.dispatchDraw(canvas)
            return
        }

        // When our native 4K SurfaceView is ready, suppress 1080p window draw of children
        // and render razor-sharp 3840x2160 stereo directly into the SurfaceView!
        if (surfaceReady && stereoSurfaceView?.visibility == View.VISIBLE) {
            if (opaqueStereoBackground) {
                canvas.drawColor(Color.BLACK)
            }
            schedule4KRender()
            return
        }

        // Fallback for the first frame before SurfaceView creation completes
        val w = width.toFloat()
        val h = height.toFloat()
        if (w <= 0f || h <= 0f) {
            super.dispatchDraw(canvas)
            return
        }
        if (opaqueStereoBackground) {
            canvas.drawColor(Color.BLACK)
        }
        when (mode) {
            StereoUiController.StereoMode.TAB -> {
                val halfH = h * 0.5f
                canvas.save()
                canvas.clipRect(0f, 0f, w, halfH)
                canvas.scale(1f, 0.5f)
                drawNormalChildren(canvas)
                canvas.restore()

                canvas.save()
                canvas.clipRect(0f, halfH, w, h)
                canvas.translate(0f, halfH)
                canvas.scale(1f, 0.5f)
                drawNormalChildren(canvas)
                canvas.restore()
            }
            StereoUiController.StereoMode.SBS -> {
                val halfW = w * 0.5f
                canvas.save()
                canvas.clipRect(0f, 0f, halfW, h)
                canvas.scale(0.5f, 1f)
                drawNormalChildren(canvas)
                canvas.restore()

                canvas.save()
                canvas.clipRect(halfW, 0f, w, h)
                canvas.translate(halfW, 0f)
                canvas.scale(0.5f, 1f)
                drawNormalChildren(canvas)
                canvas.restore()
            }
            StereoUiController.StereoMode.OFF -> super.dispatchDraw(canvas)
        }
    }
}
