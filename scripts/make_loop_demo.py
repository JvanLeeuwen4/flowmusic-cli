"""Build the README loop demo: raw-vs-fmusic seam clips (MP3) and a waveform comparison (SVG).

    python scripts/make_loop_demo.py SONG.wav [--out docs/media] [--context 8]

Both clips are centred on the loop seam: the last CONTEXT seconds before the wrap and the first CONTEXT
seconds after it. "raw" is what an engine plays when you loop the downloaded file as-is (the ending
jumps back to the start); "fmusic" is the `_loop` file that `fmusic loop` writes.
Needs the [game] extra.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import soundfile as sf

from flowmusic_cli.audio.loop import find_loop, render_loop


def seam_clip(y: np.ndarray, sr: int, ctx: float) -> np.ndarray:
    n = int(ctx * sr)
    clip = np.concatenate([y[-n:], y[:n]]).astype(np.float32)
    f = int(0.3 * sr)  # soft edges so the clip itself doesn't click
    clip[:f] *= np.linspace(0, 1, f)[:, None]
    clip[-f:] *= np.linspace(1, 0, f)[:, None]
    return clip


def write_mp3(path: Path, y: np.ndarray, sr: int) -> None:
    with sf.SoundFile(str(path), "w", samplerate=sr, channels=y.shape[1], format="MP3",
                      subtype="MPEG_LAYER_III") as fh:
        for i in range(0, len(y), 8192):
            fh.write(y[i:i + 8192])


def envelope(y: np.ndarray, width: int) -> np.ndarray:
    m = np.abs(y).max(axis=1)
    k = len(m) // width
    return m[:k * width].reshape(width, k).max(axis=1)


def svg(raw: np.ndarray, fixed: np.ndarray, sr: int, ctx: float) -> str:
    w, h, pad, lane = 800, 260, 16, 92
    rows = [("Raw file, looped by the engine", raw, "#e5534b"), ("fmusic loop", fixed, "#3fb950")]
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" '
             'font-family="-apple-system,Segoe UI,Helvetica,Arial,sans-serif" font-size="13">',
             f'<rect width="{w}" height="{h}" rx="10" fill="#0d1117"/>']
    plot_w = w - 2 * pad
    for i, (label, y, color) in enumerate(rows):
        top = 36 + i * (lane + 30)
        mid = top + lane / 2
        env = envelope(y, plot_w)
        env = env / (env.max() + 1e-9) * (lane / 2 - 4)
        pts = " ".join(f"{pad + x},{mid - v:.1f}" for x, v in enumerate(env))
        pts += " " + " ".join(f"{pad + x},{mid + v:.1f}" for x, v in reversed(list(enumerate(env))))
        parts.append(f'<text x="{pad}" y="{top - 8}" fill="#c9d1d9" font-weight="600">{label}</text>')
        parts.append(f'<polygon points="{pts}" fill="{color}" fill-opacity="0.85"/>')
    seam_x = pad + plot_w / 2
    parts.append(f'<line x1="{seam_x}" y1="26" x2="{seam_x}" y2="{h - 22}" stroke="#d29922" '
                 'stroke-width="2" stroke-dasharray="5 4"/>')
    parts.append(f'<text x="{seam_x}" y="{h - 6}" fill="#d29922" text-anchor="middle">loop seam '
                 f'(end → start), {ctx:g} s either side</text>')
    parts.append("</svg>")
    return "\n".join(parts)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("song", type=Path)
    ap.add_argument("--out", type=Path, default=Path("docs/media"))
    ap.add_argument("--context", type=float, default=8.0)
    ap.add_argument("--name", default="loop-demo")
    a = ap.parse_args()

    x, sr = sf.read(str(a.song), dtype="float32", always_2d=True)
    pts = find_loop(x, sr)
    fixed = render_loop(x, pts)
    raw = x * (10 ** (-1 / 20) / (np.abs(x).max() + 1e-9))  # same peak level as the loop file

    a.out.mkdir(parents=True, exist_ok=True)
    raw_clip, fixed_clip = seam_clip(raw, sr, a.context), seam_clip(fixed, sr, a.context)
    write_mp3(a.out / f"{a.name}-raw.mp3", raw_clip, sr)
    write_mp3(a.out / f"{a.name}-fmusic.mp3", fixed_clip, sr)
    (a.out / f"{a.name}.svg").write_text(svg(raw_clip, fixed_clip, sr, a.context), "utf-8")
    print(pts.to_dict())


if __name__ == "__main__":
    main()
