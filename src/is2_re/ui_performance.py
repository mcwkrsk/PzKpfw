"""Utilities for keeping Tk event handlers responsive."""
import tkinter as tk

# Full redraw after mouse-wheel zoom: once the wheel has been still this long.
ZOOM_REDRAW_DELAY_MS = 150


class CoalescedCallback:
    """Run at most once per interval while retaining the latest widget state.

    Tk calls the callback on its own event loop; no UI work crosses threads.
    Events arriving during the interval share the same pending redraw. A final
    resize event therefore always produces an update after dragging stops.
    """
    def __init__(self, widget, callback, interval_ms=40):
        self.widget = widget
        self.callback = callback
        self.interval_ms = interval_ms
        self._job = None
        self.widget.bind('<Destroy>', self._on_destroy, add='+')

    def _on_destroy(self, event):
        if event.widget is self.widget:
            self.cancel()

    def cancel(self):
        if self._job is None:
            return
        job, self._job = self._job, None
        try:
            self.widget.after_cancel(job)
        except tk.TclError:
            pass

    def request(self, _event=None):
        if self._job is not None:
            return
        try:
            self._job = self.widget.after(self.interval_ms, self._run)
        except tk.TclError:
            pass

    def _run(self):
        self._job = None
        try:
            alive = self.widget.winfo_exists()
        except tk.TclError:
            return
        if alive:
            self.callback()


class ViewportResize:
    """<Configure> handler for a diagram canvas.

    The drawing itself does not depend on the canvas size; only the
    background grid is stretched to cover the viewport. So when the canvas
    gets smaller (e.g. leaving a maximized window) the picture is kept and
    only the scroll region is narrowed; a real redraw is requested only
    when the canvas grows beyond what is already drawn.
    """
    def __init__(self, canvas, redraw: CoalescedCallback):
        self.canvas = canvas
        self.redraw = redraw
        self.drawn = None          # (grid_w, grid_h, content_w, content_h) of the last full draw

    def remember(self, grid_w, grid_h, content_w, content_h):
        self.drawn = (grid_w, grid_h, content_w, content_h)

    def __call__(self, event=None):
        drawn = self.drawn
        try:
            width = event.width if event is not None else self.canvas.winfo_width()
            height = event.height if event is not None else self.canvas.winfo_height()
        except (AttributeError, tk.TclError):
            drawn = None
        if drawn is None or width > drawn[0] + 1 or height > drawn[1] + 1:
            self.redraw.request()
            return
        try:
            self.canvas.configure(scrollregion=(0, 0, max(drawn[2], width), max(drawn[3], height)))
        except tk.TclError:
            pass


class DebouncedCallback(CoalescedCallback):
    """Run once, `interval_ms` after the LAST request (trailing debounce).

    Used for the expensive part of an interaction that arrives in bursts,
    such as a full redraw after several mouse-wheel zoom steps.
    """
    def request(self, _event=None):
        self.cancel()
        try:
            self._job = self.widget.after(self.interval_ms, self._run)
        except tk.TclError:
            pass

    def flush(self):
        """Run a pending callback now (e.g. before something reads the result)."""
        if self._job is not None:
            self.cancel()
            self._run()


def _region(canvas):
    try:
        values = [float(v) for v in str(canvas.cget('scrollregion')).split()]
        return values if len(values) == 4 else None
    except (tk.TclError, ValueError):
        return None


def _move_view_to(canvas, left, top):
    """Scroll so that canvas point (left, top) is at the top-left corner."""
    region = _region(canvas)
    if not region:
        return
    width, height = max(1.0, region[2] - region[0]), max(1.0, region[3] - region[1])
    try:
        canvas.xview_moveto(max(0.0, (left - region[0]) / width))
        canvas.yview_moveto(max(0.0, (top - region[1]) / height))
    except tk.TclError:
        pass


def redraw_keeping_view(canvas, draw):
    """Run a full redraw without the picture jumping: the canvas point that
    was at the top-left corner stays there (the scroll region usually changes)."""
    try:
        left, top = canvas.canvasx(0), canvas.canvasy(0)
    except tk.TclError:
        return draw()
    result = draw()
    values = _region(canvas)
    if values:
        try:
            width, height = canvas.winfo_width(), canvas.winfo_height()
            if left + width > values[2] or top + height > values[3]:
                # The zoomed-out picture is smaller than the view was: keep a
                # little empty space instead of snapping the picture away.
                canvas.configure(scrollregion=(values[0], values[1],
                                               max(values[2], left + width), max(values[3], top + height)))
        except tk.TclError:
            pass
    _move_view_to(canvas, left, top)
    return result


