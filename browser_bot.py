"""
Magic Pop bot that plays inside its own game window (v1.1).

The bot opens playfantage.com as an app window in a separate Edge profile
(no address bar or tabs, purple icon, grouped with the bot on the taskbar).
While farming, the window is parked off-screen and the bot reads/controls the
page directly: screenshots come from the page, clicks/keys go into the page.
Your real mouse and keyboard are never used.

Stop Bot doesn't close the game: it brings the window back so you can play
yourself. Start Bot hides it again and carries on.

(Edge stops drawing a *minimized* window, so the window is moved off-screen
instead of minimized while the bot farms.)
"""

import os
import queue
import threading
import time
import traceback

import cv2
import numpy as np

import corner_bot as cb
import winutil

URL = "https://playfantage.com/game"
GAME_TITLE = "Magic Pop Bot — Game"
ICON = os.path.join(os.path.dirname(cb.TEMPLATE_DIR), "icon.ico")
VIEWPORT = {"width": 1280, "height": 800}
PROFILE_DIR = os.environ.get("MAGICPOPBOT_PROFILE") or os.path.join(
    os.environ.get("LOCALAPPDATA") or cb.HERE, "MagicPopBot", "browser-profile")
HIDDEN_POS = (-12000, -12000)   # far off every screen
SHOWN_POS = (80, 40)

MOVE_KEY = "ArrowRight"   # works whether or not Fantage's "Move with WASD" is on
HOLD_SECONDS = 5.0        # walk into the corner
SPACE_HOLD_MS = 40
SPACE_GAP_MS = 40
CHECK_INTERVAL = 0.5      # how often to look at the screen during a round
CLICK_SETTLE = 1.5        # wait after a click for the next screen
LOST_AFTER = 8.0          # seconds of "no known screen" before asking you for help

FLAGS = [
    "--disable-background-timer-throttling",
    "--disable-renderer-backgrounding",
    "--disable-backgrounding-occluded-windows",
    "--no-first-run",
    "--window-size=1296,900",
]

# Keep our name on the game window (the site would otherwise set its own).
TITLE_JS = f"""(() => {{
  const t = {GAME_TITLE!r};
  const keep = () => {{ if (document.title !== t) document.title = t; }};
  document.addEventListener('DOMContentLoaded', keep);
  setInterval(keep, 500);
}})();"""

LABELS = {"exit": "EXIT", "close": "CLOSE", "yes": "YES", "play": "PLAY",
          "sign": "the Magic Pop sign", "jar": "the Magic Pop jar"}


class StopFarming(Exception):
    pass


class WindowClosed(Exception):
    pass


