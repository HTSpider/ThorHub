"""Plays the Thor inside Thor Hub's own window: no extra windows.

scrcpy shows each screen in a window of its own. This opens them borderless and out of sight, then makes them part of
Thor Hub's window (Windows lets a window adopt another program's window as a child) and keeps them lying exactly over
the screens drawn on the Screens page; the page tells it where those are. Mouse and keyboard go straight to the Thor.

The sound plays apart from the screens, through Thor Hub's own low-delay player (thor_sound), whether screens are
playing or not: switching screens never interrupts it.
"""
import ctypes
import os
import threading
import time
from ctypes import wintypes

import thor_link as link

user32 = ctypes.windll.user32
user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
user32.SetParent.argtypes = [wintypes.HWND, wintypes.HWND]
user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                wintypes.UINT]
user32.GetAncestor.restype = wintypes.HWND
user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
GWL_STYLE, GWL_EXSTYLE = -16, -20
WS_CHILD, WS_VISIBLE, WS_POPUP, WS_CAPTION, WS_THICKFRAME = 0x40000000, 0x10000000, 0x80000000, 0x00C00000, 0x00040000
WS_EX_APPWINDOW, WS_EX_TOOLWINDOW = 0x00040000, 0x00000080
SWP_NOACTIVATE, SWP_SHOWWINDOW, SWP_HIDEWINDOW = 0x0010, 0x0040, 0x0080

SOUND = "Thor Hub sound"


def adopt(child, parent):
    """Makes another program's window part of ours: no frame, no taskbar button of its own. True when it worked."""
    style = user32.GetWindowLongPtrW(child, GWL_STYLE)
    user32.SetWindowLongPtrW(child, GWL_STYLE, (style & ~(WS_POPUP | WS_CAPTION | WS_THICKFRAME)) | WS_CHILD)
    ex = user32.GetWindowLongPtrW(child, GWL_EXSTYLE)
    user32.SetWindowLongPtrW(child, GWL_EXSTYLE, (ex & ~WS_EX_APPWINDOW) | WS_EX_TOOLWINDOW)
    user32.SetParent(child, parent)
    return user32.GetAncestor(child, 1) == parent  # GA_PARENT


class Player:
    def __init__(self, host_title, on_stop=lambda reason: None):
        self.host_title = host_title
        self.on_stop = on_stop      # called (from a background thread) when the screens stop by themselves
        self.screens = {}           # "top" / "bottom" → its scrcpy window
        self.titles = {}            # "top" / "bottom" → that window's title
        self.lock = threading.Lock()
        self.generation = 0
        self.sound_lock = threading.Lock()  # one start at a time, or two could play at once
        self.sound_stops = 0        # goes up each time the sound is stopped, so a start still under way ends too

    # ---- screens ----
    def play(self, serial, which, displays, sound):
        """which: "top", "bottom" or "both"; displays: [(id, size)] top first. Returns (worked, message)."""
        host = link.find_window(self.host_title, os.getpid())
        if not host:
            return False, "Thor Hub's window wasn't found."
        self.stop(quiet=True)
        if not sound:
            self.stop_sound()
        wanted = ["top", "bottom"] if which == "both" else [which]
        notes = []
        with self.lock:
            self.generation += 1
            for i, name in enumerate(wanted):
                index = 0 if name == "top" else 1
                if index >= len(displays):
                    self._close_all()
                    return False, "The bottom screen didn't show up. Check it's switched on, then press Play again."
                title = f"Thor Hub {name} screen"
                worked, message = link.show_screen(serial, displays[index][0], True, False, title,
                                                   place=(-4000, -4000, 640, 360),
                                                   bit_rate="12M" if name == "top" else "8M", borderless=True)
                hwnd = link.find_window(title)
                for _ in range(100):  # still coming up on slow Wi-Fi
                    if hwnd or not worked:
                        break
                    time.sleep(0.15)
                    hwnd = link.find_window(title)
                if not worked or not hwnd:
                    self._close_all()
                    return False, f"The {name} screen didn't open. " + message
                user32.SetWindowPos(hwnd, None, 0, 0, 0, 0, SWP_HIDEWINDOW | SWP_NOACTIVATE)
                self.titles[name] = title
                if not adopt(hwnd, host):
                    self._close_all()
                    return False, f"The {name} screen couldn't be put inside Thor Hub. Press Play again."
                self.screens[name] = hwnd
            generation = self.generation
        threading.Thread(target=self._watch, args=(generation,), daemon=True).start()
        if sound and not self.sound_playing():
            worked, message = self.start_sound(serial)
            if not worked:
                notes.append("No sound: " + message)
        return True, " ".join(["Playing."] + notes)

    def place(self, rects, page_width, visible):
        """rects: {"top": [x, y, w, h], ...} in page pixels; page_width: the page's width in page pixels, which
        against the window's real width gives the scale (it differs with Windows' display scaling)."""
        host = link.find_window(self.host_title, os.getpid())
        inside = wintypes.RECT()
        if not host or not user32.GetClientRect(host, ctypes.byref(inside)) or not page_width:
            return
        scale = inside.right / float(page_width)
        with self.lock:
            for name, hwnd in self.screens.items():
                box = rects.get(name)
                if not visible or not box or box[2] < 2 or box[3] < 2:
                    user32.SetWindowPos(hwnd, None, 0, 0, 0, 0, SWP_HIDEWINDOW | SWP_NOACTIVATE | 0x0001 | 0x0002)
                    continue
                x, y, w, h = (round(v * scale) for v in box)
                user32.SetWindowPos(hwnd, wintypes.HWND(0), x, y, w, h, SWP_SHOWWINDOW | SWP_NOACTIVATE)  # HWND_TOP

    def playing(self):
        return sorted(self.screens)

    def stop(self, quiet=False):
        with self.lock:
            self.generation += 1
            self._close_all()
        return True

    def _close_all(self):
        for name, title in list(self.titles.items()):
            link.stop_window(title)
        self.screens.clear()
        self.titles.clear()

    def _watch(self, generation):
        """If a screen stops by itself (the Thor left the Wi-Fi), stop the rest and tell the page."""
        while True:
            time.sleep(1)
            with self.lock:
                if generation != self.generation:
                    return
                gone = [t for t in self.titles.values() if t not in link.RUNNING or link.RUNNING[t].poll() is not None]
                if gone:
                    self.generation += 1
                    self._close_all()
                    break
        self.on_stop("The Thor's screen stopped. It may have dropped off the Wi-Fi.")

    # ---- sound only ----
    def start_sound(self, serial):
        stops = self.sound_stops
        with self.sound_lock:
            if stops == self.sound_stops:
                result = link.listen(serial, SOUND)
                if stops == self.sound_stops:
                    return result
                link.stop_window(SOUND)  # it was stopped while it was starting
        return True, "The sound is back on the Thor."

    def stop_sound(self):
        self.sound_stops += 1
        link.stop_window(SOUND)

    def sound_stream(self):
        """Thor Hub's own player, when it's playing (not scrcpy's)."""
        stream = link.RUNNING.get(SOUND)
        return stream if stream and stream.poll() is None and hasattr(stream, "delay") else None

    def sound_playing(self):
        return SOUND in link.RUNNING and link.RUNNING[SOUND].poll() is None