class ZoomFonts:
    """Fonts of the last full drawing, so a zoom preview can resize the text
    together with the boxes (one Font.configure updates every text using it)."""
    def __init__(self):
        self._fonts = []
        self._zoom = None

    def remember(self, zoom, fonts):
        self._zoom = zoom
        self._fonts = []
        for font in fonts:
            try:
                self._fonts.append((font, abs(int(font.cget('size')))))
            except (tk.TclError, ValueError, AttributeError):
                pass

    def preview(self, zoom):
        if not self._zoom:
            return
        ratio = zoom / self._zoom
        for font, base in self._fonts:
            size = -max(1, round(base * ratio))
            try:
                # Re-measuring every text costs a lot; only when the pixel size really changes.
                if int(font.cget('size')) != size:
                    font.configure(size=size)
            except (tk.TclError, ValueError):
                pass


def preview_scale(canvas, factor, anchor=None):
    """Scale what is already drawn on `canvas` around the origin.

    Shapes and positions follow the new zoom at once (a cheap Tk operation);
    text keeps its size until the real redraw replaces the preview.
    """
    if not factor or abs(factor - 1) < 1e-6:
        return
    try:
        # The point under the mouse (or the view centre) stays where it is.
        if anchor is None:
            anchor = (canvas.winfo_width() / 2, canvas.winfo_height() / 2)
        ax, ay = anchor
        px, py = canvas.canvasx(ax), canvas.canvasy(ay)
        canvas.scale('all', 0, 0, factor, factor)
        values = _region(canvas)
        if values:
            # Keep the region at least as large as the viewport plus the
            # offset, otherwise Tk clamps the view and the picture jumps.
            new = [v * factor for v in values]
            new[2] = max(new[2], px * factor - ax + canvas.winfo_width())
            new[3] = max(new[3], py * factor - ay + canvas.winfo_height())
            canvas.configure(scrollregion=tuple(new))
        _move_view_to(canvas, px * factor - ax, py * factor - ay)
    except (tk.TclError, ValueError):
        pass


# ---- smooth motion --------------------------------------------------------------------------------
FRAME_MS = 15          # ~60 frames per second
GLIDE_FRACTION = 0.35  # share of the remaining distance covered per frame (ease-out)


def wheel_notches(event) -> float:
    """Mouse-wheel notches of a <MouseWheel>/<Button-4/5> event (+ = away from the user).
    Windows reports 120 per notch (touchpads send fractions), macOS ±1."""
    num = getattr(event, 'num', None)
    if num == 4:
        return 1.0
    if num == 5:
        return -1.0
    delta = getattr(event, 'delta', 0) or 0
    try:
        system = event.widget.tk.call('tk', 'windowingsystem')
    except (AttributeError, tk.TclError):
        system = 'win32'
    return delta / 120.0 if system == 'win32' else float(delta)


class Glide:
    """Ease a value (a scroll offset, a zoom, a panel position) towards a target.

    `get()` reads the current value, `set_(value)` applies it, `bounds()`
    returns (low, high) or None. Several requests in a row add up, so fast
    wheel turns travel further without stutter. Runs on the Tk event loop.
    """
    def __init__(self, widget, get, set_, *, bounds=None, fraction=GLIDE_FRACTION,
                 epsilon=0.5, on_done=None):
        self.widget, self.get, self.set_, self.bounds = widget, get, set_, bounds
        self.fraction, self.epsilon, self.on_done = fraction, epsilon, on_done
        self.target = None
        self._job = None
        self.widget.bind('<Destroy>', self._on_destroy, add='+')

    def _on_destroy(self, event):
        if event.widget is self.widget:
            self.stop()

    @property
    def active(self):
        return self._job is not None

    def _clamp(self, value):
        limits = self.bounds() if self.bounds else None
        if limits:
            low, high = limits
            value = max(low, min(high, value))
        return value

    def by(self, delta):
        base = self.target if self.active and self.target is not None else self.get()
        self.to(base + delta)

    def to(self, value):
        self.target = self._clamp(value)
        if self._job is None:
            self._step()

    def stop(self):
        if self._job is not None:
            try:
                self.widget.after_cancel(self._job)
            except tk.TclError:
                pass
        self._job = None

    def _step(self):
        self._job = None
        try:
            current = self.get()
        except tk.TclError:
            return
        remaining = self.target - current
        if abs(remaining) <= self.epsilon:
            self.set_(self.target)
            if self.on_done:
                self.on_done()
            return
        self.set_(current + remaining * self.fraction)
        try:
            if abs(self.get() - current) < 1e-9:
                # Nothing moved (the widget clamps or snaps): stop, do not spin.
                if self.on_done:
                    self.on_done()
                return
        except tk.TclError:
            return
        try:
            self._job = self.widget.after(FRAME_MS, self._step)
        except tk.TclError:
            self._job = None


