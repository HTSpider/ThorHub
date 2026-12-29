"""Tests Thor Hub's Wi-Fi link: reading adb's answers, and the hub with a pretend adb."""
import sys
from pathlib import Path as _Path
sys.path.insert(0, str(_Path(__file__).resolve().parent.parent / "hub"))  # the program lives in hub
import base64
import shlex
import tempfile

import thor_link as link
import thor_hub

failures = 0


def check(name, passed, detail=""):
    global failures
    print(("PASS " if passed else "FAIL ") + name + (f"  ({detail})" if detail and not passed else ""))
    if not passed:
        failures += 1


# ---- reading adb's answers ----
devices = link.parse_devices(
    "List of devices attached\n"
    "192.168.1.40:5555       device product:thor model:AYN_Thor device:thor transport_id:3\n"
    "ABC123                  unauthorized usb:1-1 transport_id:4\n"
    "adb-XYZ._adb-tls-connect._tcp device product:thor model:AYN_Thor transport_id:5\n")
check("reads three devices", len(devices) == 3, devices)
check("reads the model with spaces", devices[0]["model"] == "AYN Thor", devices[0])
check("reads unauthorized", devices[1]["state"] == "unauthorized")
check("an IP address is Wi-Fi", link.is_wireless("192.168.1.40:5555"))
check("Wireless debugging's name is Wi-Fi", link.is_wireless(devices[2]["serial"]))
check("a USB serial isn't Wi-Fi", not link.is_wireless("ABC123"))

check("finds Wireless debugging", link.parse_mdns(
    "List of discovered mdns services\nadb-R5CT-AbCd\t_adb-tls-connect._tcp\t192.168.1.40:41237\n"
    "adb-R5CT-AbCd\t_adb-tls-pairing._tcp\t192.168.1.40:37000\n") == ["192.168.1.40:41237"])
check("reads the Wi-Fi address", link.parse_wifi_ip(
    "30: wlan0: <BROADCAST,MULTICAST,UP>\n    inet 192.168.1.40/24 brd 192.168.1.255 scope global wlan0\n") == "192.168.1.40")
check("reads the volume", link.parse_volume(
    "[V] will control stream=3 (STREAM_MUSIC)\n[V] will get volume\n[V] volume is 4 in range [0..15]\n") == (4, 15))
check("no volume from an error", link.parse_volume("Error: no media session") is None)
check("no Wi-Fi address when off", link.parse_wifi_ip("30: wlan0: <BROADCAST> state DOWN") is None)
check("reads both screens", link.parse_displays(
    "[server] INFO: List of displays:\n    --display-id=0    (1920x1080)\n    --display-id=4    (1240x1080)\n") == [(0, "1920x1080"), (4, "1240x1080")])
check("reads both screens from scrcpy 5.1 and up", link.parse_displays(
    'List of displays:\n    --display-id=0    (1920x1080 420dpi, internal, "Built-in Screen")\n'
    '    --display-id=4    (1240x1080 420dpi, external, "Second (bottom) screen")\n') == [(0, "1920x1080"), (4, "1240x1080")])
listing = link.parse_listing("Music/\nb.txt\nAlarms/\nA.png\nls: ./x: Permission denied\n")
check("folders first, then files", [i["name"] for i in listing] == ["Alarms", "Music", "A.png", "b.txt"], listing)
check("quotes a path with a quote in it", link.quote("it's here") == "'it'\\''s here'")
check("plain text can be typed", link.typeable("Hello, world! 123"))
check("Japanese can't be typed", not link.typeable("こんにちは"))

