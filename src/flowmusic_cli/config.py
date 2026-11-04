"""Runtime configuration: constants plus ``FMUSIC_*`` environment overrides."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import platformdirs

from flowmusic_cli import __version__

APP_NAME = "flowmusic-cli"

SITE_URL = "https://www.flowmusic.app"
API_PREFIX = "/__api"

# Public Supabase project used by the flowmusic.app web client. The anon key is
# shipped in the site's JavaScript bundle (it is designed to be public); it only
# identifies the project, all user access is governed by the user's own session.
SUPABASE_URL = "https://sb.flowmusic.app"
SUPABASE_ANON_KEY = (
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9."
    "eyJpc3MiOiJzdXBhYmFzZSIsInJlZiI6ImVkbmpjY3FjbWJ4ZWF4YmlkaW5yIiwicm9sZSI6ImFub24iLCJpYXQiOjE3NzE1NjEwNjQsImV4cCI6MjA4NzEzNzA2NH0."
    "XCXSuL7Th1xHecfRrP0vAOFmKwJxwBqVFLu06SxtVzg"
)

DEFAULT_MODEL = "Lyria 3.5"


@dataclass(frozen=True)
class Settings:
    home: Path
    output_dir: Path
    profile: str
    site_url: str
    supabase_url: str
    supabase_anon_key: str
    user_agent: str
    timeout: float

    @property
    def api_base(self) -> str:
        return self.site_url.rstrip("/") + API_PREFIX

    def profile_dir(self, profile: str | None = None) -> Path:
        return self.home / "profiles" / (profile or self.profile)


def load_settings(profile: str | None = None) -> Settings:
    env = os.environ.get
    home = Path(env("FMUSIC_HOME") or platformdirs.user_data_dir(APP_NAME, appauthor=False))
    out = env("FMUSIC_OUTPUT_DIR")
    output_dir = Path(out) if out else Path(platformdirs.user_music_dir()) / APP_NAME
    return Settings(
        home=home,
        output_dir=output_dir.expanduser(),
        profile=profile or env("FMUSIC_PROFILE") or "default",
        site_url=env("FMUSIC_SITE_URL") or SITE_URL,
        supabase_url=env("FMUSIC_SUPABASE_URL") or SUPABASE_URL,
        supabase_anon_key=env("FMUSIC_SUPABASE_ANON_KEY") or SUPABASE_ANON_KEY,
        user_agent=env("FMUSIC_USER_AGENT") or f"flowmusic-cli/{__version__} (+https://github.com/JvanLeeuwen4/flowmusic-cli)",
        timeout=float(env("FMUSIC_TIMEOUT") or 60),
    )
