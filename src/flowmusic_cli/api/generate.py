"""Generation orchestration: send → stream → wait for audio → fetch clip metadata.

The web app talks to an LLM "co-producer" (chat mode). It decides which tools to
call (``audio__create_song`` etc.); each successful tool-return carries a
``clip_id`` + ``operation_id`` which we poll until the audio has rendered.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from flowmusic_cli.api.client import UPLOAD_AUDIO_INSTRUCTIONS, FlowMusicClient
from flowmusic_cli.config import DEFAULT_MODEL
from flowmusic_cli.errors import ApiError, Blocked, GenerationFailed, NoAccess, UsageError

ProgressFn = Callable[[str, dict], None]

# Tools whose result is a new audio clip.
AUDIO_TOOLS = {
    "audio__create_song",
    "lyria__generate_song",
    "audio__modify_song",
    "audio__render_edit",
    "audio__apply_effect",
    "audio__convert_format",
    "audio__split_stems",
}


@dataclass
class JobOutcome:
    job_id: str
    conversation_id: str | None = None
    title: str | None = None
    text: str = ""
    tool_calls: list[dict] = field(default_factory=list)
    tool_returns: list[dict] = field(default_factory=list)
    suggestions: list[str] = field(default_factory=list)
    completed: bool = False

    @property
    def clip_refs(self) -> list[dict]:
        """``[{clip_id, operation_id, title, tool}]`` for every audio result."""
        refs: list[dict] = []
        for tr in self.tool_returns:
            content = tr.get("content")
            if not isinstance(content, dict):
                continue
            # Edit/remix tools (audio__render_edit, ...) return a list of outputs.
            for o in content.get("clip_outputs") or []:
                if isinstance(o, dict) and o.get("clip_id"):
                    refs.append({
                        "clip_id": o["clip_id"],
                        "operation_id": content.get("operation_id"),
                        "title": o.get("title"),
                        "tool": tr.get("tool_name"),
                        "estimated_time": content.get("estimated_time"),
                    })
            for cid_key, op_key in (("clip_id", "operation_id"), ("clip_id_b", "operation_id_b")):
                if content.get(cid_key):
                    refs.append({
                        "clip_id": content[cid_key],
                        "operation_id": content.get(op_key),
                        "title": content.get("title"),
                        "tool": tr.get("tool_name"),
                        "estimated_time": content.get("estimated_time"),
                    })
        return refs

    @property
    def failures(self) -> list[dict]:
        out = []
        for tr in self.tool_returns:
            c = tr.get("content")
            if isinstance(c, dict) and c.get("status") not in (None, "success", "complete", "completed"):
                out.append({"tool": tr.get("tool_name"), **c})
            elif isinstance(c, str) and tr.get("tool_name") in AUDIO_TOOLS and "error" in c.lower():
                out.append({"tool": tr.get("tool_name"), "status": "error", "message": c})
        return out


def run_job(client: FlowMusicClient, job_id: str, on_progress: ProgressFn | None = None) -> JobOutcome:
    out = JobOutcome(job_id=job_id)
    emit = on_progress or (lambda kind, data: None)
    for ev in client.stream_job(job_id):
        d = ev.data if isinstance(ev.data, dict) else {}
        if ev.event == "conversation_id":
            out.conversation_id = d.get("id")
            emit("conversation", d)
        elif ev.event == "part":
            part = d.get("part") or {}
            kind = part.get("part_kind")
            status = d.get("status")
            if kind == "tool-call" and status == "final":
                out.tool_calls.append(part)
                emit("tool_call", part)
            elif kind == "tool-return":
                out.tool_returns.append(part)
                emit("tool_return", part)
            elif kind == "text":
                if status == "delta":
                    emit("text_delta", {"delta": d.get("delta", "")})
                elif status == "final":
                    out.text = (out.text + "\n\n" + part.get("content", "")).strip()
                    emit("text", part)
        elif ev.event == "message" and isinstance(d.get("parts"), list):
            # Direct tool-call jobs stream whole messages instead of incremental parts.
            for part in d["parts"]:
                kind = part.get("part_kind")
                if kind == "tool-call":
                    out.tool_calls.append(part)
                    emit("tool_call", part)
                elif kind == "tool-return":
                    out.tool_returns.append(part)
                    emit("tool_return", part)
                elif kind == "text":
                    out.text = (out.text + "\n\n" + part.get("content", "")).strip()
                    emit("text", part)
        elif ev.event == "complete":
            out.completed = True
            emit("complete", d)
        elif ev.event == "generated-title":
            out.title = d.get("title")
        elif ev.event == "suggestion":
            for p in d.get("parts", []):
                if p.get("tool_name") == "synthetic__suggest_actions" and isinstance(p.get("args"), dict):
                    out.suggestions = [v for v in p["args"].values() if isinstance(v, str)]
        elif ev.event == "error":
            msg = d.get("message") or d.get("detail") or str(ev.data)
            raise GenerationFailed(f"Producer error: {msg}")
    return out


def wait_for_clips(
    client: FlowMusicClient,
    refs: list[dict],
    *,
    timeout: float = 600,
    interval: float = 3,
    on_progress: ProgressFn | None = None,
) -> list[dict]:
    """Poll render status until every clip is done; return full clip objects."""
    emit = on_progress or (lambda kind, data: None)
    pending = {r["clip_id"]: r for r in refs}
    errors: list[str] = []
    deadline = time.monotonic() + timeout
    while pending and time.monotonic() < deadline:
        for cid, ref in list(pending.items()):
            op = ref.get("operation_id")
            if op and ref.get("tool") in (None, "audio__create_song", "lyria__generate_song"):
                try:
                    st = client.song_status(op)
                except ApiError:
                    st = None
                if st:
                    status = (st.get("status") or "").lower()
                    if status in ("complete", "completed", "success"):
                        pending.pop(cid)
                        emit("clip_ready", ref)
                    elif status in ("error", "failed", "failure", "cancelled"):
                        pending.pop(cid)
                        errors.append(f"{ref.get('title') or cid}: {st.get('error_type')} {st.get('error_message')}")
                    else:
                        emit("clip_progress", {**ref, "progress": st.get("progress")})
                    continue
            # Fallback for other tools: the clip is ready once it has audio.
            clip = client.get_clips([cid]).get(cid) or {}
            if clip.get("wav_url") or clip.get("audio_url"):
                pending.pop(cid)
                emit("clip_ready", ref)
        if pending:
            time.sleep(interval)
    if pending:
        errors.append(f"timed out waiting for {', '.join(pending)}")
    ids = [r["clip_id"] for r in refs]
    clips_by_id = client.get_clips(ids)
    clips = [clips_by_id[i] for i in ids if i in clips_by_id]
    if errors and not clips:
        _raise_failure("; ".join(errors))
    for c in clips:
        c.setdefault("_errors", [])
    if errors:
        clips[0]["_errors"] = errors
    return clips


def _raise_failure(message: str):
    low = message.lower()
    if any(w in low for w in ("moderat", "policy", "blocked", "safety", "copyright", "flag")):
        raise Blocked(message)
    raise GenerationFailed(message)


LOOP_PROMPT = ("Make it loopable as video game background music: a steady groove from the first bar, "
               "no intro build-up, no ending, no ritardando and no fade-out.")
LOOP_SOUND_PROMPT = "seamless loop, steady groove, no intro, no ending"


def build_prompt(prompt: str, *, lyrics: str | None = None, instrumental: bool = False, loop: bool = False) -> str:
    text = prompt.strip()
    if instrumental:
        text += "\n\nMake it instrumental (no vocals)."
    if loop:
        text += "\n\n" + LOOP_PROMPT
    if lyrics:
        text += "\n\nUse exactly these lyrics, unchanged:\n\n" + lyrics.strip()
    return text


def upload_parts(clip: dict, *, name: str | None = None) -> list[dict]:
    """The synthetic tool-call/return pair the web app sends for an attached upload."""
    call_id = str(uuid.uuid4())
    args: dict[str, Any] = {
        "id": clip["id"],
        "url": clip.get("audio_url") or clip.get("url") or clip.get("wav_url"),
        "name": name or clip.get("title") or "upload",
        "instructions": UPLOAD_AUDIO_INSTRUCTIONS,
    }
    dur = (clip.get("duration") or {}).get("value") if isinstance(clip.get("duration"), dict) else clip.get("duration")
    if dur:
        try:
            args["duration_s"] = float(dur)
        except (TypeError, ValueError):
            pass
    return [
        {"tool_name": "synthetic__upload_audio", "args": args, "tool_call_id": call_id, "part_kind": "tool-call"},
        {
            "tool_name": "synthetic__upload_audio",
            "content": None,
            "tool_call_id": call_id,
            "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "part_kind": "tool-return",
        },
    ]


@dataclass
class GenerationResult:
    conversation_id: str | None
    job_ids: list[str]
    clips: list[dict]
    message: str = ""
    title: str | None = None
    suggestions: list[str] = field(default_factory=list)


def chat(
    client: FlowMusicClient,
    prompt: str,
    *,
    conversation_id: str | None = None,
    model: str = DEFAULT_MODEL,
    lyrics: str | None = None,
    instrumental: bool = False,
    attachments: list[dict] | None = None,
    loop: bool = False,
    wait: bool = True,
    timeout: float = 600,
    on_progress: ProgressFn | None = None,
) -> GenerationResult:
    """Send a message to the co-producer (new or existing conversation)."""
    parts: list[dict] = []
    for clip in attachments or []:
        parts.extend(upload_parts(clip))
    parts.append({"content": build_prompt(prompt, lyrics=lyrics, instrumental=instrumental, loop=loop),
                  "part_kind": "user-prompt"})
    job_id = client.send_message(parts, conversation_id=conversation_id, model=model)
    (on_progress or (lambda k, d: None))("job", {"job_id": job_id})
    if not wait:
        return GenerationResult(conversation_id=conversation_id, job_ids=[job_id], clips=[])
    outcome = run_job(client, job_id, on_progress)
    refs = outcome.clip_refs
    if not refs and outcome.failures:
        _raise_failure("; ".join(str(f.get("message") or f.get("error_message") or f) for f in outcome.failures))
    clips = wait_for_clips(client, refs, timeout=timeout, on_progress=on_progress) if refs else []
    return GenerationResult(
        conversation_id=outcome.conversation_id or conversation_id,
        job_ids=[job_id],
        clips=clips,
        message=outcome.text,
        title=outcome.title,
        suggestions=outcome.suggestions,
    )


def direct_create(
    client: FlowMusicClient,
    sound_prompt: str,
    *,
    count: int = 1,
    title: str | None = None,
    lyrics: str | None = None,
    instrumental: bool = False,
    conversation_id: str | None = None,
    model: str = DEFAULT_MODEL,
    loop: bool = False,
    timeout: float = 600,
    on_progress: ProgressFn | None = None,
) -> GenerationResult:
    """EXPERIMENTAL: call the song tools directly, bypassing the LLM producer.

    Lyria 4 (the compose panel of the web app): ``lyria__write_song_plan`` turns the
    prompt, lyrics and title into a song plan, then ``lyria__generate_song`` renders it.
    Lyria 3.x: ``audio__create_song`` with the prompt verbatim as ``sound_prompt``;
    lyrics are first registered with ``lyrics__register``.
    """
    if count < 1:
        raise UsageError("--count must be >= 1")
    if loop:
        sound_prompt = f"{sound_prompt.rstrip(' .,')}, {LOOP_SOUND_PROMPT}"
    if uses_song_plan(model):
        return _direct_song_plan(client, sound_prompt, count=count, title=title, lyrics=lyrics,
                                 instrumental=instrumental, conversation_id=conversation_id, model=model,
                                 timeout=timeout, on_progress=on_progress)
    lyrics_id = None
    if instrumental and not lyrics:
        lyrics = "[Instrumental]"
    if lyrics:
        job = client.send_tool_call("lyrics__register", {"lyrics": lyrics}, conversation_id=conversation_id,
                                    model=model)
        outcome = run_job(client, job, on_progress)
        conversation_id = outcome.conversation_id or conversation_id
        for tr in outcome.tool_returns:
            c = tr.get("content")
            if isinstance(c, dict) and c.get("lyrics_id"):
                lyrics_id = c["lyrics_id"]
        if not lyrics_id:
            raise GenerationFailed("lyrics__register returned no lyrics_id")
    job_ids, refs = [], []
    for _ in range(count):
        args: dict[str, Any] = {"sound_prompt": sound_prompt}  # the tool rejects a `title` arg
        if lyrics_id:
            args["lyrics_id"] = lyrics_id
        job = client.send_tool_call("audio__create_song", args, conversation_id=conversation_id, model=model)
        job_ids.append(job)
        outcome = run_job(client, job, on_progress)
        conversation_id = outcome.conversation_id or conversation_id
        if not outcome.clip_refs and outcome.failures:
            _raise_failure("; ".join(str(f) for f in outcome.failures))
        refs.extend(outcome.clip_refs)
    clips = wait_for_clips(client, refs, timeout=timeout, on_progress=on_progress) if refs else []
    _set_titles(client, clips, title)
    return GenerationResult(conversation_id=conversation_id, job_ids=job_ids, clips=clips)


def uses_song_plan(model: str) -> bool:
    """Lyria 4 and later generate from a song plan; Lyria 3.x uses ``audio__create_song``."""
    return not model.strip().lower().startswith("lyria 3")


def _set_titles(client: FlowMusicClient, clips: list[dict], title: str | None) -> None:
    if not title:
        return
    for i, clip in enumerate(clips):
        t = title if len(clips) == 1 else f"{title} ({i + 1})"
        if clip.get("title") == t:
            continue
        try:
            client.update_clip(clip["id"], title=t)
            clip["title"] = t
        except ApiError:
            pass


def song_plan_args(sound_prompt: str, *, lyrics: str | None = None, instrumental: bool = False,
                   title: str | None = None) -> dict:
    """``lyria__write_song_plan`` args, as the web app's compose panel builds them."""
    intent = ", ".join(p for p in (sound_prompt.strip(), "instrumental, no vocals" if instrumental else "") if p)
    has_lyrics = bool(lyrics and lyrics.strip()) and not instrumental
    args: dict[str, Any] = {
        "user_intent": intent or ("A song with these lyrics" if has_lyrics else "A new song"),
        "reference_clip_ids": [],
        "region_edits": [],
    }
    if has_lyrics:
        args["lyrics"] = lyrics
    if title and title.strip():
        args["title"] = title.strip()
    return args


