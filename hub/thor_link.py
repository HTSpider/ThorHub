"""Reaches the AYN Thor over Wi-Fi with adb, for Thor Hub: no cable needed after the first time.

Ways in, tried in order:
1. a Thor that's already connected over Wi-Fi,
2. the address that worked last time (kept in user-data/thor-wireless.json),
3. Android's Wireless debugging, found on the network (once the Thor has been paired with a code),
4. a Thor plugged in by USB, which is switched to Wi-Fi so the cable can come out.
"""
import base64
import glob
import json
import os
import re
import subprocess
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SAVED = os.path.join(ROOT, "user-data", "thor-wireless.json")
HELPER_APK = os.path.join(ROOT, "helper-app", "ThorHubHelper.apk")
HELPER_PACKAGE = "app.thorhub.helper"
# Where the hub gets the helper when it hasn't been built on this PC.
RELEASES = "https://github.com/HTSpider/ThorHub/releases/latest/download"
WIFI_PORT = 5555
NO_WINDOW = 0x08000000  # CREATE_NO_WINDOW: no black boxes flashing up


def find_adb():
    """adb from the Android SDK if there is one, else the copy that comes with scrcpy, else whatever is on PATH."""
    places = [os.path.join(os.environ[name], "platform-tools", "adb.exe")
              for name in ("ANDROID_HOME", "ANDROID_SDK_ROOT") if os.environ.get(name)]
    places += [r"E:\dev\android-sdk\platform-tools\adb.exe",
               os.path.join(os.environ.get("LOCALAPPDATA", ""), "Android", "Sdk", "platform-tools", "adb.exe")]
    for place in places:
        if os.path.exists(place):
            return place
    scrcpy = find_scrcpy()
    if scrcpy and os.path.exists(os.path.join(os.path.dirname(scrcpy), "adb.exe")):
        return os.path.join(os.path.dirname(scrcpy), "adb.exe")
    return "adb"


def find_scrcpy():
    """scrcpy shows and controls the Thor's screen. winget puts it in its own folder."""
    found = glob.glob(os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "WinGet", "Packages", "Genymobile.scrcpy*", "*", "scrcpy.exe"))
    found += glob.glob(os.path.join(ROOT, "tools", "scrcpy*", "scrcpy.exe"))
    if found:
        return sorted(found)[-1]
    for folder in os.environ.get("PATH", "").split(os.pathsep):
        if os.path.exists(os.path.join(folder, "scrcpy.exe")):
            return os.path.join(folder, "scrcpy.exe")
    return None


ADB = find_adb()


