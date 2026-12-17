# Changelog

All notable changes to `flowmusic-cli` are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses [semantic versioning](https://semver.org/).

## [0.3.0] - 2026-12-17

Flow Music was redesigned in December 2026 and its new model, **Lyria 4**, is now the default on the site. This release makes it the default in `fmusic` too, and adds the Lyria 4 editor.

### Added
- `fmusic edit cover | extend | replace`: Lyria 4 edits of an existing clip, like the Editor in the web app.
  - `cover` re-makes the whole song in another style (`--strength` 0–1).
  - `extend` adds `--seconds`, from the end or `--from` a time you choose.
  - `replace` re-makes one or more `--section START-END` parts and keeps the rest.
  - All three take `-i/--instruction`, `--title` and `-n/--count`.
- MCP tool `fmusic_edit` with the same three edits.
- `--direct` now works with Lyria 4. It writes a song plan (`lyria__write_song_plan`) and renders it (`lyria__generate_song`). Your lyrics and title are kept exactly, and `-n` renders more takes of the same plan.
- `CHANGELOG.md`.

### Changed
- **The default model is now `Lyria 4`** for `generate`, `chat`, `--direct` and the MCP tools. Use `-m "Lyria 3.5"` for the previous model. `--direct -m "Lyria 3.5"` still sends your prompt word for word.
- The docs now cover the new audio host (`media.flowmusic.app`), the single "main" conversation of the new web app, and the Lyria 4 tools ([how it works](docs/how-it-works.md)).

### Compatibility
- Nothing was removed. Commands, options, JSON output and exit codes are unchanged. Scripts that relied on the old default model should pass `-m "Lyria 3.5"`.

## [0.2.0] - 2026-11-05

### Added
- `--loop` for `generate`, `chat` and `clips download`, plus `fmusic loop`: seamless game-music loops with a RIFF `smpl` chunk (optional `[game]` extra).

## [0.1.1] - 2026-11-05

### Fixed
- Publishing to the MCP Registry: `server.json` description shortened to the registry's 100-character limit.

## [0.1.0] - 2026-11-04

- First release: browser sign-in, `generate`, `chat`, `clips`, `stems`, `upload`, `conversations`, `credits`, `models` and the MCP server.

[0.3.0]: https://github.com/JvanLeeuwen4/flowmusic-cli/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/JvanLeeuwen4/flowmusic-cli/compare/v0.1.1...v0.2.0
[0.1.1]: https://github.com/JvanLeeuwen4/flowmusic-cli/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/JvanLeeuwen4/flowmusic-cli/releases/tag/v0.1.0
