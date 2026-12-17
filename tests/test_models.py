"""Lyria 4 (default model) and the model-specific --direct paths."""

import json
import time
from pathlib import Path

import httpx
import pytest
import respx
from click.testing import CliRunner

from flowmusic_cli.api import generate as gen
from flowmusic_cli.api.client import FlowMusicClient
from flowmusic_cli.cli import main
from flowmusic_cli.config import DEFAULT_MODEL
from flowmusic_cli.errors import Blocked

API = "https://www.flowmusic.app/__api"
FIXTURES = Path(__file__).parent / "fixtures"
SSE = {"content-type": "text/event-stream"}

LYRIA4_CLIP = {
    "id": "clip-0002-bbbb",
    "title": "Night Drive",
    "op_type": "lyria__generate_song",
    "duration": {"status": "completed", "value": "40.6"},
    "lyrics": {"status": "completed", "value": {"id": "l2", "text": "[Verse]\nNeon on the highway"}},
    "operation": {"op_type": "lyria__generate_song", "conversation_id": "conv-0002",
                  "sound_prompt": "A minimal synthwave track with a warm analog bassline and airy male vocals."},
    "created_at": "2026-12-17T18:00:14.027731Z",
    "audio_url": "https://media.flowmusic.app/clips/clip-0002-bbbb.m4a",
    "wav_url": "https://media.flowmusic.app/clips/clip-0002-bbbb.wav",
    "image_url": "https://media.flowmusic.app/assets/op-0002.jpg",
}


def _body(call) -> dict:
    return json.loads(call.request.content)


def test_default_model_is_lyria_4():
    assert DEFAULT_MODEL == "Lyria 4"


def test_uses_song_plan():
    assert gen.uses_song_plan("Lyria 4")
    assert not gen.uses_song_plan("Lyria 3.5")
    assert not gen.uses_song_plan("lyria 3")


def test_song_plan_args():
    assert gen.song_plan_args("synthwave", lyrics="[Verse]\nhi", title=" Night ") == {
        "user_intent": "synthwave", "reference_clip_ids": [], "region_edits": [],
        "lyrics": "[Verse]\nhi", "title": "Night"}
    inst = gen.song_plan_args("synthwave", lyrics="[Verse]\nhi", instrumental=True)
    assert inst["user_intent"] == "synthwave, instrumental, no vocals" and "lyrics" not in inst
    assert gen.song_plan_args("", lyrics="la la")["user_intent"] == "A song with these lyrics"
    assert gen.song_plan_args("")["user_intent"] == "A new song"


def test_chat_sends_lyria_4(settings, logged_in):
    with respx.mock:
        sent = respx.post(f"{API}/conversation").mock(return_value=httpx.Response(200, json={"job_id": "job-1"}))
        CliRunner().invoke(main, ["--json", "generate", "lofi", "--no-wait"])
    assert _body(sent.calls[0])["client_context"]["selected_model"] == "Lyria 4"


