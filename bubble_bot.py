"""
Bubble mini-game bot for Fantage Project (playfantage.com).

It watches the game on screen, finds your wizard and the bubbles, then holds
the arrow keys to line up under a bubble and clicks to shoot it, dodging any
bubble that is about to land on you.

Hotkeys (work while the browser has focus):
    F8   set the game's TOP-LEFT corner to the current mouse position
    F9   set the game's BOTTOM-RIGHT corner to the current mouse position
    F6   start / pause the bot
    F10  quit

Run:
    python bubble_bot.py              normal run
    python bubble_bot.py --debug      also show a window with what the bot sees
    python bubble_bot.py --test-image sample.png
                                      check detection on a screenshot, no input sent
"""

import argparse
import ctypes
import json
import math
import os
import sys
import threading
import time

import cv2
import numpy as np

# Make screen coordinates match real pixels on scaled (125%, 150%...) displays.
# This must happen before pyautogui is imported.
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass

import keyboard  # noqa: E402
import mss  # noqa: E402
import pyautogui  # noqa: E402

pyautogui.PAUSE = 0          # no built-in delay after each action
pyautogui.FAILSAFE = True    # slam the mouse into the top-left screen corner to abort

CONFIG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bubble_bot_config.json")

# Sizes ending in _frac are fractions of the game's width/height, so the bot
# works no matter how big the browser window is.
DEFAULTS = {
    "region": None,                 # [left, top, width, height] in screen pixels
    "hud_frac": 0.15,               # top strip with stars/score is ignored
    "player_band_frac": 0.40,       # the wizard is searched for in the bottom 40%
    "player_hsv_lo": [30, 120, 120],  # lime green of the wizard's hat and pants
    "player_hsv_hi": [58, 255, 255],
    "bubble_min_s": 70,             # bubbles are bright and colorful;
    "bubble_min_v": 170,            # the room behind them is dark and muted
    "bubble_min_radius_frac": 0.008,
    "bubble_min_roundness": 0.45,   # filters out the thin shot/harpoon line
    "align_tol_frac": 0.012,        # how close counts as "under" a bubble
    "danger_height_frac": 0.30,     # bubbles this close above your head are threats
    "danger_margin_frac": 0.03,     # extra sideways safety room around you
    "lookahead_s": 0.25,            # how far ahead bubble motion is predicted
    "fire_mode": "click_bubble",    # click_bubble | click_above | key
    "fire_key": "space",            # used when fire_mode is "key"
    "fire_cooldown_s": 0.12,
    "fps": 60,
}


# --------------------------------------------------------------------------- config

def load_config():
    cfg = dict(DEFAULTS)
    if os.path.exists(CONFIG_PATH):
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            cfg.update(json.load(f))
    return cfg


def save_config(cfg):
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)


# --------------------------------------------------------------------------- detection

class Player:
    def __init__(self, x, top, bottom, half_w):
        self.x, self.top, self.bottom, self.half_w = x, top, bottom, half_w


class Bubble:
    def __init__(self, x, y, r):
        self.x, self.y, self.r = x, y, r
        self.vx = 0.0
        self.vy = 0.0