def _direct_song_plan(
    client: FlowMusicClient,
    sound_prompt: str,
    *,
    count: int,
    title: str | None,
    lyrics: str | None,
    instrumental: bool,
    conversation_id: str | None,
    model: str,
    timeout: float,
    on_progress: ProgressFn | None,
) -> GenerationResult:
    args = song_plan_args(sound_prompt, lyrics=lyrics, instrumental=instrumental, title=title)
    return _render_plan(client, args, count=count, title=title, conversation_id=conversation_id, model=model,
                        timeout=timeout, on_progress=on_progress)


def _render_plan(
    client: FlowMusicClient,
    plan_args: dict,
    *,
    prompt_strength: float = 1,
    instruction: str | None = None,
    count: int = 1,
    title: str | None = None,
    conversation_id: str | None = None,
    model: str = DEFAULT_MODEL,
    timeout: float = 600,
    on_progress: ProgressFn | None = None,
) -> GenerationResult:
    """``lyria__write_song_plan`` once, then ``lyria__generate_song`` ``count`` times."""
    job = client.send_tool_call("lyria__write_song_plan", plan_args, conversation_id=conversation_id, model=model)
    job_ids = [job]
    outcome = run_job(client, job, on_progress)
    conversation_id = outcome.conversation_id or conversation_id
    plan_id = None
    for tr in outcome.tool_returns:
        c = tr.get("content")
        if isinstance(c, dict) and isinstance(c.get("song_plan_id"), str):
            plan_id = c["song_plan_id"]
    if not plan_id:
        _raise_failure("lyria__write_song_plan returned no song plan: "
                       + ("; ".join(str(f) for f in outcome.failures) or outcome.text or "no details"))
    gen_args: dict[str, Any] = {"song_plan_id": plan_id, "prompt_strength": prompt_strength}
    if instruction:
        gen_args["instruction"] = instruction
    refs: list[dict] = []
    for _ in range(count):  # each take renders the same plan with a fresh seed
        job = client.send_tool_call("lyria__generate_song", dict(gen_args),
                                    conversation_id=conversation_id, model=model)
        job_ids.append(job)
        outcome = run_job(client, job, on_progress)
        conversation_id = outcome.conversation_id or conversation_id
        if not outcome.clip_refs and outcome.failures:
            _raise_failure("; ".join(str(f) for f in outcome.failures))
        refs.extend(outcome.clip_refs)
    clips = wait_for_clips(client, refs, timeout=timeout, on_progress=on_progress) if refs else []
    _set_titles(client, clips, title)
    return GenerationResult(conversation_id=conversation_id, job_ids=job_ids, clips=clips)