@respx.mock
def test_direct_lyria_4_song_plan(settings, logged_in, monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda s: None)
    calls = respx.post(f"{API}/producer/tool-call").mock(side_effect=[
        httpx.Response(200, json={"job_id": "j-plan"}),
        httpx.Response(200, json={"job_id": "j-gen1"}),
        httpx.Response(200, json={"job_id": "j-gen2"}),
    ])
    respx.get(f"{API}/messages/j-plan/stream").mock(return_value=httpx.Response(
        200, text=(FIXTURES / "stream_write_song_plan.sse").read_text("utf-8"), headers=SSE))
    gen_stream = (FIXTURES / "stream_lyria_generate_song.sse").read_text("utf-8")
    respx.get(f"{API}/messages/j-gen1/stream").mock(return_value=httpx.Response(200, text=gen_stream, headers=SSE))
    respx.get(f"{API}/messages/j-gen2/stream").mock(return_value=httpx.Response(
        200, text=gen_stream.replace("clip-0002-bbbb", "clip-0003-cccc"), headers=SSE))
    respx.get(f"{API}/audio-create-song-status/op-0002").mock(
        return_value=httpx.Response(200, json={"status": "complete"}))
    clip_b = {**LYRIA4_CLIP, "id": "clip-0003-cccc"}
    respx.post(f"{API}/clips").mock(return_value=httpx.Response(
        200, json={"clips": {LYRIA4_CLIP["id"]: dict(LYRIA4_CLIP), clip_b["id"]: clip_b}}))
    patch = respx.patch(url__regex=rf"{API}/clips/.*").mock(return_value=httpx.Response(200, json={}))

    with FlowMusicClient(settings) as c:
        res = gen.direct_create(c, "minimal synthwave, 100 bpm", lyrics="[Verse]\nNeon on the highway",
                                title="Night Drive", count=2)

    plan, gen1, gen2 = (_body(x) for x in calls.calls)
    assert plan["part"]["tool_name"] == "lyria__write_song_plan"
    assert plan["part"]["args"] == {"user_intent": "minimal synthwave, 100 bpm", "reference_clip_ids": [],
                                    "region_edits": [], "lyrics": "[Verse]\nNeon on the highway",
                                    "title": "Night Drive"}
    assert plan["client_context"]["selected_model"] == "Lyria 4" and plan["conversation_id"] is None
    for g in (gen1, gen2):
        assert g["part"]["tool_name"] == "lyria__generate_song"
        assert g["part"]["args"] == {"song_plan_id": "plan-0001", "prompt_strength": 1}
        assert g["conversation_id"] == "conv-0002"
    assert res.conversation_id == "conv-0002" and res.job_ids == ["j-plan", "j-gen1", "j-gen2"]
    assert [x["title"] for x in res.clips] == ["Night Drive (1)", "Night Drive (2)"]
    assert patch.call_count == 2


@respx.mock
def test_direct_lyria_4_single_take_keeps_plan_title(settings, logged_in, monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda s: None)
    respx.post(f"{API}/producer/tool-call").mock(side_effect=[
        httpx.Response(200, json={"job_id": "j-plan"}), httpx.Response(200, json={"job_id": "j-gen"})])
    respx.get(f"{API}/messages/j-plan/stream").mock(return_value=httpx.Response(
        200, text=(FIXTURES / "stream_write_song_plan.sse").read_text("utf-8"), headers=SSE))
    respx.get(f"{API}/messages/j-gen/stream").mock(return_value=httpx.Response(
        200, text=(FIXTURES / "stream_lyria_generate_song.sse").read_text("utf-8"), headers=SSE))
    respx.get(f"{API}/audio-create-song-status/op-0002").mock(
        return_value=httpx.Response(200, json={"status": "complete"}))
    respx.post(f"{API}/clips").mock(return_value=httpx.Response(
        200, json={"clips": {LYRIA4_CLIP["id"]: dict(LYRIA4_CLIP)}}))
    patch = respx.patch(url__regex=rf"{API}/clips/.*").mock(return_value=httpx.Response(200, json={}))
    with FlowMusicClient(settings) as c:
        res = gen.direct_create(c, "minimal synthwave", title="Night Drive")
    assert res.clips[0]["title"] == "Night Drive" and patch.call_count == 0  # the plan already set it


@respx.mock
def test_direct_lyria_4_plan_failure(settings, logged_in):
    respx.post(f"{API}/producer/tool-call").mock(return_value=httpx.Response(200, json={"job_id": "j-plan"}))
    stream = ('data: {"parts": [{"tool_name": "lyria__write_song_plan", "content": {"status": "error", '
              '"message": "blocked by safety filter"}, "part_kind": "tool-return"}], "kind": "request"}\n\n')
    respx.get(f"{API}/messages/j-plan/stream").mock(return_value=httpx.Response(200, text=stream, headers=SSE))
    with FlowMusicClient(settings) as c, pytest.raises(Blocked, match="song plan"):
        gen.direct_create(c, "x")


def test_direct_lyria_3_5_uses_create_song(settings, logged_in):
    with respx.mock:
        sent = respx.post(f"{API}/producer/tool-call").mock(return_value=httpx.Response(400, json={"detail": "x"}))
        CliRunner().invoke(main, ["--json", "generate", "lofi", "--direct", "-m", "Lyria 3.5"])
    body = _body(sent.calls[0])
    assert body["part"]["tool_name"] == "audio__create_song"
    assert body["client_context"]["selected_model"] == "Lyria 3.5"
