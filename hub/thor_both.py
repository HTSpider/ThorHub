"""One "AYN Thor" window holding both of the Thor's screens, stacked like the device, for playing from the PC or for
streaming with a single OBS Window Capture.

scrcpy shows one screen per window, so this opens two borderless scrcpy windows and tucks them inside its own window
(Windows lets a window adopt another program's window as a child). Mouse and keyboard still go straight to each
screen. Resizing keeps both screens in proportion; closing closes both.

Run by Thor Hub: thor_both.py <serial> <top id> <top size> <bottom id> <bottom size> <control 0/1> <sound 0/1>
It prints one line when it's ready ("ok ...") or couldn't start ("error ...").
"""
import ctypes
import os
import re
import sys
import time
import tkinter as tk
from ctypes import wintypes

import thor_link as link

TITLE = "AYN Thor"
GAP = 6
BACKGROUND = "#000000"
HERE = os.path.dirname(os.path.abspath(__file__))

user32 = ctypes.windll.user32
user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
user32.SetParent.argtypes = [wintypes.HWND, wintypes.HWND]
user32.MoveWindow.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.BOOL]
GWL_STYLE, GWL_EXSTYLE = -16, -20
WS_CHILD, WS_VISIBLE, WS_POPUP, WS_CAPTION, WS_THICKFRAME = 0x40000000, 0x10000000, 0x80000000, 0x00C00000, 0x00040000
WS_EX_APPWINDOW, WS_EX_TOOLWINDOW = 0x00040000, 0x00000080


def adopt(child, parent):
    """Makes another program's window part of ours: no frame, no taskbar button of its own."""
    style = user32.GetWindowLongPtrW(child, GWL_STYLE)
    user32.SetWindowLongPtrW(child, GWL_STYLE, (style & ~(WS_POPUP | WS_CAPTION | WS_THICKFRAME)) | WS_CHILD | WS_VISIBLE)
    ex = user32.GetWindowLongPtrW(child, GWL_EXSTYLE)
    user32.SetWindowLongPtrW(child, GWL_EXSTYLE, (ex & ~WS_EX_APPWINDOW) | WS_EX_TOOLWINDOW)
    user32.SetParent(child, parent)


def main():
    serial, top_id, top_size, bottom_id, bottom_size, control, sound = sys.argv[1:8]
    control, sound = control == "1", sound == "1"
    sizes = []
    for size in (top_size, bottom_size):
        found = re.match(r"(\d+)x(\d+)", size)
        sizes.append((int(found.group(1)), int(found.group(2))) if found else (1920, 1080))

    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # real pixels, the same as scrcpy's windows
    except (AttributeError, OSError):
        pass
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("ThorHub.Screens")

    # The window: as big as fits on the screen, shaped like the two screens stacked.
    area = link.work_area()
    inner = link.stack_layout(sizes, area, gap=GAP, bar=0, fill=0.9)
    width = max(w for x, y, w, h in inner)
    height = sum(h for x, y, w, h in inner) + GAP
    left = area[0] + ((area[2] - area[0]) - width) // 2
    top = area[1] + ((area[3] - area[1]) - height - 32) // 2 + 32

    root = tk.Tk()
    root.title(TITLE)
    root.configure(background=BACKGROUND)
    root.geometry(f"{width}x{height}+{left}+{top}")
    root.minsize(240, 240)
    try:
        root.iconbitmap(os.path.join(HERE, "thor_hub.ico"))
    except tk.TclError:
        pass
    holder = tk.Frame(root, background=BACKGROUND, highlightthickness=0, borderwidth=0)
    holder.pack(fill="both", expand=True)
    root.update()
    parent = holder.winfo_id()

    # Open both, one after the other (at the same moment the Thor refuses the sound to one), out of sight until adopted.
    titles = ["AYN Thor top screen (inside)", "AYN Thor bottom screen (inside)"]
    children, notes = [], []
    for i, (display, title) in enumerate(zip((top_id, bottom_id), titles)):
        worked, message = link.show_screen(serial, int(display), control, sound and i == 0, title,
                                           place=(-4000, -4000, 640, 360), bit_rate="12M" if i == 0 else "8M", borderless=True)
        hwnd = user32.FindWindowW(None, title)
        for _ in range(100):  # the window may still be coming up on slow Wi-Fi
            if hwnd or not worked:
                break
            time.sleep(0.15)
            hwnd = user32.FindWindowW(None, title)
        if not worked or not hwnd:
            close_all()
            print("error " + ("The top" if i == 0 else "The bottom") + " screen didn't open. " + message, flush=True)
            root.destroy()
            return
        if "without sound" in message:
            notes.append("The sound didn't come through: the Thor wouldn't share it just now.")
        adopt(hwnd, parent)
        children.append(hwnd)

    def place(event=None):
        w, h = holder.winfo_width(), holder.winfo_height()
        for hwnd, (x, y, cw, ch) in zip(children, link.stack_layout(sizes, (0, 0, w, h), gap=GAP, bar=0, fill=1.0)):
            user32.MoveWindow(hwnd, x, y, cw, ch, True)

    holder.bind("<Configure>", place)
    place()
    root.lift()
    root.focus_force()
    print("ok " + " ".join(["Both screens open in one window."] + notes), flush=True)

    def watch():
        """If either screen stops (the Thor left the Wi-Fi), close the window rather than leave half of it."""
        if any(p.poll() is not None for t, p in link.RUNNING.items()):
            close()
            return
        root.after(1000, watch)

    def close():
        close_all()
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", close)
    root.after(1000, watch)
    root.mainloop()


def close_all():
    for process in link.RUNNING.values():
        try:
            process.terminate()
        except OSError:
            pass


if __name__ == "__main__":
    main()