# Lyria 4 edits of an existing clip (the web app's Editor: cover / extend / replace section).
EDIT_KINDS = ("cover", "extend", "replace")
EDIT_LABELS = {"cover": "Cover song", "extend": "Extend audio", "replace": "Replace section"}
DEFAULT_COVER_STRENGTH = 0.5
MIN_COVER_STRENGTH = 0.01
DEFAULT_EXTEND_S = 30.0
EXTEND_OVERLAP_S = 2.0  # without an explicit start, an extension re-renders the last 2 s for a smooth join


def clip_duration(clip: dict) -> float | None:
    d = clip.get("duration")
    v = d.get("value") if isinstance(d, dict) else d
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def edit_plan(
    kind: str,
    clip_id: str,
    *,
    duration_s: float | None = None,
    instruction: str | None = None,
    strength: float | None = None,
    extend_s: float | None = None,
    extend_from_s: float | None = None,
    sections: list[tuple[float, float]] | None = None,
    title: str | None = None,
) -> tuple[dict, float]:
    """``(lyria__write_song_plan args, prompt_strength)`` for an edit, as the web Editor builds them."""
    if kind not in EDIT_KINDS:
        raise UsageError(f"Unknown edit kind {kind!r}; use one of {', '.join(EDIT_KINDS)}.")
    instruction = (instruction or "").strip() or None
    strength_out = 1.0
    if kind == "cover":
        s = DEFAULT_COVER_STRENGTH if strength is None else float(strength)
        if not 0 <= s <= 1:
            raise UsageError("--strength must be between 0 and 1.")
        strength_out = max(s, MIN_COVER_STRENGTH)
        regions: list[dict] = []
    elif kind == "extend":
        length = DEFAULT_EXTEND_S if extend_s is None else float(extend_s)
        if length <= 0:
            raise UsageError("--seconds must be > 0.")
        start = extend_from_s
        if start is None:
            if duration_s is None:
                raise UsageError("The clip's duration is unknown; pass --from.")
            start = max(0.0, duration_s - EXTEND_OVERLAP_S)
        if start < 0:
            raise UsageError("--from must be >= 0.")
        regions = [{"start_s": float(start), "end_s": float(start) + length}]
    else:
        if not sections:
            raise UsageError("replace needs at least one --section START-END.")
        regions = []
        for a, b in sorted(sections):
            if a < 0 or b <= a:
                raise UsageError(f"Invalid section {a}-{b}: start must be >= 0 and before the end.")
            if duration_s is not None and a >= duration_s:
                raise UsageError(f"Section {a}-{b} starts after the end of the clip ({duration_s:.1f} s).")
            regions.append({"start_s": float(a), "end_s": float(b)})
    args: dict[str, Any] = {
        "user_intent": instruction or EDIT_LABELS[kind],
        "reference_clip_ids": [clip_id],
        "region_edits": regions,
    }
    if title and title.strip():
        args["title"] = title.strip()
    return args, strength_out


