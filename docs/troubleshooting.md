# Troubleshooting

## Exit codes

Every failure exits with one of these codes. With `--json`, the same code is in `error.exit_code`.

| Code | Type | Meaning | What to do |
|---|---|---|---|
| 0 | | Success | |
| 1 | `FmusicError` | Unexpected error | Re-run, then open an issue |
| 2 | `UsageError` | Wrong flags or arguments | Check `--help` |
| 3 | `AuthExpired` | Session expired or revoked | `fmusic auth login` |
| 8 | `NotLoggedIn` | No saved session | `fmusic auth login` |
| 9 | `NoAccess` | Account has no Flow Music access (subscription or region) | Check the account on flowmusic.app |
| 10 | `RateLimited` | Producer busy / too many requests (retryable) | Wait and retry |
| 12 | `LoginFailed` | Browser sign-in did not complete | See [sign-in problems](#sign-in-problems) |
| 20 | `GenerationFailed` | Rendering failed | Retry or rephrase |
| 21 | `Blocked` | Content policy, copyright match or region restriction | Rephrase, or see [uploads with vocals](#uploads-with-vocals) |
| 30 | `NetworkError` | Network problem (retryable) | Check your connection |
| 31 | `ServerError` | flowmusic.app 5xx (retryable) | Retry later |
| 32 | `ApiError` | Other API error, such as an unknown clip id | Check the id |
| 37 | `OutOfCredits` | No credits left | `fmusic credits`; credits refill daily and with your subscription |
| 130 | | Interrupted (Ctrl+C) | |

`retryable: true` in the JSON means retrying the same command later can succeed.

## Sign-in problems

- **"Could not start a browser":** install Google Chrome or Microsoft Edge, or run `playwright install chromium` and use `fmusic auth login --browser chromium`.
- **Google shows "This browser or app may not be secure":** use `--browser chrome`, so your real Chrome is used rather than the bundled Chromium. You can also use `fmusic auth import`; see [commands.md](commands.md#auth).
- **The window doesn't close after signing in:** make sure you finished signing in on flowmusic.app itself (you see the studio). If it still waits, close the window and run `fmusic auth login` again.
- **"No sign-in detected within 300s":** you need more time. Use `fmusic auth login --timeout 600`.
- **Headless server:** sign in on a desktop machine, then use `fmusic auth import` on the server.

## Uploads with vocals

Flow Music checks every upload. The possible outcomes:

| Outcome | What `fmusic` does |
|---|---|
| `allowed` | Upload succeeds |
| `requires_vocal_removal` | Fails with exit 21 unless you pass `--remove-vocals`. With the flag, the vocals are stripped and the instrumental is used. |
| `blocked` | Fails with exit 21, with the server's reason |

In some regions, including the EU, uploading tracks with vocals is **not available at all**. Vocal removal is refused there too. You will see:

```text
✗ Request blocked: Upload rejected: This track contains vocals. Uploading tracks with vocals is not available in your region.
```

The only option is to upload an instrumental, for example a track you made with `--instrumental`, or the non-vocal stems from `fmusic stems`.

## Generation

- **The command finished but there are no clips:** the co-producer asked a question instead of making a song. The question is shown as `producer: …` (or in the JSON `message` field). Answer it with `fmusic chat <conversation_id> "…"`.
- **Blocked prompts (exit 21):** avoid real artist names, famous song titles and copyrighted lyrics.
- **Timeouts:** rendering usually takes 30–90 seconds. Use `--timeout 1200` for long songs, or `--no-wait` and download later with `fmusic clips download`.

## Files and folders

| What | Where |
|---|---|
| Session | `fmusic --json auth status` shows the profile. Sessions live in the user-data dir: `%LOCALAPPDATA%\flowmusic-cli\profiles\<name>\` on Windows, `~/Library/Application Support/flowmusic-cli/` on macOS, `~/.local/share/flowmusic-cli/` on Linux. |
| Downloads | `~/Music/flowmusic-cli/<date>/`. Override with `-o` or `FMUSIC_OUTPUT_DIR`. |

If you think the session file is corrupt, delete it with `fmusic auth logout`.

## Still stuck?

Open an issue at <https://github.com/JvanLeeuwen4/flowmusic-cli/issues>. Include the output of `fmusic --json <command>`, but **remove ids and paths you don't want to share**. Never post your session file or cookies.
