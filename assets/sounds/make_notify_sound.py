"""Makes ccc's notification sound (#268) from nothing but arithmetic: two soft
bell strokes a fifth apart (G5 → D6), each a handful of slightly inharmonic
partials that ring out at their own speed. No sample, no recording — run it
again and the same file comes out.

    python3 assets/sounds/make_notify_sound.py                # → src/ccc/sounds/notify.wav
    python3 assets/sounds/make_notify_sound.py out.wav        # anywhere else

The Android app (ccc_android) plays the same sound: its res/raw/ccc_notify.ogg
is this file in Ogg Vorbis (ffmpeg -i notify.wav -c:a libvorbis -q:a 5 ccc_notify.ogg)."""
from __future__ import annotations

import math
import struct
import sys
import wave
from pathlib import Path

RATE = 44100
LENGTH = 1.15  # seconds
PEAK = 0.7  # of full scale (-3 dBFS)

# (ratio to the note's pitch, loudness, how many seconds until it has faded to 1/e)
PARTIALS = (
    (1.0, 1.0, 0.42),
    (2.0, 0.32, 0.22),
    (2.76, 0.16, 0.12),  # the bell's slightly "off" overtone
    (4.07, 0.07, 0.07),
)
# (start in seconds, pitch in Hz, loudness)
STROKES = (
    (0.0, 783.99, 0.85),  # G5
    (0.13, 1174.66, 1.0),  # D6
)
ATTACK = 0.006  # a soft start: no click
DETUNE = 1.0025  # a second, slightly higher copy of each partial: a gentle shimmer


def sample(t: float) -> float:
    value = 0.0
    for start, pitch, loudness in STROKES:
        local = t - start
        if local < 0:
            continue
        envelope = min(1.0, local / ATTACK)
        for ratio, amount, decay in PARTIALS:
            ring = amount * math.exp(-local / decay)
            frequency = pitch * ratio
            value += loudness * envelope * ring * 0.5 * (
                math.sin(2 * math.pi * frequency * local) + math.sin(2 * math.pi * frequency * DETUNE * local))
    # The last 120 ms fade to silence, so the file never ends on a cut.
    tail = LENGTH - t
    if tail < 0.12:
        value *= max(0.0, tail / 0.12)
    return value


def render() -> list[int]:
    raw = [sample(i / RATE) for i in range(int(LENGTH * RATE))]
    scale = PEAK / max(abs(v) for v in raw)
    return [round(v * scale * 32767) for v in raw]


def write(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(RATE)
        out.writeframes(b"".join(struct.pack("<h", v) for v in render()))


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else (
        Path(__file__).resolve().parents[2] / "src" / "ccc" / "sounds" / "notify.wav")
    write(target)
    print(target)
