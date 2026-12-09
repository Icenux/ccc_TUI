"""Renders ccc's notification sound (#268) from its LMMS project, notify.mmp next to this file: a warm D major
synth chord whose filter opens, with two high pings (A6 → D7) on top. Every instrument in it is set up in
LMMS's own synthesizers (TripleOscillator), no preset and no sample — ccc's own sound.

    python3 assets/sounds/render_notify_sound.py            # → src/ccc/sounds/notify.wav
    python3 assets/sounds/render_notify_sound.py out.wav    # anywhere else

Needs LMMS (`lmms render`, 1.2). The render is cut to LENGTH seconds, faded out over FADE and brought to PEAK.

The Android app (ccc_android) plays the same sound: its res/raw/ccc_notify.ogg is the result in Ogg Vorbis
(ffmpeg -i notify.wav -c:a libvorbis -q:a 5 ccc_notify.ogg)."""
from __future__ import annotations

import array
import os
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

LENGTH = 1.5  # seconds
FADE = 0.3  # seconds at the end
PEAK = 0.89  # of full scale (-1 dBFS)

HERE = Path(__file__).resolve().parent


def render(project: Path, raw: Path) -> None:
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
    subprocess.run(["lmms", "render", str(project), "-f", "wav", "-o", str(raw)],
                   check=True, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def finish(raw: Path, out: Path) -> None:
    with wave.open(str(raw)) as w:
        rate, channels = w.getframerate(), w.getnchannels()
        samples = array.array("h", w.readframes(w.getnframes()))
    frames, fade = int(LENGTH * rate), int(FADE * rate)
    samples = samples[:frames * channels]
    gain = PEAK * 32767 / max(abs(s) for s in samples)
    result = array.array("h", bytes(len(samples) * 2))
    for frame in range(frames):
        level = gain * (1.0 if frame < frames - fade else ((frames - frame) / fade) ** 2)
        for c in range(channels):
            result[frame * channels + c] = int(samples[frame * channels + c] * level)
    with wave.open(str(out), "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(result.tobytes())


def main() -> None:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE.parents[1] / "src" / "ccc" / "sounds" / "notify.wav"
    with tempfile.TemporaryDirectory() as tmp:
        raw = Path(tmp) / "render.wav"
        render(HERE / "notify.mmp", raw)
        finish(raw, out)
    print(out)


if __name__ == "__main__":
    main()
