"""Thor Hub: a small window on the PC for doing things with the AYN Thor over Wi-Fi.

Show or take control of either screen, send files to it, get files from it, screenshots, recordings,
installing apps, wake and lock. Everything goes through adb over Wi-Fi (thor_link).
"""
import json
import os
import posixpath
import subprocess
import threading
import time
from pathlib import Path

import webview

import thor_link as link
import thor_player

HERE = os.path.dirname(os.path.abspath(__file__))
FROM_THOR = Path.home() / "Downloads" / "From Thor"


class Hub:
    def __init__(self):
        self._window = None
        self.player = thor_player.Player(TITLE, on_stop=self._player_stopped)
        self.serial = None
        self._busy = threading.Lock()
        self._pulse = threading.Lock()
        self._linking = threading.Lock()  # one reconnect at a time: two would hang up on each other
        self._left = False  # Disconnect was pressed: don't reconnect by itself until Connect is
        self._cancel = False  # Cancel was pressed on a file transfer
        self._known = False  # the Thor was connected since the hub opened: keep looking for it

    # ---- talking back to the page ----
    def _player_stopped(self, reason):
        if self._window:
            self._window.evaluate_js(f"void playStopped({json.dumps(reason)})")

    def tell(self, text, kind="info"):
        if self._window:
            self._window.evaluate_js(f"tell({json.dumps(text)}, {json.dumps(kind)})")

    def need(self):
        """The Thor's serial, reconnecting if Wi-Fi dropped."""
        with self._linking:
            if self.serial and any(d["serial"] == self.serial and d["state"] == "device" for d in link.devices()):
                return self.serial
            self.serial, _ = link.connect(switch=True)
            return self.serial

    # ---- connecting ----
    def connect(self):
        self._left = False
        with self._linking:
            self.serial, message = link.connect(say=lambda text: self.tell(text), switch=True)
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
                was = self._known = bool(self.serial) or self._known
                self.serial = None
                if not self._left and (was or link.load_saved().get("address")):
                    self.need()
                if not self.serial:
                    return {"connected": False, "message": "Lost the Thor. Looking for it…" if was else ""}
                message = "Reconnected to the Thor." if was else "Found the Thor."
            self._known = True
            result = {"connected": True, "message": message, "fresh": bool(message)}
            result.update(link.info(self.serial))
            result["volume"] = self.loudness(self.serial)
            result["sound"] = self.player.sound_playing()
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
    def screens(self):
        """The Thor's screens right now, for when only one was found on connecting."""
        return link.displays(self.serial) if self.serial else []

    def play(self, which, sound, displays=None):
        """Plays the Thor's top, bottom or both screens inside this window (thor_player.py)."""
        serial = self.need()
        if not serial:
            return {"ok": False, "message": "The Thor isn't connected."}
        displays = [tuple(d) for d in displays] if displays else link.displays(serial)
        worked, message = self.player.play(serial, which, displays, bool(sound))
        if not worked and sound:
            self.player.start_sound(serial)  # don't leave the sound switched off by the attempt
        return {"ok": worked, "message": message, "playing": self.player.playing()}

    def full_screen(self):
        self._window.toggle_fullscreen()
        return {"ok": True}

    def place(self, rects, page_width, visible):
        """The page says where its drawn screens are; the real ones are kept lying over them."""
        self.player.place(rects, float(page_width), bool(visible))
        return True

    def stop(self, sound):
        """Stops the screens. With "Sound on PC" on, the sound carries on here by itself."""
        self.player.stop()
        if sound and self.serial:
            self.player.start_sound(self.serial)
        return {"ok": True, "message": "Stopped.", "playing": []}

    def sound_pc(self, on):
        """The "Sound on PC" switch. On: the Thor's sound plays on this PC now, with the screens if they're playing,
        else by itself with no window. Off: back on the Thor straight away."""
        if not on:
            self.player.stop_sound()
            return {"ok": True, "message": "The sound is back on the Thor."}
        serial = self.need()
        if not serial:
            return {"ok": False, "message": "The Thor isn't connected."}
        if self.player.sound_playing():
            return {"ok": True, "message": "The sound is already playing on this PC."}
        worked, message = self.player.start_sound(serial)
        return {"ok": worked, "message": message}

    def sound_delay(self):
        """The whole sound delay as one number, shown next to Sound on PC."""
        stream = self.player.sound_stream()
        return stream.delay() if stream else {"total": None}

    RECORDING = "Thor Hub recording"

    def record(self, display, sound):
        """Starts recording a screen to Downloads/From Thor, with no window: record_stop() ends it."""
        serial = self.need()
        if not serial:
            return {"ok": False, "message": "The Thor isn't connected."}
        FROM_THOR.mkdir(parents=True, exist_ok=True)
        # mkv: still a whole video if the recording is cut off (an mp4 needs a tidy finish to play)
        self._recording = FROM_THOR / time.strftime("Thor recording %Y-%m-%d %H.%M.%S.mkv")
        worked, message = link.record(serial, int(display), bool(sound), str(self._recording), self.RECORDING)
        return {"ok": worked, "message": "Recording…" if worked else message}

    def record_stop(self):
        link.stop_window(self.RECORDING)
        path = getattr(self, "_recording", None)
        if path and path.exists():
            path = tidy_recording(path)
            return {"ok": True, "message": f"Saved to {path}", "path": str(path)}
        return {"ok": False, "message": "The recording didn't save."}

    def show_file(self, path):
        subprocess.Popen(["explorer", "/select,", path])
        return True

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
        worked, message = link.copy_text(serial, text, say=lambda line: self.tell(line, "busy"))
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

    # The storage itself and the folders Android needs, which Thor Hub never moves or deletes.
    KEEP = {"/sdcard", "/sdcard/Android", "/sdcard/Android/data", "/sdcard/Android/obb", "/sdcard/Android/media"}

    def _mine(self, paths):
        return bool(paths) and all(p.startswith("/sdcard/") and p == posixpath.normpath(p) and p not in self.KEEP
                                   for p in paths)

    def _there(self, serial, path):
        """True or False, or None when the Thor didn't answer."""
        worked, out = link.run("shell", f"[ -e {link.quote(path)} ] || [ -L {link.quote(path)} ] && echo yes || echo no",
                               serial=serial)
        return {"yes": True, "no": False}.get(out.strip()) if worked else None

    def sizes(self, paths):
        """How much space the picked things take, for the question before deleting."""
        serial = self.need()
        return {"ok": bool(serial), "size": self.nice(sum(link.remote_size(serial, p) for p in paths)) if serial else ""}

    def _change(self, paths, act):
        """Runs act(serial, path) on each: it returns "" when it worked, else why not. Returns (how many, problems)."""
        if not self._mine(paths):
            return 0, ["Android needs that folder, so it stays."]
        serial = self.need()
        if not serial:
            return 0, ["The Thor isn't connected."]
        if not self._busy.acquire(blocking=False):
            return 0, ["Wait for the files being copied first."]
        try:
            said = [act(serial, p) for p in paths]
            return said.count(""), [s for s in said if s]
        finally:
            self._busy.release()

    def delete(self, paths):
        """Deletes files and folders on the Thor for good. The page asks first."""
        def act(serial, path):
            link.run("shell", f"rm -rf {link.quote(path)}", serial=serial, timeout=600)
            return "" if self._there(serial, path) is False else f"Couldn't delete {posixpath.basename(path)}."
        count, problems = self._change(paths, act)
        return {"ok": not problems, "message": " ".join(problems[:2]) or f"Deleted {self.things(count, paths)}."}

    def move(self, paths, to):
        """Moves files and folders to another folder on the Thor. Never replaces anything that's there already."""
        to = to.rstrip("/")
        if any(p.startswith("/sdcard/Android/") for p in paths + [to + "/"]):
            return {"ok": False, "message": "Apps keep their own files in Android, so nothing is moved in or out of it."}

        def act(serial, path):
            name = posixpath.basename(path)
            target = f"{to}/{name}"
            if to == path or to.startswith(path + "/"):
                return f"{name} can't go inside itself."
            there = self._there(serial, target)
            if there is not False:
                return f"{name} is already in that folder." if there else "The Thor didn't answer."
            link.run("shell", f"mv -n {link.quote(path)} {link.quote(to + '/')}", serial=serial, timeout=600)
            return "" if self._there(serial, target) and self._there(serial, path) is False else f"Couldn't move {name}."
        count, problems = self._change(paths, act)
        return {"ok": not problems, "message": " ".join(problems[:2]) or
                f"Moved {self.things(count, paths)} to {posixpath.basename(to) if to != '/sdcard' else 'Thor'}."}

    @staticmethod
    def things(count, paths):
        return posixpath.basename(paths[0]) if count == 1 else f"{count} things"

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
                    "name": name, "size": self.size(path), "args": ["push", path, to.rstrip("/") + "/"], "folder": folder,
                    "measure": lambda t=target, b=before: max(0, link.remote_size(self.serial or serial, t) - b),
                    # A half-sent file is removed when Cancel is pressed. Folders are left as they are.
                    "undo": None if folder else lambda t=target: link.run("shell", f"rm -f {link.quote(t)}", serial=self.serial or serial),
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

    # adb's words for problems that trying again won't fix. Anything else is taken as the link dropping.
    FINAL = ("no space", "permission denied", "read-only", "no such file", "cannot stat", "not permitted", "too large")

    def _wait_for_link(self, seconds=60):
        """The Thor's serial once it's back, or None: it stayed away, or Cancel or Disconnect was pressed."""
        end = time.time() + seconds
        while time.time() < end and not self._cancel and not self._left:
            serial = self.need()
            if serial:
                return serial
            time.sleep(1)
        return None

    def _transfer(self, serial, verb, place, jobs):
        """Runs each adb push/pull, telling the page how far along it is about twice a second. When the link drops, it
        waits for the Thor and sends that file again (in a folder, only what hadn't arrived).
        Returns (failed names, the stopped job or None, seconds taken)."""
        self._cancel = False
        total = sum(j["size"] for j in jobs)
        finished, failed, start = 0, [], time.time()
        try:
            for i, job in enumerate(jobs, 1):
                for attempt in range(5):
                    if attempt:
                        self.tell("The Thor dropped off. Trying again as soon as it's back…", "busy")
                        serial = self._wait_for_link()
                        if serial:
                            self.tell("The Thor is back. Trying again.", "good")
                    args = job["args"]
                    if attempt and job.get("folder"):
                        args = [args[0], "--sync"] + args[1:]
                    out = []
                    proc = subprocess.Popen([link.ADB, "-s", serial] + args, stdout=subprocess.PIPE,
                                            stderr=subprocess.STDOUT, creationflags=link.NO_WINDOW) if serial else None
                    if proc:  # read as it goes, so a full pipe never stalls adb
                        reader = threading.Thread(target=lambda p=proc, o=out: o.append(p.stdout.read()), daemon=True)
                        reader.start()
                    current = 0
                    while proc and proc.poll() is None and not self._cancel:
                        self.progress({"verb": verb, "place": place, "name": job["name"], "index": i, "count": len(jobs),
                                       "done": finished + current, "total": total})
                        time.sleep(0.45)
                        try:
                            current = min(job["size"], job["measure"]()) if job["size"] else job["measure"]()
                        except Exception:
                            pass
                    if self._cancel and not (proc and proc.poll() == 0):
                        if proc and proc.poll() is None:
                            proc.kill()
                            proc.wait()
                        if job["undo"]:
                            try:
                                job["undo"]()
                            except OSError:
                                pass
                        return failed, job, time.time() - start
                    if proc and proc.returncode == 0:
                        break
                    if proc:
                        reader.join(2)
                    said = b"".join(out).decode("utf-8", "replace").lower()
                    if not proc or any(words in said for words in self.FINAL):
                        failed.append(job["name"])
                        break
                else:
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


def tidy_recording(path):
    """A recording stopped mid-way has no length written in it, so players can't seek. ffmpeg (if installed) copies
    it into a normal mp4 in a second or two, without re-encoding; otherwise the mkv is kept as it is."""
    import shutil
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return path
    out = path.with_suffix(".mp4")
    try:
        done = subprocess.run([ffmpeg, "-v", "error", "-y", "-i", str(path), "-c", "copy", "-movflags", "+faststart", str(out)],
                              capture_output=True, timeout=120, creationflags=link.NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        return path
    if done.returncode == 0 and out.exists() and out.stat().st_size > 0:
        path.unlink(missing_ok=True)
        return out
    out.unlink(missing_ok=True)
    return path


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
    hwnd = link.find_window(TITLE)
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
        hwnd = link.find_window(TITLE, os.getpid())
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
                                        width=1280, height=790, min_size=(720, 560), background_color="#0e0f12")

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

    def closing():
        hub.player.stop()
        hub.player.stop_sound()

    hub._window.events.closing += closing
    webview.start(ready)


if __name__ == "__main__":
    main()
