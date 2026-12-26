"""Move app windows by dragging unused background, without stealing controls."""
import tkinter as tk
from tkinter import ttk


def is_background(widget, x, y, window):
    if widget.winfo_toplevel() != window:
        return False
    kind = widget.winfo_class()
    if widget is window or kind in ('Frame', 'TFrame', 'Labelframe', 'TLabelframe'):
        return True
    if kind == 'TNotebook':
        return not widget.identify(x, y)
    if kind == 'Treeview':
        return widget.identify_region(x, y) == 'nothing' and not widget.identify_row(y)
    if kind == 'Canvas' and getattr(widget, '_window_drag_background', False):
        return not widget.find_overlapping(widget.canvasx(x), widget.canvasy(y), widget.canvasx(x), widget.canvasy(y))
    return False


class BackgroundDrag:
    def __init__(self, window):
        self.window = window
        self.anchor = None
        window.bind('<ButtonPress-1>', self.press, add='+')
        window.bind('<B1-Motion>', self.motion, add='+')
        window.bind('<ButtonRelease-1>', self.release, add='+')
        window.bind('<Unmap>', self.unmap, add='+')

    def movable(self):
        try:
            return self.window.state() == 'normal' and not bool(self.window.attributes('-fullscreen'))
        except tk.TclError:
            return False

    def press(self, event):
        self.anchor = None
        if self.movable() and is_background(event.widget, event.x, event.y, self.window):
            self.anchor = (event.x_root, event.y_root, self.window.winfo_x(), self.window.winfo_y())

    def motion(self, event):
        if not self.anchor or not self.movable():
            self.anchor = None
            return
        x, y, wx, wy = self.anchor
        dx, dy = event.x_root-x, event.y_root-y
        if abs(dx)+abs(dy) < 3:
            return
        self.window.geometry(f'+{wx+dx}+{wy+dy}')
        return 'break'

    def release(self, event=None):
        self.anchor = None

    def unmap(self, event):
        if event.widget is self.window:
            self.release()


def install(window):
    if not hasattr(window, '_background_drag'):
        window._background_drag = BackgroundDrag(window)
    return window._background_drag
