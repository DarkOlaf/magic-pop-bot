"""
Window for the Magic Pop bot (corner_bot.py).

Start it with "Start Magic Pop Bot.bat", or:  python bot_gui.py

The background is whatever image is saved as background.png / .jpg / .webp
next to this file. Replace that file to change it, or delete it for a plain
dark background.
"""

import glob
import os
import queue
import threading
import time
import tkinter as tk

import keyboard
from PIL import Image, ImageDraw, ImageFilter, ImageTk

import corner_bot as cb

HERE = cb.HERE  # the bot's folder, or the folder holding MagicPopBot.exe
H = 740
COL_CX = 220         # centre of the 440 px controls column

C = {
    "bg": "#151026",
    "card_hi": "#2b2147",
    "line": "#4a3b75",
    "text": "#ffffff",
    "muted": "#d6cdf0",
    "faint": "#b4a8d6",
    "accent": "#a855f7",
    "accent_hi": "#c084fc",
    "green": "#34d399",
    "amber": "#fbbf24",
    "red": "#f87171",
    "log_bg": "#120d22",
}
FONT = "Segoe UI"

# Keys the bot presses by itself: using one as the hotkey would make the bot pause itself.
RESERVED = {cb.MOVE_KEY, "space"}

# Which part of the background picture to keep when it's cropped to the window
# (0 = left/top edge, 1 = right/bottom edge).
FOCUS_X, FOCUS_Y = 0.70, 0.35

# Frosted-glass panels: (x0, y0, x1, y1, corner radius, darkness 0-255)
PANELS = [
    (20, 16, 420, 78, 14, 150),     # title
    (20, 92, 420, 264, 14, 165),    # status
    (20, 364, 420, 522, 14, 165),   # hotkey
    (20, 536, 420, 700, 14, 175),   # activity log
    (20, 708, 420, 734, 10, 165),   # footer
]
STAT_BOXES = [(36, 176, 223, 248), (233, 176, 404, 248)]


def pretty_key(key):
    return " + ".join(part.upper() if len(part) <= 3 else part.title() for part in key.split("+"))


def find_background():
    for ext in ("png", "jpg", "jpeg", "webp"):
        hits = glob.glob(os.path.join(HERE, f"background.{ext}"))
        if hits:
            return hits[0]
    return None


BG_PATH = find_background()
# With a picture the window widens so it shows beside the controls column.
W = 800 if BG_PATH else 440


def build_background(path):
    """Background picture cropped to the window, with frosted-glass panels baked in."""
    base = Image.new("RGB", (W, H), C["bg"])
    if path:
        try:
            img = Image.open(path).convert("RGB")
            scale = max(W / img.width, H / img.height)
            img = img.resize((round(img.width * scale), round(img.height * scale)), Image.LANCZOS)
            left = int(min(max(img.width * FOCUS_X - W / 2, 0), img.width - W))
            top = int(min(max(img.height * FOCUS_Y - H / 2, 0), img.height - H))
            base = img.crop((left, top, left + W, top + H))
        except Exception:
            pass
    base = base.convert("RGBA")
    blurred = base.filter(ImageFilter.GaussianBlur(10))

    for x0, y0, x1, y1, r, dark in PANELS:
        mask = Image.new("L", (W, H), 0)
        ImageDraw.Draw(mask).rounded_rectangle((x0, y0, x1, y1), r, fill=255)
        base = Image.composite(blurred, base, mask)
        tint = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        ImageDraw.Draw(tint).rounded_rectangle((x0, y0, x1, y1), r, fill=(18, 12, 34, dark),
                                               outline=(255, 255, 255, 55), width=1)
        base = Image.alpha_composite(base, tint)

    boxes = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(boxes)
    for box in STAT_BOXES:
        d.rounded_rectangle(box, 10, fill=(255, 255, 255, 22))
    return ImageTk.PhotoImage(Image.alpha_composite(base, boxes))


def round_rect(cv, x0, y0, x1, y1, r, **kw):
    pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1,
           x1 - r, y1, x0 + r, y1, x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]
    return cv.create_polygon(pts, smooth=True, **kw)


class CanvasButton:
    """Rounded button drawn on the canvas, with a hover colour."""

    def __init__(self, cv, box, text, command, bg, hover, font, radius=12):
        self.cv, self.command, self.colors, self.hovered = cv, command, (bg, hover), False
        tag = f"btn{id(self)}"
        x0, y0, x1, y1 = box
        self.rect = round_rect(cv, x0, y0, x1, y1, radius, fill=bg, outline="", tags=tag)
        self.label = cv.create_text((x0 + x1) / 2, (y0 + y1) / 2, text=text, fill="#ffffff",
                                    font=font, tags=tag)
        cv.tag_bind(tag, "<Enter>", lambda e: self._hover(True))
        cv.tag_bind(tag, "<Leave>", lambda e: self._hover(False))
        cv.tag_bind(tag, "<Button-1>", lambda e: self.command())

    def _hover(self, on):
        self.hovered = on
        self.cv.config(cursor="hand2" if on else "")
        self.cv.itemconfig(self.rect, fill=self.colors[on])

    def set_colors(self, bg, hover):
        if (bg, hover) != self.colors:
            self.colors = (bg, hover)
            self.cv.itemconfig(self.rect, fill=self.colors[self.hovered])

    def set_text(self, text):
        self.cv.itemconfig(self.label, text=text)