def run(*args, serial=None, timeout=20):
    """Runs adb and returns (worked, output)."""
    command = [ADB] + (["-s", serial] if serial else []) + list(args)
    try:
        done = subprocess.run(command, capture_output=True, timeout=timeout, creationflags=NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, str(e)
    out = (done.stdout + done.stderr).decode("utf-8", "replace").strip()
    return done.returncode == 0, out


def quote(text):
    """Puts a path in single quotes for the Thor's shell."""
    return "'" + str(text).replace("'", "'\\''") + "'"


def remote_size(serial, path):
    """Bytes in a file or folder on the Thor (0 when it isn't there)."""
    worked, out = run("shell", f"du -sb {quote(path)} 2>/dev/null", serial=serial, timeout=10)
    found = re.match(r"\s*(\d+)", out) if worked else None
    return int(found.group(1)) if found else 0


def is_wireless(serial):
    return bool(re.match(r"^\d+\.\d+\.\d+\.\d+:\d+$", serial)) or "_adb-tls-connect" in serial


def parse_devices(text):
    """`adb devices -l` → [{serial, state, model}]."""
    devices = []
    for line in text.splitlines()[1:]:
        parts = line.split()
        if len(parts) < 2 or line.startswith("*"):
            continue
        model = next((p.split(":", 1)[1] for p in parts[2:] if p.startswith("model:")), "")
        devices.append({"serial": parts[0], "state": parts[1], "model": model.replace("_", " ")})
    return devices


def parse_mdns(text):
    """`adb mdns services` → addresses of phones with Wireless debugging on (already paired)."""
    return re.findall(r"_adb-tls-connect\._tcp\.?\s+(\d+\.\d+\.\d+\.\d+:\d+)", text)


def parse_wifi_ip(text):
    found = re.search(r"inet (\d+\.\d+\.\d+\.\d+)/", text)
    return found.group(1) if found else None


def parse_displays(text):
    """`scrcpy --list-displays` → [(id, "1920x1080")]."""
    return [(int(i), size) for i, size in re.findall(r"--display-id=(\d+)\s+\((\d+x\d+)\)", text)]


def parse_listing(text):
    """`ls -1p` → folders first, then files, each sorted by name."""
    names = [n for n in text.splitlines() if n and not n.startswith("ls:")]
    folders = sorted((n[:-1] for n in names if n.endswith("/")), key=str.lower)
    files = sorted((n for n in names if not n.endswith("/")), key=str.lower)
    return [{"name": n, "folder": True} for n in folders] + [{"name": n, "folder": False} for n in files]


def load_saved():
    try:
        with open(SAVED, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save(**values):
    data = load_saved()
    data.update(values)
    os.makedirs(os.path.dirname(SAVED), exist_ok=True)
    with open(SAVED, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


def devices():
    worked, out = run("devices", "-l")
    return parse_devices(out) if worked else []


def connected_wireless():
    return next((d["serial"] for d in devices() if d["state"] == "device" and is_wireless(d["serial"])), None)


def try_connect(address):
    worked, out = run("connect", address, timeout=8)
    if worked and ("connected to" in out) and "cannot" not in out and "failed" not in out:
        for _ in range(10):
            if any(d["serial"] == address and d["state"] == "device" for d in devices()):
                return True
            time.sleep(0.3)
    run("disconnect", address, timeout=5)
    return False


def connect(say=lambda text: None):
    """Finds the Thor on Wi-Fi. Returns (serial, message)."""
    serial = connected_wireless()
    if serial:
        return serial, "Connected over Wi-Fi."

    saved = load_saved().get("address")
    if saved:
        say(f"Trying {saved}…")
        if try_connect(saved):
            return saved, "Connected over Wi-Fi."

    say("Looking for Wireless debugging on the network…")
    for address in parse_mdns(run("mdns", "services", timeout=8)[1]):
        if try_connect(address):
            return address, "Connected over Wi-Fi (Wireless debugging)."

    cabled = [d for d in devices() if d["state"] == "device" and not is_wireless(d["serial"])
              and not d["serial"].startswith("emulator-")]
    if cabled:
        usb = cabled[0]["serial"]
        say("Found the Thor on USB: switching it to Wi-Fi…")
        ip = parse_wifi_ip(run("shell", "ip", "-f", "inet", "addr", "show", "wlan0", serial=usb)[1])
        if not ip:
            return None, "The Thor is plugged in but isn't on Wi-Fi. Connect it to the same Wi-Fi as this PC."
        run("tcpip", str(WIFI_PORT), serial=usb)
        time.sleep(2)
        address = f"{ip}:{WIFI_PORT}"
        for _ in range(5):
            if try_connect(address):
                save(address=address)
                return address, "Connected over Wi-Fi. You can unplug the cable now."
            time.sleep(1)
        return None, f"Switched the Thor to Wi-Fi but couldn't reach {address}. Check the PC and Thor are on the same Wi-Fi."

    if any(d["state"] == "unauthorized" for d in devices()):
        return None, "The Thor is asking whether to allow this PC. Tap Allow on the Thor, then press Connect again."
    return None, ("Couldn't find the Thor. Either plug it in by USB once and press Connect, "
                  "or pair it with Wireless debugging below.")


def pair(address, code):
    """Pairs with Android's Wireless debugging (Developer options > Wireless debugging > Pair device with pairing code)."""
    address, code = address.strip(), code.strip()
    if not re.match(r"^\d+\.\d+\.\d+\.\d+:\d+$", address) or not re.match(r"^\d{6}$", code):
        return False, "Type the IP address & port and the 6-digit code exactly as the Thor shows them."
    worked, out = run("pair", address, code, timeout=20)
    if not worked or "Successfully paired" not in out:
        return False, "Pairing didn't work: " + (out.splitlines()[-1] if out else "no answer") + ". Get a new code and try again."
    time.sleep(1.5)
    ip = address.split(":")[0]
    for _ in range(4):
        for found in parse_mdns(run("mdns", "services", timeout=8)[1]):
            if found.startswith(ip + ":") and try_connect(found):
                return True, "Paired and connected."
        time.sleep(1)
    return True, ("Paired. Now type the IP address & port shown at the top of the Wireless debugging screen "
                  "(not the pairing one) into Address and press Connect.")


def connect_to(address):
    address = address.strip()
    if ":" not in address:
        address = f"{address}:{WIFI_PORT}"
    if not re.match(r"^\d+\.\d+\.\d+\.\d+:\d+$", address):
        return None, "That doesn't look like an address. It looks like 192.168.1.23:5555."
    if try_connect(address):
        save(address=address)
        return address, "Connected over Wi-Fi."
    return None, f"Couldn't reach {address}."


def info(serial):
    """Name, battery, free space and Wi-Fi address, for the top of the hub (a few quick adb calls)."""
    def ask(*args):
        return run("shell", *args, serial=serial, timeout=8)[1]
    power = ask("dumpsys", "battery")
    battery = re.search(r"level: (\d+)", power)
    charging = re.search(r"status: (\d+)", power)
    space = ask("df", "-h", "/sdcard").splitlines()
    free = space[-1].split()[3] if len(space) > 1 and len(space[-1].split()) > 3 else "?"
    return {
        "name": ask("getprop", "ro.product.model").strip() or "Thor",
        "android": ask("getprop", "ro.build.version.release").strip(),
        "battery": int(battery.group(1)) if battery else None,
        "charging": bool(charging and charging.group(1) in ("2", "5")),
        "free": free,
        "address": serial.split(":")[0] if re.match(r"^\d", serial) else serial,
    }


def parse_volume(text):
    """`cmd media_session volume --get` → (level, most), or None."""
    found = re.search(r"volume is (\d+) in range \[(\d+)\.\.(\d+)\]", text)
    return (int(found.group(1)), int(found.group(3))) if found else None


def volume(serial):
    """The Thor's media volume (what games and videos play at), as (level, most), or None."""
    return parse_volume(run("shell", "cmd", "media_session", "volume", "--stream", "3", "--get", serial=serial, timeout=8)[1])


def set_volume(serial, level):
    """Sets the media volume straight to a level, without showing the Thor's volume bar."""
    return run("shell", "cmd", "media_session", "volume", "--stream", "3", "--set", str(int(level)), serial=serial, timeout=8)[0]


def pc_sound_sessions():
    """The screen windows' sound on this PC: Windows keeps a volume for each app playing sound (the Volume mixer)."""
    try:
        from pycaw.pycaw import AudioUtilities
        return [s for s in AudioUtilities.GetAllSessions() if s.Process and s.Process.name().lower() == "scrcpy.exe"]
    except Exception:  # no pycaw, or Windows' sound service is busy
        return []


def pc_volume():
    """How loud the screen windows play on this PC, 0 to 100, or None when none is playing sound here."""
    sessions = pc_sound_sessions()
    return round(sessions[0].SimpleAudioVolume.GetMasterVolume() * 100) if sessions else None


def set_pc_volume(level):
    sessions = pc_sound_sessions()
    for session in sessions:
        session.SimpleAudioVolume.SetMasterVolume(max(0, min(100, level)) / 100, None)
    return bool(sessions)


def list_folder(serial, path):
    worked, out = run("shell", f"ls -1p {quote(path)}", serial=serial)
    return parse_listing(out) if worked or out else []


def displays(serial):
    scrcpy = find_scrcpy()
    if not scrcpy:
        return []
    try:
        done = subprocess.run([scrcpy, "-s", serial, "--list-displays"], capture_output=True, timeout=30,
                              creationflags=NO_WINDOW, env=dict(os.environ, ADB=ADB))
        return parse_displays((done.stdout + done.stderr).decode("utf-8", "replace"))
    except (OSError, subprocess.TimeoutExpired):
        return []


def work_area():
    """The part of the PC's main screen not covered by the taskbar, in real pixels: (left, top, right, bottom)."""
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    try:
        old = user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))  # per-monitor aware, like scrcpy's windows
    except AttributeError:
        old = None
    area = wintypes.RECT()
    user32.SystemParametersInfoW(0x30, 0, ctypes.byref(area), 0)  # SPI_GETWORKAREA
    if old:
        user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(old))
    return area.left, area.top, area.right, area.bottom