# ---- the saved address ----
with tempfile.TemporaryDirectory() as folder:
    link.SAVED = str(_Path(folder) / "user-data" / "thor-wireless.json")
    check("nothing saved at first", link.load_saved() == {})
    link.save(address="192.168.1.40:5555")
    check("keeps the address", link.load_saved()["address"] == "192.168.1.40:5555")

    # ---- a pretend adb ----
    sent = []
    on_wifi = {"192.168.1.40:5555": False}

    def fake_run(*args, serial=None, timeout=20):
        sent.append((serial, args))
        if args[:2] == ("devices", "-l"):
            lines = ["List of devices attached"]
            lines += [f"{a} device model:AYN_Thor" for a, up in on_wifi.items() if up]
            lines += ["USB1 device model:AYN_Thor"] if usb["in"] else []
            return True, "\n".join(lines)
        if args[0] == "connect":
            if args[1] in on_wifi and tcpip["on"]:
                on_wifi[args[1]] = True
                return True, f"connected to {args[1]}"
            return False, f"cannot connect to {args[1]}"
        if args[0] == "disconnect":
            on_wifi[args[1]] = False if args[1] in on_wifi else None
            return True, ""
        if args[:2] == ("mdns", "services"):
            return True, "List of discovered mdns services"
        if args[:3] == ("shell", "ip", "-f"):
            return True, "inet 192.168.1.40/24 brd 192.168.1.255 scope global wlan0"
        if args[0] == "tcpip":
            tcpip["on"] = True
            return True, "restarting in TCP mode port: 5555"
        if args[:2] == ("shell", "am"):
            if "--es" in args:
                text = base64.b64decode(args[-1]).decode("utf-8")
                clip["text"] = text
                return True, "Broadcasting: Intent\nBroadcast completed: result=1, data=\"copied\""
            return True, ""
        return True, ""

    usb, tcpip, clip = {"in": False}, {"on": False}, {}
    link.run = fake_run
    link.time.sleep = lambda s: None
    link.SAVED = str(_Path(folder) / "none.json")

    serial, message = link.connect()
    check("no Thor anywhere: says how to connect", serial is None and "plug it in" in message, message)

    usb["in"] = True
    serial, message = link.connect()
    check("USB Thor is switched to Wi-Fi", serial == "192.168.1.40:5555", message)
    check("says the cable can come out", "unplug" in message, message)
    check("remembers the address", link.load_saved().get("address") == "192.168.1.40:5555")

    usb["in"] = False
    serial, message = link.connect()
    check("already connected over Wi-Fi", serial == "192.168.1.40:5555", message)

    on_wifi["192.168.1.40:5555"] = False
    serial, message = link.connect()
    check("reconnects to the saved address", serial == "192.168.1.40:5555", message)

    worked, message = link.copy_text(serial, "日本語のテキスト\nline two")
    check("copies Japanese to the Thor's clipboard", worked and clip.get("text") == "日本語のテキスト\nline two", message)

    sent.clear()
    worked, message = link.type_text(serial, "hi there\nok")
    typed = [a for s, a in sent if a and a[0] == "shell" and len(a) == 2 and a[1].startswith("input text")]
    entered = [a for s, a in sent if a[:3] == ("shell", "input", "keyevent")]
    check("types with spaces as %s", worked and typed and typed[0][1] == "input text 'hi%sthere'", typed)
    check("presses Enter between lines", len(entered) == 1, entered)
    check("won't type Japanese", not link.type_text(serial, "日本")[0])

    check("pairing needs a 6-digit code", not link.pair("192.168.1.40:37000", "12")[0])
    check("bad address is refused", link.connect_to("not an address")[0] is None)

    # ---- the simpler link: port 5555 is opened over Wireless debugging, once, and only when asked ----
    steady = serial; tls = serial.replace(":5555", ":41237")
    on_wifi.update({tls: True, steady: False}); tcpip["on"] = False; sent.clear()
    check("other programs never switch the link", link.connect()[0] == tls and not any(a[0] == "tcpip" for s, a in sent))
    link.save(simple_link=False)
    check("the way back: the encrypted link stays", link.connect(switch=True)[0] == tls and not any(a[0] == "tcpip" for s, a in sent))
    link.save(simple_link=True)
    check("Thor Hub moves to the simpler link", link.connect(switch=True)[0] == steady and (tls, ("tcpip", "5555")) in sent, sent)
    on_wifi.update({tls: True, steady: False}); tcpip["on"] = False; sent.clear()
    check("...and doesn't keep asking when that fails", link.connect(switch=True)[0] == tls and not any(a[0] == "tcpip" for s, a in sent))
    del on_wifi[tls]; on_wifi[steady] = tcpip["on"] = True

    # ---- Copy to Thor puts the helper on the Thor when it's missing ----
    on_thor, fetched = {"helper": False}, []
    real_fetch = link.fetch_helper

    def bare_run(*args, serial=None, timeout=20):
        if args[0] == "install":
            on_thor["helper"] = True
            return True, "Success"
        if "--es" in args and not on_thor["helper"]:
            return True, "Broadcasting: Intent\nBroadcast completed: result=0"
        return fake_run(*args, serial=serial, timeout=timeout)
    link.run = bare_run
    link.fetch_helper = lambda say=None: fetched.append(1) or False
    check("no helper and no internet: says so", "internet" in link.copy_text(serial, "あ")[1] and not on_thor["helper"])
    link.fetch_helper = lambda say=None: fetched.append(1) or True
    check("installs the helper, then copies", link.copy_text(serial, "い")[0] and clip["text"] == "い")
    fetched.clear()
    check("only the first time", link.copy_text(serial, "う")[0] and not fetched)
    link.fetch_helper = real_fetch

    # ---- silent updates ----
    versions = {"installed": 500}
    installs = []
    real_run = fake_run

    def update_run(*args, serial=None, timeout=20):
        if args[:3] == ("shell", "dumpsys", "package"):
            return True, f"Packages:\n  Package [app.thorhub.helper]\n    versionCode={versions['installed']} minSdk=29 targetSdk=33\n"
        if args[0] == "install":
            installs.append(args)
            versions["installed"] = 900
            return True, "Performing Streamed Install\nSuccess"
        return real_run(*args, serial=serial, timeout=timeout)

    link.run = update_run
    apk = _Path(folder) / "ThorHubHelper.apk"
    apk.write_bytes(b"pretend")
    link.HELPER_APK = str(apk)
    (_Path(folder) / "ThorHubHelper.json").write_text('{"elements": [{"versionCode": 900}]}')
    check("doesn't download a helper that's already here", link.fetch_helper())
    check("reads the PC's helper version", link.apk_version() == 900)
    check("reads the Thor's installed version", link.installed_version(serial) == 500)
    check("newer on the PC: installs it", link.update_if_newer(serial) == "Updated the Thor Hub helper on the Thor." and len(installs) == 1)
    check("already up to date: leaves it", link.update_if_newer(serial) == "" and len(installs) == 1)
    grants = [a for s, a in sent if a[:2] == ("shell", "pm")]
    check("lets the helper keep Wireless debugging on", any("WRITE_SECURE_SETTINGS" in " ".join(a) for a in grants), grants)
    check("opens the helper once, so it hears about restarts",
          any(a[:3] == ("shell", "am", "start") and "app.thorhub.helper/.HelperActivity" in a for s, a in sent), sent)

    usb["in"] = True
    on_wifi["192.168.1.40:5555"] = False
    sent.clear()
    check("USB setup works", link.setup_usb(say=lambda text: None))
    check("USB setup switches Wireless debugging on", any(a[-2:] == ("adb_wifi_enabled", "1") for s, a in sent), sent)
    check("USB setup remembers the Thor", link.load_saved().get("setup") is True)
    usb["in"] = False

    # ---- both screens at once ----
    places = link.stack_layout([(1920, 1080), (1240, 1080)], (0, 0, 1920, 1032))
    (tx, ty, tw, th), (bx, by, bw, bh) = places
    check("top screen above the bottom one", ty + th < by - 32, places)
    check("both fit above the taskbar", by + bh <= 1032 and ty - 32 >= 0, places)
    check("keeps each screen's shape", abs(tw / th - 1920 / 1080) < 0.01 and abs(bw / bh - 1240 / 1080) < 0.01, places)
    check("both centred", abs((tx + tw / 2) - 960) <= 1 and abs((bx + bw / 2) - 960) <= 1, places)
    check("never bigger than the real screen", link.stack_layout([(300, 200), (300, 200)], (0, 0, 1920, 1032))[0][2] == 300)

    opened, windows = [], set()
    refuse_sound = {"on": False}

    class FakeScrcpy:
        """Opens its window at once, or stops with scrcpy's sound error when the Thor won't share the sound."""
        def __init__(self, command, **kw):
            opened.append(command)
            self.fails = refuse_sound["on"] and ("--audio-dup" in command
                                                 or (refuse_sound.get("all") and "--audio-source=playback" in command))
            self.stdout = iter([b"[server] ERROR: Could not capture audio playback\n",
                                b"java.lang.RuntimeException: registerAudioPolicy() returned -1\n"] if self.fails else [])
            if not self.fails:
                windows.add(next(c for c in command if c.startswith("--window-title=")).split("=", 1)[1])

        def poll(self):
            return 1 if self.fails else None

    real_popen, real_find, real_area, real_open = link.subprocess.Popen, link.find_scrcpy, link.work_area, link.window_open
    link.subprocess.Popen = FakeScrcpy
    link.find_scrcpy = lambda: "scrcpy.exe"
    link.work_area = lambda: (0, 0, 1920, 1032)
    link.window_open = lambda title: title in windows
    worked, message = link.show_both(serial, [(0, "1920x1080"), (4, "1240x1080")], control=True, sound=True)
    check("opens two windows", worked and len(opened) == 2, opened)
    check("one for each screen", "--display-id=0" in opened[0] and "--display-id=4" in opened[1], opened)
    check("sound only from the top window", "--audio-dup" in opened[0] and "--no-audio" in opened[1], opened)
    check("windows have fixed titles for OBS", "--window-title=AYN Thor top screen" in opened[0]
          and "--window-title=AYN Thor bottom screen" in opened[1], opened)
    check("placed where the layout says", f"--window-y={places[1][1]}" in opened[1], opened)
    check("says both are open", message == "Both screens open.", message)

    opened.clear(); windows.clear()
    refuse_sound["on"] = True
    worked, message = link.show_both(serial, [(0, "1920x1080"), (4, "1240x1080")], control=True, sound=True)
    check("Thor won't share sound: still opens both", worked and windows == {"AYN Thor top screen", "AYN Thor bottom screen"}, (message, windows))
    check("...by trying sound on the PC only", "--audio-dup" in opened[0] and "--audio-source=playback" in opened[1], opened)
    check("...and the bottom one stays silent", "--no-audio" in opened[2], opened)

    opened.clear(); windows.clear()
    refuse_sound["all"] = True
    worked, message = link.show_both(serial, [(0, "1920x1080"), (4, "1240x1080")], control=True, sound=True)
    check("no sound at all: still opens both", worked and windows == {"AYN Thor top screen", "AYN Thor bottom screen"}, (message, windows))
    check("...and says the top one has no sound", "without sound" in message, message)
    check("...after trying both ways", "--audio-dup" in opened[0] and "--audio-source=playback" in opened[1]
          and "--no-audio" in opened[2], opened)
    refuse_sound["all"] = False
    check("an open screen isn't opened twice", link.show_screen(serial, 0, title="AYN Thor top screen")[1] == "That screen is already open.")
    refuse_sound["on"] = False
    windows.clear()
    worked, message = link.show_screen(serial, 4, sound=False, title="AYN Thor bottom screen")
    check("one screen on its own still opens", worked and "AYN Thor bottom screen" in windows, message)
    link.subprocess.Popen, link.find_scrcpy, link.work_area, link.window_open = real_popen, real_find, real_area, real_open

    # ---- live status ----
    hub = thor_hub.Hub()
    on_wifi["192.168.1.40:5555"] = True
    tcpip["on"] = True
    hub.serial = "192.168.1.40:5555"
    p = hub.pulse()
    check("pulse: still there", p.get("connected") and not p.get("fresh"), p)
    on_wifi["192.168.1.40:5555"] = False  # Wi-Fi blip: adb dropped it
    p = hub.pulse()
    check("pulse: reconnects by itself", p.get("connected") and p.get("fresh") and "Reconnected" in p["message"], p)
    hub.disconnect()
    p = hub.pulse()
    check("pulse: stays away after Disconnect", not p.get("connected") and hub.serial is None, p)
    hub.connect()
    check("Connect turns auto-reconnect back on", hub._left is False and hub.serial)

    # ---- the Thor hops to another Wi-Fi access point: its Wireless debugging port dies, port 5555 doesn't ----
    link.SAVED = str(_Path(folder) / "roam.json")
    tls, steady = "192.168.1.50:40827", "192.168.1.50:5555"
    state, ports, found = {tls: "device"}, {tls}, []

    def roam_run(*args, serial=None, timeout=20):
        if args[:2] == ("devices", "-l"):
            return True, "\n".join(["List of devices attached"] + [f"{a} {s} model:AYN_Thor" for a, s in state.items()])
        if args[0] == "connect":
            if args[1] not in ports:
                return False, f"cannot connect to {args[1]}"
            state[args[1]] = "device"
            return True, f"connected to {args[1]}"
        if args[0] == "disconnect":
            state.pop(args[1], None)
            return True, ""
        if args[:2] == ("mdns", "services"):
            return True, "\n".join(["List"] + [f"adb-X\t_adb-tls-connect._tcp\t{a}" for a in found])
        return True, ""

    link.run = roam_run
    hub = thor_hub.Hub()
    hub.connect()
    check("no port 5555: stays on Wireless debugging and remembers it",
          hub.serial == tls and link.load_saved().get("address") == tls, hub.serial)
    state[tls] = "offline"
    ports.clear()
    p = hub.pulse()
    check("hop: says it's looking", not p["connected"] and "Looking" in p["message"], p)
    check("hop: drops the dead port", tls not in state, state)
    link.SAVED = str(_Path(folder) / "gone.json")  # even with nothing saved
    check("hop: still looking on later checks", "Looking" in hub.pulse()["message"])
    found.append("192.168.1.50:44403")
    ports.update({"192.168.1.50:44403", steady})
    p = hub.pulse()
    check("hop: comes back by itself, on port 5555", p.get("connected") and "Reconnected" in p["message"] and hub.serial == steady, hub.serial)
    check("hop: remembers port 5555", link.load_saved().get("address") == steady)
    state.clear()
    state[tls] = "offline"
    link.SAVED = str(_Path(folder) / "gone2.json")
    check("a dead port alone is enough to find port 5555", link.connect()[0] == steady)
    link.run = update_run
    link.SAVED = str(_Path(folder) / "none.json")

    # ---- the hub itself ----
    hub = thor_hub.Hub()
    hub.serial = serial
    check("hub copies text", hub.copy_text("テスト")["ok"] and clip["text"] == "テスト")
    check("hub refuses an unknown key", not hub.key("explode")["ok"])
    check("hub sizes files", thor_hub.Hub.nice(1536) == "2 KB" and thor_hub.Hub.nice(5 * 1024 ** 3) == "5.0 GB")
    check("reads this PC's clipboard without failing", isinstance(thor_hub.pc_clipboard_text(), str))

    # ---- moving and deleting on the Thor ----
    disk = {"/sdcard/Download/a.txt", "/sdcard/Download/it's b", "/sdcard/ROMs/a.txt", "/sdcard/Android/data"}
    did, disk_before = [], link.run

    def disk_run(*args, serial=None, timeout=20):
        if args[0] == "shell" and len(args) == 2 and args[1][:2] in ("[ ", "rm", "mv"):
            words = shlex.split(args[1])
            if words[0] == "[":
                return True, "yes" if words[2] in disk else "no"
            did.append(args[1])
            disk.discard(words[2])
            if words[0] == "mv":
                disk.add(words[3] + words[2].rsplit("/", 1)[1])
            return True, ""
        return disk_before(*args, serial=serial, timeout=timeout)
    link.run = disk_run
    r = hub.move(["/sdcard/Download/a.txt"], "/sdcard/ROMs")
    check("a move never replaces a file", not r["ok"] and "already" in r["message"] and not did, r)
    r = hub.move(["/sdcard/Download/it's b"], "/sdcard/ROMs")
    check("moves a file", r["ok"] and "/sdcard/ROMs/it's b" in disk and "/sdcard/Download/it's b" not in disk, (r, disk))
    did.clear()
    check("a folder can't go inside itself", not hub.move(["/sdcard/ROMs"], "/sdcard/ROMs/psp")["ok"] and not did)
    for bad in ("/sdcard", "/sdcard/Android/data", "/sdcard/ROMs/..", "/data/local/x", "/sdcard/"):
        check(f"won't delete {bad}", not hub.delete([bad])["ok"] and not did, did)
    check("won't move an app's own files", not hub.move(["/sdcard/Android/data/x"], "/sdcard/ROMs")["ok"] and not did)
    r = hub.delete(["/sdcard/ROMs/it's b"])
    check("deletes only what was picked", r["ok"] and disk == {"/sdcard/Download/a.txt", "/sdcard/ROMs/a.txt", "/sdcard/Android/data"}, (r, disk))
    link.run = disk_before

    # ---- live progress while sending big files ----
    class FakeCopy:
        """Stands in for a running adb push: the file on the Thor grows 25 bytes each check."""
        def __init__(self, *a, **k):
            self.stdout = type("Out", (), {"read": lambda self: b""})()
            self.returncode = None
            self.killed = False
        def poll(self):
            return self.returncode
        def kill(self):
            self.killed = True
            self.returncode = 1
        def wait(self):
            return self.returncode

    reports, removed, grown = [], [], {"n": 0}
    real_popen, real_sleep, run_before = thor_hub.subprocess.Popen, thor_hub.time.sleep, link.run
    running = []

    def popen(*a, **k):
        running.append(FakeCopy())
        return running[-1]

    def sleep(_):
        grown["n"] += 25
        if grown["n"] >= 100:
            running[-1].returncode = 0

    def size_run(*args, serial=None, timeout=20):
        if args[0] == "shell" and args[1].startswith("du -sb"):
            return True, f"{grown['n']}\t/x"
        if args[0] == "shell" and args[1].startswith("rm -f"):
            removed.append(args[1])
            return True, ""
        if args[0] == "shell" and "MEDIA_SCANNER" in " ".join(args):
            return True, ""
        return run_before(*args, serial=serial, timeout=timeout)

    thor_hub.subprocess.Popen, thor_hub.time.sleep, link.run = popen, sleep, size_run
    hub.progress = reports.append
    with tempfile.TemporaryDirectory() as pc:
        big = _Path(pc) / "Persona 5 Royal.nsp"
        big.write_bytes(b"x" * 100)
        r = hub.push([str(big)], "/sdcard/ROMs/switch")
        live = [x for x in reports if x]
        check("send reports progress as it goes", len(live) >= 3 and live[0]["done"] < live[-1]["done"] == 100, live)
        check("progress names the file and place", live[0]["name"] == "Persona 5 Royal.nsp" and live[0]["place"] == "switch" and live[0]["total"] == 100)
        check("progress never goes past the total", all(x["done"] <= x["total"] for x in live))
        check("the card is put away when done", reports[-1] is None)
        check("says it was sent", r["ok"] and r["message"].startswith("Sent 100 B"), r)

        reports.clear()
        grown["n"] = 0
        def sleep_then_cancel(_):
            grown["n"] += 25
            hub.cancel_transfer()
        thor_hub.time.sleep = sleep_then_cancel
        r = hub.push([str(big)], "/sdcard/ROMs/switch")
        check("Cancel stops adb", running[-1].killed)
        check("Cancel removes the half-sent file", any("Persona 5 Royal.nsp" in c for c in removed), removed)
        check("Cancel says it stopped", r["ok"] and r["message"].startswith("Stopped"), r)
        check("can send again after Cancel", hub._busy.acquire(blocking=False))
        hub._busy.release()
        # ---- the link drops half way: waits for the Thor, then sends it again ----
        thor_hub.time.sleep = sleep
        starts, says = [], [b"adb: error: failed to copy: connect failed: closed", b""]

        class DroppedCopy(FakeCopy):
            def __init__(self, command, *a, **k):
                super().__init__()
                starts.append(command)
                said = says[min(len(starts), len(says)) - 1]
                self.stdout = type("Out", (), {"read": lambda self: said})()
                self.returncode = 1 if said else 0
        real_need = hub.need
        away = {"n": 0}

        def need():  # gone for a moment, then back
            away["n"] += 1
            return None if away["n"] in (2, 3) else serial
        hub.need = need
        thor_hub.subprocess.Popen = DroppedCopy
        r = hub.push([str(big)], "/sdcard/ROMs/switch")
        check("a dropped transfer is sent again by itself", r["ok"] and r["message"].startswith("Sent") and len(starts) == 2, (r, len(starts)))
        starts.clear(); away["n"] = 9
        r = hub.push([pc], "/sdcard/ROMs/")
        check("a dropped folder only sends what's missing", r["ok"] and "--sync" not in starts[0] and "--sync" in starts[1], starts)
        starts.clear(); says[:] = [b"adb: error: failed to copy: No space left on device"]
        r = hub.push([str(big)], "/sdcard/ROMs/switch")
        check("a full Thor isn't tried again", not r["ok"] and len(starts) == 1, (r, len(starts)))
        hub.need, thor_hub.subprocess.Popen = real_need, popen
        # ---- Share: copied to this PC and put on the clipboard ----
        thor_hub.time.sleep = sleep
        grown["n"] = 0
        thor_hub.FROM_THOR = _Path(pc) / "From Thor"
        on_clipboard = []
        real_clip = thor_hub.copy_files_to_clipboard
        thor_hub.copy_files_to_clipboard = lambda paths: on_clipboard.extend(paths) or True
        hub._cancel = False
        r = hub.share(["/sdcard/Pictures/clip.mp4"])
        thor_hub.copy_files_to_clipboard = real_clip
        check("Share puts the copied file on the clipboard", on_clipboard == [str(thor_hub.FROM_THOR / "clip.mp4")], on_clipboard)
        check("Share says to paste it", r["ok"] and "Ctrl+V" in r["message"] and "clip.mp4" in r["message"], r)
    thor_hub.subprocess.Popen, thor_hub.time.sleep, link.run = real_popen, real_sleep, run_before
    drop = thor_hub.hdrop([r"C:\a.txt", r"C:\b\c.mp4"])
    check("the clipboard file list has the Explorer layout", drop[:4] == (20).to_bytes(4, "little") and drop[16:20] == (1).to_bytes(4, "little")
          and drop[20:].decode("utf-16-le") == "C:\\a.txt\0C:\\b\\c.mp4\0\0", drop)
    check("says how long it took", thor_hub.Hub.took(42) == "42 s" and thor_hub.Hub.took(581) == "9 min 41 s"
          and thor_hub.Hub.took(3700) == "1 h 01 min")

# ---- finding our own window, not one of Explorer's invisible ones with the same title ----
import ctypes
import os
import tkinter
from ctypes import wintypes
root = tkinter.Tk()
root.withdraw()
root.title("Thor Hub test window")
root.update()
real = link.find_window("Thor Hub test window", os.getpid())
check("finds a window by its title", bool(real))
check("only in the program asked for", link.find_window("Thor Hub test window", 4) is None)
kind = ctypes.create_unicode_buffer(256)
ctypes.windll.user32.GetClassNameW(wintypes.HWND(real), kind, 256)
shell_before, link.SHELL_WINDOWS = link.SHELL_WINDOWS, (kind.value,)
check("skips Explorer's own windows", link.find_window("Thor Hub test window") is None)
link.SHELL_WINDOWS = shell_before
root.destroy()
check("no window, no answer", not link.window_open("Thor Hub test window"))

print("\nAll Thor Hub tests passed." if not failures else f"\n{failures} test(s) failed.")
sys.exit(1 if failures else 0)
