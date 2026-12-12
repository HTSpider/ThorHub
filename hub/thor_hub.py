"""Thor Hub: a small window on the PC for doing things with the AYN Thor over Wi-Fi.

Show or take control of either screen, send files to it, get files from it, screenshots, recordings,
installing apps, wake and lock. Everything goes through adb over Wi-Fi (thor_link).
"""
import json
import os
import subprocess
import threading
import time
from pathlib import Path

import webview

import thor_link as link

HERE = os.path.dirname(os.path.abspath(__file__))
FROM_THOR = Path.home() / "Downloads" / "From Thor"


class Hub:
    def __init__(self):
        self._window = None
        self.serial = None
        self._busy = threading.Lock()
        self._pulse = threading.Lock()
        self._left = False  # Disconnect was pressed: don't reconnect by itself until Connect is
        self._cancel = False  # Cancel was pressed on a file transfer

    # ---- talking back to the page ----
    def tell(self, text, kind="info"):
        if self._window:
            self._window.evaluate_js(f"tell({json.dumps(text)}, {json.dumps(kind)})")

    def need(self):
        """The Thor's serial, reconnecting if Wi-Fi dropped."""
        if self.serial and any(d["serial"] == self.serial and d["state"] == "device" for d in link.devices()):
            return self.serial
        self.serial, _ = link.connect()
        return self.serial

    # ---- connecting ----
    def connect(self):
        self._left = False
        self.serial, message = link.connect(say=lambda text: self.tell(text))
        if self.serial:
            message = link.update_if_newer(self.serial, say=lambda text: self.tell(text, "busy")) or message
        return self.status(message)

    def connect_to(self, address):
        self._left = False
        self.serial, message = link.connect_to(address)
        return self.status(message)

    def pair(self, address, code):
        self._left = False
        worked, message = link.pair(address, code)
        if worked:
            self.serial = link.connected_wireless()
        return self.status(message)

    def disconnect(self):
        if self.serial:
            link.run("disconnect", self.serial)
        self.serial = None
        self._left = True
        return self.status("Disconnected.")

    def pulse(self):
        """The page asks every few seconds: is the Thor still there, and how's its battery? Reconnects by itself when
        Wi-Fi drops, and finds the Thor once it's back. Never slow: no screen lookup, and only one at a time."""
        if not self._pulse.acquire(blocking=False):
            return {"skip": True}
        try:
            alive = self.serial and any(d["serial"] == self.serial and d["state"] == "device" for d in link.devices())
            message = ""
            if not alive:
                was = bool(self.serial)
                self.serial = None
                if not self._left and (was or link.load_saved().get("address")):
                    self.serial = link.connected_wireless() or link.connect()[0]
                if not self.serial:
                    return {"connected": False, "message": "Lost the Thor. Looking for it…" if was else ""}
                message = "Reconnected to the Thor." if was else "Found the Thor."
            result = {"connected": True, "message": message, "fresh": bool(message)}
            result.update(link.info(self.serial))
            result["volume"] = self.loudness(self.serial)
            return result
        except Exception as e:  # a hiccup in adb mustn't stop the checks
            return {"skip": True, "error": str(e)}
        finally:
            self._pulse.release()

    def status(self, message=""):
        if self.serial and not any(d["serial"] == self.serial and d["state"] == "device" for d in link.devices()):
            self.serial = None
        result = {"connected": bool(self.serial), "message": message, "saved": link.load_saved().get("address", ""),
                  "scrcpy": bool(link.find_scrcpy())}
        if self.serial:
            result.update(link.info(self.serial))
            result["displays"] = link.displays(self.serial) or [(0, "")]
        return result

    # ---- screens ----
    def screen(self, display, control, sound):
        serial = self.need()
        if not serial:
            return {"ok": False, "message": "The Thor isn't connected."}
        name = "top" if int(display) == 0 else "bottom"
        title = f"AYN Thor {name} screen" + ("" if control else " (watching)")
        worked, message = link.show_screen(serial, int(display), bool(control), bool(sound), title)
        return {"ok": worked, "message": message}

    def both(self, control, sound):
        """Both screens in one "AYN Thor" window (thor_both.py), so OBS can stream them with one Window Capture."""
        serial = self.need()
        if not serial:
            return {"ok": False, "message": "The Thor isn't connected."}
        import ctypes
        open_one = ctypes.windll.user32.FindWindowW(None, "AYN Thor")
        if open_one:
            ctypes.windll.user32.ShowWindow(open_one, 9)
            ctypes.windll.user32.SetForegroundWindow(open_one)
            return {"ok": True, "message": "Both screens are already open."}
        screens = link.displays(serial)
        if len(screens) < 2:
            return {"ok": False, "message": "Only one screen showed up. Check the bottom screen is switched on, then press Refresh."}
        (top, top_size), (bottom, bottom_size) = screens[:2]
        command = [PYTHONW, os.path.join(HERE, "thor_both.py"), serial, str(top), top_size, str(bottom), bottom_size,
                   "1" if control else "0", "1" if sound else "0"]
        try:
            process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, cwd=HERE,
                                       creationflags=link.NO_WINDOW)
        except OSError as e:
            return {"ok": False, "message": str(e)}
        answer = []
        reader = threading.Thread(target=lambda: answer.append(process.stdout.readline().decode("utf-8", "replace").strip()), daemon=True)
        reader.start()
        reader.join(60)
        line = answer[0] if answer else ""
        if line.startswith("ok"):
            return {"ok": True, "message": line[3:]}
        return {"ok": False, "message": line[6:] if line.startswith("error") else "Both screens didn't open."}

    def record(self, display, sound):
        serial = self.need()
        if not serial:
            return {"ok": False, "message": "The Thor isn't connected."}
        FROM_THOR.mkdir(parents=True, exist_ok=True)
        path = FROM_THOR / time.strftime("Thor recording %Y-%m-%d %H.%M.%S.mp4")
        worked, message = link.show_screen(serial, int(display), True, bool(sound), "AYN Thor (recording, close to stop)", str(path))
        return {"ok": worked, "message": f"Recording. Close the window to stop: it's saved to {path}" if worked else message}

    def screenshot(self, display):
        serial = self.need()
        if not serial:
            return {"ok": False, "message": "The Thor isn't connected."}
        FROM_THOR.mkdir(parents=True, exist_ok=True)
        path = FROM_THOR / time.strftime("Thor %Y-%m-%d %H.%M.%S.png")
        command = [link.ADB, "-s", serial, "exec-out", "screencap", "-p"] + (["-d", str(display)] if int(display) else [])
        try:
            data = subprocess.run(command, capture_output=True, timeout=20, creationflags=link.NO_WINDOW).stdout
        except (OSError, subprocess.TimeoutExpired):
            data = b""
        if not data.startswith(b"\x89PNG"):
            return {"ok": False, "message": "Couldn't take the screenshot."}
        path.write_bytes(data)
        os.startfile(path)
        return {"ok": True, "message": f"Saved to {path}"}

    # ---- text ----
    def pc_clipboard(self):
        return pc_clipboard_text()

    def copy_text(self, text):
        serial = self.need()
        if not serial:
            return {"ok": False, "message": "The Thor isn't connected."}
        worked, message = link.copy_text(serial, text)
        return {"ok": worked, "message": message}

    def type_text(self, text):
        serial = self.need()
        if not serial:
            return {"ok": False, "message": "The Thor isn't connected."}
        worked, message = link.type_text(serial, text)
        return {"ok": worked, "message": message}

    # ---- buttons on the Thor ----
    def key(self, name):
        serial = self.need()
        codes = {"wake": "KEYCODE_WAKEUP", "lock": "KEYCODE_SLEEP", "home": "KEYCODE_HOME", "back": "KEYCODE_BACK",
                 "apps": "KEYCODE_APP_SWITCH", "volup": "KEYCODE_VOLUME_UP", "voldown": "KEYCODE_VOLUME_DOWN"}
        if not serial or name not in codes:
            return {"ok": False, "message": "The Thor isn't connected."}
        link.run("shell", "input", "keyevent", codes[name], serial=serial)
        return {"ok": True, "message": ""}

    def volume(self):
        """The volume of the sound being heard: a screen window's on this PC when one plays sound here (the Thor's
        speakers are then quiet, so its own volume does nothing), otherwise the Thor's."""
        found = self.loudness(self.need())
        return {"ok": bool(found), "volume": found, "message": "" if found else "Couldn't read the volume."}

    @staticmethod
    def loudness(serial):
        pc = link.pc_volume()
        if pc is not None:
            return {"where": "pc", "level": pc, "most": 100}
        thor = link.volume(serial) if serial else None
        return {"where": "thor", "level": thor[0], "most": thor[1]} if thor else None

    def set_volume(self, level, where):
        if where == "pc":
            worked = link.set_pc_volume(int(level))
            return {"ok": worked, "message": "" if worked else "The screen window isn't playing sound on this PC any more."}
        serial = self.need()
        if not serial:
            return {"ok": False, "message": "The Thor isn't connected."}
        worked = link.set_volume(serial, level)
        return {"ok": worked, "message": "" if worked else "Couldn't change the Thor's volume."}

    def restart(self):
        serial = self.need()
        if not serial:
            return {"ok": False, "message": "The Thor isn't connected."}
        link.run("reboot", serial=serial, timeout=10)
        self.serial = None
        return {"ok": True, "message": "Restarting the Thor. Press Connect once it's back (after a restart it may need the cable or Wireless debugging again)."}

    # ---- files ----
    def folder(self, path):
        serial = self.need()
        if not serial:
            return {"ok": False, "items": [], "message": "The Thor isn't connected."}
        return {"ok": True, "path": path, "items": link.list_folder(serial, path)}

    def make_folder(self, path):
        serial = self.need()
        worked, out = link.run("shell", f"mkdir -p {link.quote(path)}", serial=serial) if serial else (False, "")
        return {"ok": worked, "message": "" if worked else "Couldn't make the folder."}

    def send(self, to, folders=False):
        """Asks for files (or a folder) on the PC and copies them to `to` on the Thor."""
        serial = self.need()
        if not serial:
            return {"ok": False, "message": "The Thor isn't connected."}
        if folders:
            picked = self._window.create_file_dialog(webview.FileDialog.FOLDER)
        else:
            picked = self._window.create_file_dialog(webview.FileDialog.OPEN, allow_multiple=True)
        if not picked:
            return {"ok": True, "message": ""}
        return self.push(list(picked), to)

    def push(self, paths, to):
        serial = self.need()
        if not serial:
            return {"ok": False, "message": "The Thor isn't connected."}
        if not self._busy.acquire(blocking=False):
            return {"ok": False, "message": "Still copying the last lot."}
        try:
            to = to.rstrip("/") or "/"
            jobs = []
            for path in paths:
                name = os.path.basename(path.rstrip("\\/"))
                target = to.rstrip("/") + "/" + name
                folder = os.path.isdir(path)
                before = link.remote_size(serial, target) if folder else 0
                jobs.append({
                    "name": name, "size": self.size(path), "args": ["push", path, to.rstrip("/") + "/"],
                    "measure": lambda t=target, b=before: max(0, link.remote_size(serial, t) - b),
                    # A half-sent file is removed when Cancel is pressed. Folders are left as they are.
                    "undo": None if folder else lambda t=target: link.run("shell", f"rm -f {link.quote(t)}", serial=serial),
                })
            place = to.rsplit("/", 1)[-1] or "the Thor"
            failed, stopped, seconds = self._transfer(serial, "Sending", place, jobs)
            # Lets gallery and music apps see new pictures, videos and songs straight away.
            link.run("shell", "am", "broadcast", "-a", "android.intent.action.MEDIA_SCANNER_SCAN_FILE",
                     "-d", "file://" + to, serial=serial)
            total = sum(j["size"] for j in jobs)
            if stopped:
                return {"ok": True, "message": "Stopped sending." + (" The half-sent file was removed." if jobs and stopped["undo"] else "")}
            if failed:
                return {"ok": False, "message": "Couldn't send: " + ", ".join(failed)}
            return {"ok": True, "message": f"Sent {self.nice(total)} in {self.took(seconds)} ({self.nice(total / seconds)}/s) to {place}"}
        finally:
            self._busy.release()

    def share(self, paths):
        """Copies the picked files to this PC and puts them on the clipboard, ready to paste into a chat or an email."""
        return self.pull(paths, share=True)

    def pull(self, paths, share=False):
        serial = self.need()
        if not serial:
            return {"ok": False, "message": "The Thor isn't connected."}
        if not self._busy.acquire(blocking=False):
            return {"ok": False, "message": "Still copying the last lot."}
        try:
            FROM_THOR.mkdir(parents=True, exist_ok=True)
            jobs = []
            for path in paths:
                name = path.rstrip("/").rsplit("/", 1)[-1]
                local = FROM_THOR / name
                folder = local.is_dir()
                before = self.size(str(local)) if folder else 0
                jobs.append({
                    "name": name, "size": link.remote_size(serial, path), "args": ["pull", "-a", path, str(FROM_THOR)],
                    "measure": lambda l=str(local), b=before: max(0, self.size(l) - b),
                    "undo": None if folder or local.exists() else lambda l=local: l.unlink(missing_ok=True) if l.is_file() else None,
                })
            failed, stopped, seconds = self._transfer(serial, "Copying", "this PC", jobs)
            if stopped:
                return {"ok": True, "message": "Stopped copying."}
            if share:
                ready = [str(FROM_THOR / j["name"]) for j in jobs if j["name"] not in failed]
                if ready and copy_files_to_clipboard(ready):
                    things = f"{len(ready)} files are" if len(ready) > 1 else f"{jobs[0]['name']} is"
                    note = " (some couldn't be copied: " + ", ".join(failed) + ")" if failed else ""
                    return {"ok": True, "message": f"{things} copied. Press Ctrl+V in a chat, an email or a folder to share{'' if len(ready) > 1 else ' it'}.{note}"}
                if ready:
                    os.startfile(FROM_THOR)
                    return {"ok": False, "message": "Couldn't use the clipboard, so the From Thor folder is open instead."}
            os.startfile(FROM_THOR)
            if failed:
                return {"ok": False, "message": "Couldn't get: " + ", ".join(failed)}
            total = sum(j["size"] for j in jobs)
            return {"ok": True, "message": f"Copied {self.nice(total)} in {self.took(seconds)} to {FROM_THOR}"}
        finally:
            self._busy.release()

    def cancel_transfer(self):
        self._cancel = True

    def _transfer(self, serial, verb, place, jobs):
        """Runs each adb push/pull, telling the page how far along it is about twice a second.
        Returns (failed names, the stopped job or None, seconds taken)."""
        self._cancel = False
        total = sum(j["size"] for j in jobs)
        finished, failed, start = 0, [], time.time()
        try:
            for i, job in enumerate(jobs, 1):
                proc = subprocess.Popen([link.ADB, "-s", serial] + job["args"], stdout=subprocess.PIPE,
                                        stderr=subprocess.STDOUT, creationflags=link.NO_WINDOW)
                threading.Thread(target=proc.stdout.read, daemon=True).start()  # so a full pipe never stalls adb
                current = 0
                while proc.poll() is None:
                    self.progress({"verb": verb, "place": place, "name": job["name"], "index": i, "count": len(jobs),
                                   "done": finished + current, "total": total})
                    if self._cancel:
                        proc.kill()
                        proc.wait()
                        if job["undo"]:
                            try:
                                job["undo"]()
                            except OSError:
                                pass
                        return failed, job, time.time() - start
                    time.sleep(0.45)
                    try:
                        current = min(job["size"], job["measure"]()) if job["size"] else job["measure"]()
                    except Exception:
                        pass
                if proc.returncode != 0:
                    failed.append(job["name"])
                finished += job["size"]
            self.progress({"verb": verb, "place": place, "name": jobs[-1]["name"] if jobs else "", "index": len(jobs),
                           "count": len(jobs), "done": total, "total": total})
            return failed, None, max(time.time() - start, 0.1)
        finally:
            self.progress(None)

    def progress(self, state):
        if self._window:
            self._window.evaluate_js(f"progress({json.dumps(state)})")

    def open_from_thor(self):
        FROM_THOR.mkdir(parents=True, exist_ok=True)
        os.startfile(FROM_THOR)

    # ---- apps ----
    def install(self):
        serial = self.need()
        if not serial:
            return {"ok": False, "message": "The Thor isn't connected."}
        picked = self._window.create_file_dialog(webview.FileDialog.OPEN, allow_multiple=True, file_types=("Android apps (*.apk)",))
        if not picked:
            return {"ok": True, "message": ""}
        failed = []
        for path in picked:
            self.tell(f"Installing {os.path.basename(path)}…", "busy")
            worked, out = link.run("install", "-r", "-g", path, serial=serial, timeout=300)
            if not worked or "Success" not in out:
                failed.append(os.path.basename(path))
        return {"ok": not failed, "message": "Couldn't install: " + ", ".join(failed) if failed else "Installed."}

    def install_helper(self):
        """Installs (or updates) the Thor Hub helper over Wi-Fi: the same as the cable setup, without the cable."""
        serial = self.need()
        if not serial:
            return {"ok": False, "message": "The Thor isn't connected."}
        if not link.fetch_helper(say=lambda text: self.tell(text, "busy")):
            return {"ok": False, "message": "Couldn't download the helper. Check this PC's internet connection."}
        self.tell("Installing the Thor Hub helper on the Thor…", "busy")
        if not link.install_helper(serial):
            return {"ok": False, "message": "Couldn't install the helper."}
        return {"ok": True, "message": "The Thor Hub helper is on the Thor. Copy to Thor now works in any language."}

    # ---- helpers ----
    @staticmethod
    def size(path):
        if os.path.isdir(path):
            return sum(f.stat().st_size for f in Path(path).rglob("*") if f.is_file())
        try:
            return os.path.getsize(path)
        except OSError:
            return 0

    @staticmethod
    def took(seconds):
        seconds = int(round(seconds))
        if seconds < 60:
            return f"{seconds} s"
        if seconds < 3600:
            return f"{seconds // 60} min {seconds % 60:02d} s"
        return f"{seconds // 3600} h {seconds % 3600 // 60:02d} min"

    @staticmethod
    def nice(n):
        for unit in ("B", "KB", "MB", "GB"):
            if n < 1024 or unit == "GB":
                return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
            n /= 1024