def stack_layout(sizes, area, gap=6, bar=32, fill=0.96):
    """Places the screens one above the other like on the Thor, as big as fits, centred.
    sizes: [(width, height)] top first; area: (left, top, right, bottom). Returns [(x, y, width, height)] of each
    picture; each window's title bar (bar pixels) sits just above its picture."""
    left, top, right, bottom = area
    n = len(sizes)
    room_w = (right - left) * fill
    room_h = (bottom - top) * fill - gap * (n - 1) - bar * n
    scale = min(room_w / max(w for w, h in sizes), room_h / sum(h for w, h in sizes), 1)
    total = sum(round(h * scale) for w, h in sizes) + gap * (n - 1) + bar * n
    placed, y = [], top + ((bottom - top) - total) / 2
    for w, h in sizes:
        width, height = round(w * scale), round(h * scale)
        y += bar
        placed.append((round(left + ((right - left) - width) / 2), round(y), width, height))
        y += height + gap
    return placed


def show_both(serial, screens, control=True, sound=True):
    """Opens the top and bottom screens together, stacked like the Thor. Good for playing from the PC, or for
    streaming: OBS can capture each window by its title, and the sound comes through the top one."""
    sizes = []
    for _, size in screens:
        found = re.match(r"(\d+)x(\d+)", size or "")
        sizes.append((int(found.group(1)), int(found.group(2))) if found else (1920, 1080))
    places = stack_layout(sizes, work_area())
    notes = []
    # One after the other: started at the same moment, the Thor refuses the sound to one of them.
    for i, ((display, _), place) in enumerate(zip(screens, places)):
        name = "top" if i == 0 else "bottom" if i == 1 else f"screen {i + 1}"
        worked, message = show_screen(serial, display, control, sound and i == 0, f"AYN Thor {name} screen", place=place,
                                      bit_rate="12M" if i == 0 else "8M")
        if not worked:
            return False, f"The {name} screen didn't open. " + message
        if "without sound" in message:
            notes.append("The top screen opened without sound: the Thor wouldn't share it just now.")
    return True, " ".join(["Both screens open."] + notes)


