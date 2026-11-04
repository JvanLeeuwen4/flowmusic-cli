import json
import time

import httpx
import pytest
import respx

from flowmusic_cli.api import generate as gen
from flowmusic_cli.api.client import FlowMusicClient
from flowmusic_cli.api.download import download_clip, fetch_to
from flowmusic_cli.api.sse import parse_sse
from flowmusic_cli.auth.session import Session
from flowmusic_cli.errors import ApiError, AuthExpired, Blocked, NotLoggedIn, OutOfCredits

API = "https://www.flowmusic.app/__api"
SB = "https://sb.flowmusic.app/auth/v1/token"


def test_parse_sse(sse_text):
    evs = list(parse_sse(sse_text.splitlines()))
    kinds = [e.event for e in evs]
    assert kinds[0] == "begin" and kinds[-1] == "final"
    assert "complete" in kinds and all(e.event != "message" for e in evs)  # ping comment skipped
    assert evs[1].data == {"id": "conv-0001"}


@respx.mock
def test_generate_flow(settings, logged_in, sse_text, clip, monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda s: None)
    sent = respx.post(f"{API}/conversation").mock(return_value=httpx.Response(200, json={"job_id": "job-1"}))
    respx.get(f"{API}/messages/job-1/stream").mock(
        return_value=httpx.Response(200, text=sse_text, headers={"content-type": "text/event-stream"}))
    respx.get(f"{API}/audio-create-song-status/op-0001").mock(side_effect=[
        httpx.Response(200, json={"status": "pending"}),
        httpx.Response(200, json={"status": "complete", "clip_id": clip["id"]}),
    ])
    respx.post(f"{API}/clips").mock(return_value=httpx.Response(200, json={"clips": {clip["id"]: clip}}))

    with FlowMusicClient(settings) as c:
        res = gen.chat(c, "lofi piano", lyrics="la la", instrumental=False)

    body = json.loads(sent.calls[0].request.content)
    assert body["parts"][-1]["part_kind"] == "user-prompt"
    assert "la la" in body["parts"][-1]["content"]
    assert body["model_name"] == "producer:standard"
    assert sent.calls[0].request.headers["authorization"] == "Bearer AT-1"
    assert res.conversation_id == "conv-0001"
    assert [c["id"] for c in res.clips] == [clip["id"]]
    assert res.title == "Upbeat Lo-Fi Piano"
    assert res.suggestions == ["Tweak the drum groove", "Add a dreamy synth pad"]
    assert res.message == "I've laid down a take for you."


@respx.mock
def test_401_triggers_single_refresh(settings, logged_in):
    me = respx.get(f"{API}/users/me").mock(side_effect=[
        httpx.Response(401, json={"detail": "Unauthorized"}),
        httpx.Response(200, json={"id": "u1"}),
    ])
    sb = respx.post(SB).mock(return_value=httpx.Response(200, json={
        "access_token": "AT-2", "refresh_token": "RT-2", "expires_in": 3600, "user": {"email": "me@example.com"}}))
    with FlowMusicClient(settings) as c:
        assert c.me() == {"id": "u1"}
    assert sb.call_count == 1
    assert json.loads(sb.calls[0].request.content) == {"refresh_token": "RT-1"}
    assert me.calls[1].request.headers["authorization"] == "Bearer AT-2"
    assert logged_in.load().refresh_token == "RT-2"  # rotated token persisted


@respx.mock
def test_expired_token_refreshes_proactively(settings, logged_in):
    logged_in.save(Session("OLD", "RT-1", int(time.time()) - 10, {"email": "x"}))
    respx.post(SB).mock(return_value=httpx.Response(200, json={
        "access_token": "NEW", "refresh_token": "RT-2", "expires_in": 3600}))
    route = respx.get(f"{API}/models").mock(return_value=httpx.Response(200, json={"models": []}))
    with FlowMusicClient(settings) as c:
        c.models()
    assert route.calls[0].request.headers["authorization"] == "Bearer NEW"
    assert logged_in.load().user == {"email": "x"}  # user kept when refresh omits it


@respx.mock
def test_refresh_rejected_raises_auth_expired(settings, logged_in):
    respx.get(f"{API}/users/me").mock(return_value=httpx.Response(401))
    respx.post(SB).mock(return_value=httpx.Response(400, json={"error_description": "Invalid Refresh Token"}))
    with FlowMusicClient(settings) as c, pytest.raises(AuthExpired):
        c.me()


def test_not_logged_in(settings):
    with FlowMusicClient(settings) as c, pytest.raises(NotLoggedIn):
        c.me()


@respx.mock
def test_error_mapping(settings, logged_in):
    respx.post(f"{API}/conversation").mock(return_value=httpx.Response(402, json={"detail": "Not enough credits"}))
    with FlowMusicClient(settings) as c, pytest.raises(OutOfCredits):
        c.send_message([{"content": "x", "part_kind": "user-prompt"}])