class BrowserBot:
    """Runs in its own thread. The GUI calls start(), stop(), show() and close()."""

    def __init__(self, log=print):
        self.log = log
        # closed | opening | idle | farming | playing | login | lost | error
        self.state = "closed"
        self.rounds = 0
        self.total_casts = 0
        self.farm_started = None
        self.visible = False
        self._auto_shown = False
        self._farm = threading.Event()
        self._quit = threading.Event()
        self._cmds = queue.Queue()
        self._thread = None
        self._last_decorate = 0.0
        self.finder = cb.Finder({"scale": 1.0}, log=log)  # the page is always 1280x800, no zoom

    # ---------------------------------------------------------------- GUI API
    @property
    def window_open(self):
        return self._thread is not None and self._thread.is_alive()

    @property
    def farming(self):
        return self._farm.is_set() and self.window_open

    def start(self):
        """Start farming (opens the game window first if needed)."""
        self._farm.set()
        self.farm_started = time.time()
        self._cmds.put(("show", False, False))
        self._open()

    def stop(self):
        """Stop farming and hand the game window to you."""
        self._farm.clear()
        self.farm_started = None
        self._cmds.put(("show", True, True))

    def open_game(self):
        """Open the game window to play yourself (no farming)."""
        self._cmds.put(("show", True, True))
        self._open()

    def show(self, visible):
        self._cmds.put(("show", visible, True))

    def close(self):
        self._farm.clear()
        self._quit.set()

    def join(self, timeout=None):
        if self._thread is not None:
            self._thread.join(timeout)

    def _open(self):
        if self.window_open:
            return
        self._quit.clear()
        self.state = "opening"
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    # ---------------------------------------------------------------- thread
    def _run(self):
        from playwright.sync_api import sync_playwright
        try:
            with sync_playwright() as p:
                self.log("Opening the game window...")
                start_hidden = self._farm.is_set()
                pos = HIDDEN_POS if start_hidden else SHOWN_POS
                try:
                    ctx = p.chromium.launch_persistent_context(
                        PROFILE_DIR, channel="msedge", headless=False, viewport=VIEWPORT,
                        args=FLAGS + [f"--window-position={pos[0]},{pos[1]}", f"--app={URL}"])
                except Exception as exc:
                    msg = str(exc).strip().splitlines()[0]
                    if "msedge" in msg.lower() or "executable" in msg.lower():
                        self.log("Couldn't find Microsoft Edge. Install Edge and try again.")
                    else:
                        self.log("Couldn't open the game window. If another Magic Pop Bot is "
                                 f"running, close it first. ({msg})")
                    self.state = "error"
                    self._farm.clear()
                    return
                try:
                    ctx.add_init_script(TITLE_JS)
                    self.page = ctx.pages[0] if ctx.pages else ctx.new_page()
                    for extra in ctx.pages[1:]:
                        extra.close()
                    self.page.wait_for_load_state("load", timeout=60000)
                    if "playfantage" not in self.page.url:
                        self.page.goto(URL, wait_until="load", timeout=60000)
                    self.page.evaluate(TITLE_JS)
                    self.cdp = ctx.new_cdp_session(self.page)
                    self.window_id = self.cdp.send("Browser.getWindowForTarget")["windowId"]
                    self.visible = not start_hidden
                    self._decorate(force=True)
                    self.log("Game window ready" + (" (hidden while the bot farms)." if start_hidden else "."))
                    self._session()
                finally:
                    try:
                        ctx.close()
                    except Exception:
                        pass
        except WindowClosed:
            self.log("The game window was closed.")
        except Exception:
            if not self._quit.is_set():
                self.log("The bot hit an error:\n" + traceback.format_exc())
                self.state = "error"
                self._farm.clear()
                return
        self._farm.clear()
        self.state = "closed"

    def _session(self):
        """Lives as long as the game window: farms while Start is on, idles otherwise."""
        while not self._quit.is_set():
            if self._farm.is_set():
                try:
                    self._farm_loop()
                except StopFarming:
                    if self._quit.is_set():
                        return
                    self._release_keys()
                    self._apply_cmds()
                    self.state = "idle"
                    self.log("Bot stopped. The game is yours: play as long as you like, "
                             "then press Start Bot to farm again.")
            else:
                self.state = "idle"
                self._apply_cmds()
                self._decorate()
                self._wait(0.1)

    # ---------------------------------------------------------------- helpers
    def _alive(self):
        if self.page.is_closed():
            raise WindowClosed()

    def _apply_cmds(self):
        while not self._cmds.empty():
            cmd, visible, by_user = self._cmds.get()
            if cmd == "show":
                self._set_visible(visible)
                if by_user:
                    self._auto_shown = False

    def _check(self):
        """Handle GUI commands; raise StopFarming when Stop or Close was pressed."""
        self._alive()
        self._apply_cmds()
        self._decorate()
        if self._quit.is_set() or not self._farm.is_set():
            raise StopFarming()

    def _wait(self, seconds):
        try:
            self.page.wait_for_timeout(seconds * 1000)
        except Exception:
            self._alive()
            raise

    def _sleep(self, seconds):
        end = time.time() + seconds
        while True:
            self._check()
            left = end - time.time()
            if left <= 0:
                return
            self._wait(min(left, 0.05))

    def _decorate(self, force=False):
        """Purple icon, our title and our taskbar group for the game window."""
        now = time.time()
        if not force and now - self._last_decorate < 3:
            return
        self._last_decorate = now
        hwnd = winutil.find_window(GAME_TITLE)
        if hwnd:
            if os.path.exists(ICON):
                winutil.set_window_icon(hwnd, ICON)
            if force:
                winutil.set_window_app_id(hwnd, icon_path=ICON if os.path.exists(ICON) else None)

    def _set_visible(self, visible):
        x, y = SHOWN_POS if visible else HIDDEN_POS
        self.cdp.send("Browser.setWindowBounds", {"windowId": self.window_id, "bounds": {"windowState": "normal"}})
        self.cdp.send("Browser.setWindowBounds", {"windowId": self.window_id, "bounds": {"left": x, "top": y}})
        if visible:
            self.page.bring_to_front()
        self.visible = visible

    def _auto_show(self, reason):
        self.log(reason)
        if not self.visible:
            self._set_visible(True)
            self._auto_shown = True

    def _auto_hide(self):
        if self._auto_shown and self.visible:
            self._set_visible(False)
            self._auto_shown = False
            self.log("Hiding the game window again and farming.")

    def _release_keys(self):
        try:
            self.page.keyboard.up(MOVE_KEY)
            self.page.keyboard.up("Space")
        except Exception:
            pass

    def _grab(self):
        png = self.page.screenshot()
        return cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_COLOR)

    def _click(self, pos):
        self.page.mouse.move(pos[0], pos[1], steps=5)
        self._sleep(0.1)
        self.page.mouse.down()
        self._sleep(0.08)
        self.page.mouse.up()

    def _login_needed(self):
        try:
            return self.page.get_by_placeholder("Email").is_visible(timeout=200)
        except Exception:
            return False

    # ---------------------------------------------------------------- farming
    def _farm_loop(self):
        self.state = "farming"
        lost_since = None
        while True:
            self._check()
            img = self._grab()
            name, pos = self.finder.first_menu(img)

            if name:
                lost_since = None
                if self.state in ("login", "lost"):
                    self._auto_hide()
                self.state = "farming"
                self.log(f"Clicking {LABELS[name]}")
                self._click(pos)
                self._sleep(CLICK_SETTLE)
                if name == "play":
                    self._play_round()
                continue

            if self.finder.find(img, "score"):
                lost_since = None
                self._auto_hide()
                self._play_round()
                continue

            if self._login_needed():
                if self.state != "login":
                    self.state = "login"
                    self._auto_show("Please log in to Fantage in the game window, then go to the "
                                    "Magic Pop room. Tick \"Keep me logged in\" so you only do this once.")
                self._sleep(1)
                continue

            lost_since = lost_since or time.time()
            if time.time() - lost_since > LOST_AFTER and self.state != "lost":
                self.state = "lost"
                self._auto_show("Can't see Magic Pop. Go to the room with the Magic Pop sign "
                                "in the game window; the bot carries on from there.")
            self._sleep(0.5)

    def _play_round(self):
        self.rounds += 1
        self.state = "playing"
        self.log(f"Round {self.rounds}: walking into the corner and casting spells...")
        kb = self.page.keyboard
        start = time.time()
        next_check = start + CHECK_INTERVAL
        walking = True
        casts = 0
        try:
            while True:
                now = time.time()
                if walking:
                    if now - start < HOLD_SECONDS:
                        kb.down(MOVE_KEY)        # repeated like a real held key
                    else:
                        kb.up(MOVE_KEY)
                        walking = False
                kb.down("Space")
                self._sleep(SPACE_HOLD_MS / 1000)
                kb.up("Space")
                casts += 1
                self.total_casts += 1
                self._sleep(SPACE_GAP_MS / 1000)

                if now >= next_check:
                    next_check = now + CHECK_INTERVAL
                    img = self._grab()
                    name, _ = self.finder.first_menu(img)
                    if name or not self.finder.find(img, "score"):
                        self.log(f"Round {self.rounds} over after {casts} spells.")
                        return
        finally:
            self._release_keys()
            if self.state == "playing":
                self.state = "farming"
