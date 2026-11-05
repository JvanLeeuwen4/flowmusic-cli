"""Loop finder, smpl chunk and the [game] extra guard."""

import builtins
import wave

import pytest

np = pytest.importorskip("numpy")
sf = pytest.importorskip("soundfile")

from flowmusic_cli.audio import deps  # noqa: E402
from flowmusic_cli.audio.loop import find_loop, render_loop  # noqa: E402
from flowmusic_cli.audio.make import make_loop_files  # noqa: E402
from flowmusic_cli.audio.wavmeta import add_smpl_loop, read_smpl_loop  # noqa: E402
from flowmusic_cli.errors import UsageError  # noqa: E402

SR = 22050
PERIOD = 2.0  # seconds per repeating "bar pair"


def fake_song(seconds_body: float = 40.0, seed: int = 1) -> np.ndarray:
    """1 s silence, a quiet 3 s intro, a body that repeats every PERIOD seconds, then a 5 s fade-out."""
    rng = np.random.default_rng(seed)
    bar_len = int(PERIOD * SR)
    t = np.arange(bar_len) / SR
    chords = [(220, 277, 330), (196, 247, 294), (175, 220, 262), (196, 247, 311)]
    bar = np.zeros(bar_len, np.float32)
    q = bar_len // 4
    for i, ch in enumerate(chords):  # four beats, each with its own chord and a noise "drum" hit
        seg = slice(i * q, (i + 1) * q)
        bar[seg] += sum(np.sin(2 * np.pi * f * t[seg]) for f in ch) * 0.15
        hit = rng.standard_normal(q // 8) * np.exp(-np.linspace(0, 6, q // 8))
        bar[i * q:i * q + q // 8] += hit * 0.3
    body = np.tile(bar, int(seconds_body / PERIOD))
    intro = np.sin(2 * np.pi * 110 * np.arange(3 * SR) / SR).astype(np.float32) * 0.03
    tail = np.tile(bar, 3)[: 5 * SR] * np.linspace(1, 0, 5 * SR) ** 2
    song = np.concatenate([np.zeros(SR, np.float32), intro, body, tail]).astype(np.float32)
    return np.stack([song, song], axis=1)


def test_find_loop_on_repeating_song():
    x = fake_song()
    pts = find_loop(x, SR)
    body_start, body_end = 4 * SR, 4 * SR + 40 * SR
    assert pts.start >= SR, "loop must start after the leading silence"
    assert pts.end <= body_end, "loop must end before the fade-out"
    length = (pts.end - pts.start) / SR
    assert length >= 10
    periods = length / PERIOD
    assert abs(periods - round(periods)) * PERIOD < 0.06, f"loop {length:.3f}s is not whole bars"
    assert pts.similarity > 0.9 and pts.quality == "good"
    assert body_start - SR <= pts.start


def test_render_loop_seam_is_continuous():
    x = fake_song()
    pts = find_loop(x, SR)
    y = render_loop(x, pts)
    assert len(y) == pts.end - pts.start
    assert np.abs(y).max() == pytest.approx(10 ** (-1 / 20), rel=1e-3)
    seam = abs(float(y[0, 0] - y[-1, 0]))
    typical_step = float(np.median(np.abs(np.diff(y[:, 0]))))
    assert seam < 20 * typical_step + 1e-3


def test_too_short_raises():
    with pytest.raises(UsageError):
        find_loop(np.zeros((5 * SR, 2), np.float32), SR)


def test_smpl_roundtrip(tmp_path):
    p = tmp_path / "a.wav"
    with wave.open(str(p), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(b"\0\0" * 2 * SR)
    add_smpl_loop(p, 100, 2000, SR)
    assert read_smpl_loop(p) == (100, 2000)
    add_smpl_loop(p, 5, 50, SR)  # replaces, doesn't stack
    assert read_smpl_loop(p) == (5, 50)
    with wave.open(str(p), "rb") as w:  # still a valid WAV
        assert w.getnframes() == SR


def test_make_loop_files(tmp_path):
    src = tmp_path / "song.wav"
    sf.write(str(src), fake_song(), SR, subtype="PCM_16")
    info = make_loop_files(src, tmp_path / "out", "song", "both")
    names = sorted(p.rsplit("\\", 1)[-1].rsplit("/", 1)[-1] for p in info["files"])
    assert names == ["song_loop.ogg", "song_loop.wav"]
    assert info["quality"] == "good"
    assert read_smpl_loop(src) == (info["start_sample"], info["end_sample"])
    assert read_smpl_loop(tmp_path / "out" / "song_loop.wav")[0] == 0
    y, sr = sf.read(str(tmp_path / "out" / "song_loop.ogg"))
    assert sr == SR and abs(len(y) - (info["end_sample"] - info["start_sample"])) < SR // 10


def test_missing_extra_gives_hint(monkeypatch):
    real_import = builtins.__import__

    def fake_import(name, *a, **k):
        if name == "soundfile":
            raise ImportError("No module named 'soundfile'")
        return real_import(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    with pytest.raises(UsageError) as e:
        deps.require_game_deps()
    assert "flowmusic-cli[game]" in e.value.hint


def test_build_prompt_loop_hint():
    from flowmusic_cli.api.generate import LOOP_PROMPT, build_prompt

    assert LOOP_PROMPT in build_prompt("cozy village", loop=True)
    assert LOOP_PROMPT not in build_prompt("cozy village")


def test_cli_generate_loop_json(settings, logged_in, sse_text, clip, tmp_path, monkeypatch):
    import io
    import json
    import time

    import httpx
    import respx
    from click.testing import CliRunner

    from flowmusic_cli.api.generate import LOOP_PROMPT
    from flowmusic_cli.cli import main

    API = "https://www.flowmusic.app/__api"
    buf = io.BytesIO()
    sf.write(buf, fake_song(), SR, format="WAV", subtype="PCM_16")
    monkeypatch.setattr(time, "sleep", lambda s: None)
    with respx.mock:
        sent = respx.post(f"{API}/conversation").mock(return_value=httpx.Response(200, json={"job_id": "job-1"}))
        respx.get(f"{API}/messages/job-1/stream").mock(
            return_value=httpx.Response(200, text=sse_text, headers={"content-type": "text/event-stream"}))
        respx.get(f"{API}/audio-create-song-status/op-0001").mock(
            return_value=httpx.Response(200, json={"status": "complete", "clip_id": clip["id"]}))
        respx.post(f"{API}/clips").mock(return_value=httpx.Response(200, json={"clips": {clip["id"]: clip}}))
        respx.get(clip["wav_url"]).mock(return_value=httpx.Response(200, content=buf.getvalue()))
        r = CliRunner().invoke(main, ["--json", "generate", "village theme", "--instrumental", "--loop",
                                      "-o", str(tmp_path / "o")])
    assert r.exit_code == 0, r.output
    assert LOOP_PROMPT in json.loads(sent.calls[0].request.content)["parts"][-1]["content"]
    data = json.loads(r.stdout)["data"]
    c = data["clips"][0]
    assert c["loop"]["quality"] == "good"
    assert any(f.endswith("_loop.ogg") for f in c["files"])
    sidecar = json.loads((tmp_path / "o" / "sunbeams_clip-000.json").read_text("utf-8"))
    assert sidecar["loop"]["end_sample"] == c["loop"]["end_sample"]