class App:
    def __init__(self):
        self.logs = queue.Queue()
        self.bot = cb.Bot(log=lambda msg: self.logs.put(str(msg)))
        self.hotkey_handle = None
        self.capturing = False
        self.worker = None

        self.root = tk.Tk()
        self.root.title("Magic Pop Bot")
        icon = os.path.join(os.path.dirname(cb.TEMPLATE_DIR), "icon.ico")
        if os.path.exists(icon):
            self.root.iconbitmap(icon)
        self.root.configure(bg=C["bg"])
        self.root.geometry(f"{W}x{H}")
        self.root.resizable(False, False)
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

        self.build()
        self.bind_hotkey(self.bot.toggle_key)
        self.start_worker()
        self.log("Ready. Open Magic Pop's room or start screen, then press Start.")
        self.poll()

    # ------------------------------------------------------------------ layout
    def text(self, x, y, text, size=9, weight="normal", fill=None, anchor="w", width=None, shadow=False):
        font = (FONT, size, weight)
        if shadow:
            self.cv.create_text(x + 1, y + 1, text=text, font=font, fill="#000000",
                                anchor=anchor, width=width)
        return self.cv.create_text(x, y, text=text, font=font, fill=fill or C["text"],
                                   anchor=anchor, width=width)

    def build(self):
        self.cv = tk.Canvas(self.root, width=W, height=H, highlightthickness=0, bd=0, bg=C["bg"])
        self.cv.pack()
        self.bg_image = build_background(BG_PATH)  # keep a reference or Tk drops it
        self.cv.create_image(0, 0, image=self.bg_image, anchor="nw")

        # title
        self.text(36, 47, "✦", size=20, fill=C["accent_hi"])
        self.text(66, 38, "Magic Pop Bot", size=16, weight="bold")
        self.text(67, 61, "Fantage auto-farmer", size=9, fill=C["muted"])

        # status
        self.dot = self.cv.create_oval(38, 114, 50, 126, fill=C["amber"], outline="")
        self.status_txt = self.text(60, 120, "Paused", size=14, weight="bold")
        self.activity_txt = self.text(38, 150, "", fill=C["muted"], width=364)
        self.rounds_txt = self.text(50, 200, "0", size=16, weight="bold")
        self.text(50, 230, "Rounds played", size=8, fill=C["muted"])
        self.casts_txt = self.text(247, 200, "0", size=16, weight="bold")
        self.text(247, 230, "Spells cast", size=8, fill=C["muted"])

        # start / pause
        self.main_btn = CanvasButton(self.cv, (20, 278, 420, 330), "▶   Start", self.toggle_bot,
                                     C["accent"], C["accent_hi"], (FONT, 13, "bold"))
        self.hint_txt = self.text(COL_CX, 346, "", size=9, anchor="center", shadow=True)

        # hotkey
        self.text(38, 388, "Start / Pause hotkey", size=10, weight="bold")
        self.text(38, 410, "Works even while the game window is focused.", fill=C["muted"])
        self.keycap = round_rect(self.cv, 36, 430, 196, 474, 10, fill=C["card_hi"],
                                 outline=C["line"], width=2)
        self.keycap_txt = self.text(116, 452, "", size=13, weight="bold", anchor="center")
        self.change_btn = CanvasButton(self.cv, (316, 434, 404, 470), "Change", self.start_capture,
                                       C["card_hi"], C["line"], (FONT, 10, "bold"), radius=10)
        self.key_msg = self.text(38, 498, "", fill=C["muted"], width=364)

        # activity log
        self.text(36, 554, "Activity", weight="bold", fill=C["muted"])
        self.log_box = tk.Text(self.root, bg=C["log_bg"], fg=C["muted"], font=("Consolas", 9),
                               relief="flat", wrap="word", padx=8, pady=6, state="disabled",
                               cursor="arrow", highlightthickness=0, bd=0)
        self.log_box.tag_config("time", foreground="#8a7fb0")
        self.cv.create_window(32, 570, window=self.log_box, anchor="nw", width=376, height=118)

        # footer
        self.text(COL_CX, 721, "Emergency stop: slam the mouse into the screen's top-left corner",
                  size=8, fill=C["faint"], anchor="center")

        self.update_keycap()

    # ------------------------------------------------------------------ bot control
    def start_worker(self):
        self.bot.quit.clear()
        self.worker = threading.Thread(target=self.bot._safe_loop, daemon=True)
        self.worker.start()

    def toggle_bot(self):
        if self.capturing:
            return
        if self.worker is None or not self.worker.is_alive():  # restarted after an emergency stop
            self.bot.running.clear()
            self.start_worker()
        self.bot.toggle()

    def bind_hotkey(self, key):
        if self.hotkey_handle is not None:
            keyboard.remove_hotkey(self.hotkey_handle)
            self.hotkey_handle = None
        self.hotkey_handle = keyboard.add_hotkey(key, lambda: self.root.after(0, self.toggle_bot))

    # ------------------------------------------------------------------ hotkey picker
    def start_capture(self):
        if self.capturing:
            return
        if self.bot.running.is_set():
            self.bot.toggle()  # pause first, or the bot's own Space/D presses would be recorded
        self.capturing = True
        if self.hotkey_handle is not None:
            keyboard.remove_hotkey(self.hotkey_handle)
            self.hotkey_handle = None
        self.cv.itemconfig(self.keycap_txt, text="Press a key…", fill=C["accent_hi"])
        self.cv.itemconfig(self.keycap, outline=C["accent"])
        self.cv.itemconfig(self.key_msg, fill=C["muted"],
                           text="Press the key (or combo like Ctrl+G) you want. Esc cancels.")

        def wait_for_key():
            key = keyboard.read_hotkey(suppress=False)
            self.root.after(0, self.finish_capture, key)

        threading.Thread(target=wait_for_key, daemon=True).start()

    def finish_capture(self, key):
        self.capturing = False
        key = (key or "").strip().lower()
        if key in ("", "esc"):
            self.cv.itemconfig(self.key_msg, text="Cancelled. Hotkey unchanged.", fill=C["muted"])
        elif key in RESERVED:
            self.cv.itemconfig(self.key_msg, fill=C["red"],
                               text=f"{pretty_key(key)} can't be used: the bot presses it "
                                    "while playing and would pause itself.")
        else:
            try:
                self.bind_hotkey(key)
            except Exception as exc:  # unknown key name
                self.cv.itemconfig(self.key_msg, text=f"Couldn't use that key ({exc}).", fill=C["red"])
            else:
                self.bot.toggle_key = key
                self.bot.cfg["toggle_key"] = key
                cb.save_config(self.bot.cfg)
                self.cv.itemconfig(self.key_msg, fill=C["green"],
                                   text=f"Saved. Press {pretty_key(key)} to start or pause.")
                self.log(f"Hotkey set to {pretty_key(key)}.")
        if self.hotkey_handle is None:
            self.bind_hotkey(self.bot.toggle_key)
        self.update_keycap()

    def update_keycap(self):
        self.cv.itemconfig(self.keycap_txt, text=pretty_key(self.bot.toggle_key), fill=C["text"])
        self.cv.itemconfig(self.keycap, outline=C["line"])

    # ------------------------------------------------------------------ updates
    def log(self, msg):
        self.logs.put(msg)

    def poll(self):
        while not self.logs.empty():
            for line in self.logs.get().strip("\n").splitlines():
                if not line.strip():
                    continue
                self.log_box.config(state="normal")
                self.log_box.insert("end", time.strftime("%H:%M:%S  "), "time")
                self.log_box.insert("end", line + "\n")
                lines = int(self.log_box.index("end-1c").split(".")[0])
                if lines > 300:
                    self.log_box.delete("1.0", f"{lines - 300}.0")
                self.log_box.config(state="disabled")
                self.log_box.see("end")
                self.cv.itemconfig(self.activity_txt, text=line.strip())

        stopped = self.worker is None or not self.worker.is_alive()
        running = self.bot.running.is_set() and not stopped
        if stopped:
            color, text, btn = C["red"], "Stopped", "▶   Restart"
        elif running:
            color, text, btn = C["green"], "Running", "❚❚   Pause"
        else:
            color, text, btn = C["amber"], "Paused", "▶   Start"
        self.cv.itemconfig(self.dot, fill=color)
        self.cv.itemconfig(self.status_txt, text=text)
        self.main_btn.set_text(btn)
        if running:
            self.main_btn.set_colors(C["card_hi"], C["line"])
        else:
            self.main_btn.set_colors(C["accent"], C["accent_hi"])
        self.cv.itemconfig(self.hint_txt, text=f"or press {pretty_key(self.bot.toggle_key)} anywhere")
        self.cv.itemconfig(self.rounds_txt, text=str(self.bot.rounds))
        self.cv.itemconfig(self.casts_txt, text=f"{self.bot.total_casts:,}")
        self.root.after(150, self.poll)

    def on_close(self):
        self.bot.running.clear()
        self.bot.quit.set()
        try:
            keyboard.unhook_all()
        except Exception:
            pass
        if self.worker is not None:
            self.worker.join(timeout=2)
        cb.key_up(cb.MOVE_KEY)
        cb.key_up("space")
        self.root.destroy()

    def run(self):
        self.root.mainloop()


if __name__ == "__main__":
    App().run()
