package org.videolan.vlc.gui.view

import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.util.AttributeSet
import android.view.View
import android.widget.FrameLayout
import androidx.lifecycle.Observer

/**
 * Full-Window Stereoscopic 3D Container.
 *
 * Keeps all child views at normal full-screen layout dimensions (preserving D-Pad focus,
 * RecyclerView scrolling, SeekBar dragging, and exact proportions), and renders the child
 * hierarchy stereoscopically in TAB (Top-and-Bottom) or SBS (Side-by-Side) during dispatchDraw
 * whenever StereoUiController.activeMode is active.
 */
class StereoFrameLayout @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null,
    defStyleAttr: Int = 0
) : FrameLayout(context, attrs, defStyleAttr) {

    /**
     * When true (for standalone TV menus/settings), clears background to black before drawing
     * both eyes so no 2D background bleeds through. When false (video playback overlay), leaves
     * the underlying 3D video SurfaceView visible.
     */
    var opaqueStereoBackground: Boolean = false

    private var mode: StereoUiController.StereoMode = StereoUiController.currentMode

    private val modeObserver = Observer<StereoUiController.StereoMode> { newMode ->
        if (mode != newMode) {
            mode = newMode
            invalidate()
        }
    }

    init {
        setWillNotDraw(false)
    }

    override fun onAttachedToWindow() {
        super.onAttachedToWindow()
        mode = StereoUiController.currentMode
        StereoUiController.activeMode.observeForever(modeObserver)
        invalidate()
    }

    override fun onDetachedFromWindow() {
        StereoUiController.activeMode.removeObserver(modeObserver)
        super.onDetachedFromWindow()
    }

    override fun onDescendantInvalidated(child: View, target: View) {
        super.onDescendantInvalidated(child, target)
        if (mode != StereoUiController.StereoMode.OFF) {
            // Ensure both eyes redraw cleanly on child focus/progress animations
            invalidate()
        }
    }

    override fun dispatchDraw(canvas: Canvas) {
        when (mode) {
            StereoUiController.StereoMode.OFF -> {
                super.dispatchDraw(canvas)
            }
            StereoUiController.StereoMode.TAB -> {
                val w = width.toFloat()
                val h = height.toFloat()
                if (w <= 0f || h <= 0f) {
                    super.dispatchDraw(canvas)
                    return
                }
                if (opaqueStereoBackground) {
                    canvas.drawColor(Color.BLACK)
                }
                val halfH = h * 0.5f

                // Top Eye (Left Eye)
                canvas.save()
                canvas.clipRect(0f, 0f, w, halfH)
                canvas.scale(1f, 0.5f)
                super.dispatchDraw(canvas)
                canvas.restore()

                // Bottom Eye (Right Eye)
                canvas.save()
                canvas.clipRect(0f, halfH, w, h)
                canvas.translate(0f, halfH)
                canvas.scale(1f, 0.5f)
                super.dispatchDraw(canvas)
                canvas.restore()
            }
            StereoUiController.StereoMode.SBS -> {
                val w = width.toFloat()
                val h = height.toFloat()
                if (w <= 0f || h <= 0f) {
                    super.dispatchDraw(canvas)
                    return
                }
                if (opaqueStereoBackground) {
                    canvas.drawColor(Color.BLACK)
                }
                val halfW = w * 0.5f

                // Left Eye
                canvas.save()
                canvas.clipRect(0f, 0f, halfW, h)
                canvas.scale(0.5f, 1f)
                super.dispatchDraw(canvas)
                canvas.restore()

                // Right Eye
                canvas.save()
                canvas.clipRect(halfW, 0f, w, h)
                canvas.translate(halfW, 0f)
                canvas.scale(0.5f, 1f)
                super.dispatchDraw(canvas)
                canvas.restore()
            }
        }
    }
}