def hdrop(paths):
    """The clipboard's file-list format (CF_HDROP): a DROPFILES header, then the paths, each ending in a nul, then one more."""
    import struct
    names = "".join(str(p) + "\0" for p in paths) + "\0"
    return struct.pack("<IiiII", 20, 0, 0, 0, 1) + names.encode("utf-16-le")


def copy_files_to_clipboard(paths):
    """Puts files on the clipboard as if copied in Explorer, so Ctrl+V pastes them into Discord, email or a folder."""
    import ctypes
    from ctypes import wintypes
    user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
    kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    user32.SetClipboardData.restype = wintypes.HANDLE
    user32.RegisterClipboardFormatW.argtypes = [wintypes.LPCWSTR]
    CF_HDROP, GMEM_MOVEABLE = 15, 0x0002

    def block(data):
        handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        pointer = kernel32.GlobalLock(handle)
        ctypes.memmove(pointer, data, len(data))
        kernel32.GlobalUnlock(handle)
        return handle

    for _ in range(10):  # another program may have it open for a moment
        if user32.OpenClipboard(None):
            break
        time.sleep(0.05)
    else:
        return False
    try:
        user32.EmptyClipboard()
        worked = bool(user32.SetClipboardData(CF_HDROP, block(hdrop(paths))))
        # Tells Explorer it's a copy, not a cut, when pasted into a folder.
        user32.SetClipboardData(user32.RegisterClipboardFormatW("Preferred DropEffect"), block((1).to_bytes(4, "little")))
        return worked
    finally:
        user32.CloseClipboard()


