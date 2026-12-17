"""Lyria 4 edits: cover, extend, replace section."""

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
from flowmusic_cli.errors import UsageError

API = "https://www.flowmusic.app/__api"
FIXTURES = Path(__file__).parent / "fixtures"
SSE = {"content-type": "text/event-stream"}

SOURCE = {
    "id": "clip-src",
    "title": "Source",
    "op_type": "lyria__generate_song",
    "duration": {"status": "completed", "value": "40.6"},
    "operation": {"op_type": "lyria__generate_song", "conversation_id": "conv-src"},
    "created_at": "2026-12-17T18:00:14.027731Z",
}
EDITED = {
    "id": "clip-0002-bbbb",
    "title": "Night Drive",
    "op_type": "lyria__generate_song",
    "duration": {"status": "completed", "value": "59.08"},
    "operation": {"op_type": "lyria__generate_song", "conversation_id": "conv-src"},
    "audio_url": "https://media.flowmusic.app/clips/clip-0002-bbbb.m4a",
    "wav_url": "https://media.flowmusic.app/clips/clip-0002-bbbb.wav",
    "created_at": "2026-12-17T18:11:35.323526Z",
}


def test_parse_time_and_section():
    assert gen.parse_time("75") == 75 and gen.parse_time("1:15") == 75 and gen.parse_time("1:02:03") == 3723
    assert gen.parse_time("0:10.5") == 10.5
    assert gen.parse_section("1:00-1:15") == (60, 75) and gen.parse_section("10-20") == (10, 20)
    for bad in ("x", "1:2:3:4", "-5"):
        with pytest.raises(UsageError):
            gen.parse_time(bad)
    with pytest.raises(UsageError):
        gen.parse_section("75")


def test_edit_plan_cover():
    args, strength = gen.edit_plan("cover", "c1", instruction=" as jazz ")
    assert args == {"user_intent": "as jazz", "reference_clip_ids": ["c1"], "region_edits": []}
    assert strength == 0.5
    assert gen.edit_plan("cover", "c1", strength=0)[1] == 0.01  # the web app's minimum
    assert gen.edit_plan("cover", "c1")[0]["user_intent"] == "Cover song"
    with pytest.raises(UsageError):
        gen.edit_plan("cover", "c1", strength=1.5)


def test_edit_plan_extend():
    args, strength = gen.edit_plan("extend", "c1", duration_s=40.6, extend_s=20)
    assert args["region_edits"] == [{"start_s": pytest.approx(38.6), "end_s": pytest.approx(58.6)}]
    assert strength == 1 and args["user_intent"] == "Extend audio"
    args, _ = gen.edit_plan("extend", "c1", duration_s=40.6, extend_from_s=30)
    assert args["region_edits"] == [{"start_s": 30.0, "end_s": 60.0}]  # default 30 s
    with pytest.raises(UsageError, match="--from"):
        gen.edit_plan("extend", "c1")
    with pytest.raises(UsageError):
        gen.edit_plan("extend", "c1", duration_s=40, extend_s=0)


def test_edit_plan_replace():
    args, strength = gen.edit_plan("replace", "c1", duration_s=40.6, sections=[(30, 35), (10, 20)],
                                   title="New")
    assert args["region_edits"] == [{"start_s": 10.0, "end_s": 20.0}, {"start_s": 30.0, "end_s": 35.0}]
    assert args["title"] == "New" and args["user_intent"] == "Replace section" and strength == 1
    with pytest.raises(UsageError):
        gen.edit_plan("replace", "c1", sections=[])
    with pytest.raises(UsageError):
        gen.edit_plan("replace", "c1", sections=[(20, 10)])
    with pytest.raises(UsageError, match="after the end"):
        gen.edit_plan("replace", "c1", duration_s=40, sections=[(45, 50)])
    with pytest.raises(UsageError):
        gen.edit_plan("remix", "c1")


def test_edit_needs_song_plan_model(settings, logged_in):
    with FlowMusicClient(settings) as c, pytest.raises(UsageError, match="Lyria 4"):
        gen.edit_song(c, SOURCE, "cover", model="Lyria 3.5")


def _mock_render():
    calls = respx.post(f"{API}/producer/tool-call").mock(side_effect=[
        httpx.Response(200, json={"job_id": "j-plan"}), httpx.Response(200, json={"job_id": "j-gen"})])
    respx.get(f"{API}/messages/j-plan/stream").mock(return_value=httpx.Response(
        200, text=(FIXTURES / "stream_write_song_plan.sse").read_text("utf-8"), headers=SSE))
    respx.get(f"{API}/messages/j-gen/stream").mock(return_value=httpx.Response(
        200, text=(FIXTURES / "stream_lyria_generate_song.sse").read_text("utf-8"), headers=SSE))
    respx.get(f"{API}/audio-create-song-status/op-0002").mock(
        return_value=httpx.Response(200, json={"status": "complete"}))
    return calls


@respx.mock
def test_edit_song_cover_flow(settings, logged_in, monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda s: None)
    calls = _mock_render()
    respx.post(f"{API}/clips").mock(return_value=httpx.Response(200, json={"clips": {EDITED["id"]: dict(EDITED)}}))
    with FlowMusicClient(settings) as c:
        res = gen.edit_song(c, SOURCE, "cover", instruction="as jazz", strength=0.7)
    plan, render = (json.loads(x.request.content) for x in calls.calls)
    assert plan["conversation_id"] == "conv-src"  # the clip's own conversation
    assert plan["part"]["args"] == {"user_intent": "as jazz", "reference_clip_ids": ["clip-src"],
                                    "region_edits": []}
    assert render["part"]["tool_name"] == "lyria__generate_song"
    assert render["part"]["args"] == {"song_plan_id": "plan-0001", "prompt_strength": 0.7, "instruction": "as jazz"}
    assert [x["id"] for x in res.clips] == ["clip-0002-bbbb"]


@respx.mock
def test_cli_edit_replace(settings, logged_in, monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda s: None)
    calls = _mock_render()
    respx.post(f"{API}/clips").mock(side_effect=lambda req: httpx.Response(200, json={"clips": {
        cid: dict(SOURCE if cid == "clip-src" else EDITED) for cid in json.loads(req.content)["clip_ids"]}}))
    r = CliRunner().invoke(main, ["--json", "edit", "replace", "clip-src", "--section", "0:10-0:20",
                                  "--section", "30-35", "--no-download"])
    assert r.exit_code == 0, r.output
    plan = json.loads(calls.calls[0].request.content)["part"]["args"]
    assert plan["region_edits"] == [{"start_s": 10.0, "end_s": 20.0}, {"start_s": 30.0, "end_s": 35.0}]
    assert json.loads(r.stdout)["data"]["clips"][0]["id"] == "clip-0002-bbbb"


@respx.mock
def test_cli_edit_extend_defaults(settings, logged_in, monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda s: None)
    calls = _mock_render()
    respx.post(f"{API}/clips").mock(side_effect=lambda req: httpx.Response(200, json={"clips": {
        cid: dict(SOURCE if cid == "clip-src" else EDITED) for cid in json.loads(req.content)["clip_ids"]}}))
    r = CliRunner().invoke(main, ["--json", "edit", "extend", "clip-src", "--no-download"])
    assert r.exit_code == 0, r.output
    plan = json.loads(calls.calls[0].request.content)["part"]["args"]
    assert plan["region_edits"] == [{"start_s": pytest.approx(38.6), "end_s": pytest.approx(68.6)}]
