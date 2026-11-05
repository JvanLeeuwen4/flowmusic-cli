"""Turn a song file into game-ready loop files plus loop metadata."""

from __future__ import annotations

from pathlib import Path

from flowmusic_cli.audio.deps import require_game_deps
from flowmusic_cli.errors import UsageError

LOOP_FORMATS = ("ogg", "wav", "both")


def resolve_source(source: str) -> Path | None:
    """A local file path, or None if ``source`` looks like a clip id. Raises for a missing file."""
    p = Path(source).expanduser()
    if p.exists():
        return p
    if any(ch in source for ch in "/\\.") or len(source) < 30:
        raise UsageError(f"File not found: {source}", hint="Pass an existing audio file or a clip id.")
    return None


def _write_ogg(sf, path: Path, y, sr: int) -> None:
    kw = dict(samplerate=sr, channels=y.shape[1], format="OGG", subtype="VORBIS")
    try:  # soundfile >= 0.13: 0.4 ~ Vorbis quality 6
        fh = sf.SoundFile(str(path), "w", compression_level=0.4, **kw)
    except TypeError:
        fh = sf.SoundFile(str(path), "w", **kw)
    with fh:
        # libsndfile's Vorbis encoder overflows the stack on big single writes, so feed it in blocks
        for i in range(0, len(y), 8192):
            fh.write(y[i:i + 8192])


def make_loop_files(src: Path, out_dir: Path, basename: str, loop_format: str = "ogg",
                    tag_source: bool = True) -> dict:
    """Find a loop in ``src``, write ``<basename>_loop.<ext>`` and return the loop info.

    If ``src`` is a WAV and ``tag_source`` is set, the loop points are also written into it as a
    ``smpl`` chunk, so engines that read WAV loop points can play the intro once and then loop.
    """
    if loop_format not in LOOP_FORMATS:
        raise UsageError(f"Unknown loop format {loop_format!r}; use one of {', '.join(LOOP_FORMATS)}.")
    _, sf = require_game_deps()
    from flowmusic_cli.audio.loop import find_loop, render_loop
    from flowmusic_cli.audio.wavmeta import add_smpl_loop

    src = Path(src)
    try:
        info = sf.info(str(src))
        x, sr = sf.read(str(src), dtype="float32", always_2d=True)
    except Exception as e:  # soundfile raises its own LibsndfileError / RuntimeError
        raise UsageError(f"Can't read {src.name}: {e}",
                         hint="Use WAV, FLAC, OGG or MP3 (download clips with --format wav).") from e
    pts = find_loop(x, sr)
    y = render_loop(x, pts)

    out_dir.mkdir(parents=True, exist_ok=True)
    files: list[str] = []
    if loop_format in ("ogg", "both"):
        p = out_dir / f"{basename}_loop.ogg"
        _write_ogg(sf, p, y, sr)
        files.append(str(p))
    if loop_format in ("wav", "both"):
        p = out_dir / f"{basename}_loop.wav"
        subtype = info.subtype if info.format == "WAV" and info.subtype.startswith("PCM") else "PCM_16"
        sf.write(str(p), y, sr, format="WAV", subtype=subtype)
        add_smpl_loop(p, 0, len(y), sr)  # whole file loops; lets Godot "Detect From WAV" pick it up
        files.append(str(p))

    result = {**pts.to_dict(), "files": files, "source": str(src)}
    if tag_source and info.format == "WAV":
        add_smpl_loop(src, pts.start, pts.end, sr)
        result["source_has_loop_points"] = True
    return result
