"""The Thor's sound on this PC, with as little delay as the Wi-Fi allows.

scrcpy plays the sound itself behind a fixed cushion (its --audio-buffer), big enough for the worst Wi-Fi hiccup, so
every sound arrives that much late. This plays it here instead:

- The Thor side is scrcpy's own server (it ships with scrcpy), asked for the sound only, uncompressed.
- A smart cushion (Cushion): it keeps only as much sound in hand as the Wi-Fi needs right now. It learns: a hiccup
  that runs it dry makes it bigger; a quiet stretch shrinks it again. It never jumps to change size: it plays a
  fraction of a percent faster or slower until it's there, which nobody can hear.
- Windows' own sound engine (WASAPI) with a short queue, to the default device, so it goes wherever the PC's sound
  goes.

Stream looks like a subprocess.Popen to the rest of Thor Hub (poll, terminate, wait, kill), so thor_link can keep it
in RUNNING next to scrcpy windows.
"""
import ctypes
import os
import random
import re
import socket
import struct
import subprocess
import threading
import time
from collections import deque
from ctypes import wintypes

import numpy as np

RATE = 48000                     # scrcpy's server always sends 48 kHz stereo
CHANNELS = 2
REMOTE_JAR = "/data/local/tmp/thorhub-sound.jar"
NO_WINDOW = 0x08000000
REFUSED = ("registerAudioPolicy", "Could not capture audio", "AudioRecord", "audio capture")

_active = set()                  # streams playing right now
_active_lock = threading.Lock()


def active():
    with _active_lock:
        return any(s.poll() is None for s in _active)


# ---------------------------------------------------------------- the smart cushion

