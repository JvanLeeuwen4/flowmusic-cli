---
name: fmusic
description: Generate, tweak and download music with Google Flow Music (Lyria) via the `fmusic` CLI. Use when the user wants a song, jingle, beat, soundtrack, instrumental, stems, or a remix of their own audio file.
---

# fmusic: Flow Music from the terminal

`fmusic` is an unofficial CLI for flowmusic.app. It runs as the user's own account (a Google AI subscription gives the most credits). Always pass `--json` and parse stdout. Progress messages go to stderr.

## Preflight
```bash
fmusic --json auth status      # exit 0 = ready; exit 8/3 = run `fmusic auth login` (the user must sign in)
fmusic --json credits
```
Never try to sign in on the user's behalf. Ask them to run `fmusic auth login`.

## Generate
```bash
fmusic --json generate "<genre, mood, instruments, tempo, vocals>" [--lyrics FILE|-] [--instrumental] [-o DIR] [--format wav|m4a|both]
```
- Generation takes about 1–2 minutes. The AI co-producer may make 2 takes.
- The output is `data.clips[]`, each with `title`, `duration_s`, `sound_prompt`, `files[]` (local paths) and `id`, plus `data.conversation_id`.
- If `data.clips` is empty, the producer asked a question (`data.message`). Answer it with `fmusic chat`.
- For an exact prompt with no LLM rewriting, add `--direct` (experimental; `-n` sets the number of takes).

## Iterate
```bash
fmusic --json chat <conversation_id> "make it faster, add a guitar solo"
fmusic --json generate "turn this into synthwave" --audio path/to/file.mp3   # own audio, max 4 min
fmusic --json stems <clip_id>                                               # vocals/drums/bass/other
fmusic --json clips list --limit 10
fmusic --json clips download <clip_id> --format both
```

## Rules
- Generation spends the user's credits. Don't generate repeatedly without asking.
- `fmusic clips delete <id> --yes` is permanent. Only delete when the user asks you to.
- Uploads with vocals are refused in some regions, including the EU. If that happens, suggest an instrumental.
- Full flag reference: `docs/commands.md` in the repo, or run `fmusic <command> --help`.

## Errors
On failure, `{"status":"fail","error":{"type","detail","exit_code","retryable","hint"}}`:
- 3/8: not logged in
- 10: busy, so retry later
- 21: blocked by policy, so rephrase (no real artist names or copyrighted lyrics)
- 37: out of credits

Show the `hint` to the user.
