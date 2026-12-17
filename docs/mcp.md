# MCP server

`fmusic mcp run` starts a [Model Context Protocol](https://modelcontextprotocol.io) server on stdio. Through it, any MCP-capable assistant can generate and manage music with your account.

## Setup

You must sign in once before the MCP server can work. In a terminal, run:

```bash
uvx --from "flowmusic-cli[game]" fmusic auth login    # or `fmusic auth login` if installed
```

Then pick your client:

| Client | How to add the server |
|---|---|
| **Claude Code (plugin)** | Run `/plugin marketplace add JvanLeeuwen4/flowmusic-cli`, then `/plugin install fmusic@flowmusic-cli`. This also installs the skill. |
| **Claude Code (MCP only)** | `claude mcp add --scope user fmusic -- uvx --from "flowmusic-cli[game]" fmusic mcp run`, or `fmusic mcp setup --target claude-code` |
| **Claude Desktop** | `fmusic mcp setup --target claude-desktop`, or edit the config by hand as shown below, then restart the app. |
| **Cursor / VS Code / Windsurf / Codex / others** | Add the JSON below to the client's MCP settings. |

```json
{
  "mcpServers": {
    "fmusic": {
      "command": "uvx",
      "args": ["--from", "flowmusic-cli[game]", "fmusic", "mcp", "run"]
    }
  }
}
```

**Other variants:**
- **Another account:** add `"--profile", "work"` before `"mcp"`.
- **`[game]`** adds numpy + soundfile for the loop features. Without it, everything else works and the loop tools return a hint.
- **Already installed with `uv tool install`:** you can use `"command": "fmusic", "args": ["mcp", "run"]` instead.

## Tools

Tools that fail return `{"status": "fail", "error": {type, detail, exit_code, retryable, hint}}`. They don't raise a protocol error, so the agent can read the `hint` and tell the user what to do.

### `fmusic_generate`

Generates song(s) from a description. It takes about 1–2 minutes, and the co-producer may make 1–2 takes.

| Parameter | Type | Default | Notes |
|---|---|---|---|
| `prompt` | string | required | Genre, mood, instruments, tempo, vocals |
| `lyrics` | string | null | Full lyrics; `[Verse]`/`[Chorus]` markers recommended |
| `instrumental` | bool | false | |
| `model` | string | `Lyria 4` | |
| `download` | bool | true | Save the files locally |
| `out_dir` | string | `~/Music/flowmusic-cli/<date>` | |
| `format` | `wav` / `m4a` / `both` | `wav` | |
| `loop` | bool | false | Game music: ask for a loopable song and write a seamless `<name>_loop` file per clip |
| `loop_format` | `ogg` / `wav` / `both` | `ogg` | |

**Returns:** `{status, conversation_id, title, producer_message, suggestions[], clips[]}`. Each clip has `id`, `title`, `duration_s`, `sound_prompt`, `lyrics`, the URLs and `files[]`. With `loop`, each clip also has `loop: {start_s, end_s, length_s, start_sample, end_sample, similarity, quality}`.

### `fmusic_chat`

Sends a follow-up in an existing conversation, for example "make it faster", "extend it" or "remix take 1 as drum & bass".

**Parameters:** `conversation_id`, `message`, `download`, `out_dir`, `format`, `loop`, `loop_format`.

**Returns:** the same as `fmusic_generate`.

### `fmusic_edit`

Edits an existing clip with Lyria 4 and makes a new clip (see [`fmusic edit`](commands.md#edit)). It takes about 1–2 minutes.

| Parameter | Type | Default | Notes |
|---|---|---|---|
| `clip_id` | string | required | |
| `kind` | `cover` / `extend` / `replace` | required | |
| `instruction` | string | null | What to change, e.g. "as a jazz trio" |
| `strength` | number | 0.5 | `cover` only: 0–1, higher means freer |
| `extend_seconds` | number | 30 | `extend` only |
| `extend_from` | string | 2 s before the end | `extend` only: `"1:30"` or `"90"` |
| `sections` | string[] | | `replace` only: e.g. `["0:45-1:05"]` |
| `title` | string | null | |
| `count` | int | 1 | Number of takes |
| `download`, `out_dir`, `format` | | | As for `fmusic_generate` |

**Returns:** the same as `fmusic_generate`.

### `fmusic_list_clips`

Lists the user's clips, newest first.

**Parameters:** `limit` (default 20), `offset` (default 0).

### `fmusic_get_clip`

Returns one clip's metadata.

**Parameter:** `clip_id`.

### `fmusic_download`

Downloads a clip, plus a metadata JSON.

**Parameters:** `clip_id`, `out_dir`, `format`, `cover`, `loop`, `loop_format`.

**Returns:** `{files[], metadata}`.

### `fmusic_loop`

Makes a seamless loop for game background music, without spending credits.

| Parameter | Type | Default | Notes |
|---|---|---|---|
| `source` | string | required | A local audio file (wav/flac/ogg/mp3) or a clip id |
| `out_dir` | string | next to the file, or `~/Music/flowmusic-cli/<date>` | |
| `loop_format` | `ogg` / `wav` / `both` | `ogg` | |

**Returns:** `{start_s, end_s, length_s, start_sample, end_sample, sample_rate, similarity, quality, files[]}` (for a clip id: the clip metadata with `loop` and `files[]`). `quality` is `good`, `ok` or `poor`. If it is `poor`, suggest another take.

### `fmusic_stems`

Splits a clip into vocals, drums, bass and other, and saves the stems.

**Parameters:** `clip_id`, `out_dir`.

**Returns:** `{files[]}`.

### `fmusic_credits`

Returns the remaining credits: `{credits_remaining, tokens_remaining}`.

### `fmusic_auth_status`

Checks whether the server is logged in. Returns `{email, subscription}`. If it isn't logged in, the result has exit code 8 and the hint "run `fmusic auth login`".

## Tips for agents

- Call `fmusic_auth_status` first. If it fails, ask the user to run `fmusic auth login`. You can't sign in for them.
- Generation spends the user's credits. Don't generate in loops without asking.
- If `clips` is empty, `producer_message` usually holds a question. Answer it with `fmusic_chat`.
- For game background music, pass `loop=True` (or call `fmusic_loop` on an existing clip) and use the `_loop.ogg` file.
- Avoid real artist names and copyrighted lyrics in prompts. They get blocked (exit code 21).
