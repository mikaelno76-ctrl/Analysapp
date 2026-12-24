package se.analysapp.live

import android.content.Context
import android.graphics.Color
import android.graphics.PixelFormat
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.provider.Settings
import android.view.Gravity
import android.view.MotionEvent
import android.view.ViewConfiguration
import android.view.WindowManager
import android.widget.TextView
import se.analysapp.ui.Connection
import se.analysapp.ui.UiState
import kotlin.math.abs
import kotlin.math.roundToInt

/** Small touchable window; never intercepts touches outside its own bounds. */
class FloatingControl(private val context: Context, private val onToggle: () -> Unit) {
    private val windows = context.getSystemService(WindowManager::class.java)
    private val prefs = context.getSharedPreferences("floating_position", Context.MODE_PRIVATE)
    private val width = dp(76)
    private val height = dp(52)
    private var view: TextView? = null
    private var params: WindowManager.LayoutParams? = null

    private fun dp(value: Int) = (value * context.resources.displayMetrics.density).roundToInt()

    @Suppress("DEPRECATION")
    private fun clamp(p: WindowManager.LayoutParams) {
        val size = android.graphics.Point()
        windows.defaultDisplay.getSize(size)
        p.x = p.x.coerceIn(0, (size.x - width).coerceAtLeast(0))
        p.y = p.y.coerceIn(0, (size.y - height).coerceAtLeast(0))
    }

    fun show(state: UiState): Boolean {
        if (!Settings.canDrawOverlays(context)) { hide(); return false }
        if (view == null) {
            val p = WindowManager.LayoutParams(
                width, height, WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
                WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL,
                PixelFormat.TRANSLUCENT,
            ).apply {
                gravity = Gravity.TOP or Gravity.LEFT
                x = prefs.getInt("x", Int.MAX_VALUE)
                y = prefs.getInt("y", dp(180))
            }
            clamp(p)
            val button = TextView(context).apply {
                gravity = Gravity.CENTER
                setTextColor(Color.WHITE)
                setTextSize(13f)
                setTypeface(Typeface.DEFAULT, Typeface.BOLD)
                elevation = dp(5).toFloat()
                isClickable = true
                setOnClickListener { onToggle() }
            }
            var downX = 0f
            var downY = 0f
            var startX = 0
            var startY = 0
            var dragging = false
            val slop = ViewConfiguration.get(context).scaledTouchSlop
            button.setOnTouchListener { v, e ->
                when (e.actionMasked) {
                    MotionEvent.ACTION_DOWN -> {
                        downX = e.rawX; downY = e.rawY; startX = p.x; startY = p.y
                        dragging = false
                        true
                    }
                    MotionEvent.ACTION_MOVE -> {
                        val dx = e.rawX - downX
                        val dy = e.rawY - downY
                        if (abs(dx) > slop || abs(dy) > slop) dragging = true
                        if (dragging) {
                            p.x = startX + dx.toInt(); p.y = startY + dy.toInt()
                            clamp(p)
                            runCatching { windows.updateViewLayout(button, p) }
                        }
                        true
                    }
                    MotionEvent.ACTION_UP -> {
                        if (dragging) prefs.edit().putInt("x", p.x).putInt("y", p.y).apply()
                        else v.performClick()
                        true
                    }
                    MotionEvent.ACTION_CANCEL -> true
                    else -> true
                }
            }
            try {
                windows.addView(button, p)
                view = button
                params = p
            } catch (_: RuntimeException) {
                return false
            }
        }
        val text = when {
            state.busy -> "VÄNTA"
            state.connection != Connection.CONNECTED -> "PI ?"
            state.running -> "STOPP"
            else -> "START"
        }
        val color = when {
            state.busy -> 0xFF996A11.toInt()
            state.connection != Connection.CONNECTED -> 0xFF505660.toInt()
            state.running -> 0xFFB91C1C.toInt()
            else -> 0xFF087F43.toInt()
        }
        view?.apply {
            this.text = text
            contentDescription = when (text) {
                "START" -> "Starta analys"
                "STOPP" -> "Stoppa pågående analys"
                "VÄNTA" -> "Analyssystemet arbetar, vänta"
                else -> "Pi-status okänd, tryck för att kontrollera"
            }
            background = GradientDrawable().apply {
                setColor(color)
                cornerRadius = dp(18).toFloat()
                setStroke(dp(1), Color.WHITE)
            }
        }
        return true
    }

    fun reposition() {
        val p = params ?: return
        val v = view ?: return
        clamp(p)
        runCatching { windows.updateViewLayout(v, p) }
    }

    fun hide() {
        view?.let { runCatching { windows.removeViewImmediate(it) } }
        view = null
        params = null
    }
}
