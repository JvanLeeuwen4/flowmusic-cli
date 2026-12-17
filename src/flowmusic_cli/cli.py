"""``fmusic`` command-line interface."""

from __future__ import annotations

import functools
import sys
from pathlib import Path

import click
from rich.table import Table

from flowmusic_cli import __version__
from flowmusic_cli.api import generate as gen
from flowmusic_cli.api.client import FlowMusicClient
from flowmusic_cli.api.download import download_clip, output_dir_for, save_stems
from flowmusic_cli.auth.session import SessionStore, session_from_any
from flowmusic_cli.auth.supabase import refresh_session
from flowmusic_cli.config import DEFAULT_MODEL, Settings, load_settings
from flowmusic_cli.errors import FmusicError, NotLoggedIn, UsageError
from flowmusic_cli.output import emit_error_json, emit_json, err, fmt_duration, out, print_error


class Ctx:
    def __init__(self, settings: Settings, json_mode: bool, profile: str):
        self.settings = settings
        self.json = json_mode
        self.profile = profile

    def client(self) -> FlowMusicClient:
        return FlowMusicClient(self.settings, self.profile)

    def store(self) -> SessionStore:
        return SessionStore(self.settings.profile_dir(self.profile))

    def say(self, msg: str) -> None:
        if not self.json:
            err.print(msg)


def handle_errors(fn):
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        ctx: Ctx = click.get_current_context().find_object(Ctx)
        try:
            return fn(*args, **kwargs)
        except FmusicError as e:
            if ctx and ctx.json:
                emit_error_json(e)
            else:
                print_error(e)
            sys.exit(e.exit_code)
        except KeyboardInterrupt:
            err.print("[yellow]Interrupted.[/]")
            sys.exit(130)

    return wrapper


pass_ctx = click.make_pass_decorator(Ctx)


@click.group(context_settings={"help_option_names": ["-h", "--help"]})
@click.option("--json", "json_mode", is_flag=True, help="Machine-readable JSON on stdout.")
@click.option("--profile", "-p", default=None, envvar="FMUSIC_PROFILE", help="Account profile name.")
@click.version_option(__version__, prog_name="fmusic")
@click.pass_context
def main(cctx: click.Context, json_mode: bool, profile: str | None):
    """Unofficial CLI for Google Flow Music (flowmusic.app, Lyria).

    Not affiliated with or endorsed by Google. Uses your own account and
    subscription; respect the Flow Music terms of service.
    """
    settings = load_settings(profile)
    cctx.obj = Ctx(settings, json_mode, settings.profile)


# --------------------------------------------------------------------- auth
@main.group()
def auth():
    """Sign in, inspect and manage the saved session."""


def _account_summary(c: FlowMusicClient) -> dict:
    s = c.tokens.session
    info = {"profile": c.store.dir.name, "email": s.email, "user_id": s.user_id}
    try:
        info["subscription"] = (c.subscription() or {}).get("data")
    except FmusicError as e:
        info["subscription_error"] = e.detail
    try:
        info["access_granted"] = (c.access_granted() or {}).get("access_granted")
    except FmusicError:
        pass
    try:
        info["credits"] = (c.credits() or {}).get("data")
    except FmusicError:
        pass
    return info


@auth.command("login")
@click.option("--timeout", default=300, show_default=True, help="Seconds to wait for sign-in.")
@click.option("--browser", type=click.Choice(["auto", "chrome", "msedge", "chromium"]), default="auto",
              show_default=True, help="Browser to open for sign-in.")
@pass_ctx
@handle_errors
def auth_login(ctx: Ctx, timeout: int, browser: str):
    """Open a browser window once to sign in with Google."""
    from flowmusic_cli.auth.browser_login import browser_login

    store = ctx.store()

    def validate(session):
        # Exchange immediately: proves the refresh token works and gives the CLI
        # its own fresh token pair.
        fresh = refresh_session(ctx.settings, session.refresh_token)
        if not fresh.user:
            fresh.user = session.user
        return fresh

    session = browser_login(
        ctx.settings.site_url,
        store.dir / "browser",
        timeout=timeout,
        channel=None if browser == "chromium" else browser,
        on_status=ctx.say,
        validate=validate,
    )
    store.save(session)
    with ctx.client() as c:
        info = _account_summary(c)
    if ctx.json:
        emit_json(info)
    else:
        sub = info.get("subscription") or {}
        err.print(f"[green]✓ Logged in[/] as [bold]{info.get('email')}[/] "
                  f"(tier: {sub.get('subscription_tier', '?')}, profile: {ctx.profile})")


