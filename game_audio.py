"""Mute / unmute only the bot's game window, through the Windows volume mixer.

The bot's Edge runs with its own profile folder, and its audio process shows up
in the Windows mixer with that folder on its command line. Muting that mixer
entry silences the game without touching any other app or browser.
"""

import os

try:
    from pycaw.pycaw import AudioUtilities
except Exception:  # pycaw missing: the button just does nothing
    AudioUtilities = None

_known = {}  # pid -> belongs to the bot's Edge?


def _is_bot_audio(proc, marker):
    pid = proc.pid
    if pid not in _known:
        try:
            cmd = " ".join(proc.cmdline()).lower()
        except Exception:
            cmd = ""
        _known[pid] = proc.name().lower() == "msedge.exe" and marker in cmd
    return _known[pid]


def apply_mute(muted, profile_dir):
    """Set the mute state on every mixer entry of the bot's Edge. Returns how many it found."""
    if AudioUtilities is None:
        return 0
    marker = os.path.basename(os.path.dirname(profile_dir)).lower()  # "magicpopbot"
    found = 0
    try:
        sessions = AudioUtilities.GetAllSessions()
    except Exception:
        return 0
    for s in sessions:
        proc = s.Process
        if proc is None or not _is_bot_audio(proc, marker):
            continue
        found += 1
        try:
            if bool(s.SimpleAudioVolume.GetMute()) != muted:
                s.SimpleAudioVolume.SetMute(1 if muted else 0, None)
        except Exception:
            pass
    return found
