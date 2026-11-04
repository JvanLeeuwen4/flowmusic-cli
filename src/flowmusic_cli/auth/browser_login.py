"""One-time interactive login in a real browser window.

The user signs in with Google on flowmusic.app as usual; we only watch the
cookie jar until the Supabase session cookie appears, then close the window.
After that, the CLI never needs a browser again (tokens refresh over HTTP).

The launch flags mirror gflow-cli's measured "stealth set": without them Google
may flag the automated window and reject the sign-in.
"""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any

from flowmusic_cli.auth.session import COOKIE_BASE, Session, decode_cookie_value, join_cookie_chunks
from flowmusic_cli.errors import LoginFailed

_CHANNELS = ("chrome", "msedge", None)  # None = Playwright's bundled Chromium


def _launch_kwargs(profile_dir: Path, channel: str | None) -> dict[str, Any]:
    return {
        "user_data_dir": str(profile_dir),
        "channel": channel,
        "headless": False,
        "no_viewport": True,
        "chromium_sandbox": True,
        "ignore_default_args": ["--enable-automation"],
        "args": [
            "--disable-blink-features=AutomationControlled",
            "--password-store=basic",
            "--window-size=1200,900",
        ],
    }


def browser_login(
    site_url: str,
    browser_profile_dir: Path,
    *,
    timeout: float = 300,
    channel: str | None = "auto",
    on_status=lambda msg: None,
    validate=None,
) -> Session:
    """Return a session once one is found and ``validate(session)`` accepts it.

    ``validate`` should exchange the refresh token (returning the fresh session)
    or raise. A profile reused from an earlier login may still hold a cookie
    whose refresh token the CLI has since rotated; such a stale session is
    discarded and the user is asked to sign in again.
    """
    try:
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import sync_playwright
    except ImportError as e:  # pragma: no cover
        raise LoginFailed("Playwright is not installed.", hint="pip install playwright") from e

    browser_profile_dir.mkdir(parents=True, exist_ok=True)
    channels = _CHANNELS if channel == "auto" else (channel,)

    with sync_playwright() as p:
        ctx = None
        last_err: Exception | None = None
        for ch in channels:
            try:
                ctx = p.chromium.launch_persistent_context(**_launch_kwargs(browser_profile_dir, ch))
                on_status(f"Opened {ch or 'bundled Chromium'}.")
                break
            except PlaywrightError as e:
                last_err = e
        if ctx is None:
            raise LoginFailed(
                f"Could not start a browser ({last_err}).",
                hint="Install Google Chrome, or run `playwright install chromium`.",
            )
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.goto(site_url, wait_until="domcontentloaded")
            on_status("Sign in with Google in the browser window (this window closes by itself).")
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                # All domains: the auth callback may set the cookie on the apex or www host.
                jar = {c["name"]: c["value"] for c in ctx.cookies()
                       if c["name"].startswith(COOKIE_BASE) and "flowmusic" in c.get("domain", "")}
                joined = join_cookie_chunks(jar)
                session = None
                if joined:
                    try:
                        data = decode_cookie_value(joined)
                        if data.get("access_token") and data.get("refresh_token"):
                            session = Session.from_dict(data)
                    except ValueError:
                        pass  # chunks still being written
                if session is not None:
                    if validate is None:
                        return session
                    try:
                        return validate(session)
                    except Exception as e:  # stale/revoked: start over
                        on_status(f"Stored browser session is no longer valid ({e}); please sign in again.")
                        try:
                            ctx.clear_cookies(domain=re.compile(r"flowmusic\.app$"))
                        except TypeError:  # older Playwright
                            ctx.clear_cookies()
                        page.goto(site_url, wait_until="domcontentloaded")
                if not ctx.pages:
                    raise LoginFailed("The browser window was closed before sign-in completed.")
                time.sleep(1.0)
            raise LoginFailed(f"No sign-in detected within {int(timeout)}s.")
        finally:
            try:
                ctx.close()
            except Exception:
                pass