@auth.command("status")
@pass_ctx
@handle_errors
def auth_status(ctx: Ctx):
    """Show who is logged in, subscription and credits (exit 0 = OK)."""
    with ctx.client() as c:
        c.tokens.access_token()  # refreshes if needed; raises if not logged in
        info = _account_summary(c)
    if ctx.json:
        emit_json(info)
        return
    sub = info.get("subscription") or {}
    cr = info.get("credits") or {}
    out.print(f"[green]✓[/] {info.get('email')}  profile=[bold]{ctx.profile}[/]")
    out.print(f"  subscription: {sub.get('type', '?')} / {sub.get('subscription_tier', '?')}")
    out.print(f"  access granted: {info.get('access_granted')}")
    if cr:
        out.print(f"  credits: {cr.get('credits_remaining'):g}")


@auth.command("refresh")
@pass_ctx
@handle_errors
def auth_refresh(ctx: Ctx):
    """Force a token refresh."""
    with ctx.client() as c:
        c.tokens.access_token(force_refresh=True)
        exp = c.tokens.session.expires_at
    ctx.json and emit_json({"expires_at": exp}) or ctx.say("[green]✓ Token refreshed.[/]")


@auth.command("logout")
@click.option("--browser-profile", is_flag=True, help="Also delete the saved browser profile.")
@pass_ctx
@handle_errors
def auth_logout(ctx: Ctx, browser_profile: bool):
    """Forget the saved session for this profile."""
    import shutil

    store = ctx.store()
    removed = store.delete()
    if browser_profile and (store.dir / "browser").exists():
        shutil.rmtree(store.dir / "browser", ignore_errors=True)
    ctx.json and emit_json({"removed": removed}) or ctx.say(
        "[green]✓ Logged out.[/]" if removed else "Nothing to remove.")


@auth.command("import")
@click.argument("value", required=False)
@pass_ctx
@handle_errors
def auth_import(ctx: Ctx, value: str | None):
    """Import a session without Playwright.

    VALUE (or stdin) may be the session JSON, the ``base64-...`` value of the
    ``sb-sb-auth-token`` cookie(s), or a full Cookie header copied from your
    browser's dev tools while logged in on flowmusic.app.
    """
    text = value if value and value != "-" else sys.stdin.read()
    session = session_from_any(text)
    fresh = refresh_session(ctx.settings, session.refresh_token)
    if not fresh.user:
        fresh.user = session.user
    ctx.store().save(fresh)
    ctx.json and emit_json({"email": fresh.email}) or ctx.say(f"[green]✓ Imported session for {fresh.email}[/]")


# ------------------------------------------------------------------ account
@main.command()
@pass_ctx
@handle_errors
def credits(ctx: Ctx):
    """Show remaining credits."""
    with ctx.client() as c:
        data = c.credits()
    if ctx.json:
        emit_json(data)
        return
    d = data.get("data") or {}
    out.print(f"credits remaining: [bold]{d.get('credits_remaining', 0):g}[/]")
    for t in (data.get("add_token_transactions") or [])[:5]:
        out.print(f"  [dim]{t.get('created_at', '')[:10]}  +{t.get('credits')}  {t.get('type')}[/]")


@main.command()
@pass_ctx
@handle_errors
def models(ctx: Ctx):
    """List available music models."""
    with ctx.client() as c:
        ms = c.models()
    if ctx.json:
        emit_json(ms)
        return
    for m in ms:
        star = "*" if m.get("is_default") else " "
        out.print(f"{star} [bold]{m.get('public_name')}[/]  [dim]{m.get('description')}[/]")


