# Command reference

Every command has this shape:

```text
fmusic [--json] [--profile NAME] <command> [options]
```

**Global options:**

| Option | Meaning |
|---|---|
| `--json` | Print one JSON object on stdout (see [JSON output](#json-output)). Progress messages still go to stderr. |
| `-p, --profile NAME` | Which saved account to use. Default `default`; can also be set with `FMUSIC_PROFILE`. |
| `--version`, `-h/--help` | Show the version / help. |

`flowmusic` is an alias of `fmusic`.

**Contents:**
- [auth](#auth): sign in, status, refresh, logout, import
- [generate](#generate): make songs
- [chat](#chat): continue a conversation
- [edit](#edit): cover, extend or replace a section of a clip (Lyria 4)
- [clips](#clips): list, show, download, rename, delete
- [stems](#stems): split into vocals, drums, bass, other
- [upload](#upload): upload your own audio
- [conversations](#conversations): list and show conversations
- [credits / models](#credits--models)
- [mcp](#mcp): run as an MCP server
- [JSON output](#json-output)

---

## auth

| Command | What it does |
|---|---|
| `fmusic auth login [--timeout 300] [--browser auto\|chrome\|msedge\|chromium]` | Opens a browser window. Sign in with Google and the window closes by itself. |
| `fmusic auth status` | Shows email, subscription, access and credits. Exits 0 when you're logged in. |
| `fmusic auth refresh` | Forces a token refresh. Not normally needed, because refresh is automatic. |
| `fmusic auth logout [--browser-profile]` | Deletes the saved session. `--browser-profile` also deletes the browser profile used for sign-in. |
| `fmusic auth import [VALUE\|-]` | Imports a session without a browser (see below). |

`auth import` accepts any of these, as an argument or on stdin:
- the `Cookie` request header copied from DevTools while logged in on flowmusic.app;
- the `base64-…` value of the `sb-sb-auth-token` cookie(s);
- the session JSON.

---

## generate

```text
fmusic generate PROMPT [options]
```

Sends PROMPT to the Flow Music co-producer, waits until the audio has rendered, then downloads it.

| Option | Default | Meaning |
|---|---|---|
| `-l, --lyrics TEXT\|FILE\|-` | | Lyrics as text, a file path, or `-` for stdin. Mark sections with `[Verse]`, `[Chorus]` and so on. |
| `--instrumental` | | Ask for an instrumental (no vocals). |
| `-a, --audio FILE\|CLIP_ID` | | Attach audio: a local file (uploaded first, max 4 min / 40 MB) or an existing clip id. Repeatable. |
| `--remove-vocals` | | When an upload needs it, strip the vocals. Not available in every region; see [troubleshooting](troubleshooting.md#uploads-with-vocals). |
| `-m, --model NAME` | `Lyria 4` | Model, from `fmusic models`. |
| `--no-wait` | | Submit and exit immediately; prints the job id. |
| `--timeout SECONDS` | `600` | Maximum wait for rendering. |
| `-o, --out DIR` | `~/Music/flowmusic-cli/<date>` | Download folder. When set, files go directly into DIR. |
| `--format wav\|m4a\|both` | `wav` | Which audio to download. |
| `--cover` | | Also download the cover image (`.jpg`). |
| `--no-download` | | Only print the clips; download later with `clips download`. |
| `--loop` | | Game music: ask for a loopable song and also write a seamless `<name>_loop` file. Needs the `[game]` extra; see [loop](#loop). |
| `--loop-format ogg\|wav\|both` | `ogg` | Format of the loop file. |
| `--direct` | | **Experimental.** Skip the co-producer and send PROMPT unchanged to the song model (Lyria 4: as the song-plan intent, Lyria 3.5: as the sound prompt). |
| `-n, --count N` | `1` | Number of takes. Only with `--direct`. |
| `--title TEXT` | | Song title. Only with `--direct`. |

Examples:

```bash
fmusic generate "dreamy synthwave, airy female vocals, 100 bpm"
fmusic generate "acoustic folk ballad" --lyrics lyrics.txt --format both --cover
fmusic generate "lofi beat, 80 bpm, dusty vinyl" --instrumental -o ./beats
fmusic generate "turn this into a jazz trio" --audio demo.m4a
fmusic generate "minimal techno, 126 bpm" --direct -n 2 --title "Night Drive"
fmusic generate "cozy pixel-art village theme" --instrumental --loop -o assets/music
cat lyrics.txt | fmusic generate "power ballad" --lyrics -
```

> [!NOTE]
> In normal (chat) mode, the co-producer decides how many takes to make, usually one or two. It can also answer with a question instead of a song. If it does, the result has no clips and `message` holds the question. Reply with `fmusic chat <conversation_id> "…"`.

---

## chat

```text
fmusic chat CONVERSATION_ID MESSAGE [options]
```

Continues an existing conversation: tweak, extend, remix, change tempo, add instruments, and so on. Takes the same options as `generate`, except `--direct`, `--count` and `--title`.

```bash
fmusic chat 95a7e360-… "make it faster, 115 bpm, add a driving arpeggiator"
fmusic chat 95a7e360-… "now a half-time version" --format m4a
```

You can find the conversation id in the output of `generate` (`continue with: …`), in its JSON (`data.conversation_id`), or with `fmusic conversations list`.

---

## edit

```text
fmusic edit cover   CLIP_ID [-i INSTRUCTION] [--strength 0.5]       [options]
fmusic edit extend  CLIP_ID [-i INSTRUCTION] [--seconds 30] [--from TIME] [options]
fmusic edit replace CLIP_ID [-i INSTRUCTION] --section START-END…   [options]
```

These are Lyria 4 edits of an existing clip, the same as the web app's Editor. Each one makes a new clip and leaves the original as it is. There's no co-producer in between: you pick the operation yourself. If you'd rather describe the change in words, use [chat](#chat). Times are seconds (`75`) or `m:ss` (`1:15`).

| Command | What it does |
|---|---|
| `cover` | Re-makes the whole clip in another style and keeps the song (melody, lyrics, structure). `--strength` (0–1, default 0.5) sets how far it may move away from the original. |
| `extend` | Adds `--seconds` (default 30). Without `--from`, the new part starts 2 s before the end for a smooth join. With `--from 1:30`, everything after 1:30 is re-made and extended. |
| `replace` | Re-makes the `--section`s and keeps the rest. Repeat `--section` for several parts. |

Shared options:

| Option | Default | Meaning |
|---|---|---|
| `-i, --instruction TEXT` | | What to change, for example "as a jazz trio" or "a guitar solo here". |
| `--title TEXT` | chosen by Flow Music | Title for the new clip(s). |
| `-n, --count N` | `1` | Number of takes. |
| `-m, --model NAME` | `Lyria 4` | Must be Lyria 4 or later. |
| `--conversation ID` | the clip's own | Conversation the edit is added to. |
| `--timeout SECONDS` | `600` | Maximum wait for rendering. |
| `-o, --out DIR`, `--format wav\|m4a\|both`, `--no-download` | | As for [generate](#generate). |

```bash
fmusic edit cover 9f6d4dad-… -i "as a laid-back bossa nova with nylon guitar"
fmusic edit extend 9f6d4dad-… --seconds 20 -i "end with a big final chorus"
fmusic edit replace 9f6d4dad-… --section 0:10-0:20 -i "a short electric guitar solo here"
```

---

## clips

| Command | What it does |
|---|---|
| `fmusic clips list [--limit 20] [--offset 0]` | Your clips, newest first. Stems and uploads are listed too. |
| `fmusic clips show CLIP_ID` | Metadata: title, duration, sound prompt, lyrics, URLs. |
| `fmusic clips download CLIP_ID… [-o DIR] [--format wav\|m4a\|both] [--cover] [--loop] [--loop-format …]` | Downloads one or more clips, optionally with a seamless loop. |
| `fmusic clips rename CLIP_ID "New title"` | Renames a clip. |
| `fmusic clips delete CLIP_ID… [--yes]` | Deletes clips **permanently**. Asks for confirmation unless you pass `--yes`, which is required with `--json`. |

---

## stems

```text
fmusic stems CLIP_ID [-o DIR]
```

Splits a clip into `vocals`, `drums`, `bass` and `other` (`.m4a` files). The first split can take a minute.

---

## loop

```text
fmusic loop FILE|CLIP_ID [-o DIR] [--loop-format ogg|wav|both]
```

Makes a seamless loop for game background music, without spending credits. Needs the optional extra: `uv tool install --force "flowmusic-cli[game]"`.

- **Input:** a local WAV/FLAC/OGG/MP3 file, or an existing clip id (its WAV is downloaded first).
- **`<name>_loop.ogg`** (or `.wav`): skips the intro and the ending, and is crossfaded at the seam. It loops cleanly with looping turned on in any engine.
- **The source WAV** gets the loop points as a `smpl` chunk (Godot: *Loop Mode: Detect From WAV*, to play the intro once and then loop).
- **Output** (`--json`): `{start_s, end_s, length_s, start_sample, end_sample, sample_rate, similarity, quality, files[]}`. `quality` is `good` (similarity ≥ 0.90), `ok` (≥ 0.80) or `poor`. Poor loops still get written, with a warning on stderr.

The same works while generating, with `generate --loop`, `chat --loop` or `clips download --loop`. The loop info then appears under `loop` in each clip's JSON.

```bash
fmusic loop 467c790b-e6f5-4504-8db7-bb707652e858
fmusic loop theme.wav --loop-format both -o assets/music
```

---

## upload

```text
fmusic upload FILE [--remove-vocals]
```

Uploads an audio file (max 4 minutes / 40 MB) and prints its clip id. Use the clip id later with `--audio CLIP_ID`. `generate --audio FILE` uploads for you, so you only need this command to reuse a file across several generations.

---

## conversations

| Command | What it does |
|---|---|
| `fmusic conversations list [--limit 20]` | Recent conversations. |
| `fmusic conversations show CONVERSATION_ID` | The transcript, plus the clips made in it. |

---

## credits / models

| Command | What it does |
|---|---|
| `fmusic credits` | Remaining credits and recent top-ups. |
| `fmusic models` | Available models (`*` marks the default). |

---

## mcp

| Command | What it does |
|---|---|
| `fmusic mcp run` | Starts the MCP server on stdio. MCP clients launch this; you don't run it yourself. |
| `fmusic mcp setup --target claude-code\|claude-desktop\|print` | Registers the server with a client, or prints the config. |

See [mcp.md](mcp.md).

---

## JSON output

With `--json`, stdout contains exactly one JSON object.

**Success:**

```json
{ "status": "ok", "data": { … } }
```

**Failure:**

```json
{
  "status": "fail",
  "error": {
    "type": "Blocked",
    "title": "Request blocked",
    "detail": "Upload rejected: This track contains vocals…",
    "exit_code": 21,
    "retryable": false,
    "hint": "Upload an instrumental (no vocals) instead."
  }
}
```

**`generate` / `chat` data:**

```json
{
  "conversation_id": "95a7e360-…",
  "job_ids": ["b6e33e7e-…"],
  "title": "Dreamy Synthwave Instrumental",
  "message": "Laying down some warm analog pads…",
  "suggestions": ["Add a driving arpeggiator", "Switch to half-time groove"],
  "clips": [
    {
      "id": "5fe4fd40-…",
      "title": "Analog Drift",
      "duration_s": 70.3,
      "sound_prompt": "short dreamy synthwave instrumental, warm analog pads, 100 bpm",
      "lyrics": "[Instrumental]",
      "op_type": "audio__create_song",
      "conversation_id": "95a7e360-…",
      "created_at": "2026-11-04T16:36:12Z",
      "wav_url": "https://media.flowmusic.app/clips/…wav",
      "audio_url": "https://media.flowmusic.app/clips/…m4a",
      "image_url": "https://media.flowmusic.app/assets/…jpg",
      "web_url": "https://www.flowmusic.app/song/5fe4fd40-…",
      "files": ["/home/me/Music/flowmusic-cli/2026-11-04/analog-drift_5fe4fd40.wav", "…json"]
    }
  ]
}
```

Exit codes are listed in [troubleshooting.md](troubleshooting.md#exit-codes).
