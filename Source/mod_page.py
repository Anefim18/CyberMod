"""Responsive Nexus mod reader. Text and links remain usable while the cover loads."""
from io import BytesIO
from tkinter import ttk
import tkinter as tk
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from neon_theme import BODY_FONT, CYAN, DISPLAY_FONT, FIELD, MUTED, PANEL, RED, SELECT, TEXT, YELLOW


class _DirectOnly(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def fetch_cover(url, user_agent):
    """Download only the public Nexus picture. Keep a bounded copy for resizes."""
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.netloc != "staticdelivery.nexusmods.com":
        return None
    request = Request(url, headers={"User-Agent": user_agent})
    limit = 6 * 1024 * 1024
    with build_opener(_DirectOnly).open(request, timeout=6) as response:
        if int(response.headers.get("Content-Length") or 0) > limit:
            return None
        data = response.read(limit + 1)
    if len(data) > limit:
        return None
    from PIL import Image
    with Image.open(BytesIO(data), formats=("JPEG", "PNG", "WEBP")) as src:
        if src.width * src.height > 16_000_000:
            return None
        src.thumbnail((1024, 576))
        return src.convert("RGB")


class ModReader:
    def __init__(self, parent, open_link):
        self._links = {}
        self._open = open_link
        self._resize_job = None
        self._cover = None
        self._photo = None
        self._image_id = None
        self._size = None
        self.text = text = tk.Text(parent, bg=FIELD, fg=TEXT, wrap="word", relief="flat",
                                   selectbackground=SELECT, selectforeground=TEXT, cursor="arrow",
                                   state="disabled", padx=15, pady=10, spacing2=2, highlightthickness=0,
                                   font=(BODY_FONT, 10), width=1, height=1, takefocus=True)
        bar = ttk.Scrollbar(parent, orient="vertical", command=text.yview)
        bar.pack(side="right", fill="y")
        text.configure(yscrollcommand=bar.set)
        text.pack(side="left", fill="both", expand=True)
        text.tag_configure("title", font=(DISPLAY_FONT, 18, "bold"), foreground=TEXT, spacing3=4)
        text.tag_configure("heading", font=(BODY_FONT, 11, "bold"), foreground=CYAN)
        text.tag_configure("metadata", foreground=MUTED, spacing3=3)
        text.tag_configure("note", foreground=MUTED, spacing3=6)
        text.tag_configure("requirements", foreground=YELLOW, spacing3=7)
        text.tag_configure("error", foreground=RED)
        text.tag_configure("picture", justify="center", spacing1=4, spacing3=10)
        text.tag_configure("external_link", foreground=CYAN, underline=True)
        text.tag_bind("external_link", "<Button-1>", self._follow)
        text.tag_bind("external_link", "<Enter>", lambda _: text.configure(cursor="hand2"))
        text.tag_bind("external_link", "<Leave>", lambda _: text.configure(cursor="arrow"))
        text.bind("<Configure>", self._schedule_resize)

    def _follow(self, event):
        for tag in self.text.tag_names(f"@{event.x},{event.y}"):
            if tag in self._links:
                self._open(self._links[tag])
                return "break"

    def render(self, title, metadata="", requirements="", body="", preview=None, error=False):
        text = self.text
        if self._resize_job:
            text.after_cancel(self._resize_job)
            self._resize_job = None
        self._image_id = self._photo = self._cover = self._size = None
        if self._links:
            text.tag_delete(*self._links)
            self._links.clear()
        text.configure(cursor="arrow", state="normal")
        text.delete("1.0", "end")
        text.insert("end", title + "\n", "title")
        if metadata:
            text.insert("end", metadata + "\n", "error" if error else "metadata")
        if requirements:
            text.insert("end", requirements + "\n", "requirements")
        text.mark_set("cover", "end-1c")
        text.mark_gravity("cover", "left")
        self._body(body, preview)
        text.configure(state="disabled")
        text.yview_moveto(0)

    def _body(self, body, preview):
        runs = []
        for line, style, url in preview or [(body, "", None)]:
            tags = [style] if style else []
            if url:
                key = "desc-url-%d" % len(self._links)
                self._links[key] = url
                tags.extend(("external_link", key))
            runs.extend((line, tuple(tags)))
        if runs:
            self.text.insert("end", *runs)

    def show_cover(self, cover):
        self._cover = cover
        self._resize()

    def _schedule_resize(self, event):
        if self._cover is not None:
            if self._resize_job:
                self.text.after_cancel(self._resize_job)
            self._resize_job = self.text.after(75, self._resize)

    def _resize(self):
        self._resize_job = None
        text = self.text
        if self._cover is None or text.winfo_width() < 70:
            return
        ratio = .78 if text.winfo_width() >= 800 else .53
        height = max(110, min(420, int(text.winfo_height() * ratio)))
        bounds = (text.winfo_width() - 36, height)
        if self._size == bounds:
            return
        self._size = bounds
        from PIL import ImageTk
        image = self._cover.copy()
        image.thumbnail(bounds)
        photo = ImageTk.PhotoImage(image, master=text)
        if self._image_id:
            text.image_configure(self._image_id, image=photo)
        else:
            text.configure(state="normal")
            text.insert("cover", "\n", "picture")
            self._image_id = text.image_create("cover", image=photo)
            text.tag_add("picture", "cover", "cover + 2 chars")
            text.configure(state="disabled")
        self._photo = photo