# --------------------------------------------------------------- generation
def _progress_printer(ctx: Ctx):
    takes = {"n": 0}

    def on(kind: str, data: dict):
        if ctx.json:
            return
        if kind == "job":
            err.print(f"[dim]job {data['job_id']}[/]")
        elif kind == "conversation":
            err.print(f"[dim]conversation {data.get('id')}[/]")
        elif kind == "tool_call":
            name = data.get("tool_name", "")
            if name in gen.AUDIO_TOOLS:
                takes["n"] += 1
                sp = (data.get("args") or {}).get("sound_prompt") or ""
                err.print(f"[cyan]♪ take {takes['n']}[/] ({name}) {sp}")
            elif not name.startswith("synthetic__"):
                err.print(f"[dim]· {name}[/]")
        elif kind == "tool_return":
            c = data.get("content")
            if isinstance(c, dict):
                eta = c.get("estimated_time")
                outs = [c] if c.get("clip_id") else [o for o in c.get("clip_outputs") or [] if isinstance(o, dict)]
                for o in outs:
                    err.print(f"  [green]queued[/] “{o.get('title')}” {o.get('clip_id')}"
                              + (f" (~{int(eta)}s)" if eta else ""))
        elif kind == "clip_ready":
            err.print(f"  [green]✓ rendered[/] “{data.get('title')}”")
        elif kind == "text":
            content = (data.get("content") or "").strip()
            if content:
                err.print(f"[magenta]producer:[/] {content}")

    return on


def _say_loop(ctx: Ctx, info: dict) -> None:
    color = {"good": "green", "ok": "yellow"}.get(info["quality"], "red")
    ctx.say(f"  [cyan]⟳ loop[/] {fmt_duration(info['start_s'])} → {fmt_duration(info['end_s'])} "
            f"(length {info['length_s']:.1f}s, similarity {info['similarity']:.2f} [{color}]{info['quality']}[/])")
    if info["quality"] == "poor":
        err.print("  [yellow]warning:[/] the loop seam may be audible; try another take or "
                  "generate again with --loop.")


def _download_all(ctx: Ctx, clips: list[dict], out_opt: str | None, fmt: str, cover: bool,
                  loop_format: str | None = None) -> list[dict]:
    formats = ("wav", "m4a") if fmt == "both" else (fmt,)
    base = Path(out_opt).expanduser() if out_opt else ctx.settings.output_dir
    target = output_dir_for(base, explicit=bool(out_opt))
    results = []
    for clip in clips:
        r = download_clip(clip, target, formats=formats, cover=cover, loop=loop_format)
        results.append(r)
        ctx.say(f"[green]⬇[/] {r['files'][0]}")
        if r["metadata"].get("loop"):
            _say_loop(ctx, r["metadata"]["loop"])
            for f in r["files"]:
                if "_loop." in f:
                    ctx.say(f"[green]⬇[/] {f}")
    return results


def _loop_format(loop: bool, loop_format: str) -> str | None:
    """Check the [game] extra up front, so nobody spends credits and then hits a missing dependency."""
    if not loop:
        return None
    from flowmusic_cli.audio.deps import require_game_deps

    require_game_deps()
    return loop_format


def _read_lyrics(lyrics: str | None) -> str | None:
    if not lyrics:
        return None
    if lyrics == "-":
        return sys.stdin.read()
    p = Path(lyrics).expanduser()
    return p.read_text("utf-8") if p.exists() else lyrics


def _resolve_attachment(ctx: Ctx, c: FlowMusicClient, ref: str, remove_vocals: bool, on) -> dict:
    p = Path(ref).expanduser()
    if p.exists():
        ctx.say(f"[dim]uploading {p.name}…[/]")
        up = gen.upload_audio(c, p, remove_vocals=remove_vocals, on_progress=on)
        clip = c.get_clips([up["clip_id"]]).get(up["clip_id"]) or {"id": up["clip_id"]}
        clip.setdefault("audio_url", up.get("url"))
        clip.setdefault("title", p.stem)
        return clip
    return c.get_clip(ref)


def _result_payload(res: gen.GenerationResult, downloads: list[dict] | None) -> dict:
    from flowmusic_cli.api.download import clip_metadata

    if downloads:
        clips_out = [{**d["metadata"], "files": d["files"]} for d in downloads]
    else:
        clips_out = [clip_metadata(c) for c in res.clips]
    return {
        "conversation_id": res.conversation_id,
        "job_ids": res.job_ids,
        "title": res.title,
        "message": res.message,
        "suggestions": res.suggestions,
        "clips": clips_out,
    }


