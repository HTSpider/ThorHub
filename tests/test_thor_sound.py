"""Tests Thor Hub's low-delay sound player's smart cushion, on a pretend clock (no Thor, no sound device)."""
import sys
from pathlib import Path as _Path
sys.path.insert(0, str(_Path(__file__).resolve().parent.parent / "hub"))  # the program lives in hub

import numpy as np

import thor_sound

failures = 0


def check(name, passed, detail=""):
    global failures
    print(("PASS " if passed else "FAIL ") + name + (f"  ({detail})" if detail and not passed else ""))
    if not passed:
        failures += 1


clock = [0.0]
thor_sound.time.monotonic = lambda: clock[0]
PACKET = 1024  # frames the Thor sends at a time (~21 ms)


def run(seconds, device_rate=48000, stall_every=None, stall=0.0, tone=False):
    """The Thor sends a packet every 21 ms; Windows asks for 2.67 ms at a time at device_rate. Returns the cushion and
    the most sound ever waiting in the last 10 seconds (ms)."""
    clock[0] = 0.0
    cushion = thor_sound.Cushion()
    t = np.arange(PACKET) / 48000
    packet = np.zeros((PACKET, 2), np.int16)
    sent, next_send, next_pull, next_stall = 0, 0.0, 0.0, stall_every or 1e9
    worst, out = 0.0, []
    while clock[0] < seconds:
        if next_send <= next_pull:
            clock[0] = next_send
            if tone:
                wave = (np.sin(2 * np.pi * 440 * (t + sent * PACKET / 48000)) * 8000).astype(np.int16)
                packet = np.stack([wave, wave], axis=1)
            cushion.push(packet.tobytes())
            sent += 1
            next_send = sent * PACKET / 48000
            if next_send > next_stall:  # a Wi-Fi hiccup: nothing, then everything at once
                next_send += stall
                next_stall += stall_every
        else:
            clock[0] = next_pull
            chunk = cushion.pull(128)
            if tone:
                out.append(chunk[:, 0])
            next_pull += 128 / device_rate
        if clock[0] > seconds - 10:
            worst = max(worst, cushion.ms(cushion.count))
    return cushion, worst, (np.concatenate(out) if tone else None)


cushion, worst, _ = run(60)
check("steady Wi-Fi: never runs dry", cushion.dry_count == 0, cushion.stats())
check("steady Wi-Fi: keeps under 60 ms waiting", worst < 60, worst)
check("steady Wi-Fi: the spare shrinks", cushion.spare < thor_sound.Cushion.SPARE_START, cushion.spare)

cushion, worst, _ = run(90, device_rate=47700)
check("a slow sound device: learns the clock difference", 1.004 < cushion.base < 1.009, cushion.base)
check("...and doesn't pile up delay", worst < 70, worst)

cushion, worst, _ = run(90, device_rate=48300)
check("a fast sound device: learns it too", 0.991 < cushion.base < 0.996, cushion.base)

cushion, worst, _ = run(60, stall_every=7.0, stall=0.06)
first_dry = cushion.dry_count
check("Wi-Fi hiccups: the spare grows to ride them out", cushion.spare > 40, cushion.stats())
check("...so it seldom runs dry (a short gap now and then is the price of less delay)", first_dry <= 9, first_dry)

cushion, worst, out = run(20, device_rate=47700, tone=True)
steady = out[48000 * 10:48000 * 10 + 32768]
spectrum = np.abs(np.fft.rfft(steady * np.hanning(len(steady)))) ** 2
peak = spectrum.argmax()
tone_power = spectrum[peak - 20:peak + 20].sum()
noise_db = 10 * np.log10((spectrum.sum() - tone_power) / tone_power)
check("playing a touch faster adds no static (noise under -70 dB)", cushion.speed != 1.0 and noise_db < -70,
      (round(noise_db, 1), cushion.speed))

cushion = thor_sound.Cushion()
cushion.push(np.zeros((4800, 2), np.int16).tobytes())
check("fills up before it starts playing", not cushion.playing and cushion.pull(480).shape == (480, 2))

print("\nAll Thor sound tests passed." if not failures else f"\n{failures} Thor sound test(s) FAILED.")
sys.exit(1 if failures else 0)