class Detector:
    def __init__(self, cfg):
        self.cfg = cfg
        self.last_player_x = None

    def find_player(self, hsv):
        h, w = hsv.shape[:2]
        y0 = int(h * (1 - self.cfg["player_band_frac"]))
        band = hsv[y0:]
        mask = cv2.inRange(band, np.array(self.cfg["player_hsv_lo"]), np.array(self.cfg["player_hsv_hi"]))
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        contours = [c for c in contours if cv2.contourArea(c) > (0.006 * w) ** 2]
        if not contours:
            return None

        def score(c):
            x, _, cw, _ = cv2.boundingRect(c)
            s = cv2.contourArea(c)
            if self.last_player_x is not None:  # prefer the blob near where we last saw the wizard
                s -= abs((x + cw / 2) - self.last_player_x) * 2
            return s

        main = max(contours, key=score)
        mx, _, mw, _ = cv2.boundingRect(main)
        cx = mx + mw / 2
        # Hat and pants are separate green blobs: merge everything near the main one.
        near = [c for c in contours
                if abs(cv2.boundingRect(c)[0] + cv2.boundingRect(c)[2] / 2 - cx) < 0.05 * w]
        xs, ys = [], []
        for c in near:
            x, y, cw, ch = cv2.boundingRect(c)
            xs += [x, x + cw]
            ys += [y, y + ch]
        left, right = min(xs), max(xs)
        px = (left + right) / 2
        self.last_player_x = px
        return Player(px, min(ys) + y0, max(ys) + y0, max((right - left) / 2, 0.025 * w))

    def find_bubbles(self, hsv, player):
        h, w = hsv.shape[:2]
        s, v = hsv[:, :, 1], hsv[:, :, 2]
        mask = ((s >= self.cfg["bubble_min_s"]) & (v >= self.cfg["bubble_min_v"])).astype(np.uint8) * 255
        mask[: int(h * self.cfg["hud_frac"])] = 0
        if player is not None:  # blank out the wizard so his cape isn't seen as a bubble
            x0 = int(player.x - player.half_w * 1.9)
            x1 = int(player.x + player.half_w * 1.9)
            mask[int(player.top - 0.01 * w):, max(x0, 0):max(x1, 0)] = 0
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((7, 7), np.uint8))
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        bubbles = []
        min_r = self.cfg["bubble_min_radius_frac"] * w
        for c in contours:
            (x, y), r = cv2.minEnclosingCircle(c)
            if r < min_r:
                continue
            # Convex hull so the white highlight on a bubble doesn't count against it.
            roundness = cv2.contourArea(cv2.convexHull(c)) / (math.pi * r * r)
            if roundness < self.cfg["bubble_min_roundness"]:
                continue
            bubbles.append(Bubble(x, y, r * 1.12))  # + the dark outline the mask misses
        return bubbles, mask

    def detect(self, bgr):
        hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
        player = self.find_player(hsv)
        bubbles, mask = self.find_bubbles(hsv, player)
        return player, bubbles, mask


class Tracker:
    """Matches bubbles between frames to estimate how fast each one moves."""

    def __init__(self, width):
        self.width = width
        self.prev = []
        self.prev_t = None

    def update(self, bubbles, t):
        if self.prev_t is not None and t > self.prev_t:
            dt = t - self.prev_t
            used = set()
            for b in bubbles:
                best, best_d = None, max(b.r * 1.5, 0.05 * self.width)
                for i, p in enumerate(self.prev):
                    if i in used or abs(p.r - b.r) > max(p.r, b.r) * 0.4:
                        continue
                    d = math.hypot(b.x - p.x, b.y - p.y)
                    if d < best_d:
                        best, best_d = i, d
                if best is not None:
                    used.add(best)
                    p = self.prev[best]
                    b.vx = 0.5 * p.vx + 0.5 * (b.x - p.x) / dt
                    b.vy = 0.5 * p.vy + 0.5 * (b.y - p.y) / dt
        self.prev = bubbles
        self.prev_t = t


# --------------------------------------------------------------------------- decisions

def decide(cfg, player, bubbles, w, h):
    """Returns (move_dir, bubble_to_shoot_or_None, threat_or_None, target_or_None).
    move_dir is -1 (left), 0 (stay) or 1 (right)."""
    look = cfg["lookahead_s"]
    tol = cfg["align_tol_frac"] * w
    margin = cfg["danger_margin_frac"] * w
    px = player.x

    def future_x(b):
        return min(max(b.x + b.vx * look, b.r), w - b.r)

    def can_hit(b):
        # The shot goes straight up from the wizard: it hits any bubble it passes through.
        return abs(b.x - px) < max(tol, 0.7 * b.r)

    shoot = None
    hittable = [b for b in bubbles if can_hit(b)]
    if hittable:
        shoot = max(hittable, key=lambda b: b.y)  # lowest one first

    # Threats: bubbles about to come down on the wizard.
    threats = []
    for b in bubbles:
        bottom = b.y + b.r + max(b.vy, 0) * look
        close_above = bottom > player.top - cfg["danger_height_frac"] * h
        close_side = abs(future_x(b) - px) < b.r + player.half_w + margin
        if close_above and close_side:
            threats.append(b)

    if threats:
        threat = max(threats, key=lambda b: b.y + b.r)
        if can_hit(threat):
            return 0, threat, threat, None
        direction = 1 if px >= future_x(threat) else -1
        room = player.half_w + 2 * threat.r
        if (direction == -1 and px - room < 0) or (direction == 1 and px + room > w):
            direction = -direction  # cornered: dash underneath instead
        return direction, shoot, threat, None

    if not bubbles:
        return 0, None, None, None

    target = min(bubbles, key=lambda b: abs(future_x(b) - px))
    dx = future_x(target) - px
    if abs(dx) <= max(tol, 0.5 * target.r):
        return 0, shoot or target, None, target
    return (1 if dx > 0 else -1), shoot, None, target