class Cushion:
    """Sound waiting to be played. The network side pushes; Windows' side pulls.

    What matters is the low point: how close the cushion comes to running dry between two arrivals. The cushion
    aims to keep that low point at `spare` milliseconds. Above it, it plays slightly faster to use the extra up (less
    delay); below it, slightly slower. When it does run dry (a Wi-Fi hiccup longer than the spare), the spare grows,
    and after a calm stretch it shrinks again: so on good Wi-Fi it stays small, and on bad Wi-Fi it stops glitching.
    """
    SPARE_MIN = 4.0          # ms: never less spare than this
    SPARE_MAX = 60.0         # a hiccup longer than this is heard; staying later than this all the time is worse
    SPARE_START = 6.0
    GROW = 7.0               # ms more spare after each time it ran dry
    SHRINK = 3.0             # ms less spare...
    CALM = 6.0               # ...after this many seconds without running dry
    FASTER = 0.006           # nudge at most 0.6% faster or 0.4% slower than the learned clock difference: too
    SLOWER = 0.004           # little to hear
    BASE_LIMIT = (0.98, 1.02)
    WINDOW = 2.0             # s: the low point is looked for over this long

    def __init__(self, seconds=2.0):
        self.size = int(RATE * seconds)
        self.ring = np.zeros((self.size, CHANNELS), np.float32)
        self.start = 0           # oldest frame
        self.count = 0           # frames waiting
        self.lock = threading.Lock()
        self.spare = self.SPARE_START
        self.playing = False     # False while filling up before playing (at the start, and after running dry)
        self.base = 1.0          # the learned clock difference
        self.speed = 1.0
        self.frac = 0.0          # how far between two frames playback is (speed changes make it fractional)
        self.history = np.zeros((3, CHANNELS), np.float32)
        self.lows = deque()      # (time, lowest ms) per half second
        self.low_now, self.low_since = None, time.monotonic()
        self.last_dry = time.monotonic()
        self.last_shrink = time.monotonic()
        self.dry_count = 0
        self.filling = time.monotonic()  # when sound began to arrive after a silence

    def ms(self, frames):
        return frames * 1000.0 / RATE

    def push(self, pcm16):
        samples = np.frombuffer(pcm16, np.int16)
        frames = samples.reshape(-1, CHANNELS).astype(np.float32) * (1 / 32768)
        with self.lock:
            n = len(frames)
            if n >= self.size:
                frames, n = frames[-self.size:], self.size
            overflow = self.count + n - self.size
            if overflow > 0:  # far behind (shouldn't happen): drop the oldest
                self.start = (self.start + overflow) % self.size
                self.count -= overflow
            end = (self.start + self.count) % self.size
            first = min(n, self.size - end)
            self.ring[end:end + first] = frames[:first]
            self.ring[:n - first] = frames[first:]
            self.count += n

    def _take(self, n):
        first = min(n, self.size - self.start)
        out = np.concatenate([self.ring[self.start:self.start + first], self.ring[:n - first]]) if first < n \
            else self.ring[self.start:self.start + n].copy()
        self.start = (self.start + n) % self.size
        self.count -= n
        return out

    def pull(self, n):
        """n frames for Windows, as float32 (n, 2).

        Plays at `speed` by reading the sound at fractional positions, smoothly across calls (cubic interpolation over
        the last few frames kept in `history`): stretching each call's chunk on its own instead leaves a tiny jump at
        every chunk edge, 100 times a second, which is heard as static."""
        with self.lock:
            now = time.monotonic()
            fade_in = False
            if not self.playing:
                # Sound comes 21 ms at a time, so starting on one arrival runs dry just before the next. Wait `spare` ms
                # longer than that instead of for another whole arrival.
                if not self.count:
                    self.filling = now
                if self.ms(self.count) + (now - self.filling) * 1000 < self.spare + 21.5:
                    return np.zeros((n, CHANNELS), np.float32)
                self.playing, fade_in = True, True
                self.frac = 0.0
                self.history = np.zeros((3, CHANNELS), np.float32)
            used = int(self.frac + n * self.speed)   # whole frames this call moves past
            if self.count < used + 1:  # ran dry: play what's left, fade to silence, fill up again with more spare
                got = self._take(self.count)[:n]
                out = np.zeros((n, CHANNELS), np.float32)
                if len(got):
                    out[:len(got)] = got
                    fade = min(len(got), 96)
                    out[len(got) - fade:len(got)] *= np.linspace(1, 0, fade, dtype=np.float32)[:, None]
                self.playing = False
                self.filling = now
                self.dry_count += 1
                self.last_dry = self.last_shrink = now
                self.spare = min(self.SPARE_MAX, self.spare + self.GROW)
                self.lows.clear()
                self.low_now = None
                return out
            new = self._take(used)
            ahead = self.ring[self.start:self.start + 1]          # the next frame, looked at but left waiting
            frames = np.concatenate([self.history, new, ahead])   # history = the 3 frames before `new`
            where = 1 + self.frac + np.arange(n) * self.speed
            i = np.minimum(where.astype(np.int64), len(frames) - 3)
            t = (where - i).astype(np.float32)[:, None]
            p0, p1, p2, p3 = frames[i - 1], frames[i], frames[i + 1], frames[i + 2]
            out = 0.5 * (2 * p1 + (p2 - p0) * t + (2 * p0 - 5 * p1 + 4 * p2 - p3) * t * t
                         + (3 * (p1 - p2) + p3 - p0) * t * t * t)  # Catmull-Rom
            self.frac = self.frac + n * self.speed - used
            self.history = np.concatenate([self.history, new])[-3:]
            if fade_in:
                fade = min(n, 96)
                out[:fade] *= np.linspace(0, 1, fade, dtype=np.float32)[:, None]
            self._steer(now)
            return out.astype(np.float32)

    def _steer(self, now):
        level = self.ms(self.count)
        self.low_now = level if self.low_now is None else min(self.low_now, level)
        if now - self.low_since < 0.5:
            return
        self.lows.append((now, self.low_now))
        self.low_now, self.low_since = None, now
        while self.lows and now - self.lows[0][0] > self.WINDOW:
            self.lows.popleft()
        if now - self.last_shrink > self.CALM:
            self.spare = max(self.SPARE_MIN, self.spare - self.SHRINK)
            self.last_shrink = now
        low = min(v for _, v in self.lows)
        extra = low - self.spare
        if extra > 120:  # a big pile-up after a stall: skip it rather than stay that late
            self._take(int((extra - 20) * RATE / 1000))
            self.lows.clear()
            self.speed = self.base
            return
        # The two clocks never quite agree (a PC's sound device can play ~0.4% slower than the Thor sends):
        # `base` slowly learns that difference, and the extra above or below the spare nudges around it.
        self.base = min(self.BASE_LIMIT[1], max(self.BASE_LIMIT[0], self.base + max(-50, min(50, extra)) * 0.00002))
        nudge = extra * 0.0004 if (extra > 2 or extra < -1) else 0.0
        self.speed = min(self.base + self.FASTER, max(self.base - self.SLOWER, self.base + nudge))

    def stats(self):
        with self.lock:
            return {"waiting_ms": round(self.ms(self.count), 1), "spare_ms": round(self.spare, 1),
                    "speed": round(self.speed, 4), "clock": round(self.base, 4), "ran_dry": self.dry_count, "playing": self.playing}


