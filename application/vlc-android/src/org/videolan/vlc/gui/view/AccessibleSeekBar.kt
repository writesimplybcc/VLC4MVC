package org.videolan.vlc.gui.view

import android.app.Activity
import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.RectF
import android.util.AttributeSet
import android.view.View
import android.view.accessibility.AccessibilityEvent
import androidx.appcompat.widget.AppCompatSeekBar
import androidx.core.view.AccessibilityDelegateCompat
import androidx.core.view.ViewCompat
import org.videolan.vlc.R
import org.videolan.vlc.gui.helpers.TalkbackUtil
import org.videolan.vlc.util.isTalkbackIsEnabled

class AccessibleSeekBar : AppCompatSeekBar {

    private var chapterFractions: FloatArray = FloatArray(0)
    private var currentChapterIndex: Int = -1

    private val notchOutlinePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.argb(210, 8, 12, 18)
        style = Paint.Style.FILL
    }
    private val notchUpcomingPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.argb(235, 241, 245, 249)
        style = Paint.Style.FILL
    }
    private val notchPassedPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.argb(200, 12, 18, 28)
        style = Paint.Style.FILL
    }
    private val notchActivePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.parseColor("#38BDF8")
        style = Paint.Style.FILL
    }
    private val notchRect = RectF()

    private val customAccessibilityDelegate = object : AccessibilityDelegateCompat() {
        var force = false
            set(value) {
                field = value
                if ((context as? Activity)?.isTalkbackIsEnabled() == true && value) {
                    sendAccessibilityEventUnchecked(
                        this@AccessibleSeekBar,
                        AccessibilityEvent.obtain().apply { eventType = AccessibilityEvent.TYPE_VIEW_SELECTED }
                    )
                }
            }
        var disabled = true

        override fun sendAccessibilityEventUnchecked(host: View, event: AccessibilityEvent) {
            if (disabled) {
                super.sendAccessibilityEventUnchecked(host, event)
                return
            }
            contentDescription = context.getString(
                R.string.talkback_out_of,
                TalkbackUtil.millisToString(context, progress.toLong()),
                TalkbackUtil.millisToString(context, max.toLong())
            )
            if (event.eventType != AccessibilityEvent.TYPE_WINDOW_CONTENT_CHANGED &&
                event.eventType != AccessibilityEvent.TYPE_VIEW_SELECTED
            ) {
                super.sendAccessibilityEventUnchecked(host, event)
            } else if (force) {
                super.sendAccessibilityEventUnchecked(host, event)
                force = false
            }
        }
    }

    constructor(context: Context) : super(context) { initialize() }
    constructor(context: Context, attrs: AttributeSet) : super(context, attrs) { initialize() }
    constructor(context: Context, attrs: AttributeSet, defStyle: Int) : super(context, attrs, defStyle) { initialize() }

    private fun initialize() {
        ViewCompat.setAccessibilityDelegate(this, customAccessibilityDelegate)
    }

    fun setChapterMarkers(fractions: FloatArray, activeIndex: Int) {
        chapterFractions = fractions
        currentChapterIndex = activeIndex
        invalidate()
    }

    @Synchronized
    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        if (chapterFractions.isEmpty()) return

        val density = resources.displayMetrics.density
        val trackLeft = paddingLeft.toFloat()
        val trackRight = (width - paddingRight).toFloat()
        val trackWidth = trackRight - trackLeft
        if (trackWidth <= 0f) return

        val centerY = height * 0.5f
        val progressFrac = if (max > 0) progress.toFloat() / max.toFloat() else 0f
        val notchW = 2.6f * density
        val notchH = 14f * density
        val activeH = 18f * density
        val outlinePad = 1.0f * density
        val radius = 1.4f * density

        for (i in chapterFractions.indices) {
            val f = chapterFractions[i]
            if (f <= 0.002f || f >= 0.998f) continue
            val cx = trackLeft + f * trackWidth
            val isActive = (i == currentChapterIndex)
            val h = if (isActive) activeH else notchH
            val w = if (isActive) notchW * 1.35f else notchW

            // Outer dark halo for high contrast on both bright & dark scenes
            notchRect.set(
                cx - w * 0.5f - outlinePad,
                centerY - h * 0.5f - outlinePad,
                cx + w * 0.5f + outlinePad,
                centerY + h * 0.5f + outlinePad
            )
            canvas.drawRoundRect(notchRect, radius, radius, notchOutlinePaint)

            // Crisp inner chapter tick
            notchRect.set(
                cx - w * 0.5f,
                centerY - h * 0.5f,
                cx + w * 0.5f,
                centerY + h * 0.5f
            )
            val paint = when {
                isActive -> notchActivePaint
                f <= progressFrac -> notchPassedPaint
                else -> notchUpcomingPaint
            }
            canvas.drawRoundRect(notchRect, radius, radius, paint)
        }
    }

    fun forceAccessibilityUpdate() {
        customAccessibilityDelegate.force = true
    }

    fun disableAccessibilityEvents() {
        customAccessibilityDelegate.disabled = true
    }

    fun enableAccessibilityEvents() {
        customAccessibilityDelegate.disabled = false
    }
}