def _print_result(ctx: Ctx, res: gen.GenerationResult, downloads: list[dict] | None):
    if ctx.json:
        emit_json(_result_payload(res, downloads))
        return
    if not res.clips:
        if res.job_ids and not res.message:
            out.print(f"job: {res.job_ids[0]}  conversation: {res.conversation_id or '(new)'}")
        else:
            out.print("[yellow]No audio was produced[/] (the producer may be asking a question).")
    for c in res.clips:
        dur = (c.get("duration") or {}).get("value") if isinstance(c.get("duration"), dict) else None
        out.print(f"[bold]{c.get('title')}[/]  {fmt_duration(dur)}  [dim]{c.get('id')}[/]")
    if res.conversation_id:
        out.print(f"[dim]continue with: fmusic chat {res.conversation_id} \"…\"[/]")
    if res.suggestions:
        out.print("[dim]suggestions: " + " · ".join(res.suggestions) + "[/]")


def _apply(f, options):
    # click shows the last-applied option first, so apply in reverse to keep this order in --help
    for opt in reversed(options):
        f = opt(f)
    return f


def download_options(f):
    return _apply(f, [
        click.option("--out", "-o", "out_opt", type=click.Path(file_okay=False),
                     help="Output directory (default: Music/flowmusic-cli/<date>)."),
        click.option("--format", "fmt", type=click.Choice(["wav", "m4a", "both"]), default="wav",
                     show_default=True, help="Audio format to download."),
        click.option("--cover", is_flag=True, help="Also download the cover image."),
        click.option("--no-download", is_flag=True, help="Don't download, just print the clips."),
        click.option("--loop", is_flag=True,
                     help="Game music: ask for a loopable song and also write a seamless <name>_loop file "
                          "(needs the [game] extra)."),
        click.option("--loop-format", type=click.Choice(["ogg", "wav", "both"]), default="ogg", show_default=True,
                     help="Format of the loop file."),
    ])


def gen_options(f):
    return _apply(f, [
        click.option("--lyrics", "-l", help="Lyrics text, a file path, or '-' for stdin."),
        click.option("--instrumental", is_flag=True, help="Ask for an instrumental (no vocals)."),
        click.option("--audio", "-a", "audio", multiple=True,
                     help="Attach an audio file (uploads it) or an existing clip id. Repeatable."),
        click.option("--remove-vocals", is_flag=True, help="Strip vocals from uploads that require it."),
        click.option("--model", "-m", default=DEFAULT_MODEL, show_default=True, help="See `fmusic models`."),
        click.option("--no-wait", is_flag=True, help="Submit and return immediately."),
        click.option("--timeout", default=600, show_default=True, help="Max seconds to wait for audio."),
    ])


@main.command()
@click.argument("prompt")
@gen_options
@download_options
@click.option("--direct", is_flag=True, help="EXPERIMENTAL: skip the LLM producer and call the song tools directly.")
@click.option("--count", "-n", default=1, show_default=True, help="Number of takes (only with --direct).")
@click.option("--title", help="Song title (only with --direct).")
@pass_ctx
@handle_errors
def generate(ctx: Ctx, prompt, lyrics, instrumental, model, audio, remove_vocals, no_wait, timeout,
             out_opt, fmt, cover, no_download, loop, loop_format, direct, count, title):
    """Generate a song from a PROMPT and download it.

    \b
    Examples:
      fmusic generate "dreamy synthwave, female vocals, 100 bpm"
      fmusic generate "folk ballad about the sea" --lyrics lyrics.txt
      fmusic generate "turn this into a jazz trio" --audio demo.mp3
      fmusic generate "cozy pixel-art village theme" --instrumental --loop
    """
    lf = _loop_format(loop, loop_format)
    lyr = _read_lyrics(lyrics)
    on = _progress_printer(ctx)
    with ctx.client() as c:
        if direct:
            if audio:
                raise UsageError("--audio is not supported with --direct.")
            res = gen.direct_create(c, prompt, count=count, title=title, lyrics=lyr, instrumental=instrumental,
                                    model=model, loop=loop, timeout=timeout, on_progress=on)
        else:
            if count != 1 or title:
                raise UsageError("--count/--title only apply with --direct (the producer decides in chat mode).")
            attachments = [_resolve_attachment(ctx, c, a, remove_vocals, on) for a in audio]
            res = gen.chat(c, prompt, model=model, lyrics=lyr, instrumental=instrumental, attachments=attachments,
                           loop=loop, wait=not no_wait, timeout=timeout, on_progress=on)
        downloads = None if (no_download or no_wait or not res.clips) else _download_all(
            ctx, res.clips, out_opt, fmt, cover, lf)
    _print_result(ctx, res, downloads)


