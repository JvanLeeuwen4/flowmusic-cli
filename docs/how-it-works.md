# How it works

This document is for contributors and the curious. It describes what flowmusic.app does under the hood and how `fmusic` copies it. None of these endpoints are official or documented, so they can change at any time.

## Authentication

```text
fmusic auth login ──► real Chrome window ──► Google OAuth (Supabase) ──► cookie sb-sb-auth-token.N
        │                                                                     │
        └──────── reads + decodes cookie ◄────────────────────────────────────┘
                     │
                     ▼
     exchanges refresh token at sb.flowmusic.app/auth/v1/token ──► session.json (own token pair)
```

- **Supabase sign-in.** flowmusic.app uses [Supabase Auth](https://supabase.com/docs/guides/auth) at `https://sb.flowmusic.app` with Google as the OAuth provider. The anon key is public; it's part of the site's JavaScript bundle.
- **The session cookie.** The browser stores the session in chunked cookies `sb-sb-auth-token.0`, `.1`, … The joined value is `base64-<base64url JSON>` with `access_token` (a JWT, valid 1 hour), `refresh_token`, `expires_at` and `user`.
- **Login.** `fmusic auth login` starts a persistent Chrome profile with the launch flags gflow-cli measured to pass Google's automation checks (`--disable-blink-features=AutomationControlled`, no `--enable-automation`). It polls the cookie jar until the session appears, then immediately exchanges the refresh token. That proves the token works and gives the CLI its own token pair.
- **Refresh.** Supabase refresh tokens are **single-use**: every refresh returns a new pair. `TokenManager` refreshes 60 seconds before expiry, and on a 401 it refreshes once more. It does this under a file lock and re-reads the session file first, so concurrent `fmusic` processes never reuse a rotated token.

## API

All calls go to `https://www.flowmusic.app/__api/*`, a Next.js rewrite to the backend. The only header needed is `Authorization: Bearer <access_token>`.

### Generating (chat mode)

```text
POST /conversation            {parts:[{content, part_kind:"user-prompt"}], client_context, model_name:"producer:standard", mode, conversation_id?}
  → {job_id}
GET  /messages/{job_id}/stream?last_id=0&tool_progress=true        (Server-Sent Events)
  event: conversation_id   {id}
  event: part              {index, status: start|delta|final, part:{part_kind: tool-call|tool-return|text, …}}
  event: complete | generated-title | suggestion | final
GET  /audio-create-song-status/{operation_id}  → {status: pending|complete|error, clip_id, error_type}
POST /clips                   {clip_ids:[…]} → {clips:{id: {title, duration, lyrics, operation, wav_url, audio_url, image_url}}}
```

- **Model.** `client_context.selected_model` is the model's `public_name` from `GET /models` (`Lyria 4`, the default since December 2026, or `Lyria 3.5`). `model_name` is the co-producer agent (`producer:standard` or `producer:fast`), not the music model.
- **What the tool results look like.** The co-producer is an LLM agent that calls tools. Lyria 3.5 songs come from `audio__create_song`; Lyria 4 songs come from `lyria__write_song_plan` (returns `song_plan_id`) followed by `lyria__generate_song {song_plan_id, prompt_strength, seed?}`. Both return `{clip_id, operation_id, title, estimated_time}`, and the clip's `op_type` is the tool name. Edit tools such as `audio__render_edit` return `{clip_outputs:[{clip_id, title}], operation_id}`.
- **Where the audio lives.** Audio files are on `media.flowmusic.app/clips/<id>.wav|.m4a` (before December 2026: public Google Cloud Storage, `storage.googleapis.com/producer-app-public/…`).
- **Conversations.** Since the December 2026 redesign the web app keeps one ongoing chat per user (`kind: "main"` in `GET /conversations`); older chats and the ones `fmusic` starts are `kind: "side"`. Sending without `conversation_id` still starts a new one.

### Direct mode (`--direct`)

```text
POST /producer/tool-call  {conversation_id, part:{tool_name, args, tool_call_id, part_kind:"tool-call"}, client_context}
  → {job_id}   (stream emits whole `message` events instead of `part` events)
```

- **Lyria 4** (the web app's compose panel). `lyria__write_song_plan {user_intent, lyrics?, title?, reference_clip_ids: [], region_edits: []}` returns `{song_plan_id, sound_prompt, title, lyrics, focus}`: the server expands the intent into a full sound prompt and tidies the lyrics. Then `lyria__generate_song {song_plan_id, prompt_strength: 1, seed?}` renders it and returns `{clip_id, operation_id, title, song_plan_id, estimated_time}`. `fmusic` puts `instrumental, no vocals` in the intent and leaves out the lyrics for `--instrumental`. For `-n N` it renders the same plan N times; each take gets a fresh seed.
- **Lyria 4 edits** (`fmusic edit`, the web app's Editor) use the same two tools with `reference_clip_ids: [<clip id>]`. `user_intent` is the instruction, or the label `Cover song` / `Extend audio` / `Replace section` when there is none. The instruction also goes to `lyria__generate_song` as `instruction`.
  - **Cover:** `region_edits: []`, `prompt_strength` = strength (default 0.5, minimum 0.01).
  - **Extend:** one region `{start_s: from, end_s: from + seconds}` that runs past the end of the clip. Without an explicit start, the web app uses `duration − 2 s`.
  - **Replace:** one region per section, all inside the clip. A region past the end counts as an extension.
  - Extend and replace use `prompt_strength: 1`. The new clip gets its own `clip_id`; the original stays as it is.
- **Lyria 3.x** (`-m "Lyria 3.5" --direct`). Lyrics are first registered with `lyrics__register {lyrics}`, which returns a `lyrics_id`. Then `audio__create_song {sound_prompt, lyrics_id}` is called with the prompt verbatim. A `title` argument is rejected, so `fmusic` renames the clip afterwards.

### Uploads

```text
POST /producer/upload-audio (multipart: file, file_type, filename)  → {clip_id, operation_id, …}
GET  /producer/upload-audio/{clip_id}/upload-check-status?operation_id=…
     → {status, decision: allowed|requires_vocal_removal|blocked, reason, has_vocals, has_cid_match}
POST /producer/upload-audio/{clip_id}/confirm        {operation_id}
POST /producer/upload-audio/{clip_id}/remove-vocals  {operation_id}
```

- **Attaching an upload to a message.** The upload goes in as a synthetic `synthetic__upload_audio` tool-call/tool-return pair in `parts`, followed by the user prompt.

### Other endpoints

| Endpoint | Purpose |
|---|---|
| `GET /users/me`, `/subscription`, `/billing/credits`, `/models`, `/producer/access-granted` | Account |
| `GET /clips/auth-user?limit&offset`, `PATCH /clips/{id}`, `POST /clips/delete` | Library |
| `GET /stems/clip/{id}` | Splits on first call and returns `{stems:{vocals,drums,bass,other: base64 m4a}}` |
| `GET /conversations`, `GET /conversations/{id}` | Conversations |

## Seamless loops

`--loop` and `fmusic loop` run locally on the downloaded WAV (`audio/loop.py`, numpy only):

1. **Trim.** Skip leading silence and a quiet intro, and find where the ending starts: walking back from the end, the last stretch more than 6 dB below the song's typical loudness, plus a 3 s margin for the ritardando before it.
2. **Fingerprint.** Every 1024 samples, take a 4096-point spectrum, pool it into 96 log-spaced bands (60 Hz–12 kHz), take the log, remove the mean and normalize. Frames that sound alike get a high dot product.
3. **Match.** For loop-start candidates in the first 30 s at full level, slide over the second half of the song and average the similarity of the next 4 s after the start S and after the end E. The best pair wins. Because it compares 4 s of harmony and rhythm, E usually lands a whole number of bars after S.
4. **Seam.** Snap S and E to upward zero crossings, cut `[S, E)`, and blend the first 0.25 s with the audio that followed E (equal-power crossfade). Wrapping from the last sample to the first then continues exactly as the song would have. Peak-normalize to −1 dBFS.
5. **Metadata.** The full WAV gets a RIFF `smpl` chunk with one forward loop `[S, E)` (`audio/wavmeta.py`), and the loop WAV gets one covering the whole file.

`similarity` is the averaged cosine similarity at the best match. `quality` is `good` from 0.90, `ok` from 0.80, and `poor` below that.

## Code map

| Module | Responsibility |
|---|---|
| `auth/session.py` | Cookie decoding, `Session`, `SessionStore` (file plus lock) |
| `auth/supabase.py` | Token refresh, `TokenManager` |
| `auth/browser_login.py` | One-time Playwright sign-in |
| `api/client.py` | HTTP client: auth, retries, error mapping, all endpoints |
| `api/sse.py` | SSE parser |
| `api/generate.py` | Chat and direct generation, render polling, uploads |
| `api/download.py` | Downloads (host allowlist), sidecar JSON, stems |
| `audio/loop.py`, `audio/wavmeta.py`, `audio/make.py` | Seamless loops, WAV `smpl` loop points (optional `[game]` extra) |
| `cli.py` | Click commands |
| `mcp_server.py` | MCP tools plus `mcp setup` |
| `errors.py` | Typed errors to exit codes |