@respx.mock
def test_download_writes_audio_and_sidecar(tmp_path, clip):
    respx.get(clip["wav_url"]).mock(return_value=httpx.Response(200, content=b"RIFF....WAVE"))
    res = download_clip(clip, tmp_path, formats=("wav",))
    wav = tmp_path / "sunbeams_clip-000.wav"
    assert wav.read_bytes() == b"RIFF....WAVE"
    meta = json.loads((tmp_path / "sunbeams_clip-000.json").read_text())
    assert meta["sound_prompt"].startswith("Short upbeat") and meta["duration_s"] == 74.496
    assert len(res["files"]) == 2


def test_download_host_allowlist(tmp_path):
    with pytest.raises(ApiError):
        fetch_to("https://evil.example.com/x.wav", tmp_path / "x.wav")


def test_upload_parts(clip):
    call, ret = gen.upload_parts(clip)
    assert call["tool_name"] == ret["tool_name"] == "synthetic__upload_audio"
    assert call["tool_call_id"] == ret["tool_call_id"]
    assert call["args"]["duration_s"] == 74.496 and call["args"]["url"].endswith(".m4a")


def test_clip_refs_from_edit_outputs():
    o = gen.JobOutcome(job_id="j", tool_returns=[{"tool_name": "audio__render_edit", "content": {
        "status": "success", "operation_id": "op9",
        "clip_outputs": [{"title": "Cover", "clip_id": "c9", "node_id": "out"}]}}])
    assert [(r["clip_id"], r["tool"]) for r in o.clip_refs] == [("c9", "audio__render_edit")]


@respx.mock
def test_direct_stream_message_events(settings, logged_in):
    stream = (
        'event: conversation_id\ndata: {"id": "cv"}\n\n'
        'data: {"parts": [{"tool_name": "audio__create_song", "content": {"status": "success", '
        '"operation_id": "op1", "clip_id": "c1", "title": "T"}, "part_kind": "tool-return"}], "kind": "request"}\n\n'
        'event: final\ndata: {}\n\n'
    )
    respx.get(f"{API}/messages/j1/stream").mock(
        return_value=httpx.Response(200, text=stream, headers={"content-type": "text/event-stream"}))
    with FlowMusicClient(settings) as c:
        out = gen.run_job(c, "j1")
    assert out.conversation_id == "cv" and out.clip_refs[0]["clip_id"] == "c1"


def _mock_upload(check: dict):
    respx.post(f"{API}/producer/upload-audio").mock(
        return_value=httpx.Response(200, json={"id": "u1", "clip_id": "u1", "operation_id": "op"}))
    respx.get(f"{API}/producer/upload-audio/u1/upload-check-status").mock(side_effect=[
        httpx.Response(200, json={"status": "pending"}), httpx.Response(200, json={"status": "complete", **check})])


@respx.mock
def test_upload_requires_vocal_removal(settings, logged_in, tmp_path, monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda s: None)
    f = tmp_path / "song.mp3"
    f.write_bytes(b"ID3fake")
    _mock_upload({"decision": "requires_vocal_removal", "has_vocals": True})
    rv = respx.post(f"{API}/producer/upload-audio/u1/remove-vocals").mock(
        return_value=httpx.Response(200, json={"clip_id": "u2", "url": "https://x/u2.m4a"}))
    with FlowMusicClient(settings) as c:
        with pytest.raises(Blocked):  # needs the flag
            gen.upload_audio(c, f)
        _mock_upload({"decision": "requires_vocal_removal", "has_vocals": True})
        res = gen.upload_audio(c, f, remove_vocals=True)
    assert res["clip_id"] == "u2" and json.loads(rv.calls[0].request.content) == {"operation_id": "op"}


@respx.mock
def test_upload_region_blocked_vocals(settings, logged_in, tmp_path, monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda s: None)
    f = tmp_path / "song.mp3"
    f.write_bytes(b"ID3fake")
    _mock_upload({"decision": "blocked", "has_vocals": True, "reason": "not available in your region"})
    respx.post(f"{API}/producer/upload-audio/u1/remove-vocals").mock(
        return_value=httpx.Response(403, json={"detail": "not available in your region"}))
    with FlowMusicClient(settings) as c, pytest.raises(Blocked, match="refused"):
        gen.upload_audio(c, f, remove_vocals=True)


@respx.mock
def test_deleted_clip_is_not_found(settings, logged_in):
    respx.post(f"{API}/clips").mock(return_value=httpx.Response(200, json={"clips": {"d": {"id": "d", "title": None}}}))
    with FlowMusicClient(settings) as c, pytest.raises(ApiError, match="not found"):
        c.get_clip("d")
