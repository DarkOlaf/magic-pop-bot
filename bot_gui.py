"""
Magic Pop Bot window (v1.1).

Start it with MagicPopBot.exe, "Start Magic Pop Bot.bat", or:  python bot_gui.py

The bot plays in its own game window (see browser_bot.py), so there's no
hotkey: Start Bot farms, Stop Bot hands the game to you.

The background is whatever image is saved as background.png / .jpg / .webp
next to this file (or the exe). Without one, the window is plain dark.
"""

import glob
import os
import queue
import time
import tkinter as tk

from PIL import Image, ImageDraw, ImageFilter, ImageTk

import corner_bot as cb
import game_audio
import winutil
from browser_bot import PROFILE_DIR, BrowserBot

HERE = cb.HERE  # the bot's folder, or the folder holding MagicPopBot.exe
H = 740
COL_CX = 220    # centre of the 440 px controls column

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
    "blue": "#60a5fa",
    "red": "#f87171",
    "log_bg": "#120d22",
}
FONT = "Segoe UI"

# Which part of the background picture to keep when it's cropped to the window
FOCUS_X, FOCUS_Y = 0.70, 0.35

# Frosted-glass panels: (x0, y0, x1, y1, corner radius, darkness 0-255)
PANELS = [
    (20, 16, 420, 78, 14, 150),     # title
    (20, 92, 420, 264, 14, 165),    # status
    (20, 394, 420, 522, 14, 165),   # how it works
    (20, 536, 420, 700, 14, 175),   # activity log
    (20, 708, 420, 734, 10, 165),   # footer
]
STAT_BOXES = [(36, 176, 150, 248), (160, 176, 280, 248), (290, 176, 404, 248)]

STATES = {  # bot state -> (dot colour, headline)
    "closed": ("faint", "Ready"),
    "opening": ("amber", "Opening the game…"),
    "idle": ("amber", "Stopped: your turn to play"),
    "farming": ("green", "Farming"),
    "playing": ("green", "Farming: in a round"),
    "login": ("blue", "Log in needed"),
    "lost": ("amber", "Go to the Magic Pop room"),
    "error": ("red", "Something went wrong"),
}

HOW_IT_WORKS = ("The bot plays in its own game window, hidden off-screen, so you can keep "
                "using your PC or minimize this window.\n\n"
                "Press Stop Bot any time to take over and play yourself.")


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


def fmt_duration(seconds):
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}h {m:02d}m" if h else f"{m}m {s:02d}s"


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
        winutil.set_process_app_id()  # share one taskbar button with the game window
        self.logs = queue.Queue()
        self.bot = BrowserBot(log=lambda msg: self.logs.put(str(msg)))
        self.cfg = cb.load_config()
        self.muted = bool(self.cfg.get("game_muted", False))
        self._last_mute = 0.0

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
        self.log("Ready. Press Start Bot to begin farming.")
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
        self.dot = self.cv.create_oval(38, 114, 50, 126, fill=C["faint"], outline="")
        self.status_txt = self.text(60, 120, "Ready", size=14, weight="bold")
        self.activity_txt = self.text(38, 150, "", fill=C["muted"], width=364)
        self.rounds_txt = self.text(48, 200, "0", size=16, weight="bold")
        self.text(48, 230, "Rounds played", size=8, fill=C["muted"])
        self.casts_txt = self.text(172, 200, "0", size=16, weight="bold")
        self.text(172, 230, "Spells cast", size=8, fill=C["muted"])
        self.time_txt = self.text(302, 200, "0m 00s", size=16, weight="bold")
        self.text(302, 230, "Farming time", size=8, fill=C["muted"])

        # buttons
        self.main_btn = CanvasButton(self.cv, (20, 278, 420, 330), "▶   Start Bot", self.on_main,
                                     C["accent"], C["accent_hi"], (FONT, 13, "bold"))
        self.game_btn = CanvasButton(self.cv, (20, 340, 290, 380), "Open game to play yourself",
                                     self.on_game_button, C["card_hi"], C["line"], (FONT, 10, "bold"),
                                     radius=10)
        self.mute_btn = CanvasButton(self.cv, (300, 340, 420, 380), "", self.on_mute,
                                     C["card_hi"], C["line"], (FONT, 10, "bold"), radius=10)

        # how it works
        self.text(38, 416, "How it works", size=10, weight="bold")
        self.text(38, 438, HOW_IT_WORKS, fill=C["muted"], width=364, anchor="nw")

        # activity log
        self.text(36, 554, "Activity", weight="bold", fill=C["muted"])
        self.log_box = tk.Text(self.root, bg=C["log_bg"], fg=C["muted"], font=("Consolas", 9),
                               relief="flat", wrap="word", padx=8, pady=6, state="disabled",
                               cursor="arrow", highlightthickness=0, bd=0)
        self.log_box.tag_config("time", foreground="#8a7fb0")
        self.cv.create_window(32, 570, window=self.log_box, anchor="nw", width=376, height=118)

        # footer
        self.text(COL_CX, 721, "Closing this window also closes the game window",
                  size=8, fill=C["faint"], anchor="center")

    # ------------------------------------------------------------------ actions
    def on_main(self):
        if self.bot.farming:
            self.bot.stop()
        else:
            self.bot.start()

    def on_mute(self):
        self.muted = not self.muted
        self.cfg["game_muted"] = self.muted
        cb.save_config(self.cfg)
        self.apply_mute()
        self.log("Game sound muted." if self.muted else "Game sound on.")

    def apply_mute(self):
        game_audio.apply_mute(self.muted, PROFILE_DIR)
        self._last_mute = time.time()

    def on_game_button(self):
        if not self.bot.window_open:
            self.bot.open_game()
        else:
            self.bot.show(not self.bot.visible)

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

        bot = self.bot
        state = bot.state if bot.window_open or bot.state == "error" else "closed"
        color, headline = STATES.get(state, STATES["closed"])
        self.cv.itemconfig(self.dot, fill=C[color])
        self.cv.itemconfig(self.status_txt, text=headline)

        if bot.farming:
            self.main_btn.set_text("■   Stop Bot")
            self.main_btn.set_colors(C["card_hi"], C["line"])
        else:
            self.main_btn.set_text("▶   Start Bot")
            self.main_btn.set_colors(C["accent"], C["accent_hi"])

        if not bot.window_open:
            self.game_btn.set_text("Open game to play yourself")
        else:
            self.game_btn.set_text("Hide game window" if bot.visible else "Show game window")

        self.mute_btn.set_text("🔊  Unmute" if self.muted else "🔇  Mute")
        # The game's mixer entry only appears once it makes a sound (and is new after
        # each restart), so keep re-applying the choice every couple of seconds.
        if bot.window_open and time.time() - self._last_mute > 2:
            self.apply_mute()

        self.cv.itemconfig(self.rounds_txt, text=str(bot.rounds))
        self.cv.itemconfig(self.casts_txt, text=f"{bot.total_casts:,}")
        if bot.farm_started and bot.farming:
            self._farm_total = getattr(self, "_farm_base", 0) + time.time() - bot.farm_started
        elif getattr(self, "_farm_total", None) is not None:
            self._farm_base = self._farm_total
        self.cv.itemconfig(self.time_txt, text=fmt_duration(getattr(self, "_farm_total", 0)))
        self.root.after(150, self.poll)

    def on_close(self):
        self.bot.close()
        self.bot.join(timeout=8)
        self.root.destroy()

    def run(self):
        self.root.mainloop()


if __name__ == "__main__":
    App().run()
