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

    def _finish(res: gen.GenerationResult, download: bool, out_dir: str | None, fmt: str) -> dict:
        clips = []
        for c in res.clips:
            if download:
                formats = ("wav", "m4a") if fmt == "both" else (fmt,)
                d = download_clip(c, _out(out_dir), formats=formats)
                clips.append({**d["metadata"], "files": d["files"]})
            else:
                clips.append(clip_metadata(c))
        return {"status": "ok", "conversation_id": res.conversation_id, "title": res.title,
                "producer_message": res.message, "suggestions": res.suggestions, "clips": clips}

    @server.tool()
    @safe
    def fmusic_generate(prompt: str, lyrics: str | None = None, instrumental: bool = False,
                        model: str = DEFAULT_MODEL, download: bool = True, out_dir: str | None = None,
                        format: str = "wav") -> dict:
        """Generate song(s) on Google Flow Music from a text prompt (genre, mood, instruments, tempo,
        vocals). Optionally pass full lyrics. The AI co-producer may make 1-2 takes. Takes ~1-2 minutes.
        Returns clips with local file paths (when download=True) and a conversation_id for follow-ups."""
        with client() as c:
            res = gen.chat(c, prompt, model=model, lyrics=lyrics, instrumental=instrumental)
            return _finish(res, download, out_dir, format)

    @server.tool()
    @safe
    def fmusic_chat(conversation_id: str, message: str, download: bool = True, out_dir: str | None = None,
                    format: str = "wav") -> dict:
        """Send a follow-up to an existing Flow Music conversation, e.g. 'make it faster', 'extend it',
        'add a guitar solo', 'remix the first take as drum and bass'."""
        with client() as c:
            res = gen.chat(c, message, conversation_id=conversation_id)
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
                        cover: bool = False) -> dict:
        """Download a clip's audio (wav, m4a or both) plus a metadata JSON sidecar."""
        with client() as c:
            clip = c.get_clip(clip_id)
        formats = ("wav", "m4a") if format == "both" else (format,)
        return download_clip(clip, _out(out_dir), formats=formats, cover=cover)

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