@main.command("chat")
@click.argument("conversation_id")
@click.argument("message")
@gen_options
@download_options
@pass_ctx
@handle_errors
def chat_cmd(ctx: Ctx, conversation_id, message, lyrics, instrumental, model, audio, remove_vocals, no_wait,
             timeout, out_opt, fmt, cover, no_download, loop, loop_format):
    """Continue a conversation: tweak, extend, remix ("make it faster", "add a bridge")."""
    lf = _loop_format(loop, loop_format)
    on = _progress_printer(ctx)
    with ctx.client() as c:
        attachments = [_resolve_attachment(ctx, c, a, remove_vocals, on) for a in audio]
        res = gen.chat(c, message, conversation_id=conversation_id, model=model, lyrics=_read_lyrics(lyrics),
                       instrumental=instrumental, attachments=attachments, loop=loop, wait=not no_wait,
                       timeout=timeout, on_progress=on)
        downloads = None if (no_download or no_wait or not res.clips) else _download_all(
            ctx, res.clips, out_opt, fmt, cover, lf)
    _print_result(ctx, res, downloads)


# --------------------------------------------------------------------- edit
@main.group()
def edit():
    """Lyria 4 edits of an existing clip: cover, extend, replace a section."""


def edit_options(f):
    return _apply(f, [
        click.option("--instruction", "-i", help="What to change, e.g. 'as a jazz trio' or 'add a guitar solo'."),
        click.option("--title", help="Title for the new clip(s)."),
        click.option("--count", "-n", default=1, show_default=True, help="Number of takes."),
        click.option("--model", "-m", default=DEFAULT_MODEL, show_default=True,
                     help="Song-plan model (Lyria 4 or later)."),
        click.option("--conversation", "conversation_id",
                     help="Conversation to add the edit to (default: the clip's own)."),
        click.option("--timeout", default=600, show_default=True, help="Max seconds to wait for audio."),
        click.option("--out", "-o", "out_opt", type=click.Path(file_okay=False),
                     help="Output directory (default: Music/flowmusic-cli/<date>)."),
        click.option("--format", "fmt", type=click.Choice(["wav", "m4a", "both"]), default="wav",
                     show_default=True, help="Audio format to download."),
        click.option("--no-download", is_flag=True, help="Don't download, just print the clips."),
    ])


def _run_edit(ctx: Ctx, clip_id: str, kind: str, opts: dict, **kw) -> None:
    on = _progress_printer(ctx)
    with ctx.client() as c:
        clip = c.get_clip(clip_id)
        res = gen.edit_song(c, clip, kind, instruction=opts["instruction"], title=opts["title"],
                            count=opts["count"], model=opts["model"], conversation_id=opts["conversation_id"],
                            timeout=opts["timeout"], on_progress=on, **kw)
        downloads = None if (opts["no_download"] or not res.clips) else _download_all(
            ctx, res.clips, opts["out_opt"], opts["fmt"], False)
    _print_result(ctx, res, downloads)


@edit.command("cover")
@click.argument("clip_id")
@click.option("--strength", type=float, default=gen.DEFAULT_COVER_STRENGTH, show_default=True,
              help="How far the cover may move from the original (0-1; higher = freer).")