def pc_clipboard_text():
    """The text on this PC's clipboard ("" when it holds a picture or nothing)."""
    import ctypes
    from ctypes import wintypes
    user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
    user32.GetClipboardData.restype = wintypes.HANDLE
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    CF_UNICODETEXT = 13
    for _ in range(5):  # another program may have it open for a moment
        if user32.OpenClipboard(None):
            break
        time.sleep(0.05)
    else:
        return ""
    try:
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return ""
        pointer = kernel32.GlobalLock(handle)
        try:
            return ctypes.wstring_at(pointer) if pointer else ""
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


APP_ID = "ThorHub.App"
TITLE = "Thor Hub"
ICON = os.path.join(HERE, "thor_hub.ico")
PYTHONW = os.path.join(os.path.dirname(HERE), ".venv", "Scripts", "pythonw.exe")
COMMAND = f'"{PYTHONW}" "{os.path.join(HERE, "thor_hub.py")}"'


def shortcut_places():
    import ctypes
    from ctypes import wintypes
    buffer = ctypes.create_unicode_buffer(260)
    ctypes.windll.shell32.SHGetFolderPathW(None, 0x0010, None, 0, buffer)  # the real Desktop, even under OneDrive
    start_menu = Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
    return [start_menu / f"{TITLE}.lnk", Path(buffer.value) / f"{TITLE}.lnk"]


