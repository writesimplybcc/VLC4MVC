package org.videolan.vlc.gui.view

import android.content.Context
import android.system.Os
import android.util.Log
import androidx.lifecycle.LiveData
import androidx.lifecycle.MutableLiveData
import org.videolan.tools.Settings
import org.videolan.tools.putSingle

/**
 * Central state controller for VLC4MVC Full-App 3D Interface Mode.
 *
 * State machine:
 * - On standalone app launch: starts in 2D (StereoMode.OFF).
 * - When a 3D MVC stream begins playback: auto-enables 3D UI matching the user's
 *   selected 3D format (TAB or SBS).
 * - When exiting a 3D movie back to the TV menu: stays in 3D UI (sticky) so the
 *   projector can remain in 3D mode between movies.
 * - When a 2D stream begins playback: automatically reverts back to 2D UI.
 * - Manual toggle on menu bar / quick dock overrides at any time.
 * - Works identically when launched as an external player from Emby/Plex/Kodi.
 */
object StereoUiController {
    private const val TAG = "VLC4MVC/StereoUI"
    const val PREF_OUTPUT_MODE = "vlc4mvc_output_mode"

    enum class StereoMode {
        OFF,
        SBS,
        TAB
    }

    private val _activeMode = MutableLiveData(StereoMode.OFF)
    val activeMode: LiveData<StereoMode> get() = _activeMode

    @Volatile
    var currentMode: StereoMode = StereoMode.OFF
        private set

    /** True if the user launched the current playback explicitly via "Play in 2D". */
    @Volatile
    var force2DForNextPlayback: Boolean = false

    fun mapOutputPrefToStereo(modeValue: Int): StereoMode = when (modeValue) {
        0, 2, 4 -> StereoMode.SBS
        1, 3, 5 -> StereoMode.TAB
        else -> StereoMode.OFF
    }

    fun getPreferredStereoFormat(context: Context): StereoMode {
        val raw = Settings.getInstance(context).getString(PREF_OUTPUT_MODE, "0") ?: "0"
        return mapOutputPrefToStereo(raw.toIntOrNull() ?: 0)
    }

    fun getFormatShortLabel(context: Context): String {
        val pref = getPreferredStereoFormat(context)
        return when (currentMode) {
            StereoMode.TAB -> "TAB"
            StereoMode.SBS -> "SBS"
            StereoMode.OFF -> when (pref) {
                StereoMode.TAB -> "TAB"
                StereoMode.SBS -> "SBS"
                StereoMode.OFF -> "2D"
            }
        }
    }

    fun isNativeMvcActive(): Boolean {
        return try {
            Os.getenv("VLC4MVC_ACTIVE") == "1"
        } catch (_: Throwable) {
            false
        }
    }

    fun getNativeMvcMode(): StereoMode {
        return try {
            val m = Os.getenv("VLC4MVC_ACTIVE_MODE")?.toIntOrNull() ?: -1
            mapOutputPrefToStereo(m)
        } catch (_: Throwable) {
            StereoMode.OFF
        }
    }

    fun setMode(mode: StereoMode) {
        if (currentMode != mode) {
            Log.i(TAG, "Stereo UI mode: $currentMode -> $mode")
            currentMode = mode
            _activeMode.postValue(mode)
        }
    }

    /**
     * Called during playback once video decoder / track has initialized.
     *
     * Main-page 3D UI toggle contract (strictly user-controlled):
     * - Toggle ON  -> UI stays in 3D (TAB/SBS) so projector stays in 3D between movies;
     *                 3D MVC movies play in 3D, 2D movies/ISOs play in 2D.
     * - Toggle OFF -> UI stays in 2D;
     *                 3D MVC movies play in 3D (chosen TAB/SBS/FP), 2D movies/ISOs play in 2D.
     */
    fun onStreamDetected(context: Context, isMvc3D: Boolean) {
        if (currentMode != StereoMode.OFF && isMvc3D && !force2DForNextPlayback) {
            val nativeFormat = getNativeMvcMode()
            val target = if (nativeFormat != StereoMode.OFF) nativeFormat else getPreferredStereoFormat(context)
            if (target != StereoMode.OFF) {
                setMode(target)
            }
        }
    }

    /**
     * One-click manual toggle on the Home menu bar or playback quick dock.
     */
    fun toggleManual(context: Context): StereoMode {
        val next = if (currentMode == StereoMode.OFF) {
            val pref = getPreferredStereoFormat(context)
            if (pref != StereoMode.OFF) pref else StereoMode.TAB
        } else {
            StereoMode.OFF
        }
        setMode(next)
        return next
    }

    /**
     * Called when user changes vlc4mvc_output_mode in Settings or Quick Dock.
     */
    fun updatePreferredOutputMode(context: Context, modeInt: Int) {
        Settings.getInstance(context).putSingle(PREF_OUTPUT_MODE, modeInt.toString())
        val mapped = mapOutputPrefToStereo(modeInt)
        if (mapped == StereoMode.OFF) {
            setMode(StereoMode.OFF)
        } else if (currentMode != StereoMode.OFF) {
            setMode(mapped)
        }
    }

    /**
     * Heuristic used on the Home screen before playback begins to offer both
     * "Play in 3D" and "Play in 2D" for 3D MVC titles.
     */
    fun isLikely3DTitle(titleOrPath: String?): Boolean {
        if (titleOrPath.isNullOrBlank()) return false
        val upper = titleOrPath.uppercase()
        return upper.contains("3D") ||
            upper.contains("MVC") ||
            upper.contains("BLU-RAY DISC") ||
            upper.contains("HSBS") ||
            upper.contains("HTAB") ||
            upper.contains("HALF-SBS") ||
            upper.contains("HALF-TAB")
    }
}
