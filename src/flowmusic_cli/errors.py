"""Typed errors with stable exit codes (scripts and agents can branch on them)."""

from __future__ import annotations


class FmusicError(Exception):
    exit_code = 1
    title = "Error"
    retryable = False
    hint: str | None = None

    def __init__(self, detail: str = "", *, hint: str | None = None, status: int | None = None):
        super().__init__(detail or self.title)
        self.detail = detail or self.title
        if hint:
            self.hint = hint
        self.status = status

    def to_dict(self) -> dict:
        d = {
            "type": type(self).__name__,
            "title": self.title,
            "detail": self.detail,
            "exit_code": self.exit_code,
            "retryable": self.retryable,
        }
        if self.hint:
            d["hint"] = self.hint
        if self.status is not None:
            d["http_status"] = self.status
        return d


class UsageError(FmusicError):
    exit_code = 2
    title = "Invalid usage"


class AuthExpired(FmusicError):
    exit_code = 3
    title = "Session expired"
    hint = "Run `fmusic auth login` to sign in again."


class NotLoggedIn(FmusicError):
    exit_code = 8
    title = "Not logged in"
    hint = "Run `fmusic auth login` first."


class NoAccess(FmusicError):
    exit_code = 9
    title = "No access"
    hint = "Your account has no Flow Music access (check your Google AI subscription / region)."


class RateLimited(FmusicError):
    exit_code = 10
    title = "Rate limited"
    retryable = True
    hint = "The producer is busy. Wait a bit and try again."


class GenerationFailed(FmusicError):
    exit_code = 20
    title = "Generation failed"


class Blocked(FmusicError):
    exit_code = 21
    title = "Request blocked"
    hint = "The prompt, lyrics or upload was rejected by content policy."


class NetworkError(FmusicError):
    exit_code = 30
    title = "Network error"
    retryable = True


class ServerError(FmusicError):
    exit_code = 31
    title = "Server error"
    retryable = True


class ApiError(FmusicError):
    exit_code = 32
    title = "API error"


class OutOfCredits(FmusicError):
    exit_code = 37
    title = "Out of credits"
    hint = "Check `fmusic credits`; credits refill daily / with your subscription."


class LoginFailed(FmusicError):
    exit_code = 12
    title = "Login failed"