# --------------------------------------------------------------------------- input

class Controller:
    def __init__(self, cfg):
        self.cfg = cfg
        self.held = None
        self.last_fire = 0.0

    def move(self, direction):
        key = {-1: "left", 0: None, 1: "right"}[direction]
        if key == self.held:
            return
        if self.held:
            pyautogui.keyUp(self.held)
        if key:
            pyautogui.keyDown(key)
        self.held = key

    def fire(self, region, player, bubble):
        now = time.perf_counter()
        if now - self.last_fire < self.cfg["fire_cooldown_s"]:
            return
        self.last_fire = now
        left, top, w, h = region
        mode = self.cfg["fire_mode"]
        if mode == "key":
            pyautogui.press(self.cfg["fire_key"])
            return
        if mode == "click_bubble" and bubble is not None:
            x, y = bubble.x, bubble.y
        else:
            x, y = player.x, player.top - 0.2 * h
        # Keep the click inside the play area so the browser never loses focus.
        x = min(max(x, 5), w - 5)
        y = min(max(y, h * self.cfg["hud_frac"] + 5), h - 5)
        pyautogui.click(int(left + x), int(top + y))

    def release(self):
        self.move(0)


# --------------------------------------------------------------------------- drawing

def annotate(img, player, bubbles, decision):
    out = img.copy()
    move, shoot, threat, target = decision if decision else (0, None, None, None)
    for b in bubbles:
        color = (0, 255, 255)
        if b is target:
            color = (255, 200, 0)
        if b is threat:
            color = (0, 0, 255)
        cv2.circle(out, (int(b.x), int(b.y)), int(b.r), color, 2)
        if b is shoot:
            cv2.putText(out, "SHOOT", (int(b.x - b.r), int(b.y - b.r - 6)),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 0, 255), 2)
    if player:
        cv2.rectangle(out, (int(player.x - player.half_w), int(player.top)),
                      (int(player.x + player.half_w), int(player.bottom)), (0, 255, 0), 2)
        cv2.line(out, (int(player.x), int(player.top)), (int(player.x), 0), (0, 255, 0), 1)
        label = {-1: "<- LEFT", 0: "STAY", 1: "RIGHT ->"}[move]
        cv2.putText(out, label, (int(player.x - 40), int(player.top - 10)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 0), 2)
    else:
        cv2.putText(out, "wizard not found", (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 0, 255), 2)
    return out


# --------------------------------------------------------------------------- modes

def run_test_image(path, cfg):
    img = cv2.imread(path)
    if img is None:
        sys.exit(f"Could not read {path}")
    h, w = img.shape[:2]
    player, bubbles, mask = Detector(cfg).detect(img)
    decision = decide(cfg, player, bubbles, w, h) if player else None
    print(f"image {w}x{h}")
    print("wizard:", f"x={player.x:.0f} top={player.top:.0f} half_w={player.half_w:.0f}" if player else "NOT FOUND")
    for b in bubbles:
        print(f"bubble: x={b.x:.0f} y={b.y:.0f} r={b.r:.0f}")
    if decision:
        move, shoot, threat, target = decision
        print("decision: move", {-1: "left", 0: "stay", 1: "right"}[move],
              "| shoot" if shoot else "| hold fire", "| THREAT" if threat else "")
    base = os.path.splitext(path)[0]
    cv2.imwrite(base + "_detected.png", annotate(img, player, bubbles, decision))
    cv2.imwrite(base + "_mask.png", mask)
    print(f"saved {base}_detected.png and {base}_mask.png")