class SmoothCanvasScroll:
    """Mouse-wheel scrolling of a Tk canvas that glides instead of jumping.

    Wheel: vertical; Shift+wheel: horizontal. Ctrl+wheel stays free for zoom.
    """
    STEP_PX = 70

    def __init__(self, canvas):
        self.canvas = canvas
        self._y = Glide(canvas, lambda: canvas.canvasy(0), lambda v: self._move('y', v),
                        bounds=lambda: self._bounds('y'))
        self._x = Glide(canvas, lambda: canvas.canvasx(0), lambda v: self._move('x', v),
                        bounds=lambda: self._bounds('x'))
        for sequence, axis in (('<MouseWheel>', 'y'), ('<Shift-MouseWheel>', 'x'),
                               ('<Button-4>', 'y'), ('<Button-5>', 'y'),
                               ('<Shift-Button-4>', 'x'), ('<Shift-Button-5>', 'x')):
            canvas.bind(sequence, lambda event, a=axis: self.wheel(event, a), add='+')

    def stop(self):
        self._x.stop()
        self._y.stop()

    def wheel(self, event, axis='y'):
        notches = wheel_notches(event)
        if notches:
            (self._y if axis == 'y' else self._x).by(-notches * self.STEP_PX)
        return 'break'

    def _bounds(self, axis):
        region = _region(self.canvas)
        if not region:
            return None
        if axis == 'y':
            low, high, size = region[1], region[3], self.canvas.winfo_height()
        else:
            low, high, size = region[0], region[2], self.canvas.winfo_width()
        return low, max(low, high - size)

    def _move(self, axis, value):
        region = _region(self.canvas)
        if not region:
            return
        if axis == 'y':
            span = max(1.0, region[3] - region[1])
            self.canvas.yview_moveto((value - region[1]) / span)
        else:
            span = max(1.0, region[2] - region[0])
            self.canvas.xview_moveto((value - region[0]) / span)


class SmoothZoom:
    """Animated wheel zoom: every frame scales the picture a little (cheap
    canvas.scale), the real redraw runs once the animation and the wheel stop.

    `apply(factor, anchor)` previews a relative zoom; `finish()` redraws.
    """
    def __init__(self, widget, get_zoom, set_zoom, apply, finish, *, low=0.25, high=2.5):
        self.widget, self.get_zoom, self.set_zoom = widget, get_zoom, set_zoom
        self.apply, self.finish, self.low, self.high = apply, finish, low, high
        self.anchor = None
        import math
        self._log = math.log
        self._exp = math.exp
        self._glide = Glide(widget, self._get_log, self._set_log,
                            bounds=lambda: (self._log(self.low), self._log(self.high)),
                            fraction=0.45, epsilon=0.002, on_done=self._done)

    def _get_log(self):
        return self._log(self.get_zoom())

    def _set_log(self, value):
        old = self.get_zoom()
        new = self._exp(value)
        if abs(new - old) < 1e-9:
            return
        self.set_zoom(new)
        self.apply(new / old, self.anchor)

    def _done(self):
        self.finish()

    def by(self, factor, anchor=None):
        if factor <= 0:
            return
        self.anchor = anchor
        self._glide.by(self._log(factor))

    def stop(self):
        self._glide.stop()