# ---------------------------------------------------------------- Windows' sound engine (WASAPI)

def _wasapi():
    """The few COM interfaces needed, defined once (comtypes is imported only when sound is first played)."""
    import comtypes
    from comtypes import COMMETHOD, GUID, HRESULT, IUnknown

    REFERENCE_TIME = ctypes.c_longlong

    class WAVEFORMATEX(ctypes.Structure):
        _fields_ = [("wFormatTag", wintypes.WORD), ("nChannels", wintypes.WORD), ("nSamplesPerSec", wintypes.DWORD),
                    ("nAvgBytesPerSec", wintypes.DWORD), ("nBlockAlign", wintypes.WORD),
                    ("wBitsPerSample", wintypes.WORD), ("cbSize", wintypes.WORD)]

    class IAudioRenderClient(IUnknown):
        _iid_ = GUID("{F294ACFC-3146-4483-A7BF-ADDCA7C260E2}")
        _methods_ = [
            COMMETHOD([], HRESULT, "GetBuffer", (["in"], ctypes.c_uint32), (["out"], ctypes.POINTER(ctypes.POINTER(ctypes.c_byte)))),
            COMMETHOD([], HRESULT, "ReleaseBuffer", (["in"], ctypes.c_uint32), (["in"], wintypes.DWORD)),
        ]

    class IAudioClient(IUnknown):
        _iid_ = GUID("{1CB9AD4C-DBFA-4c32-B178-C2F568A703B2}")
        _methods_ = [
            COMMETHOD([], HRESULT, "Initialize", (["in"], ctypes.c_int), (["in"], wintypes.DWORD),
                      (["in"], REFERENCE_TIME), (["in"], REFERENCE_TIME), (["in"], ctypes.POINTER(WAVEFORMATEX)),
                      (["in"], ctypes.c_void_p)),
            COMMETHOD([], HRESULT, "GetBufferSize", (["out"], ctypes.POINTER(ctypes.c_uint32))),
            COMMETHOD([], HRESULT, "GetStreamLatency", (["out"], ctypes.POINTER(REFERENCE_TIME))),
            COMMETHOD([], HRESULT, "GetCurrentPadding", (["out"], ctypes.POINTER(ctypes.c_uint32))),
            COMMETHOD([], HRESULT, "IsFormatSupported", (["in"], ctypes.c_int), (["in"], ctypes.POINTER(WAVEFORMATEX)),
                      (["out"], ctypes.POINTER(ctypes.POINTER(WAVEFORMATEX)))),
            COMMETHOD([], HRESULT, "GetMixFormat", (["out"], ctypes.POINTER(ctypes.POINTER(WAVEFORMATEX)))),
            COMMETHOD([], HRESULT, "GetDevicePeriod", (["out"], ctypes.POINTER(REFERENCE_TIME)),
                      (["out"], ctypes.POINTER(REFERENCE_TIME))),
            COMMETHOD([], HRESULT, "Start"),
            COMMETHOD([], HRESULT, "Stop"),
            COMMETHOD([], HRESULT, "Reset"),
            COMMETHOD([], HRESULT, "SetEventHandle", (["in"], wintypes.HANDLE)),
            COMMETHOD([], HRESULT, "GetService", (["in"], ctypes.POINTER(GUID)), (["out"], ctypes.POINTER(ctypes.POINTER(IUnknown)))),
        ]

    class IAudioClient3(IAudioClient):
        """Windows 10 and later: a shorter turn than the usual 10 ms, where the sound device allows it."""
        _iid_ = GUID("{7ED4EE07-8E67-4CD4-8C1A-2B7A5987AD42}")
        _methods_ = [
            COMMETHOD([], HRESULT, "IsOffloadCapable", (["in"], ctypes.c_int), (["out"], ctypes.POINTER(ctypes.c_int))),
            COMMETHOD([], HRESULT, "SetClientProperties", (["in"], ctypes.c_void_p)),
            COMMETHOD([], HRESULT, "GetBufferSizeLimits", (["in"], ctypes.POINTER(WAVEFORMATEX)), (["in"], ctypes.c_int),
                      (["out"], ctypes.POINTER(REFERENCE_TIME)), (["out"], ctypes.POINTER(REFERENCE_TIME))),
            COMMETHOD([], HRESULT, "GetSharedModeEnginePeriod", (["in"], ctypes.POINTER(WAVEFORMATEX)),
                      (["out"], ctypes.POINTER(ctypes.c_uint32)), (["out"], ctypes.POINTER(ctypes.c_uint32)),
                      (["out"], ctypes.POINTER(ctypes.c_uint32)), (["out"], ctypes.POINTER(ctypes.c_uint32))),
            COMMETHOD([], HRESULT, "GetCurrentSharedModeEnginePeriod",
                      (["out"], ctypes.POINTER(ctypes.POINTER(WAVEFORMATEX))), (["out"], ctypes.POINTER(ctypes.c_uint32))),
            COMMETHOD([], HRESULT, "InitializeSharedAudioStream", (["in"], wintypes.DWORD), (["in"], ctypes.c_uint32),
                      (["in"], ctypes.POINTER(WAVEFORMATEX)), (["in"], ctypes.c_void_p)),
        ]

    class IMMDevice(IUnknown):
        _iid_ = GUID("{D666063F-1587-4E43-81F1-B948E807363F}")
        _methods_ = [
            COMMETHOD([], HRESULT, "Activate", (["in"], ctypes.POINTER(GUID)), (["in"], wintypes.DWORD),
                      (["in"], ctypes.c_void_p), (["out"], ctypes.POINTER(ctypes.POINTER(IUnknown)))),
        ]

    class IMMDeviceEnumerator(IUnknown):
        _iid_ = GUID("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
        _methods_ = [
            COMMETHOD([], HRESULT, "EnumAudioEndpoints", (["in"], ctypes.c_int), (["in"], wintypes.DWORD),
                      (["out"], ctypes.POINTER(ctypes.c_void_p))),
            COMMETHOD([], HRESULT, "GetDefaultAudioEndpoint", (["in"], ctypes.c_int), (["in"], ctypes.c_int),
                      (["out"], ctypes.POINTER(ctypes.POINTER(IMMDevice)))),
        ]

    return comtypes, GUID, WAVEFORMATEX, IAudioClient, IAudioClient3, IAudioRenderClient, IMMDeviceEnumerator


class Speaker:
    """Plays a Cushion on Windows' default sound device, keeping only about one engine period queued there."""
    MARGIN_MS = 3.0   # queued beyond one period, so a late wake-up of this thread doesn't glitch...
    MARGIN_MAX = 12.0  # ...and a little more each time one did

    def __init__(self, cushion):
        self.cushion = cushion
        self.running = False
        self.thread = None
        self.info = {}
        self.error = None

    def start(self):
        self.running = True
        self.thread = threading.Thread(target=self._run, name="Thor sound", daemon=True)
        self.thread.start()

    def stop(self):
        self.running = False
        if self.thread:
            self.thread.join(timeout=2)

    def _run(self):
        comtypes, GUID, WAVEFORMATEX, IAudioClient, IAudioClient3, IAudioRenderClient, IMMDeviceEnumerator = _wasapi()
        try:
            comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
            started_com = True
        except OSError:  # importing comtypes on this thread already set it up: fine, the sound engine works either way
            started_com = False
        task = wintypes.DWORD(0)
        avrt = None
        try:
            avrt = ctypes.windll.avrt
            avrt.AvSetMmThreadCharacteristicsW.restype = wintypes.HANDLE
            mm = avrt.AvSetMmThreadCharacteristicsW("Pro Audio", ctypes.byref(task))  # Windows' audio priority
        except OSError:
            mm = None
        try:
            while self.running:
                try:
                    self._play(comtypes, GUID, WAVEFORMATEX, IAudioClient, IAudioClient3, IAudioRenderClient, IMMDeviceEnumerator)
                except Exception as e:  # the device went away (unplugged, default changed): open it again
                    self.error = str(e)
                    time.sleep(0.5)
        finally:
            if mm and avrt:
                avrt.AvRevertMmThreadCharacteristics(wintypes.HANDLE(mm))
            if started_com:
                comtypes.CoUninitialize()

    @staticmethod
    def _open_quick(device, comtypes, IAudioClient3, EVENTCALLBACK):
        """The device with its shortest turn (often 3 ms): (client, frames), or None if it can't."""
        try:
            client = device.Activate(ctypes.byref(IAudioClient3._iid_), comtypes.CLSCTX_ALL, None).QueryInterface(IAudioClient3)
            fmt = client.GetMixFormat()  # a short turn only works in the device's own format
            if (fmt.contents.nSamplesPerSec, fmt.contents.nChannels, fmt.contents.wBitsPerSample) != (RATE, CHANNELS, 32):
                return None
            usual, _step, shortest, _longest = client.GetSharedModeEnginePeriod(fmt)
            if shortest >= usual:
                return None
            client.InitializeSharedAudioStream(EVENTCALLBACK, shortest, fmt, None)
            return client, shortest
        except Exception:  # an older Windows or a fussy device: the usual way works everywhere
            return None

    def _play(self, comtypes, GUID, WAVEFORMATEX, IAudioClient, IAudioClient3, IAudioRenderClient, IMMDeviceEnumerator):
        kernel32 = ctypes.windll.kernel32
        kernel32.CreateEventW.restype = wintypes.HANDLE
        kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        enumerator = comtypes.CoCreateInstance(GUID("{BCDE0395-E52F-467C-8E3D-C4579291692E}"), IMMDeviceEnumerator,
                                               comtypes.CLSCTX_ALL)
        device = enumerator.GetDefaultAudioEndpoint(0, 1)  # render, multimedia: where the PC's sound goes
        EVENTCALLBACK, AUTOCONVERTPCM, SRC_DEFAULT_QUALITY = 0x00040000, 0x80000000, 0x08000000
        quick = self._open_quick(device, comtypes, IAudioClient3, EVENTCALLBACK)
        if quick:
            client, period = quick
        else:
            client = device.Activate(ctypes.byref(IAudioClient._iid_), comtypes.CLSCTX_ALL, None).QueryInterface(IAudioClient)
            fmt = WAVEFORMATEX(3, CHANNELS, RATE, RATE * CHANNELS * 4, CHANNELS * 4, 32, 0)  # 32-bit float
            default_period, _min_period = client.GetDevicePeriod()
            client.Initialize(0, EVENTCALLBACK | AUTOCONVERTPCM | SRC_DEFAULT_QUALITY, default_period * 2, 0,
                              ctypes.byref(fmt), None)
            period = max(1, int(default_period * RATE / 10_000_000))
        event = kernel32.CreateEventW(None, False, False, None)
        try:
            client.SetEventHandle(event)
            buffer_frames = client.GetBufferSize()
            render = client.GetService(ctypes.byref(IAudioRenderClient._iid_)).QueryInterface(IAudioRenderClient)
            margin, late, started = self.MARGIN_MS, 0, False
            keep = min(buffer_frames, period + int(margin * RATE / 1000))
            self.info = {"period_ms": round(period * 1000 / RATE, 2),
                         "engine_ms": round(client.GetStreamLatency() / 10_000, 2),
                         "queued_ms": round(keep * 1000 / RATE, 2)}
            self.error = None
            client.Start()
            try:
                while self.running:
                    kernel32.WaitForSingleObject(event, 200)
                    queued = client.GetCurrentPadding()
                    if started and not queued:  # this thread woke too late and the queue ran out: keep a bit more
                        late += 1
                        margin = min(self.MARGIN_MAX, margin + 1)
                        keep = min(buffer_frames, period + int(margin * RATE / 1000))
                        self.info.update(queued_ms=round(keep * 1000 / RATE, 2), late=late)
                    started = True
                    n = keep - queued
                    if n <= 0:
                        continue
                    frames = np.ascontiguousarray(self.cushion.pull(n), np.float32)
                    target = render.GetBuffer(n)
                    ctypes.memmove(target, frames.ctypes.data, n * CHANNELS * 4)
                    render.ReleaseBuffer(n, 0)
            finally:
                client.Stop()
        finally:
            kernel32.CloseHandle(wintypes.HANDLE(event))


# ---------------------------------------------------------------- the Thor side

def server_version(scrcpy):
    """scrcpy's server must be started with exactly scrcpy's own version."""
    found = re.search(r"v(\d+\.\d+(?:\.\d+)?)", os.path.basename(os.path.dirname(scrcpy)))
    if found:
        return found.group(1)
    out = subprocess.run([scrcpy, "--version"], capture_output=True, text=True, timeout=10,
                         creationflags=NO_WINDOW).stdout
    found = re.search(r"scrcpy (\d+\.\d+(?:\.\d+)?)", out)
    return found.group(1) if found else None


def thor_delay(dump):
    """How late the game's sound is when it's handed over, in ms, as Android itself measures it on its sound-sharing
    output. Only a game counts: menu clicks are loaded whole ("S"), and music and videos (Cocoon's) keep a quarter of a
    second or more ready. None when no game is playing there."""
    for part in re.split(r"\n(?=Output thread|Input thread)", dump.replace("\r", "")):
        if part.startswith("Output thread") and "Output devices: 0x8000 " in part:
            found = []
            for kind, line, ms in re.findall(r"^ +(\S+ +)?\d+ +yes +(\d.*) ([\d.]+) [tk]\s*$", part, re.M):
                cells = line.split()     # client, session, port, S, flags, format, channels, rate, ..., server, frames
                server = next((i for i, cell in enumerate(cells) if i > 8 and re.fullmatch(r"[0-9A-F]{8}", cell)), None)
                if "S" in kind or server is None:
                    continue
                if int(re.match(r"\d+", cells[server + 1])[0]) < int(cells[7]) / 4:
                    found.append(float(ms))
            if found:
                return min(found)
    return None


class Stream:
    """The Thor's sound, playing here. start() returns (worked, problem); problem "sound" means the Thor refused."""

    def __init__(self, adb, serial, scrcpy):
        self.adb, self.serial, self.scrcpy = adb, serial, scrcpy
        self.cushion = Cushion()
        self.speaker = Speaker(self.cushion)
        self.server = None
        self.sock = None
        self.port = None
        self.log = deque(maxlen=40)
        self.stopped = threading.Event()
        self.returncode = None
        self.packets = 0
        self.thor_ms = None      # the game's own buffer and Android's sound sharing, as Android measures them
        self.wifi_ms = None

    def _measure(self):
        """Asks the Thor now and then how late its sound is when it's handed over, and how far away the Thor is."""
        wait, last = 4, deque(maxlen=3)
        while not self.stopped.wait(wait):
            wait = 5 if len(last) < 3 else 20   # a quick first answer, then rarely
            try:
                ms = thor_delay(self._adb("shell", "dumpsys media.audio_flinger", timeout=8).stdout)
                if ms is None:
                    last.clear()
                else:
                    last.append(ms)      # it moves by about 20 ms between looks, so the last three are averaged
                self.thor_ms = sum(last) / len(last) if last else None
                host = self.serial.rsplit(":", 1)[0]
                if re.fullmatch(r"[\d.]+", host):
                    out = subprocess.run(["ping", "-n", "3", "-w", "500", host], capture_output=True, text=True, timeout=6,
                                         creationflags=NO_WINDOW).stdout
                    trips = [int(ms) for ms in re.findall(r"[=<](\d+)ms TTL", out)]
                    self.wifi_ms = sum(trips) / len(trips) / 2 if trips else self.wifi_ms
            except (OSError, ValueError, TypeError, subprocess.SubprocessError):
                pass

    def delay(self):
        """The whole delay, from the game making a sound to the headphones: {total, thor, pc, about}. None until known.
        thor and pc are measured; about (Android's hand-over step, Wi-Fi) is partly worked out."""
        if self.thor_ms is None:
            return {"total": None}
        pc = self.delay_ms()
        about = 10 + (self.wifi_ms or 3)
        return {"total": round(self.thor_ms + pc + about), "thor": round(self.thor_ms), "pc": round(pc), "about": round(about)}

    # Popen look-alike, for thor_link.RUNNING
    def poll(self):
        return self.returncode

    def terminate(self):
        self.stop()

    kill = terminate

    def wait(self, timeout=None):
        self.stopped.wait(timeout)
        return self.returncode

    def _adb(self, *args, timeout=20):
        return subprocess.run([self.adb, "-s", self.serial, *args], capture_output=True, text=True, timeout=timeout,
                              creationflags=NO_WINDOW)

    def start(self, dup=False, timeout=8.0):
        server_file = os.path.join(os.path.dirname(self.scrcpy), "scrcpy-server")
        version = server_version(self.scrcpy)
        if not os.path.exists(server_file) or not version:
            return False, "scrcpy's server file wasn't found."
        pushed = self._adb("push", server_file, REMOTE_JAR, timeout=30)
        if pushed.returncode:
            return False, "Couldn't reach the Thor: " + (pushed.stderr or pushed.stdout).strip()
        scid = random.randrange(1, 0x7FFFFFFF)
        probe = socket.socket()
        probe.bind(("127.0.0.1", 0))
        self.port = probe.getsockname()[1]
        probe.close()
        forwarded = self._adb("forward", f"tcp:{self.port}", f"localabstract:scrcpy_{scid:08x}")
        if forwarded.returncode:
            return False, "Couldn't reach the Thor: " + (forwarded.stderr or forwarded.stdout).strip()
        options = [f"scid={scid:08x}", "log_level=info", "video=false", "control=false", "audio=true",
                   "audio_codec=raw", "audio_source=playback", f"audio_dup={'true' if dup else 'false'}",
                   "tunnel_forward=true", "send_device_meta=false", "send_dummy_byte=true",
                   "send_frame_meta=true", "power_on=false", "cleanup=false"]
        self.server = subprocess.Popen([self.adb, "-s", self.serial, "shell", f"CLASSPATH={REMOTE_JAR}", "app_process",
                                        "/", "com.genymobile.scrcpy.Server", version, *options],
                                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, creationflags=NO_WINDOW)
        threading.Thread(target=self._read_log, daemon=True).start()
        sock = self._connect(time.monotonic() + timeout)
        if not sock:
            problem = "sound" if self._refused() else ("The Thor's sound didn't start: "
                                                         + (" ".join(list(self.log)[-2:]) or "no answer") + ".")
            self._cleanup()
            return False, problem
        self.sock = sock
        try:
            codec = self._exact(4)
        except OSError:
            codec = b"\0\0\0\0"
        if struct.unpack(">I", codec)[0] != 0x00726177:  # "raw"; 0 means the Thor wouldn't share its sound
            self._cleanup()
            return False, "sound"
        self.returncode = None
        with _active_lock:
            _active.add(self)
        threading.Thread(target=self._receive, name="Thor sound in", daemon=True).start()
        self.speaker.start()
        threading.Thread(target=self._measure, name="Thor sound delay", daemon=True).start()
        return True, ""

    def _read_log(self):
        for raw in self.server.stdout:
            line = raw.decode("utf-8", "replace").rstrip()
            if line:
                self.log.append(line)

    def _refused(self):
        return any(m.lower() in line.lower() for line in list(self.log) for m in REFUSED)

    def _connect(self, give_up):
        """adb accepts the connection before the server listens; the server's first byte says it's really there."""
        while time.monotonic() < give_up:
            if self.server.poll() is not None or self._refused():
                return None
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(1.0)
            try:
                sock.connect(("127.0.0.1", self.port))
                if sock.recv(1) == b"\0":
                    sock.settimeout(None)
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 18)
                    return sock
            except OSError:
                pass
            sock.close()
            time.sleep(0.1)
        return None

    def _exact(self, n):
        data = bytearray()
        while len(data) < n:
            chunk = self.sock.recv(n - len(data))
            if not chunk:
                raise ConnectionError("the Thor stopped sending")
            data += chunk
        return bytes(data)

    def _receive(self):
        try:
            while not self.stopped.is_set():
                pts_flags, size = struct.unpack(">QI", self._exact(12))
                payload = self._exact(size)
                if pts_flags >> 63:  # a setup packet, not sound
                    continue
                self.cushion.push(payload)
                self.packets += 1
        except (OSError, ConnectionError, struct.error):
            pass
        if not self.stopped.is_set():  # the Thor went away (Wi-Fi): stop like scrcpy would
            self.stop()

    def stop(self):
        if self.stopped.is_set():
            return
        self.stopped.set()
        self.speaker.stop()
        self._cleanup()
        self.returncode = 0
        with _active_lock:
            _active.discard(self)

    def _cleanup(self):
        if self.sock:
            try:
                self.sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            self.sock.close()
            self.sock = None
        if self.server and self.server.poll() is None:
            self.server.terminate()
            try:
                self.server.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.server.kill()
        if self.port:
            try:
                self._adb("forward", "--remove", f"tcp:{self.port}", timeout=5)
            except (OSError, subprocess.TimeoutExpired):
                pass
            self.port = None
        self.returncode = 1 if self.returncode is None else self.returncode
        self.stopped.set()

    def stats(self):
        info = dict(self.cushion.stats(), **self.speaker.info, packets=self.packets)
        if self.speaker.error:
            info["error"] = self.speaker.error
        return info

    def delay_ms(self):
        """The delay this PC adds: sound waiting in the cushion plus what's queued in Windows' engine."""
        s = self.stats()
        return round(s["waiting_ms"] + s.get("queued_ms", 0) + s.get("engine_ms", 0), 1)


if __name__ == "__main__":  # try it: python thor_sound.py [serial] [seconds]
    import sys
    import thor_link as link
    serial = sys.argv[1] if len(sys.argv) > 1 else link.connected_serial() if hasattr(link, "connected_serial") else None
    seconds = float(sys.argv[2]) if len(sys.argv) > 2 else 20
    stream = Stream(link.ADB, serial, link.find_scrcpy())
    worked, problem = stream.start(dup="--dup" in sys.argv)
    print("started:", worked, problem, list(stream.log)[-3:])
    end = time.time() + seconds
    while worked and time.time() < end and stream.poll() is None:
        time.sleep(1)
        print(stream.stats(), "PC delay", stream.delay_ms(), "ms", flush=True)
    stream.stop()
