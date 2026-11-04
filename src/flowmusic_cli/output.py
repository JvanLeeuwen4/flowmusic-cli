"""Human (rich, on stderr) vs machine (--json, on stdout) output."""

from __future__ import annotations

import json
import sys
from typing import Any

from rich.console import Console

from flowmusic_cli.errors import FmusicError

for _stream in (sys.stdout, sys.stderr):  # Windows consoles default to cp1252: avoid ✓ garbage
    try:
        if (getattr(_stream, "encoding", "") or "").lower() not in ("utf-8", "utf8"):
            _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

# Progress / human chatter goes to stderr so stdout stays clean for piping.
err = Console(stderr=True, highlight=False)
out = Console(highlight=False)


def emit_json(data: Any) -> None:
    sys.stdout.write(json.dumps({"status": "ok", "data": data}, ensure_ascii=False, default=str) + "\n")
    sys.stdout.flush()


def emit_error_json(e: FmusicError) -> None:
    sys.stdout.write(json.dumps({"status": "fail", "error": e.to_dict()}, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def print_error(e: FmusicError) -> None:
    err.print(f"[bold red]✗ {e.title}:[/] {e.detail}")
    if e.hint:
        err.print(f"  [dim]{e.hint}[/]")


def fmt_duration(seconds: float | str | None) -> str:
    try:
        s = int(round(float(seconds or 0)))
    except (TypeError, ValueError):
        return "?"
    return f"{s // 60}:{s % 60:02d}"
