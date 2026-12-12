"""Palette and native Tk widgets for the CyberMod desktop theme."""
import ctypes
from pathlib import Path
import struct
import sys
import tkinter as tk
from tkinter import ttk
import zlib

BG = "#0c1022"
PANEL = "#131b32"
PANEL2 = "#1c2a46"
FIELD = "#10172c"
BORDER = "#33476a"
YELLOW = "#edff4a"
CYAN = "#56f4f0"
PINK = "#ff91d6"
SELECT = "#164e60"
TEXT = "#f0f6ff"
MUTED = "#acbbd7"
GREEN = "#82f3bf"
AMBER = "#ffd28f"
RED = "#ff96b4"
OFF = "#8390b0"
DISPLAY_FONT = "Bahnschrift"
BODY_FONT = "Segoe UI"
MONO_FONT = "Consolas"
ASSETS = Path(__file__).resolve().parent


def dark_caption(window):
    """Ask Windows to draw its normal caption controls in dark mode."""
    if sys.platform != "win32":
        return

    def apply(event):
        if event.widget is not window:
            return
        get_ancestor = ctypes.windll.user32.GetAncestor
        get_ancestor.argtypes = (ctypes.c_void_p, ctypes.c_uint)
        get_ancestor.restype = ctypes.c_void_p
        hwnd = ctypes.c_void_p(get_ancestor(window.winfo_id(), 2))
        dark = ctypes.c_int(1)
        set_attribute = ctypes.windll.dwmapi.DwmSetWindowAttribute
        if set_attribute(hwnd, 20, ctypes.byref(dark), ctypes.sizeof(dark)) != 0:
            set_attribute(hwnd, 19, ctypes.byref(dark), ctypes.sizeof(dark))

    window.bind("<Map>", apply, add="+")


