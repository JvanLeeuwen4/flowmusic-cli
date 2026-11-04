"""Supabase session: decoding the browser cookie, persisting it, refreshing it.

flowmusic.app stores the Supabase session in chunked cookies
``sb-sb-auth-token.0``, ``sb-sb-auth-token.1``, ... whose concatenated value is
``base64-<base64url(JSON)>``. The JSON holds ``access_token`` (1h JWT),
``refresh_token`` (single use, rotated on every refresh), ``expires_at`` and
``user``.
"""

from __future__ import annotations

import base64
import contextlib
import json
import os
import re
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from filelock import FileLock

from flowmusic_cli.errors import AuthExpired, NotLoggedIn, UsageError

COOKIE_BASE = "sb-sb-auth-token"
_REFRESH_MARGIN = 60  # seconds before expiry at which we proactively refresh


@dataclass
class Session:
    access_token: str
    refresh_token: str
    expires_at: int
    user: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> Session:
        if not d.get("access_token") or not d.get("refresh_token"):
            raise UsageError("Session data is missing access_token/refresh_token.")
        expires_at = d.get("expires_at")
        if not expires_at:
            expires_at = int(time.time()) + int(d.get("expires_in") or 3600)
        return cls(
            access_token=d["access_token"],
            refresh_token=d["refresh_token"],
            expires_at=int(expires_at),
            user=dict(d.get("user") or {}),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "access_token": self.access_token,
            "refresh_token": self.refresh_token,
            "expires_at": self.expires_at,
            "user": self.user,
        }

    @property
    def email(self) -> str | None:
        return self.user.get("email")

    @property
    def user_id(self) -> str | None:
        return self.user.get("id")

    def needs_refresh(self, now: float | None = None) -> bool:
        return (now or time.time()) >= self.expires_at - _REFRESH_MARGIN


def decode_cookie_value(value: str) -> dict[str, Any]:
    """Decode a (joined) ``sb-*-auth-token`` cookie value into the session dict."""
    from urllib.parse import unquote

    value = unquote(value.strip())
    if value.startswith("base64-"):
        raw = value[len("base64-") :]
        raw += "=" * (-len(raw) % 4)
        value = base64.urlsafe_b64decode(raw).decode("utf-8")
    data = json.loads(value)
    # Older supabase-js stored a list: [access, refresh, provider_token, ...]
    if isinstance(data, list):
        data = {"access_token": data[0], "refresh_token": data[1]}
    return data


def join_cookie_chunks(cookies: Mapping[str, str], base: str = COOKIE_BASE) -> str | None:
    """Join ``base``, or ``base.0``, ``base.1``... into one value (numeric order)."""
    if base in cookies:
        return cookies[base]
    chunks = []
    for name, val in cookies.items():
        m = re.fullmatch(re.escape(base) + r"\.(\d+)", name)
        if m:
            chunks.append((int(m.group(1)), val))
    if not chunks:
        return None
    return "".join(v for _, v in sorted(chunks))


def parse_cookie_header(header: str) -> dict[str, str]:
    jar: dict[str, str] = {}
    for part in header.split(";"):
        if "=" in part:
            k, v = part.split("=", 1)
            jar[k.strip()] = v.strip()
    return jar


def session_from_any(text: str) -> Session:
    """Accept a session JSON, a ``base64-...`` cookie value, or a Cookie header."""
    text = text.strip()
    if not text:
        raise UsageError("Nothing to import.")
    if text.startswith("{") or text.startswith("["):
        return Session.from_dict(decode_cookie_value(text))
    if text.startswith("base64-"):
        return Session.from_dict(decode_cookie_value(text))
    if COOKIE_BASE in text:
        joined = join_cookie_chunks(parse_cookie_header(text))
        if joined:
            return Session.from_dict(decode_cookie_value(joined))
    raise UsageError(
        "Unrecognised input. Paste the session JSON, the `base64-...` value of the "
        f"`{COOKIE_BASE}` cookie(s), or a full Cookie header."
    )


class SessionStore:
    """``<profile_dir>/session.json`` guarded by a cross-process file lock."""

    def __init__(self, profile_dir: Path):
        self.dir = profile_dir
        self.path = profile_dir / "session.json"
        self.lock = FileLock(str(profile_dir / "session.lock"), timeout=60)

    def exists(self) -> bool:
        return self.path.exists()

    def load(self) -> Session:
        if not self.path.exists():
            raise NotLoggedIn("No saved session for this profile.")
        try:
            return Session.from_dict(json.loads(self.path.read_text("utf-8")))
        except (ValueError, UsageError) as e:
            raise AuthExpired(f"Saved session is unreadable ({e}).") from e

    def save(self, session: Session) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(session.to_dict(), indent=2), "utf-8")
        with contextlib.suppress(OSError):
            os.chmod(tmp, 0o600)
        os.replace(tmp, self.path)

    def delete(self) -> bool:
        if self.path.exists():
            self.path.unlink()
            return True
        return False
