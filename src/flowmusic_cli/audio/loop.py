"""Find a seamless loop in a generated song.

Lyria songs have a short intro and a real ending (ritardando, fade, final chord), so looping the raw
file jumps from that ending straight back to the start. ``find_loop``:

1. skips leading silence and a quiet intro;
2. finds where the ending starts (the last stretch that stays well below the song's typical loudness);
3. searches the second half of the song for the end point E whose next few seconds sound most like the
   loop start S (cosine similarity of log-spectrum band frames), so the jump E -> S lands mid-phrase on
   matching harmony and rhythm.

``render_loop`` then bakes a short equal-power crossfade: the head of the loop is blended with the audio
that followed E, so the seam end -> start is continuous when a game engine wraps around.

Requires numpy (the ``[game]`` extra); import this module only after ``require_game_deps()``.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from flowmusic_cli.errors import UsageError

HOP = 1024
N_FFT = 4096
MATCH_S = 4.0       # seconds compared after S and after E
XFADE_S = 0.25      # baked crossfade at the seam
ENDING_MARGIN_S = 3.0
START_WINDOW_S = 30.0
GOOD, OK = 0.90, 0.80  # similarity thresholds for loop.quality


@dataclass
class LoopPoints:
    start: int          # sample frame where the loop starts
    end: int            # sample frame where it wraps back (exclusive)
    similarity: float   # 0..1, how alike the audio after S and after E is
    sample_rate: int

    @property
    def quality(self) -> str:
        return "good" if self.similarity >= GOOD else "ok" if self.similarity >= OK else "poor"

    def to_dict(self) -> dict:
        sr = self.sample_rate
        return {
            "start_s": round(self.start / sr, 3),
            "end_s": round(self.end / sr, 3),
            "length_s": round((self.end - self.start) / sr, 3),
            "start_sample": self.start,
            "end_sample": self.end,
            "sample_rate": sr,
            "similarity": round(self.similarity, 4),
            "quality": self.quality,
        }


def rms_db(x: np.ndarray, win: int = HOP) -> np.ndarray:
    m = (x.astype(np.float32) ** 2).mean(axis=1)
    k = len(m) // win
    return 10 * np.log10(m[:k * win].reshape(k, win).mean(axis=1) + 1e-12)


def frames(mono: np.ndarray, sr: int, hop: int = HOP, n: int = N_FFT) -> np.ndarray:
    """Log-magnitude spectrum per hop, pooled into ~96 log-spaced bands, each frame unit length."""
    count = max(0, (len(mono) - n) // hop)
    win = np.hanning(n).astype(np.float32)
    top = min(12000, sr / 2 * 0.95)
    bins = np.unique(np.clip(np.round(np.geomspace(60, top, 97) * n / sr).astype(int), 1, n // 2))
    bands = np.empty((count, len(bins) - 1), np.float32)
    for c in range(0, count, 512):  # chunked: a whole song at once would need gigabytes
        idx = np.arange(n)[None, :] + hop * np.arange(c, min(count, c + 512))[:, None]
        spec = np.abs(np.fft.rfft(mono[idx] * win, axis=1))
        bands[c:c + len(idx)] = np.add.reduceat(spec, bins[:-1], axis=1)[:, :len(bins) - 1] / np.diff(bins)
    f = np.log1p(bands * 50)
    f -= f.mean(axis=1, keepdims=True)
    return f / (np.linalg.norm(f, axis=1, keepdims=True) + 1e-9)


def _snap_to_zero(mono: np.ndarray, i: int, radius: int) -> int:
    """Move ``i`` to the nearest upward zero crossing within ``radius`` samples (avoids clicks)."""
    lo, hi = max(1, i - radius), min(len(mono) - 1, i + radius)
    seg = mono[lo - 1:hi]
    zc = np.nonzero((seg[:-1] <= 0) & (seg[1:] > 0))[0] + lo
    return int(zc[np.argmin(np.abs(zc - i))]) if len(zc) else i


def find_loop(x: np.ndarray, sr: int) -> LoopPoints:
    """``x`` is float audio shaped (samples, channels)."""
    if x.ndim == 1:
        x = x[:, None]
    loud = rms_db(x)
    if len(loud) < int(20 * sr / HOP) or loud.max() < -60:
        raise UsageError("Audio is too short or too quiet to find a loop (need about 20 s of music).")
    typical = float(np.median(loud[loud > loud.max() - 40]))
    s_first = max(0, int(np.argmax(loud > typical - 20)) - 2)

    # The ending: walk back from the end while the level stays under the typical level.
    end_limit = len(loud)
    while end_limit > len(loud) // 2 and loud[end_limit - 1] < typical - 6:
        end_limit -= 1
    end_limit = end_limit * HOP - int(ENDING_MARGIN_S * sr)  # stay clear of the ritardando before the fade

    mono = x.mean(axis=1).astype(np.float32)
    f = frames(mono, sr)
    m = max(4, int(MATCH_S * sr / HOP))
    hi = min(len(f) - m, end_limit // HOP)

    # Loop start candidates: the first 30 s once the music is at full level (skips a quiet intro).
    smooth = np.convolve(loud, np.ones(m) / m, "same")
    window = range(s_first, min(s_first + int(START_WINDOW_S * sr / HOP), hi))
    cands = [s for s in window if smooth[s] >= typical - 3] or list(window)
    best, best_s, best_e = -1.0, None, None
    for s in cands[::4]:
        lo = max(s + m, len(f) // 2)
        if hi <= lo:
            continue
        g = f[lo:hi + m] @ f[s:s + m].T  # g[i, k] = similarity of frame lo+i with frame s+k
        sim = sum(g[k:k + hi - lo, k] for k in range(m)) / m
        e = int(np.argmax(sim))
        if sim[e] > best:
            best, best_s, best_e = float(sim[e]), s, lo + e
    if best_e is None:
        raise UsageError("Song is too short to find a loop.")

    radius = int(0.002 * sr)
    start = _snap_to_zero(mono, best_s * HOP, radius)
    end = _snap_to_zero(mono, best_e * HOP, radius)
    return LoopPoints(start=start, end=end, similarity=max(0.0, min(1.0, best)), sample_rate=sr)


def render_loop(x: np.ndarray, pts: LoopPoints, xfade_s: float = XFADE_S, peak_db: float = -1.0) -> np.ndarray:
    """Cut ``[start, end)`` and blend its head with the audio after ``end`` (equal power)."""
    if x.ndim == 1:
        x = x[:, None]
    n = min(int(xfade_s * pts.sample_rate), len(x) - pts.end, pts.end - pts.start)
    loop = x[pts.start:pts.end].astype(np.float32, copy=True)
    if n > 0:
        t = np.linspace(0, np.pi / 2, n, dtype=np.float32)[:, None]
        loop[:n] = loop[:n] * np.sin(t) + x[pts.end:pts.end + n] * np.cos(t)
    peak = float(np.abs(loop).max())
    if peak > 0:
        loop *= 10 ** (peak_db / 20) / peak
    return loop