def window_open(title):
    import ctypes
    return bool(ctypes.windll.user32.FindWindowW(None, title))


def plain_error(lines):
    """scrcpy's last error, in words."""
    errors = [line for line in lines if "ERROR" in line]
    text = " ".join(errors[-2:]) or (lines[-1] if lines else "")
    if "capture audio" in text or "registerAudioPolicy" in text:
        return "sound"
    if "device" in text.lower() and ("not found" in text.lower() or "offline" in text.lower()):
        return "The Thor dropped off the Wi-Fi. Press Refresh and try again."
    return "The screen didn't open: " + (text.replace("ERROR:", "").strip() or "scrcpy stopped") + "."


RUNNING = {}  # window title → its scrcpy process


SOUND_REFUSED = ("registerAudioPolicy", "Could not capture audio", "Demuxer 'audio': stream explicitly disabled")


def sound_refused(lines):
    return any(marker in line for line in list(lines) for marker in SOUND_REFUSED)


def launch(command, title, wait=20, sound_check=3.0):
    """Starts scrcpy and waits until its window is up. Returns (worked, problem): problem is "sound" when the Thor
    wouldn't share its sound, else a sentence.
    When the Thor refuses the sound, scrcpy carries on with the picture alone, so after the window is up this keeps
    watching for sound_check seconds; if the sound was refused, it closes that window and returns "sound"."""
    try:
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   creationflags=NO_WINDOW, env=dict(os.environ, ADB=ADB))
    except OSError as e:
        return False, str(e)
    RUNNING[title] = process
    lines = []

    def drain():  # keeps reading so scrcpy never stalls on a full pipe, and keeps the last lines for errors
        for raw in process.stdout:
            lines.append(raw.decode("utf-8", "replace").rstrip())
            del lines[:-40]
    threading.Thread(target=drain, daemon=True).start()
    wants_sound = "--no-audio" not in command
    give_up = time.time() + wait
    while time.time() < give_up:
        if window_open(title):
            break
        if process.poll() is not None:
            time.sleep(0.2)  # let the last lines arrive
            return False, plain_error(lines)
        time.sleep(0.15)
    else:
        return True, ""  # still starting: slow Wi-Fi, but nothing went wrong
    if wants_sound:
        watch_until = time.time() + sound_check
        while time.time() < watch_until and process.poll() is None and not sound_refused(lines):
            time.sleep(0.15)
        if sound_refused(lines):
            stop_window(title)
            return False, "sound"
    return True, ""


