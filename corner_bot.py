"""
Magic Pop auto-farmer for Fantage Project.

Loop:
  1. PLAY on the Magic Pop start screen
  2. hold D for 5 s to reach the corner, then spam SPACE
  3. death screen  -> click EXIT
  4. gem pop-up    -> click CLOSE
  5. in the room   -> click the Magic Pop jar/sign
  6. "Play?"       -> click YES, then back to 1

It finds each button by comparing the screen with the pictures in the
templates folder, so you can start it from any of those screens.

Hotkeys:
    G    start / pause
    F10  quit
    Emergency stop: slam the mouse into the top-left corner of the screen.

Test without clicking anything:
    python corner_bot.py --test shots\\death.png
"""

import argparse
import ctypes
import json
import os
import sys
import threading
import time

import cv2
import numpy as np

try:  # real pixel coordinates on scaled displays (must be before pyautogui)
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass

import keyboard  # noqa: E402
import mss  # noqa: E402
import pyautogui  # noqa: E402

TOGGLE_KEY = "g"            # start / pause the bot
QUIT_KEY = "f10"            # quit the bot
MOVE_KEY = "d"            # key held to walk into the corner ("Move with WASD" setting)
HOLD_SECONDS = 5.0          # how long to hold it
SPACE_HOLD = 0.04           # how long Space is held down on each cast
SPACE_INTERVAL = 0.04       # gap between casts (hold + gap = ~12 casts a second)
CHECK_INTERVAL = 0.5        # how often to look at the screen during a round
CLICK_SETTLE = 1.5          # wait after a click for the next screen to load

if getattr(sys, "frozen", False):
    # Running as MagicPopBot.exe: button pictures are unpacked into a temp
    # folder, but settings should live next to the exe so they're kept.
    HERE = os.path.dirname(sys.executable)
    TEMPLATE_DIR = os.path.join(sys._MEIPASS, "templates")
else:
    HERE = os.path.dirname(os.path.abspath(__file__))
    TEMPLATE_DIR = os.path.join(HERE, "templates")
CONFIG_PATH = os.path.join(HERE, "corner_bot_config.json")

# Button pictures and how closely the screen must match them (1.0 = identical).
BUTTONS = {
    "exit": 0.80,    # death screen
    "close": 0.80,   # gem pop-up
    "yes": 0.80,     # "Play?" prompt
    "play": 0.80,    # Magic Pop start screen
    "sign": 0.72,    # Magic Pop sign in the room
    "jar": 0.72,     # Magic Pop jar in the room
    "score": 0.80,   # SCORE badge: only visible while a round is on screen
}
MENU_ORDER = ["exit", "close", "yes", "play", "sign", "jar"]
SCALES = [1.0, 0.9, 1.1, 0.8, 1.25, 0.75, 1.5, 0.67, 1.75, 2.0, 0.5]

pyautogui.PAUSE = 0
pyautogui.FAILSAFE = True


# ---- keyboard input with real scan codes -----------------------------------
# pyautogui sends keys without a hardware scan code, and browser games that
# check which physical key was pressed (KeyboardEvent.code) ignore them.
# SendInput with both the virtual-key and scan code looks like a real keyboard.
from ctypes import wintypes  # noqa: E402

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_ULONG_PTR = ctypes.c_size_t
_KEYEVENTF_EXTENDEDKEY = 0x0001
_KEYEVENTF_KEYUP = 0x0002


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", _ULONG_PTR)]


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", _ULONG_PTR)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("ki", _KEYBDINPUT), ("mi", _MOUSEINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


_VK = {"space": 0x20, "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
       "shift": 0xA0, "enter": 0x0D}
_EXTENDED = {"left", "up", "right", "down"}


def _send_key(name, up):
    vk = _VK.get(name) or ord(name.upper())
    flags = _KEYEVENTF_KEYUP if up else 0
    if name in _EXTENDED:
        flags |= _KEYEVENTF_EXTENDEDKEY
    scan = _user32.MapVirtualKeyW(vk, 0)
    inp = _INPUT(type=1, u=_INPUTUNION(ki=_KEYBDINPUT(vk, scan, flags, 0, 0)))
    if _user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT)) != 1:
        raise OSError(f"SendInput failed for {name!r} (error {ctypes.get_last_error()})")


def key_down(name):
    _send_key(name, up=False)


