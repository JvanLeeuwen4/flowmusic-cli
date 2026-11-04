import json
import time
from pathlib import Path

import pytest

from flowmusic_cli.auth.session import Session, SessionStore
from flowmusic_cli.config import load_settings

FIXTURES = Path(__file__).parent / "fixtures"

CLIP = {
    "id": "clip-0001-aaaa",
    "title": "Sunbeams",
    "op_type": "audio__create_song",
    "duration": {"status": "completed", "value": "74.496"},
    "lyrics": {"status": "completed", "value": {"id": "l1", "text": "[Instrumental]"}},
    "operation": {"op_type": "audio__create_song", "conversation_id": "conv-0001",
                  "sound_prompt": "Short upbeat lo-fi instrumental, mellow piano, 85 bpm"},
    "created_at": "2026-11-04T14:42:39.313581Z",
    "audio_url": "https://storage.googleapis.com/producer-app-public/clips/clip-0001-aaaa.m4a",
    "wav_url": "https://storage.googleapis.com/producer-app-public/clips/clip-0001-aaaa.wav",
    "image_url": "https://storage.googleapis.com/producer-app-public/assets/op-0001.jpg",
}


@pytest.fixture
def settings(tmp_path, monkeypatch):
    monkeypatch.setenv("FMUSIC_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("FMUSIC_OUTPUT_DIR", str(tmp_path / "music"))
    return load_settings()


@pytest.fixture
def logged_in(settings):
    store = SessionStore(settings.profile_dir())
    store.save(Session("AT-1", "RT-1", int(time.time()) + 3600, {"id": "u1", "email": "me@example.com"}))
    return store


@pytest.fixture
def sse_text():
    return (FIXTURES / "stream_create_song.sse").read_text("utf-8")


@pytest.fixture
def clip():
    return json.loads(json.dumps(CLIP))