def stop_window(title):
    """Closes a scrcpy window this module opened, and waits until it's gone."""
    process = RUNNING.pop(title, None)
    if process and process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
    give_up = time.time() + 5
    while window_open(title) and time.time() < give_up:
        time.sleep(0.1)


def show_screen(serial, display=0, control=True, sound=True, title="AYN Thor", record=None, place=None, bit_rate="12M",
                borderless=False):
    """Opens a window with the Thor's screen, and waits until it's up. With control, the PC's mouse and keyboard work
    the Thor. If the Thor won't share its sound, opens it without sound instead of failing."""
    scrcpy = find_scrcpy()
    if not scrcpy:
        return False, "scrcpy isn't installed. Run: winget install Genymobile.scrcpy"
    if window_open(title):
        return True, "That screen is already open."
    command = [scrcpy, "-s", serial, f"--display-id={display}", f"--window-title={title}",
               f"--video-bit-rate={bit_rate}", "--max-fps=60", "--shortcut-mod=lalt,ralt"]
    if place:
        x, y, width, height = place
        command += [f"--window-x={x}", f"--window-y={y}", f"--window-width={width}", f"--window-height={height}"]
    if not control:
        command.append("--no-control")
    if borderless:
        command.append("--window-borderless")
    if record:
        command.append(f"--record={record}")
    if sound:
        worked, problem = launch(command + ["--audio-dup"], title)  # sound plays on the Thor and on the PC
        if worked:
            return True, "Screen open."
        if problem != "sound":
            return False, problem
        # The Thor often refuses to share its sound with both itself and the PC. Sound on the PC only usually works;
        # the Thor's own speakers are quiet until this window closes.
        worked, problem = launch(command + ["--audio-source=playback"], title)
        if worked:
            return True, "Screen open. The sound plays on the PC only: the Thor's speakers are quiet until you close it."
        if problem != "sound":
            return False, problem
        worked, problem = launch(command + ["--no-audio"], title)
        if worked:
            return True, "Screen open, without sound: the Thor wouldn't share it just now (another app may be using it)."
        return False, problem
    worked, problem = launch(command + ["--no-audio"], title)
    return (True, "Screen open.") if worked else (False, "The Thor wouldn't share its screen." if problem == "sound" else problem)


def copy_text(serial, text):
    """Puts text on the Thor's clipboard (any language), through the Thor Hub helper's PcClipboard."""
    if not text:
        return False, "Nothing to copy."
    b64 = base64.b64encode(text.encode("utf-8")).decode("ascii")
    worked, out = run("shell", "am", "broadcast", "-n", f"{HELPER_PACKAGE}/.PcClipboard", "--es", "b64", b64, serial=serial)
    if worked and "result=1" in out:
        return True, "On the Thor's clipboard. Long-press a text box on the Thor and choose Paste."
    if "result=0" in out and "copied" not in out:
        return False, ("Copy to Thor needs the Thor Hub helper on the Thor. Install it from Buttons & apps, "
                       "or use Type it instead.")
    return False, "Couldn't reach the Thor's clipboard."


def typeable(text):
    """`input text` only types plain English letters, numbers and punctuation."""
    return all(32 <= ord(c) < 127 for c in text)


def type_text(serial, text):
    """Types text into whatever box is open on the Thor, as if from a keyboard."""
    if not text:
        return False, "Nothing to type."
    if not typeable(text.replace("\n", " ")):
        return False, "Type it only works with plain English text. Use Copy to Thor for anything else."
    for i, line in enumerate(text.split("\n")):
        if i:
            run("shell", "input", "keyevent", "KEYCODE_ENTER", serial=serial)
        for start in range(0, len(line), 200):
            piece = line[start:start + 200].replace(" ", "%s")
            if piece:
                run("shell", f"input text {quote(piece)}", serial=serial)
    return True, "Typed on the Thor."


# ---- the helper app: one-time setup with the cable, then silent updates over Wi-Fi ----

