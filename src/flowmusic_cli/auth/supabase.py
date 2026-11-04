"""Token refresh against flowmusic.app's Supabase (GoTrue) auth server."""

from __future__ import annotations

import httpx

from flowmusic_cli.auth.session import Session, SessionStore
from flowmusic_cli.config import Settings
from flowmusic_cli.errors import AuthExpired, NetworkError, ServerError


def refresh_session(settings: Settings, refresh_token: str, http: httpx.Client | None = None) -> Session:
    url = settings.supabase_url.rstrip("/") + "/auth/v1/token"
    headers = {
        "apikey": settings.supabase_anon_key,
        "Authorization": f"Bearer {settings.supabase_anon_key}",
        "Content-Type": "application/json",
        "User-Agent": settings.user_agent,
    }
    client = http or httpx.Client(timeout=settings.timeout)
    try:
        r = client.post(url, params={"grant_type": "refresh_token"}, json={"refresh_token": refresh_token},
                        headers=headers)
    except httpx.HTTPError as e:
        raise NetworkError(f"Could not reach the auth server: {e}") from e
    finally:
        if http is None:
            client.close()
    if r.status_code >= 500:
        raise ServerError(f"Auth server error {r.status_code}", status=r.status_code)
    if r.status_code != 200:
        try:
            msg = r.json().get("error_description") or r.json().get("msg") or r.text
        except ValueError:
            msg = r.text
        raise AuthExpired(f"Refresh rejected: {msg}", status=r.status_code)
    return Session.from_dict(r.json())


class TokenManager:
    """Hands out a valid access token, refreshing (and persisting) when needed.

    Supabase refresh tokens are single-use, so refresh happens under the
    profile's file lock and we re-read the file first: another process may have
    refreshed already, in which case its rotated token is the only valid one.
    """

    def __init__(self, settings: Settings, store: SessionStore, http: httpx.Client | None = None):
        self.settings = settings
        self.store = store
        self.http = http
        self._session: Session | None = None

    @property
    def session(self) -> Session:
        if self._session is None:
            self._session = self.store.load()
        return self._session

    def access_token(self, force_refresh: bool = False) -> str:
        s = self.session
        if not force_refresh and not s.needs_refresh():
            return s.access_token
        with self.store.lock:
            disk = self.store.load()
            if disk.refresh_token != s.refresh_token and not disk.needs_refresh():
                self._session = disk  # someone else refreshed meanwhile
                return disk.access_token
            new = refresh_session(self.settings, disk.refresh_token, self.http)
            if not new.user:
                new.user = disk.user
            self.store.save(new)
            self._session = new
            return new.access_token
