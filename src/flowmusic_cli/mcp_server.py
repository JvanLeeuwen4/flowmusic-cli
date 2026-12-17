"""MCP server exposing Flow Music generation to AI agents (stdio)."""

from __future__ import annotations

import functools
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from flowmusic_cli.api import generate as gen
from flowmusic_cli.api.client import FlowMusicClient
from flowmusic_cli.api.download import clip_metadata, download_clip, output_dir_for, save_stems
from flowmusic_cli.config import DEFAULT_MODEL, load_settings
from flowmusic_cli.errors import FmusicError


def build_server(profile: str | None = None):
    try:  # mcp >= 2
        from mcp.server.mcpserver import MCPServer as Server
    except ImportError:  # mcp 1.x
        from mcp.server.fastmcp import FastMCP as Server

    settings = load_settings(profile)
    server = Server("fmusic")

    def client() -> FlowMusicClient:
        return FlowMusicClient(settings, settings.profile)

    def safe(fn):
        @functools.wraps(fn)  # keeps the signature FastMCP builds the tool schema from
        def wrapper(*a, **kw):
            try:
                return fn(*a, **kw)
            except FmusicError as e:
                return {"status": "fail", "error": e.to_dict()}
        return wrapper

    def _out(out_dir: str | None) -> Path:
        return output_dir_for(Path(out_dir).expanduser(), True) if out_dir else output_dir_for(
            settings.output_dir, False)

    def _loop(loop: bool, loop_format: str) -> str | None:
        if not loop:
            return None
        from flowmusic_cli.audio.deps import require_game_deps

        require_game_deps()  # fail before spending credits
        return loop_format

    def _finish(res: gen.GenerationResult, download: bool, out_dir: str | None, fmt: str,
                loop_format: str | None = None) -> dict:
        clips = []
        for c in res.clips:
            if download:
                formats = ("wav", "m4a") if fmt == "both" else (fmt,)
                d = download_clip(c, _out(out_dir), formats=formats, loop=loop_format)
                clips.append({**d["metadata"], "files": d["files"]})
            else:
                clips.append(clip_metadata(c))
        return {"status": "ok", "conversation_id": res.conversation_id, "title": res.title,
                "producer_message": res.message, "suggestions": res.suggestions, "clips": clips}

    @server.tool()
    @safe
    def fmusic_generate(prompt: str, lyrics: str | None = None, instrumental: bool = False,
                        model: str = DEFAULT_MODEL, download: bool = True, out_dir: str | None = None,
                        format: str = "wav", loop: bool = False, loop_format: str = "ogg") -> dict:
        """Generate song(s) on Google Flow Music from a text prompt (genre, mood, instruments, tempo,
        vocals). Optionally pass full lyrics. The AI co-producer may make 1-2 takes. Takes ~1-2 minutes.
        For video game background music set loop=True: the prompt asks for a loopable song and each clip
        also gets a seamless <name>_loop.ogg (loop_format: ogg|wav|both) plus `loop` info (start/end, quality).
        Returns clips with local file paths (when download=True) and a conversation_id for follow-ups."""
        lf = _loop(loop, loop_format)
        with client() as c:
            res = gen.chat(c, prompt, model=model, lyrics=lyrics, instrumental=instrumental, loop=loop)
            return _finish(res, download, out_dir, format, lf)

    @server.tool()
    @safe
    def fmusic_chat(conversation_id: str, message: str, download: bool = True, out_dir: str | None = None,
                    format: str = "wav", loop: bool = False, loop_format: str = "ogg") -> dict:
        """Send a follow-up to an existing Flow Music conversation, e.g. 'make it faster', 'extend it',
        'add a guitar solo', 'remix the first take as drum and bass'. loop=True also writes seamless game loops."""
        lf = _loop(loop, loop_format)
        with client() as c:
            res = gen.chat(c, message, conversation_id=conversation_id, loop=loop)
            return _finish(res, download, out_dir, format, lf)

    @server.tool()
    @safe
    def fmusic_edit(clip_id: str, kind: str, instruction: str | None = None, strength: float | None = None,
                    extend_seconds: float | None = None, extend_from: str | None = None,
                    sections: list[str] | None = None, title: str | None = None, count: int = 1,
                    download: bool = True, out_dir: str | None = None, format: str = "wav") -> dict:
        """Edit an existing clip with Lyria 4. kind is one of:
        - "cover": re-make the whole clip in another style (instruction, e.g. "as a jazz trio";
          strength 0-1, default 0.5, higher = freer).
        - "extend": make it longer by extend_seconds (default 30), continuing from 2 s before the end, or
          from extend_from ("1:30" or "90") to re-do the rest.
        - "replace": re-make sections, e.g. sections=["0:45-1:05"], and keep the rest.
        Takes ~1-2 minutes. Returns the new clips (with local files when download=True)."""
        with client() as c:
            clip = c.get_clip(clip_id)
            res = gen.edit_song(
                c, clip, kind, instruction=instruction, strength=strength, extend_s=extend_seconds,
                extend_from_s=gen.parse_time(extend_from) if extend_from else None,
                sections=[gen.parse_section(s) for s in sections] if sections else None,
                title=title, count=count)
            return _finish(res, download, out_dir, format)

    @server.tool()
    @safe
    def fmusic_list_clips(limit: int = 20, offset: int = 0) -> list[dict]:
        """List the user's songs (newest first)."""
        with client() as c:
            return [clip_metadata(x) for x in c.my_clips(limit=limit, offset=offset)]

    @server.tool()
    @safe
    def fmusic_get_clip(clip_id: str) -> dict:
        """Get a clip's metadata: title, duration, prompt, lyrics, audio URLs."""
        with client() as c:
            return clip_metadata(c.get_clip(clip_id))

    @server.tool()
    @safe
    def fmusic_download(clip_id: str, out_dir: str | None = None, format: str = "wav",
                        cover: bool = False, loop: bool = False, loop_format: str = "ogg") -> dict:
        """Download a clip's audio (wav, m4a or both) plus a metadata JSON sidecar.
        loop=True also writes a seamless game loop file (see fmusic_loop)."""
        lf = _loop(loop, loop_format)
        with client() as c:
            clip = c.get_clip(clip_id)
        formats = ("wav", "m4a") if format == "both" else (format,)
        return download_clip(clip, _out(out_dir), formats=formats, cover=cover, loop=lf)

    @server.tool()
    @safe
    def fmusic_loop(source: str, out_dir: str | None = None, loop_format: str = "ogg") -> dict:
        """Make a seamless loop for video game background music, without spending credits.
        `source` is a local audio file (wav/flac/ogg/mp3) or an existing clip id. Skips the intro and the
        ending, finds a loop point that matches the loop start, and writes <name>_loop.ogg (loop_format:
        ogg|wav|both) that loops cleanly with looping enabled in the engine. A WAV source also gets the loop
        points as a smpl chunk (Godot: Loop Mode "Detect From WAV"). Check `quality` (good|ok|poor)."""
        _loop(True, loop_format)
        from flowmusic_cli.audio.make import make_loop_files, resolve_source

        p = resolve_source(source)
        if p:
            target = Path(out_dir).expanduser() if out_dir else p.parent
            return make_loop_files(p, target, p.stem, loop_format)
        with client() as c:
            clip = c.get_clip(source)
        d = download_clip(clip, _out(out_dir), formats=("wav",), loop=loop_format)
        return {**d["metadata"], "files": d["files"]}

    @server.tool()
    @safe
    def fmusic_stems(clip_id: str, out_dir: str | None = None) -> dict:
        """Split a clip into stems (vocals, drums, bass, other) and save them locally."""
        with client() as c:
            clip = c.get_clip(clip_id)
            data = c.stems(clip_id)
        return {"files": save_stems(clip, data, _out(out_dir))}

    @server.tool()
    @safe
    def fmusic_credits() -> dict:
        """Remaining Flow Music credits."""
        with client() as c:
            return (c.credits() or {}).get("data") or {}

    @server.tool()
    @safe
    def fmusic_auth_status() -> dict:
        """Check whether the CLI is logged in, and the subscription tier."""
        with client() as c:
            c.tokens.access_token()
            return {"email": c.tokens.session.email, "subscription": (c.subscription() or {}).get("data")}

    return server