@edit_options
@pass_ctx
@handle_errors
def edit_cover(ctx: Ctx, clip_id, strength, **opts):
    """Re-make a whole clip in another style, keeping the song.

    \b
    Examples:
      fmusic edit cover <clip_id> -i "as a bossa nova trio"
      fmusic edit cover <clip_id> -i "8-bit chiptune" --strength 0.8 -n 2
    """
    _run_edit(ctx, clip_id, "cover", opts, strength=strength)


@edit.command("extend")
@click.argument("clip_id")
@click.option("--seconds", "-s", type=float, default=gen.DEFAULT_EXTEND_S, show_default=True,
              help="How much to add.")
@click.option("--from", "from_", metavar="TIME",
              help="Where the new part starts (seconds or m:ss; default: 2 s before the end).")
@edit_options
@pass_ctx
@handle_errors
def edit_extend(ctx: Ctx, clip_id, seconds, from_, **opts):
    """Make a clip longer (continue it, or re-do it from a point on).

    \b
    Examples:
      fmusic edit extend <clip_id> --seconds 60
      fmusic edit extend <clip_id> --from 1:30 --seconds 45 -i "build to a big final chorus"
    """
    _run_edit(ctx, clip_id, "extend", opts, extend_s=seconds,
              extend_from_s=gen.parse_time(from_) if from_ else None)


@edit.command("replace")
@click.argument("clip_id")
@click.option("--section", "sections", multiple=True, required=True, metavar="START-END",
              help="Part to re-make, e.g. 1:00-1:15 or 60-75. Repeatable.")
@edit_options
@pass_ctx
@handle_errors
def edit_replace(ctx: Ctx, clip_id, sections, **opts):
    """Re-make one or more sections of a clip and keep the rest.

    \b
    Examples:
      fmusic edit replace <clip_id> --section 0:45-1:05 -i "a guitar solo here"
      fmusic edit replace <clip_id> --section 0:00-0:10 --section 2:30-2:45
    """
    _run_edit(ctx, clip_id, "replace", opts, sections=[gen.parse_section(s) for s in sections])


# -------------------------------------------------------------------- clips
@main.group()
def clips():
    """Browse, download and manage your songs."""


def _clip_row(c: dict) -> tuple:
    dur = (c.get("duration") or {}).get("value") if isinstance(c.get("duration"), dict) else None
    return (c.get("id", ""), c.get("title") or "", fmt_duration(dur), (c.get("op_type") or "").split("__")[-1],
            (c.get("created_at") or "")[:10])


@clips.command("list")
@click.option("--limit", default=20, show_default=True)
@click.option("--offset", default=0, show_default=True)
@pass_ctx
@handle_errors
def clips_list(ctx: Ctx, limit, offset):
    """List your clips, newest first."""
    with ctx.client() as c:
        items = c.my_clips(limit=limit, offset=offset)
    if ctx.json:
        emit_json(items)
        return
    # ids must stay whole (users copy them); the title gets whatever width is left.
    show_type = out.width >= 100
    title_w = max(10, out.width - 36 - 5 - 10 - (14 if show_type else 0) - 8)
    t = Table(box=None, header_style="dim", pad_edge=False)
    t.add_column("id", no_wrap=True, width=36)
    t.add_column("title", no_wrap=True, width=title_w, overflow="ellipsis")
    t.add_column("len", no_wrap=True, width=5)
    if show_type:
        t.add_column("type", no_wrap=True, width=12, overflow="ellipsis")
    t.add_column("created", no_wrap=True, width=10)
    for item in items:
        row = list(_clip_row(item))
        if not show_type:
            row.pop(3)
        t.add_row(*row)
    out.print(t)


@clips.command("show")
@click.argument("clip_id")
@pass_ctx
@handle_errors
def clips_show(ctx: Ctx, clip_id):
    """Show a clip's metadata (prompt, lyrics, URLs)."""
    from flowmusic_cli.api.download import clip_metadata

    with ctx.client() as c:
        clip = c.get_clip(clip_id)
    meta = clip_metadata(clip)
    if ctx.json:
        emit_json(meta)
        return
    for k, v in meta.items():
        if v is not None:
            out.print(f"[dim]{k:>15}[/]  {v}")