def key_up(name):
    _send_key(name, up=True)


def load_config():
    if os.path.exists(CONFIG_PATH):
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}


def save_config(cfg):
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)


class Finder:
    """Looks for the button pictures on a screenshot."""

    def __init__(self, cfg, log=print):
        self.cfg = cfg
        self.log = log
        self.scale = cfg.get("scale")   # browser zoom relative to the templates, found once
        self.templates = {}
        for name in BUTTONS:
            img = cv2.imread(os.path.join(TEMPLATE_DIR, name + ".png"))
            if img is None:
                sys.exit(f"Missing templates/{name}.png")
            self.templates[name] = img
        self._cache = {}

    def _template(self, name, scale):
        key = (name, scale)
        if key not in self._cache:
            t = self.templates[name]
            self._cache[key] = t if scale == 1.0 else cv2.resize(
                t, None, fx=scale, fy=scale,
                interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_LINEAR)
        return self._cache[key]

    def score(self, screen, name):
        """Returns (score, (x, y) centre in screenshot pixels, scale)."""
        best = (0.0, None, None)
        for s in ([self.scale] if self.scale else SCALES):
            t = self._template(name, s)
            th, tw = t.shape[:2]
            if th > screen.shape[0] or tw > screen.shape[1]:
                continue
            res = cv2.matchTemplate(screen, t, cv2.TM_CCOEFF_NORMED)
            _, val, _, loc = cv2.minMaxLoc(res)
            if val > best[0]:
                best = (val, (loc[0] + tw // 2, loc[1] + th // 2), s)
            if val > 0.92:
                break
        return best

    def find(self, screen, name):
        val, pos, s = self.score(screen, name)
        if val < BUTTONS[name]:
            return None
        if self.scale is None and val >= 0.88:
            self.scale = s
            self.cfg["scale"] = s
            save_config(self.cfg)
            self.log(f"\nLocked onto the game at {s:.2f}x size (saved).")
        return pos

    def first_menu(self, screen, names=MENU_ORDER):
        for name in names:
            pos = self.find(screen, name)
            if pos:
                return name, pos
        return None, None


class Bot:
    def __init__(self, log=print):
        self.log = log
        self.cfg = load_config()
        self.toggle_key = self.cfg.get("toggle_key", TOGGLE_KEY)
        self.finder = Finder(self.cfg, log)
        self.total_casts = 0
        self.running = threading.Event()
        self.quit = threading.Event()
        self.rounds = 0

    # ---- input helpers --------------------------------------------------
    def click(self, mon, pos):
        # Glide onto the button, let the game register the hover, then press
        # and release like a person would. Games often ignore an instant
        # teleport-and-click.
        x, y = mon["left"] + pos[0], mon["top"] + pos[1]
        pyautogui.moveTo(x, y, duration=0.2)
        time.sleep(0.1)
        pyautogui.mouseDown()
        time.sleep(0.08)
        pyautogui.mouseUp()

    def wait(self, seconds):
        """Sleep, but wake up early if paused or quitting. True = keep going."""
        end = time.perf_counter() + seconds
        while time.perf_counter() < end:
            if not self.running.is_set() or self.quit.is_set():
                return False
            time.sleep(0.02)
        return True

    # ---- one round ------------------------------------------------------
    def play_round(self, sct, mon):
        self.rounds += 1
        self.log(f"\nRound {self.rounds}: casting spells and walking into the corner...")
        spamming = threading.Event()
        casts = [0]

        def spam():
            # Hold Space down briefly on every cast: games that read the
            # keyboard once per frame miss a press that is released instantly.
            while spamming.is_set():
                key_down("space")
                time.sleep(SPACE_HOLD)
                key_up("space")
                casts[0] += 1
                self.total_casts += 1
                time.sleep(SPACE_INTERVAL)

        spammer = threading.Thread(target=spam, daemon=True)
        spamming.set()
        spammer.start()   # shoot from the very start, while walking too
        try:
            # Resend key-down every few ms like a real held key, so the walk
            # still happens if the round starts listening a moment late.
            end = time.perf_counter() + HOLD_SECONDS
            while time.perf_counter() < end:
                if not self.running.is_set() or self.quit.is_set():
                    return
                key_down(MOVE_KEY)
                time.sleep(0.03)
            key_up(MOVE_KEY)
            self.log(f"In the corner ({casts[0]} casts so far). Casting until the round ends...")
            # Keep casting until any menu screen shows up (death screen etc.).
            while self.wait(CHECK_INTERVAL):
                screen = np.array(sct.grab(mon))[:, :, :3]
                name, _ = self.finder.first_menu(screen)
                if name:
                    self.log(f"Round over ({name} screen showing) after {casts[0]} casts.")
                    return
        finally:
            spamming.clear()
            if spammer.is_alive():
                spammer.join(timeout=1)
            key_up(MOVE_KEY)
            key_up("space")

    # ---- main loop ------------------------------------------------------
    def loop(self):
        with getattr(mss, "MSS", mss.mss)() as sct:
            mon = sct.monitors[0]   # all screens together
            idle_since = None
            last_click = None
            last_click_time = 0.0
            while not self.quit.is_set():
                if not self.running.is_set():
                    idle_since = None
                    time.sleep(0.1)
                    continue

                screen = np.array(sct.grab(mon))[:, :, :3]
                name, pos = self.finder.first_menu(screen)

                if name:
                    idle_since = None
                    label = {"exit": "EXIT", "close": "CLOSE", "yes": "YES",
                             "play": "PLAY", "sign": "Magic Pop", "jar": "Magic Pop"}[name]
                    if last_click == name:
                        self.log(f"Clicking {label} again (it didn't respond yet)")
                    else:
                        self.log(f"Clicking {label}")
                    self.click(mon, pos)
                    last_click = name
                    last_click_time = time.perf_counter()
                    if not self.wait(CLICK_SETTLE):
                        continue
                    if name == "play":
                        self.play_round(sct, mon)
                        last_click = None
                    continue

                # Nothing recognisable: a screen is loading, or you started the
                # bot mid-round. Only assume the latter if we haven't clicked
                # anything recently (the room can take a while to load).
                now = time.perf_counter()
                if idle_since is None:
                    idle_since = now
                    self.log("Looking for a Magic Pop button on screen...")
                if now - idle_since > 4 and now - last_click_time > 15:
                    self.log("\nNo buttons on screen for 4 s, assuming a round is in progress.")
                    self.play_round(sct, mon)
                    idle_since = None
                    last_click = None
                else:
                    self.wait(0.3)

    def toggle(self):
        if self.running.is_set():
            self.running.clear()
            self.log(f"\nPAUSED ({self.toggle_key.upper()} to resume)")
        else:
            self.running.set()
            self.log(f"\nRUNNING ({self.toggle_key.upper()} to pause)")

    def run(self):
        keyboard.add_hotkey(self.toggle_key, self.toggle)
        keyboard.add_hotkey(QUIT_KEY, self.quit.set)
        self.log(__doc__.split("Test without")[0])
        self.log(f"Open the game, then press {self.toggle_key.upper()}.")
        worker = threading.Thread(target=self._safe_loop, daemon=True)
        worker.start()
        try:
            while worker.is_alive() and not self.quit.wait(0.5):
                pass
        except KeyboardInterrupt:
            pass
        self.quit.set()
        worker.join(timeout=3)
        keyboard.unhook_all_hotkeys()
        key_up(MOVE_KEY)
        self.log(f"\nStopped after {self.rounds} round(s).")

    def _safe_loop(self):
        try:
            self.loop()
        except pyautogui.FailSafeException:
            self.log("\nMouse hit the screen corner: emergency stop.")
        except Exception:
            import traceback
            self.log("\nThe bot crashed:")
            self.log(traceback.format_exc())
        finally:
            self.quit.set()


def run_test(paths):
    finder = Finder({})
    for path in paths:
        img = cv2.imread(path)
        if img is None:
            print(f"{path}: could not read")
            continue
        scores = {n: finder.score(img, n) for n in BUTTONS}
        found = [n for n in MENU_ORDER if scores[n][0] >= BUTTONS[n]]
        detail = "  ".join(f"{n}={scores[n][0]:.2f}" for n in MENU_ORDER)
        action = f"click {found[0]} at {scores[found[0]][1]}" if found else "nothing to click"
        print(f"{os.path.basename(path):24} -> {action:28} [{detail}]")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Magic Pop auto-farmer")
    ap.add_argument("--test", nargs="+", metavar="IMAGE", help="check button finding on screenshots")
    args = ap.parse_args()
    if args.test:
        run_test(args.test)
    else:
        Bot().run()