def edit_song(
    client: FlowMusicClient,
    clip: dict,
    kind: str,
    *,
    instruction: str | None = None,
    strength: float | None = None,
    extend_s: float | None = None,
    extend_from_s: float | None = None,
    sections: list[tuple[float, float]] | None = None,
    title: str | None = None,
    count: int = 1,
    conversation_id: str | None = None,
    model: str = DEFAULT_MODEL,
    timeout: float = 600,
    on_progress: ProgressFn | None = None,
) -> GenerationResult:
    """Cover, extend or replace sections of an existing clip with Lyria 4.

    The edit goes into the clip's own conversation unless ``conversation_id`` is given.
    """
    if count < 1:
        raise UsageError("--count must be >= 1")
    if not uses_song_plan(model):
        raise UsageError(f"Cover/extend/replace need Lyria 4 or later, not {model!r}.")
    plan_args, prompt_strength = edit_plan(
        kind, clip["id"], duration_s=clip_duration(clip), instruction=instruction, strength=strength,
        extend_s=extend_s, extend_from_s=extend_from_s, sections=sections, title=title)
    conv = conversation_id or (clip.get("operation") or {}).get("conversation_id")
    return _render_plan(client, plan_args, prompt_strength=prompt_strength,
                        instruction=(instruction or "").strip() or None, count=count, title=title,
                        conversation_id=conv, model=model, timeout=timeout, on_progress=on_progress)


