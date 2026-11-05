"""Download clip audio/cover and write a metadata sidecar."""

from __future__ import annotations

import base64
import json
import re
import unicodedata
from datetime import date
from pathlib import Path
from urllib.parse import urlparse

import httpx

from flowmusic_cli.errors import ApiError, NetworkError

ALLOWED_HOSTS = ("storage.googleapis.com", "flowmusic.app", "www.flowmusic.app")
FORMATS = {"wav": "wav_url", "m4a": "audio_url"}


def slugify(text: str | None, fallback: str = "untitled") -> str:
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode()
    text = re.sub(r"[^\w\s-]", "", text).strip().lower()
    text = re.sub(r"[-\s]+", "-", text)
    return text[:60] or fallback


def clip_basename(clip: dict) -> str:
    return f"{slugify(clip.get('title'))}_{clip['id'][:8]}"


def _check_url(url: str) -> None:
    host = urlparse(url).hostname or ""
    if urlparse(url).scheme != "https" or not any(host == h or host.endswith("." + h) for h in ALLOWED_HOSTS):
        raise ApiError(f"Refusing to download from unexpected host: {host}")


def fetch_to(url: str, dest: Path, http: httpx.Client | None = None) -> Path:
    _check_url(url)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    client = http or httpx.Client(timeout=httpx.Timeout(120, connect=20))
    try:
        with client.stream("GET", url, follow_redirects=False) as r:
            if r.status_code != 200:
                raise ApiError(f"Download failed: HTTP {r.status_code} for {url}", status=r.status_code)
            with tmp.open("wb") as fh:
                for chunk in r.iter_bytes(1 << 16):
                    fh.write(chunk)
    except httpx.HTTPError as e:
        raise NetworkError(f"Download failed: {e}") from e
    finally:
        if http is None:
            client.close()
    tmp.replace(dest)
    return dest


def clip_metadata(clip: dict) -> dict:
    op = clip.get("operation") or {}
    lyrics = clip.get("lyrics") or {}
    dur = clip.get("duration") or {}
    return {
        "id": clip.get("id"),
        "title": clip.get("title"),
        "duration_s": float(dur["value"]) if isinstance(dur, dict) and dur.get("value") else None,
        "sound_prompt": op.get("sound_prompt"),
        "lyrics": (lyrics.get("value") or {}).get("text") if isinstance(lyrics, dict) else None,
        "op_type": clip.get("op_type"),
        "conversation_id": op.get("conversation_id"),
        "source_clip_id": op.get("source_clip_id"),
        "created_at": clip.get("created_at"),
        "privacy": clip.get("privacy"),
        "wav_url": clip.get("wav_url"),
        "audio_url": clip.get("audio_url"),
        "image_url": clip.get("image_url"),
        "web_url": f"https://www.flowmusic.app/song/{clip.get('id')}",
    }


def output_dir_for(base: Path, explicit: bool) -> Path:
    return base if explicit else base / date.today().isoformat()


def download_clip(
    clip: dict,
    out_dir: Path,
    *,
    formats: tuple[str, ...] = ("wav",),
    cover: bool = False,
    sidecar: bool = True,
    loop: str | None = None,
    http: httpx.Client | None = None,
) -> dict:
    """Download a clip; returns ``{"files": [...], "metadata": {...}}``.

    ``loop`` (``"ogg"``, ``"wav"`` or ``"both"``) also writes a seamless game loop next to it and adds
    the loop points to the metadata (needs the ``[game]`` extra). The WAV is always fetched for that.
    """
    base = clip_basename(clip)
    files: list[str] = []
    if loop and "wav" not in formats and clip.get("wav_url"):
        formats = ("wav", *formats)
    for fmt in formats:
        url = clip.get(FORMATS[fmt])
        if not url and fmt == "wav" and clip.get("audio_url"):
            fmt, url = "m4a", clip["audio_url"]  # fall back if no wav rendition
        if not url:
            raise ApiError(f"Clip {clip.get('id')} has no {fmt} audio (yet).")
        files.append(str(fetch_to(url, out_dir / f"{base}.{fmt}", http)))
    if cover and clip.get("image_url"):
        files.append(str(fetch_to(clip["image_url"], out_dir / f"{base}.jpg", http)))
    meta = clip_metadata(clip)
    if loop:
        from flowmusic_cli.audio.make import make_loop_files

        src = next((Path(f) for f in files if f.endswith(".wav")), Path(files[0]))
        info = make_loop_files(src, out_dir, base, loop)
        files.extend(info.pop("files"))
        info.pop("source", None)
        meta["loop"] = info
    if sidecar:
        p = out_dir / f"{base}.json"
        out_dir.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(meta, indent=2, ensure_ascii=False), "utf-8")
        files.append(str(p))
    return {"files": files, "metadata": meta}


def _sniff_ext(data: bytes) -> str:
    if data[4:8] == b"ftyp":
        return "m4a"
    if data[:4] == b"RIFF":
        return "wav"
    if data[:3] == b"ID3" or data[:2] in (b"\xff\xfb", b"\xff\xf3"):
        return "mp3"
    if data[:4] == b"fLaC":
        return "flac"
    return "bin"


def save_stems(clip: dict, stems: dict[str, str], out_dir: Path) -> list[str]:
    out_dir.mkdir(parents=True, exist_ok=True)
    base = clip_basename(clip)
    files = []
    for name, b64 in stems.items():
        data = base64.b64decode(b64)
        p = out_dir / f"{base}_{slugify(name)}.{_sniff_ext(data)}"
        p.write_bytes(data)
        files.append(str(p))
    return files