@clips.command("download")
@click.argument("clip_ids", nargs=-1, required=True)
@click.option("--out", "-o", "out_opt", type=click.Path(file_okay=False))
@click.option("--format", "fmt", type=click.Choice(["wav", "m4a", "both"]), default="wav", show_default=True)
@click.option("--cover", is_flag=True)
@click.option("--loop", is_flag=True, help="Also write a seamless <name>_loop file (needs the [game] extra).")
@click.option("--loop-format", type=click.Choice(["ogg", "wav", "both"]), default="ogg", show_default=True)
@pass_ctx
@handle_errors
def clips_download(ctx: Ctx, clip_ids, out_opt, fmt, cover, loop, loop_format):
    """Download one or more clips by id."""
    lf = _loop_format(loop, loop_format)
    with ctx.client() as c:
        found = c.get_clips(list(clip_ids))
    missing = [i for i in clip_ids if i not in found]
    if missing:
        raise UsageError(f"Clip(s) not found: {', '.join(missing)}")
    res = _download_all(ctx, [found[i] for i in clip_ids], out_opt, fmt, cover, lf)
    if ctx.json:
        emit_json(res)


@main.command("loop")
@click.argument("source")
@click.option("--out", "-o", "out_opt", type=click.Path(file_okay=False),
              help="Output directory (default: next to FILE, or Music/flowmusic-cli/<date> for a clip id).")
@click.option("--loop-format", type=click.Choice(["ogg", "wav", "both"]), default="ogg", show_default=True)
@pass_ctx
@handle_errors
def loop_cmd(ctx: Ctx, source, out_opt, loop_format):
    """Make a seamless game loop from an audio FILE or an existing CLIP_ID (no credits).

    Writes <name>_loop.ogg (or .wav), which loops cleanly with "loop" on in any engine, and stores the
    loop points in a WAV source as a smpl chunk (Godot: Loop Mode "Detect From WAV").

    \b
    Examples:
      fmusic loop 467c790b-e6f5-4504-8db7-bb707652e858
      fmusic loop theme.wav --loop-format both -o assets/music
    """
    _loop_format(True, loop_format)
    from flowmusic_cli.audio.make import make_loop_files, resolve_source

    p = resolve_source(source)
    if p:
        target = Path(out_opt).expanduser() if out_opt else p.parent
        info = make_loop_files(p, target, p.stem, loop_format)
        if ctx.json:
            emit_json(info)
            return
        _say_loop(ctx, info)
        for f in info["files"]:
            out.print(f"[green]⬇[/] {f}")
        return
    with ctx.client() as c:
        clip = c.get_clip(source)
    res = _download_all(ctx, [clip], out_opt, "wav", False, loop_format)
    if ctx.json:
        emit_json({**res[0]["metadata"], "files": res[0]["files"]})


@clips.command("rename")
@click.argument("clip_id")
@click.argument("title")
@pass_ctx
@handle_errors
def clips_rename(ctx: Ctx, clip_id, title):
    """Rename a clip."""
    with ctx.client() as c:
        res = c.update_clip(clip_id, title=title)
    ctx.json and emit_json(res) or ctx.say(f"[green]✓[/] renamed to “{title}”")


@clips.command("delete")
@click.argument("clip_ids", nargs=-1, required=True)
@click.option("--yes", "-y", is_flag=True, help="Don't ask for confirmation.")
@pass_ctx
@handle_errors
def clips_delete(ctx: Ctx, clip_ids, yes):
    """Delete clips."""
    if not yes and not ctx.json:
        click.confirm(f"Delete {len(clip_ids)} clip(s)?", abort=True, err=True)
    elif not yes:
        raise UsageError("Pass --yes to delete in --json mode.")
    with ctx.client() as c:
        res = c.delete_clips(list(clip_ids))
    ctx.json and emit_json(res) or ctx.say(f"[green]✓[/] deleted {len(clip_ids)} clip(s)")