def parse_time(value: str) -> float:
    """``75``, ``75.5``, ``1:15`` or ``1:02:03`` → seconds."""
    text = str(value).strip()
    try:
        parts = [float(p) for p in text.split(":")]
    except ValueError:
        raise UsageError(f"Invalid time {value!r}; use seconds (75) or m:ss (1:15).") from None
    if not parts or len(parts) > 3 or any(p < 0 for p in parts):
        raise UsageError(f"Invalid time {value!r}; use seconds (75) or m:ss (1:15).")
    secs = 0.0
    for p in parts:
        secs = secs * 60 + p
    return secs


def parse_section(value: str) -> tuple[float, float]:
    """``1:00-1:15`` or ``60-75`` → ``(60.0, 75.0)``."""
    a, sep, b = str(value).partition("-")
    if not sep:
        raise UsageError(f"Invalid section {value!r}; use START-END, e.g. 1:00-1:15.")
    return parse_time(a), parse_time(b)


def upload_audio(
    client: FlowMusicClient,
    path,
    *,
    remove_vocals: bool = False,
    timeout: float = 300,
    on_progress: ProgressFn | None = None,
) -> dict:
    """Upload an audio file the way the web app does; returns ``{clip_id, url, ...}``."""
    emit = on_progress or (lambda k, d: None)
    up = client.upload_audio(path)
    clip_id, op_id = up.get("clip_id"), up.get("operation_id")
    if not clip_id or not op_id:
        raise ApiError(f"Unexpected upload response: {up}")
    emit("upload_checking", {"clip_id": clip_id})
    deadline = time.monotonic() + timeout
    st: dict = {}
    while time.monotonic() < deadline:
        st = client.upload_check_status(clip_id, op_id) or {}
        if st.get("status") != "pending":
            break
        time.sleep(2)
    if st.get("status") != "complete":
        raise GenerationFailed(f"Upload check did not complete: {st or 'timeout'}")
    decision = st.get("decision") or "allowed"
    reason = st.get("reason")
    if decision == "allowed":
        res = client.confirm_upload(clip_id, op_id)
    elif decision == "requires_vocal_removal" or (st.get("has_vocals") and remove_vocals):
        # Observed decisions: "allowed", "requires_vocal_removal", "blocked" (e.g. vocals
        # in a region where vocal uploads are restricted: there removal is refused too).
        if not remove_vocals:
            raise Blocked(f"This track can only be used without vocals ({reason or 'vocals detected'}).",
                          hint="Re-run with --remove-vocals.")
        emit("removing_vocals", {"clip_id": clip_id})
        try:
            res = client.remove_vocals(clip_id, op_id)
        except (NoAccess, ApiError) as e:
            raise Blocked(f"Vocal removal was refused: {e.detail}",
                          hint="Vocal uploads/removal aren't available for your account or region; "
                               "upload an instrumental instead.") from e
    else:
        hint = "Upload an instrumental (no vocals) instead." if st.get("has_vocals") else None
        if st.get("has_cid_match"):
            hint = "The track matched existing copyrighted content."
        raise Blocked(f"Upload rejected: {reason or decision}", hint=hint)
    return {"clip_id": res.get("clip_id") or clip_id, "url": res.get("url"), "check": st}
