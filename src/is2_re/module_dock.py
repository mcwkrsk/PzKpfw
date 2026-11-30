"""Right-hand dock for module panels (AI assistant, checks, …).

One panel is visible at a time; every panel has a toggle button in the
top-right group of the main window. The dock is resizable by dragging its
left edge; the width and the last open panel are remembered.
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from .i18n import tr
from .ui_theme import _load_preferences, _save_preference, ui_scale


class DockPanel:
    def __init__(self, key, title, frame, button):
        self.key, self.title, self.frame, self.button = key, title, frame, button
        self.on_show = []


class ModuleDock(ttk.Frame):
    MIN_WIDTH = 280
    DEFAULT_WIDTH = 400

    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.panels: dict[str, DockPanel] = {}
        self.current: str | None = None
        self.is_open = False
        scale = ui_scale(app)
        stored = _load_preferences().get('dock_width')
        self.width = int(stored) if isinstance(stored, int) and stored >= self.MIN_WIDTH else round(self.DEFAULT_WIDTH * scale)
        self.configure(width=self.width)
        self.pack_propagate(False)
        # Drag handle on the left edge.
        self._grip = ttk.Frame(self, width=7, cursor='sb_h_double_arrow')
        self._grip.pack(side='left', fill='y')
        ttk.Separator(self, orient='vertical').pack(side='left', fill='y')
        body = ttk.Frame(self, padding=(10, 2, 0, 0))
        body.pack(side='left', fill='both', expand=True)
        header = ttk.Frame(body)
        header.pack(fill='x', pady=(0, 6))
        self._title = ttk.Label(header, text='', style='AppAccent.TLabel')
        self._title.pack(side='left')
        close = ttk.Button(header, text='✕', width=3, style='Quiet.TButton', command=self.hide)
        close.pack(side='right')
        close._tooltip_text = tr('Скрыть панель')
        self._stack = ttk.Frame(body)
        self._stack.pack(fill='both', expand=True)
        self._grip.bind('<ButtonPress-1>', self._drag_start)
        self._grip.bind('<B1-Motion>', self._drag)
        self._grip.bind('<ButtonRelease-1>', self._drag_end)
        self._drag_origin = None

    # ---- panels -------------------------------------------------------------------------------
    def add_panel(self, key, title, button_label, build, tooltip=''):
        if key in self.panels:
            raise ValueError(f'panel {key!r} already exists')
        frame = ttk.Frame(self._stack)
        button = ttk.Button(self.app, text=button_label, style='Quiet.TButton',
                            command=lambda: self.toggle(key))
        button._tooltip_text = tooltip or title
        panel = DockPanel(key, title, frame, button)
        self.panels[key] = panel
        build(frame)
        return panel

    def toggle(self, key):
        if self.is_open and self.current == key:
            self.hide()
        else:
            self.show(key)

    def show(self, key):
        panel = self.panels.get(key)
        if panel is None:
            return
        if self.current is not None and self.current in self.panels:
            old = self.panels[self.current]
            old.frame.pack_forget()
            old.button.state(['!pressed'])
        self.current = key
        panel.frame.pack(fill='both', expand=True)
        panel.button.state(['pressed'])
        self._title.configure(text=panel.title)
        if not self.is_open:
            self.is_open = True
            self._place()
        for callback in list(panel.on_show):
            try:
                callback()
            except Exception:
                pass
        _save_preference('dock_panel', key)

    def hide(self):
        if not self.is_open:
            return
        self.is_open = False
        if self.current in self.panels:
            self.panels[self.current].button.state(['!pressed'])
        self.pack_forget()
        _save_preference('dock_panel', None)

    def restore(self):
        """Reopen the panel that was open when the program was closed."""
        key = _load_preferences().get('dock_panel')
        if isinstance(key, str) and key in self.panels:
            self.show(key)

    def _place(self):
        # Packed before the notebook so the notebook takes what is left.
        self.configure(width=self.width)
        self.pack(side='right', fill='y', padx=(0, 20), pady=(0, 6), before=self.app.notebook)
        self.lift()

    # ---- resizing -----------------------------------------------------------------------------
    def _limits(self):
        try:
            available = self.app.winfo_width()
        except tk.TclError:
            available = 1200
        return round(self.MIN_WIDTH * ui_scale(self.app)), max(self.MIN_WIDTH, int(available * 0.6))

    def _drag_start(self, event):
        self._drag_origin = (event.x_root, self.width)

    def _drag(self, event):
        if self._drag_origin is None:
            return
        x0, w0 = self._drag_origin
        low, high = self._limits()
        width = max(low, min(high, w0 + (x0 - event.x_root)))
        if width != self.width:
            self.width = width
            self.configure(width=width)

    def _drag_end(self, _event):
        if self._drag_origin is not None:
            self._drag_origin = None
            _save_preference('dock_width', int(self.width))
