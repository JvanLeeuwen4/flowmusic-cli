import base64
import json
import time

import pytest

from flowmusic_cli.auth.session import (
    Session,
    decode_cookie_value,
    join_cookie_chunks,
    session_from_any,
)
from flowmusic_cli.errors import UsageError

DATA = {"access_token": "AT", "refresh_token": "RT", "expires_at": 2000000000, "user": {"email": "a@b.c"}}


def _cookie_value(d=DATA):
    return "base64-" + base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")


def test_decode_base64_cookie():
    assert decode_cookie_value(_cookie_value())["refresh_token"] == "RT"


def test_join_chunks_numeric_order():
    v = _cookie_value()
    jar = {f"sb-sb-auth-token.{i}": v[i * 10:(i + 1) * 10] for i in range(len(v) // 10 + 1)}
    jar = dict(reversed(list(jar.items())))  # order must not matter
    assert join_cookie_chunks(jar) == v


def test_session_from_cookie_header():
    v = _cookie_value()
    header = f"theme=dark; sb-sb-auth-token.0={v[:50]}; sb-sb-auth-token.1={v[50:]}; other=1"
    s = session_from_any(header)
    assert s.access_token == "AT" and s.email == "a@b.c"


def test_session_from_json_and_expires_in():
    s = session_from_any(json.dumps({"access_token": "A", "refresh_token": "R", "expires_in": 3600}))
    assert s.expires_at > time.time() + 3000


def test_session_from_garbage():
    with pytest.raises(UsageError):
        session_from_any("hello")


def test_needs_refresh():
    assert Session("a", "r", int(time.time()) + 30).needs_refresh()
    assert not Session("a", "r", int(time.time()) + 3600).needs_refresh()


def test_store_roundtrip(logged_in):
    assert logged_in.load().email == "me@example.com"
    assert logged_in.delete() and not logged_in.exists()