def make_shortcuts(force=False):
    """Start menu and desktop shortcuts with Thor Hub's own icon and taskbar identity, so a pin opens Thor Hub."""
    from windows_shell import set_shortcut_identity
    made = []
    for link_path in shortcut_places():
        if link_path.exists() and not force:
            continue
        script = ("$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:LINK); $s.TargetPath = $env:TARGET; "
                  "$s.Arguments = $env:ARGS; $s.WorkingDirectory = $env:WORKDIR; $s.IconLocation = $env:ICON; "
                  "$s.Description = 'Show, control and send files to the AYN Thor over Wi-Fi'; $s.Save()")
        env = dict(os.environ, LINK=str(link_path), TARGET=PYTHONW, ARGS=f'"{os.path.join(HERE, "thor_hub.py")}"',
                   WORKDIR=os.path.dirname(HERE), ICON=f"{ICON},0")
        try:
            subprocess.run(["powershell", "-NoProfile", "-Command", script], env=env, timeout=30,
                           creationflags=link.NO_WINDOW, check=True)
            set_shortcut_identity(link_path, APP_ID)
            made.append(str(link_path))
        except (OSError, subprocess.SubprocessError):
            pass
    return made


def bring_back_open_copy():
    """Only one Thor Hub at a time: opening it again brings the open one to the front. True when one was open."""
    import ctypes
    kernel32, user32 = ctypes.WinDLL("kernel32", use_last_error=True), ctypes.windll.user32
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    kernel32.CreateMutexW(None, False, "Local\\ThorHub")  # held until Thor Hub closes
    if ctypes.get_last_error() != 183:  # ERROR_ALREADY_EXISTS
        return False
    hwnd = user32.FindWindowW(None, TITLE)
    if hwnd:
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        user32.SetForegroundWindow(hwnd)
    return True