@main.command()
@click.argument("clip_id")
@click.option("--out", "-o", "out_opt", type=click.Path(file_okay=False))
@pass_ctx
@handle_errors
def stems(ctx: Ctx, clip_id, out_opt):
    """Split a clip into stems (vocals, drums, bass, other) and save them."""
    with ctx.client() as c:
        clip = c.get_clip(clip_id)
        ctx.say("[dim]splitting stems (can take a minute)…[/]")
        data = c.stems(clip_id)
    base = Path(out_opt).expanduser() if out_opt else ctx.settings.output_dir
    files = save_stems(clip, data, output_dir_for(base, explicit=bool(out_opt)))
    if ctx.json:
        emit_json({"clip_id": clip_id, "files": files})
    else:
        for f in files:
            out.print(f"[green]⬇[/] {f}")


@main.command()
@click.argument("file", type=click.Path(exists=True, dir_okay=False))
@click.option("--remove-vocals", is_flag=True, help="Strip vocals if the track requires it.")
@pass_ctx
@handle_errors
def upload(ctx: Ctx, file, remove_vocals):
    """Upload an audio file (max 4 min / 40 MB) to use with --audio CLIP_ID."""
    with ctx.client() as c:
        res = gen.upload_audio(c, Path(file), remove_vocals=remove_vocals,
                               on_progress=lambda k, d: ctx.say(f"[dim]{k.replace('_', ' ')}…[/]"))
    if ctx.json:
        emit_json(res)
    else:
        out.print(f"[green]✓ uploaded[/] clip id: [bold]{res['clip_id']}[/]")
        out.print(f"[dim]use it: fmusic generate \"remix this as lo-fi\" --audio {res['clip_id']}[/]")


# ------------------------------------------------------------ conversations
@main.group()
def conversations():
    """List and inspect co-producer conversations."""


@conversations.command("list")
@click.option("--limit", default=20, show_default=True)
@pass_ctx
@handle_errors
def conv_list(ctx: Ctx, limit):
    with ctx.client() as c:
        items = c.list_conversations(limit=limit)
    if ctx.json:
        emit_json(items)
        return
    for i in items:
        out.print(f"{i['id']}  {(i.get('created_at') or '')[:16].replace('T', ' ')}  {i.get('title') or ''}")


@conversations.command("show")
@click.argument("conversation_id")
@pass_ctx
@handle_errors
def conv_show(ctx: Ctx, conversation_id):
    """Print the transcript and the clips made in a conversation."""
    with ctx.client() as c:
        conv = c.get_conversation(conversation_id)
    if ctx.json:
        emit_json(conv)
        return
    out.print(f"[bold]{conv.get('title') or conversation_id}[/]")
    for m in conv.get("messages", []):
        for p in m.get("parts", []):
            k = p.get("part_kind")
            if k == "user-prompt" and "<ui-hidden>" not in str(p.get("content")):
                out.print(f"[cyan]you:[/] {p.get('content')}")
            elif k == "text":
                out.print(f"[magenta]producer:[/] {p.get('content')}")
            elif k == "tool-return" and isinstance(p.get("content"), dict):
                c = p["content"]
                for o in ([c] if c.get("clip_id") else c.get("clip_outputs") or []):
                    if isinstance(o, dict) and o.get("clip_id"):
                        out.print(f"  [green]♪[/] {o.get('title')}  [dim]{o['clip_id']}[/]")


# ---------------------------------------------------------------------- mcp
@main.group()
def mcp():
    """Run fmusic as an MCP server for AI agents."""


@mcp.command("run")
@pass_ctx
def mcp_run(ctx: Ctx):
    """Start the MCP server on stdio."""
    from flowmusic_cli.mcp_server import build_server

    build_server(ctx.profile).run()


@mcp.command("setup")
@click.option("--target", type=click.Choice(["claude-desktop", "claude-code", "print"]), default="print",
              show_default=True)
@pass_ctx
@handle_errors
def mcp_setup(ctx: Ctx, target):
    """Register the MCP server with an AI client."""
    from flowmusic_cli.mcp_server import setup

    res = setup(target, ctx.profile)
    ctx.json and emit_json(res) or out.print(res["message"])


@main.command(hidden=True)
@pass_ctx
@handle_errors
def whoami(ctx: Ctx):
    """Alias for `auth status`."""
    store = ctx.store()
    if not store.exists():
        raise NotLoggedIn()
    click.get_current_context().invoke(auth_status)


if __name__ == "__main__":
    main()
