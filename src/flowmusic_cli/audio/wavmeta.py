"""Read/write the RIFF ``smpl`` chunk that carries WAV loop points (Godot, samplers, trackers)."""

from __future__ import annotations

import struct
from pathlib import Path

from flowmusic_cli.errors import UsageError


def _chunks(data: bytes) -> list[tuple[bytes, bytes]]:
    if data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise UsageError("Not a RIFF/WAVE file.")
    out, pos = [], 12
    while pos + 8 <= len(data):
        cid, size = data[pos:pos + 4], struct.unpack("<I", data[pos + 4:pos + 8])[0]
        out.append((cid, data[pos + 8:pos + 8 + size]))
        pos += 8 + size + (size & 1)
    return out


def _smpl_body(start: int, end: int, sample_rate: int) -> bytes:
    header = struct.pack(
        "<9I",
        0, 0,                              # manufacturer, product
        round(1_000_000_000 / sample_rate),  # sample period in ns
        60, 0,                             # MIDI unity note, pitch fraction
        0, 0,                              # SMPTE format, offset
        1, 0,                              # one loop, no sampler data
    )
    # cue id, type 0 = forward, start, end (inclusive sample frame), fraction, play count 0 = forever
    loop = struct.pack("<6I", 0, 0, start, end, 0, 0)
    return header + loop


def add_smpl_loop(path: Path, start: int, end: int, sample_rate: int) -> None:
    """Write (or replace) a single forward loop from sample frame ``start`` to ``end`` (exclusive)."""
    path = Path(path)
    chunks = [c for c in _chunks(path.read_bytes()) if c[0] != b"smpl"]
    chunks.append((b"smpl", _smpl_body(start, end - 1, sample_rate)))
    body = b"WAVE" + b"".join(cid + struct.pack("<I", len(d)) + d + (b"\0" if len(d) & 1 else b"")
                              for cid, d in chunks)
    tmp = path.with_suffix(path.suffix + ".part")
    tmp.write_bytes(b"RIFF" + struct.pack("<I", len(body)) + body)
    tmp.replace(path)


def read_smpl_loop(path: Path) -> tuple[int, int] | None:
    """Return ``(start, end_exclusive)`` of the first loop, or None."""
    for cid, d in _chunks(Path(path).read_bytes()):
        if cid == b"smpl" and len(d) >= 60 and struct.unpack("<I", d[28:32])[0] >= 1:
            start, end = struct.unpack("<2I", d[44:52])
            return start, end + 1
    return None
