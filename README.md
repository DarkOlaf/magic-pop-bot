# Magic Pop Bot

Auto-farmer for the Magic Pop mini game in Fantage Project.

## Download (no Python needed)

1. Go to **[Releases](../../releases/latest)** and download `MagicPopBot.exe`.
2. Double-click it. Windows may say *"Windows protected your PC"* because the exe
   isn't signed: click **More info → Run anyway**. Some antivirus programs also
   flag bots that press keys and click for you.
3. In Fantage, turn on **Settings → Interface → Move with WASD**, and keep the
   browser zoom at 100%.
4. Open Magic Pop's room or start screen and press **Start** (or **G**).

Settings are saved in `corner_bot_config.json` next to the exe. To add a background,
put a picture named `background.png`, `.jpg` or `.webp` next to the exe.

To build the exe yourself, run `.\build_exe.ps1`.

## The window (easiest)

Double-click **`Start Magic Pop Bot.bat`**, or run `python bot_gui.py`.

- **Start / Pause** button, or press your hotkey (G by default) from anywhere.
- **Change** next to the hotkey: click it, then press the key or combo you want
  (for example F6 or Ctrl+G). It's saved for next time. Esc cancels. D and Space
  aren't allowed because the bot presses them itself.
- The window shows Running/Paused, rounds played, spells cast and an activity log.
- Keep the window off the game, since the bot needs to see the game's buttons.
  It's 800 px wide, so your second monitor is a good place for it.
- **Background picture (optional):** put any picture in this folder named
  `background.png`, `.jpg` or `.webp` and the window uses it, with frosted panels
  over it. Without one you get a plain dark background. No picture is included in
  this repository. To choose which part of a picture stays in view, change
  `FOCUS_X` / `FOCUS_Y` near the top of `bot_gui.py`.

## Setup

Needs Python 3 on Windows, then:

```powershell
python -m pip install opencv-python numpy mss pyautogui keyboard pillow
```

If the window doesn't open from the .bat file, run `python bot_gui.py` in a
terminal to see the error.

## Auto-farmer without the window: `corner_bot.py`

```powershell
python corner_bot.py
```

Press **G** (or the hotkey you picked in the window) on any of these screens and it loops forever:

1. Magic Pop start screen: clicks **PLAY**.
2. In the round: spams Space the whole time (about 12 casts a second) and
   holds **D** for the first 5 s to reach the corner.
   This needs **Settings → Interface → Move with WASD** turned on in Fantage.
3. Death screen: clicks **EXIT**.
4. Gem pop-up: clicks **CLOSE**.
5. Room: clicks the **Magic Pop** sign (or the jar if the sign is covered).
6. "Play?" prompt: clicks **YES**, then goes back to step 1.

**G** pauses or resumes (so don't type G in the Fantage chat while it runs), **F10** quits.
To use a different key, change `TOGGLE_KEY` at the top of `corner_bot.py`.
Keys are sent with real hardware scan codes, which the game needs to notice them.
In an emergency, slam the mouse into the top-left corner of the screen. Don't use the keyboard or mouse while it runs, since it
needs the game window to stay focused. Keep the game visible, not covered or minimized.

It finds the buttons by matching the pictures in `templates/`, which were cut from
your screenshots. It works out the browser's zoom automatically on the first match
and saves it to `corner_bot_config.json`. **If you change the browser zoom,
delete that file.** If a button stops being found, take a new screenshot, crop
just that button, and save it over the matching file in `templates/`.

Check button finding on your own screenshots without clicking anything:

```powershell
python corner_bot.py --test death_screen.png room.png
```

You can change `MOVE_KEY`, `HOLD_SECONDS`, `SPACE_INTERVAL` and `CLICK_SETTLE` at the top of the file.

## Full bot: `bubble_bot.py`

Plays the bubble-popping mini game on playfantage.com. It watches the screen,
finds your wizard (by the lime-green hat and pants) and the bubbles (bright,
colorful circles), then:

- shoots any bubble that is directly overhead,
- dodges a bubble that's about to land on it (or dashes underneath when pinned against a wall),
- otherwise walks under the nearest bubble and fires.

## Setup (once)

```powershell
python -m pip install opencv-python numpy mss pyautogui keyboard
```

## Use

1. Open the mini game in your browser. Keep the browser zoom and window size
   the same every time you play.
2. Run `python bubble_bot.py --debug`. Use `--debug` the first time so you can see what it detects.
3. Hover the mouse over the **top-left corner of the game picture** (just inside
   the white frame) and press **F8**.
4. Hover over the **bottom-right corner** and press **F9**. The area is saved to
   `bubble_bot_config.json`, so you only need to do this again if you move or resize the window.
5. Click into the game, start a round, and press **F6** to start or pause the bot.
6. Press **F10** to quit. In an emergency, slam the mouse into the top-left
   corner of your screen.

## Tuning (`bubble_bot_config.json`)

Every setting below can be added to the config file to override its default value.

| Setting | What it does |
|---|---|
| `fire_mode` | `click_bubble` (default) clicks on the target bubble. `click_above` clicks straight above the wizard. `key` presses `fire_key` instead. |
| `bubble_min_s` / `bubble_min_v` | Lower these if faint or dark bubbles are missed. Raise them if bits of the background get circled. |
| `player_hsv_lo` / `player_hsv_hi` | The wizard's green color range. Change these if you wear a different outfit color. |
| `danger_height_frac` | Raise it to make the bot dodge earlier and more cautiously. |
| `lookahead_s` | How far ahead (in seconds) the bot predicts where bubbles are moving. |

To check detection without the bot pressing anything, run it on a screenshot:

```powershell
python bubble_bot.py --test-image sample.png
```

This writes `sample_detected.png` (what it found) and `sample_mask.png`.