def _server_command(profile: str) -> tuple[str, list[str]]:
    exe = shutil.which("fmusic")
    args = ["mcp", "run"] if profile == "default" else ["--profile", profile, "mcp", "run"]
    if exe:
        return exe, args
    return sys.executable, ["-m", "flowmusic_cli", *args]


def _claude_desktop_config() -> Path:
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA", Path.home())) / "Claude" / "claude_desktop_config.json"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
    return Path.home() / ".config" / "Claude" / "claude_desktop_config.json"


def setup(target: str, profile: str) -> dict:
    cmd, args = _server_command(profile)
    entry = {"command": cmd, "args": args}
    if target == "claude-desktop":
        path = _claude_desktop_config()
        cfg = json.loads(path.read_text("utf-8")) if path.exists() and path.read_text("utf-8").strip() else {}
        cfg.setdefault("mcpServers", {})["fmusic"] = entry
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            shutil.copy2(path, path.with_suffix(".json.bak"))
        path.write_text(json.dumps(cfg, indent=2), "utf-8")
        return {"target": target, "path": str(path), "entry": entry,
                "message": f"Added 'fmusic' to {path}. Restart Claude Desktop."}
    if target == "claude-code":
        claude = shutil.which("claude")
        argv = ["mcp", "add", "--scope", "user", "fmusic", "--", cmd, *args]
        if not claude:
            return {"target": target, "entry": entry,
                    "message": "`claude` not found on PATH. Run:\n  claude " + " ".join(argv)}
        subprocess.run([claude, *argv], check=False)
        return {"target": target, "entry": entry, "message": "Registered 'fmusic' with Claude Code (user scope)."}
    return {"target": "print", "entry": entry,
            "message": "Add this MCP server to your client:\n" + json.dumps({"fmusic": entry}, indent=2)}