def set_window_icon():
    """The title bar and taskbar get Thor Hub's icon, and a pin reopens Thor Hub (not Python)."""
    import ctypes
    from ctypes import wintypes
    from windows_shell import set_window_identity
    user32 = ctypes.windll.user32
    user32.LoadImageW.restype = wintypes.HANDLE
    user32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT]
    user32.SendMessageW.restype = ctypes.c_ssize_t
    user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, ctypes.c_size_t, ctypes.c_ssize_t]
    for _ in range(40):
        hwnd = user32.FindWindowW(None, TITLE)
        if hwnd:
            break
        time.sleep(0.25)
    else:
        return False
    for which, size in ((0, 16), (1, 32)):  # ICON_SMALL, ICON_BIG
        icon = user32.LoadImageW(None, ICON, 1, size, size, 0x0010)  # IMAGE_ICON, LR_LOADFROMFILE
        if icon:
            user32.SendMessageW(hwnd, 0x0080, which, icon)  # WM_SETICON
    return set_window_identity(hwnd, APP_ID, TITLE, ICON, COMMAND)


def main():
    import ctypes
    import sys
    if "--shortcuts" in sys.argv:
        print("\n".join(make_shortcuts(force=True)) or "No shortcuts made.")
        return
    if bring_back_open_copy():
        return
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    threading.Thread(target=make_shortcuts, daemon=True).start()  # puts back a deleted Start menu entry

    hub = Hub()
    hub._window = webview.create_window(TITLE, os.path.join(HERE, "thor_hub.html"), js_api=hub,
                                        width=940, height=820, min_size=(720, 560), background_color="#0e0f12")

    def dropped(event):
        """Files dragged from Explorer onto the window are sent to the folder that's open."""
        paths = [f.get("pywebviewFullPath") for f in event["dataTransfer"]["files"] if f.get("pywebviewFullPath")]
        if paths:
            to = hub._window.evaluate_js("currentFolder()")
            threading.Thread(target=lambda: hub._window.evaluate_js(
                f"done({json.dumps(hub.push(paths, to))}, true)"), daemon=True).start()

    def ready():
        threading.Thread(target=set_window_icon, daemon=True).start()
        from webview.dom import DOMEventHandler
        hub._window.dom.document.events.drop += DOMEventHandler(dropped, True, True)

    webview.start(ready)


if __name__ == "__main__":
    main()