def fetch_helper(say=lambda text: None):
    """Downloads the helper from GitHub's Releases page when it hasn't been built on this PC. True when it's here."""
    if os.path.exists(HELPER_APK):
        return True
    import urllib.request
    say("Downloading the Thor Hub helper…")
    os.makedirs(os.path.dirname(HELPER_APK), exist_ok=True)
    try:
        for name in ("ThorHubHelper.json", "ThorHubHelper.apk"):
            part = os.path.join(os.path.dirname(HELPER_APK), name)
            urllib.request.urlretrieve(f"{RELEASES}/{name}", part + ".part")
            os.replace(part + ".part", part)
        return True
    except OSError:
        return False


def apk_version():
    """The versionCode of the helper on this PC (0 when there's none), from build.cmd's json."""
    try:
        with open(HELPER_APK[:-4] + ".json", encoding="utf-8") as f:
            return int(json.load(f)["elements"][0]["versionCode"])
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        return 0


def installed_version(serial):
    found = re.search(r"versionCode=(\d+)", run("shell", "dumpsys", "package", HELPER_PACKAGE, serial=serial)[1])
    return int(found.group(1)) if found else 0


def install_helper(serial):
    """Installs the helper, lets it keep Wireless debugging on, and opens it once (Android only sends the
    restart message to apps that have been opened)."""
    worked, out = run("install", "-r", "-g", HELPER_APK, serial=serial, timeout=600)
    if not worked or "Success" not in out:
        return False
    # Lets the helper switch Wireless debugging back on after a restart (KeepWireless). Harmless if refused.
    run("shell", "pm", "grant", HELPER_PACKAGE, "android.permission.WRITE_SECURE_SETTINGS", serial=serial)
    run("shell", "am", "start", "-n", f"{HELPER_PACKAGE}/.HelperActivity", serial=serial)
    return True


def update_if_newer(serial, say=lambda text: None):
    """Installs the PC's helper on the Thor when it's newer or missing. Returns a message ("" when up to date).
    The helper has no screen of its own to interrupt, so it can always update."""
    have, theirs = apk_version(), installed_version(serial)
    if not have or have <= theirs or not os.path.exists(HELPER_APK):
        return ""
    say("Updating the Thor Hub helper on the Thor…")
    return "Updated the Thor Hub helper on the Thor." if install_helper(serial) else ""


def setup_usb(say=print):
    """Set up Thor (cable).bat: with the Thor plugged in, installs the helper and makes the cable unnecessary."""
    cabled = [d["serial"] for d in devices() if d["state"] == "device" and not is_wireless(d["serial"])
              and not d["serial"].startswith("emulator-")]
    if not cabled:
        say("The Thor isn't plugged in (or hasn't allowed this PC yet: tap Allow on the Thor, with 'Always allow').")
        return False
    usb = cabled[0]
    if fetch_helper(say):
        say("Installing the Thor Hub helper on the Thor…")
        if not install_helper(usb):
            say("Couldn't install the helper. Thor Hub still works, but Copy to Thor needs it.")
    else:
        say("Couldn't download the helper. Thor Hub still works; install it later from Buttons & apps.")
    say("Switching on Wireless debugging, so the cable isn't needed again…")
    say("  If the Thor asks 'Allow wireless debugging on this network?', tick Always allow and tap Allow.")
    run("shell", "settings", "put", "global", "adb_wifi_enabled", "1", serial=usb)
    ip = parse_wifi_ip(run("shell", "ip", "-f", "inet", "addr", "show", "wlan0", serial=usb)[1])
    if not ip:
        say("The Thor isn't on Wi-Fi, so it can't be reached without the cable yet. Connect it to your Wi-Fi and run this again.")
        return True
    run("tcpip", str(WIFI_PORT), serial=usb)
    time.sleep(2)
    address = f"{ip}:{WIFI_PORT}"
    for _ in range(5):
        if try_connect(address):
            break
        time.sleep(1)
    save(address=address, setup=True)
    say(f"Done. The Thor can be reached over Wi-Fi at {ip}: you can unplug it.")
    return True


if __name__ == "__main__":
    import sys
    if sys.argv[1:] == ["setup"]:
        sys.exit(0 if setup_usb() else 1)
    if sys.argv[1:] == ["adb"]:  # for the .bat files: which adb to use
        print(ADB)
