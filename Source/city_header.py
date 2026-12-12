"""Responsive CyberMod wordmark and local skyline."""
import tkinter as tk
from tkinter import font

from PIL import Image, ImageOps, ImageTk

from neon_theme import ASSETS, BG, BORDER, CYAN, MONO_FONT, PANEL, PINK, TEXT, YELLOW


def welcome_badge(parent):
    badge = tk.Canvas(parent, width=138, height=138, bg=PANEL, highlightthickness=0, borderwidth=0)
    for offset in range(15, 130, 18):
        badge.create_line(8, offset, 130, offset, fill="#1d2a48")
        badge.create_line(offset, 8, offset, 130, fill="#1d2a48")
    badge.create_oval(17, 17, 121, 121, fill=BG, outline=BORDER)
    for angle, color in ((10, CYAN), (190, PINK)):
        badge.create_arc(12, 12, 126, 126, start=angle, extent=140, style="arc", width=3, outline=color)
        badge.create_arc(8, 8, 130, 130, start=angle+75, extent=48, style="arc", outline=color)
    for offset, color in ((-3, CYAN), (3, PINK), (0, TEXT)):
        badge.create_text(69 + offset, 68, text="К", fill=color, font=("Segoe UI Black", 40, "italic"))
    return badge


class CityHeader(tk.Canvas):
    def __init__(self, parent, version):
        super().__init__(parent, height=96, background=BG, borderwidth=0, highlightthickness=0)
        self.wordmark = font.Font(self, family="Segoe UI Black", size=29, slant="italic")
        self.caption = font.Font(self, family=MONO_FONT, size=10, weight="bold")
        with Image.open(ASSETS / "neon_header.png") as image:
            self.skyline = image.convert("RGBA")
        self._job = None
        self.image_id = self.create_image(0, 0, anchor="nw")
        self.title_id = self.create_text(0, 0, text="CYBER", font=self.wordmark, fill=TEXT, anchor="w")
        self.suffix_id = self.create_text(0, 0, text="MOD", font=self.wordmark, fill=YELLOW, anchor="w")
        self.caption_id = self.create_text(0, 0, text=f"CYBERPUNK 2077   /   v{version}",
                                           font=self.caption, fill=CYAN, anchor="w")
        self.bind("<Configure>", self._position_content)
        parent.bind("<Configure>", self._fit_window, add="+")

    def _fit_window(self, event):
        if event.widget is self.master:
            height = 68 if event.height < 700 else min(124, max(88, event.height // 8))
            if height != int(self.cget("height")):
                self.configure(height=height)

    def _position_content(self, event):
        compact = event.height < 85
        self.wordmark.configure(size=23 if compact else 29)
        baseline = event.height // 2 - 10
        self.coords(self.title_id, 23, baseline)
        self.coords(self.suffix_id, 23 + self.wordmark.measure("CYBER"), baseline)
        self.coords(self.caption_id, 26, event.height // 2 + (17 if compact else 21))
        if self._job:
            self.after_cancel(self._job)
        if hasattr(self, "art"):
            self._job = self.after(65, self._fit_art)
        else:
            self._fit_art()

    def _fit_art(self):
        self._job = None
        width, height = self.winfo_width(), self.winfo_height()
        frame = ImageOps.fit(self.skyline, (width, height), method=Image.Resampling.BILINEAR,
                             centering=(.72, .55))
        self.art = ImageTk.PhotoImage(frame, master=self)
        self.itemconfigure(self.image_id, image=self.art)