def run_live(cfg, debug):
    state = {"active": False, "quit": False, "corner": None}
    lock = threading.Lock()

    def toggle():
        with lock:
            if not cfg["region"]:
                print("\nSet the game area first: F8 on its top-left corner, F9 on its bottom-right.")
                return
            state["active"] = not state["active"]
            print("\nBot", "RUNNING" if state["active"] else "PAUSED")

    def set_top_left():
        state["corner"] = pyautogui.position()
        print(f"\nTop-left set to {tuple(state['corner'])}. Now point at the bottom-right corner and press F9.")

    def set_bottom_right():
        if state["corner"] is None:
            print("\nPress F8 on the top-left corner first.")
            return
        x0, y0 = state["corner"]
        x1, y1 = pyautogui.position()
        if x1 - x0 < 100 or y1 - y0 < 100:
            print("\nThat area is too small. Try F8 / F9 again.")
            return
        with lock:
            cfg["region"] = [int(x0), int(y0), int(x1 - x0), int(y1 - y0)]
            save_config(cfg)
        print(f"\nGame area saved: {cfg['region']}. Press F6 to start.")

    def quit_bot():
        state["quit"] = True

    keyboard.add_hotkey("f6", toggle)
    keyboard.add_hotkey("f8", set_top_left)
    keyboard.add_hotkey("f9", set_bottom_right)
    keyboard.add_hotkey("f10", quit_bot)

    print(__doc__.split("Run:")[0])
    if cfg["region"]:
        print(f"Using saved game area {cfg['region']}. Start the mini game, then press F6.")
    else:
        print("First, point the mouse at the game's top-left corner and press F8.")

    detector = Detector(cfg)
    controller = Controller(cfg)
    tracker = None
    frame_time = 1.0 / cfg["fps"]
    last_status = 0.0
    frames = 0
    missing_since = None

    try:
        with mss.mss() as sct:
            while not state["quit"]:
                start = time.perf_counter()
                with lock:
                    region = cfg["region"]
                    active = state["active"]
                if not region:
                    time.sleep(0.1)
                    continue
                left, top, w, h = region
                if tracker is None or tracker.width != w:
                    tracker = Tracker(w)

                img = np.array(sct.grab({"left": left, "top": top, "width": w, "height": h}))[:, :, :3]
                player, bubbles, _ = detector.detect(img)
                tracker.update(bubbles, start)
                decision = decide(cfg, player, bubbles, w, h) if player else None

                if active and decision:
                    missing_since = None
                    move, shoot, _, _ = decision
                    controller.move(move)
                    if shoot is not None:
                        controller.fire(region, player, shoot)
                else:
                    controller.release()
                    if active and player is None:
                        missing_since = missing_since or start

                frames += 1
                if start - last_status > 1.0:
                    status = "RUNNING" if active else "paused"
                    where = f"wizard x={player.x:.0f}" if player else "wizard not found"
                    if missing_since and start - missing_since > 2:
                        where += " (is the mini game open and the area right?)"
                    print(f"\r[{status}] {frames} fps | {where} | {len(bubbles)} bubbles      ",
                          end="", flush=True)
                    frames, last_status = 0, start

                if debug:
                    view = annotate(img, player, bubbles, decision)
                    cv2.imshow("bubble bot view (keep this window off the game)", view)
                    cv2.waitKey(1)

                spare = frame_time - (time.perf_counter() - start)
                if spare > 0:
                    time.sleep(spare)
    except pyautogui.FailSafeException:
        print("\nMouse hit the screen corner: emergency stop.")
    finally:
        controller.release()
        keyboard.unhook_all_hotkeys()
        if debug:
            cv2.destroyAllWindows()
        print("\nBot stopped.")


def main():
    parser = argparse.ArgumentParser(description="Fantage bubble mini-game bot")
    parser.add_argument("--debug", action="store_true", help="show what the bot sees")
    parser.add_argument("--test-image", metavar="PNG", help="test detection on a screenshot")
    args = parser.parse_args()
    cfg = load_config()
    if args.test_image:
        run_test_image(args.test_image, cfg)
    else:
        run_live(cfg, args.debug)


if __name__ == "__main__":
    main()