def add_backdrop(parent, photo):
    canvas = tk.Canvas(parent, background=BG, borderwidth=0, highlightthickness=0, takefocus=False)
    artwork = canvas.create_image(0, 0, image=photo)
    canvas.bind("<Configure>", lambda event: canvas.coords(artwork, event.width // 2, event.height // 2))
    canvas.place(x=0, y=0, relwidth=1, relheight=1)
    return canvas


def surface(parent, *, padding=14):
    if isinstance(padding, int):
        padding = (padding, padding)
    if len(padding) == 2:
        padding = (*padding, *padding)
    left, top, right, bottom = padding
    frame = tk.Frame(parent, bg=BG)
    paint = tk.Canvas(frame, background=BG, borderwidth=0, highlightthickness=0, takefocus=False)
    paint.place(x=0, y=0, relwidth=1, relheight=1)
    body = tk.Frame(frame, bg=PANEL, padx=0, pady=0)
    body.pack(fill="both", expand=True, padx=(left, right), pady=(top, bottom))
    outline = paint.create_polygon(0, 0, 0, 0, 0, 0, fill=PANEL, outline=BORDER, smooth=True)

    def reshape(event):
        w, h = event.width - 1, event.height - 1
        r = min(15, w // 2, h // 2)
        paint.coords(outline, r, 0, w-r, 0, w, 0, w, r, w, h-r,
                     w, h, w-r, h, r, h, 0, h, 0, h-r, 0, r, 0, 0)

    paint.bind("<Configure>", reshape)
    return frame, body


def _rgb(value):
    return bytes.fromhex(value.lstrip("#"))


def _chunk(kind, payload):
    return (struct.pack(">I", len(payload)) + kind + payload
            + struct.pack(">I", zlib.crc32(kind + payload)))


def _tile(master, fill, border, outside, radius, size, gradient):
    """Draw a small antialiased tile whose edges and center can stretch in ttk."""
    width, height = size
    primary = _rgb(fill)
    secondary = _rgb(gradient or fill)
    edge = _rgb(border or fill)
    surround = _rgb(outside)
    pixels = bytearray()
    for y in range(height):
        pixels.append(0)
        fraction = y / (height - 1)
        center = tuple(round(a + (b - a) * fraction) for a, b in zip(primary, secondary))
        solid = bytes(center)
        for x in range(width):
            inset = min(x, y, width - 1 - x, height - 1 - y)
            if inset >= radius:
                pixels.extend(solid)
                continue
            dx = max(radius - x - .5, x + .5 - (width - radius), 0)
            dy = max(radius - y - .5, y + .5 - (height - radius), 0)
            distance = (dx * dx + dy * dy) ** .5
            opacity = max(0, min(1, radius + .5 - distance))
            inner = max(0, min(1, radius - .5 - distance)) if inset else 0
            pixels.extend(round(c + (a + (b - a) * inner - c) * opacity)
                          for a, b, c in zip(edge, center, surround))
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    png = (b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", header)
           + _chunk(b"IDAT", zlib.compress(pixels)) + _chunk(b"IEND", b""))
    return tk.PhotoImage(master=master, data=png, format="png")


def style_controls(style, root):
    # Keep image references for the lifetime of the Tcl theme.
    photos = []
    root.neon_tiles = photos

    def skin(name, fill, border, radius, *states, gradient=None, size=(96, 36), outside=PANEL):
        normal = _tile(root, fill, border, outside, radius, size, gradient)
        photos.append(normal)
        images = [normal]
        for state, state_fill, state_border in states:
            photo = _tile(root, state_fill, state_border, outside, radius, size, None)
            photos.append(photo)
            images.append((state, photo))
        style.element_create(name, "image", *images, border=radius + 1, sticky="nsew",
                             padding=0, width=0, height=0)

    def rounded_button(name, fill, border, color, hover, pressed, *, gradient=None, padding=(13, 7)):
        element = name.replace("TButton", "neon.border")
        skin(element, fill, border, 7,
             ("disabled", "#242740", "#383e5a"), ("pressed", pressed, border),
             ("focus", hover, CYAN), ("active", hover, border), gradient=gradient)
        style.layout(name, [(element, {"sticky": "nsew", "children": [
            ("Button.padding", {"sticky": "nsew", "children": [
                ("Button.label", {"sticky": "nsew"})]})]})])
        style.configure(name, foreground=color, font=(BODY_FONT, 10, "bold"), padding=padding,
                        width=0, background=PANEL)
        style.map(name, foreground=[("disabled", "#a3acc9")])

    style.configure("TButton", background="#23314f", foreground=TEXT, borderwidth=0, relief="flat",
                    padding=(12, 7), font=(BODY_FONT, 10, "bold"), width=0)
    style.map("TButton", background=[("disabled", "#1c253e"), ("pressed", "#203a52"),
                                     ("focus", "#354665"), ("active", "#304564")],
              foreground=[("disabled", "#a3acc9")])
    rounded_button("Launch.TButton", "#f3ff72", "#f5ff95", "#10182b", "#f8ff99", "#cbda35",
                   gradient="#e4fa34", padding=(23, 9))
    rounded_button("Accent.TButton", "#75fff3", "#8ffffc", "#091829", "#a4fff8", "#39ccce",
                   gradient="#3de1e4", padding=(15, 8))
    rounded_button("Pink.TButton", "#362343", "#944979", "#ffc4ed", "#503357", "#472b50")
    style.configure("Filter.TButton", padding=(10, 7))
    style.configure("Active.Filter.TButton", background="#173e50", foreground=CYAN, padding=(10, 7))
    style.map("Active.Filter.TButton", background=[("pressed", "#22445a"), ("active", "#2b5870")])
    style.configure("Compact.TButton", padding=(10, 6), font=(BODY_FONT, 9, "bold"))

    style.configure("TEntry", padding=(11, 7), foreground=TEXT, insertcolor=CYAN,
                    fieldbackground=FIELD, bordercolor=BORDER, lightcolor=FIELD, darkcolor=FIELD)
    style.map("TEntry", foreground=[("disabled", MUTED)],
              fieldbackground=[("readonly", PANEL2)], bordercolor=[("focus", CYAN)])

    skin("Neon.tab", BG, BG, 8,
         ("selected focus", "#8cfff2", YELLOW), ("selected", CYAN, "#99fff9"),
         ("active", PANEL2, BORDER), outside=BG)
    style.layout("TNotebook.Tab", [("Neon.tab", {"sticky": "nsew", "children": [
        ("Notebook.padding", {"sticky": "nsew", "children": [
            ("Notebook.label", {"sticky": ""})]})]})])
    style.configure("TNotebook.Tab", padding=(15, 8), font=(BODY_FONT, 10, "bold"),
                    background=BG, expand=(0, 0, 0, 0))
    style.map("TNotebook.Tab", padding=[("selected", (15, 8))],
              foreground=[("selected", BG), ("active", TEXT), ("!selected", MUTED)])
