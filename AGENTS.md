# AGENTS.md

This file is a guide for AI coding agents and contributors working **on** this repository.

To **use** the tool, read [README.md](README.md), [docs/commands.md](docs/commands.md) and [docs/mcp.md](docs/mcp.md). Agents using it through Claude Code should also read the skill in [skills/fmusic/SKILL.md](skills/fmusic/SKILL.md).

## What this is

`flowmusic-cli` is an unofficial Python CLI and MCP server for Google Flow Music (flowmusic.app). It signs in once with a browser, then makes plain HTTP calls to the site's `/__api` backend. [docs/how-it-works.md](docs/how-it-works.md) describes every endpoint and payload.

## Setup and checks

```bash
uv venv && uv pip install -e ".[dev]"
uv run --extra dev pytest -q          # unit tests (no network, respx mocks)
uv run --extra dev ruff check src tests
```

## Rules

- **Tests never touch the network.** Mock HTTP with `respx`. Fixtures in `tests/fixtures/` are scrubbed captures of real responses; keep them free of real user ids, emails and tokens.
- **Never commit secrets.** That includes `session.json`, cookie values, `ya29.` tokens and anything under `out/`.
- **Errors are typed.** Raise a subclass from `errors.py`; each one maps to a stable exit code, so don't renumber them. User-facing advice goes in `hint`.
- **Output channels.** Results go to stdout through `emit_json` / `out`. Progress and chatter go to stderr through `err` / `ctx.say`. `--json` output must stay one JSON object.
- **numpy/soundfile stay optional.** Import them only inside `audio/` and only after `require_game_deps()`.
- **Keep the CLI and MCP tools in sync.** A new capability belongs in `cli.py` and in `mcp_server.py`, plus `docs/commands.md` and `docs/mcp.md`.
- **The API is reverse-engineered.** When a response shape changes, update `docs/how-it-works.md` along with the code, and add a fixture or test for the new shape.
- **Be careful with live testing.** It spends real credits on the developer's account, and `clips delete` is permanent. Only delete clips you created during the test.

## Layout

```text
src/flowmusic_cli/
  cli.py              Click commands (entry point: fmusic / flowmusic)
  mcp_server.py       MCP tools + `mcp setup`
  config.py           constants + FMUSIC_* env settings
  errors.py           typed errors → exit codes
  output.py           stdout/stderr helpers
  auth/               session.py, supabase.py (refresh), browser_login.py
  api/                client.py, sse.py, generate.py, download.py
  audio/              loop.py, wavmeta.py, make.py (optional [game] extra: numpy + soundfile)
tests/                pytest + respx
docs/                 user + contributor docs
skills/fmusic/        Claude Code skill
.claude-plugin/       Claude Code plugin + marketplace manifest
.mcp.json             MCP server config used by the plugin
server.json           MCP Registry metadata
```

## Releasing

1. Bump `version` in `pyproject.toml`, `src/flowmusic_cli/__init__.py`, `server.json` (twice) and `.claude-plugin/plugin.json`, then run `uv lock`.
2. Add a section to `CHANGELOG.md` (Added / Changed / Fixed, plus anything users must do differently).
3. `git tag vX.Y.Z && git push --tags`. CI runs the tests, publishes to PyPI (trusted publishing), then publishes `server.json` to the MCP Registry.
4. Create the GitHub release from the changelog section: `gh release create vX.Y.Z --title vX.Y.Z --notes-file <section>`.
