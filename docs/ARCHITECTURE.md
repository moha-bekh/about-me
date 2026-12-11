# Architecture

```
collector/
├── __main__.py / cli.py   commands (doctor, discover, collect, verify, report, export, audit-repo)
├── platform_env.py        OS/arch detection + per-OS data locations (macOS / Linux, XDG aware)
├── machine.py             stable machine id + environment description
├── config.py              local, non-versioned user config (<data_root>/config.json)
├── runner.py              collection pipeline, coverage, integrity, checksums, legacy migration
├── core.py                Source registry, file strategies (copy / redact / restricted / metadata), SQLite snapshots
├── common.py              hashing, timestamps, secret redaction, idempotent placement, sandboxed subprocesses
├── report.py              reports/*.md from inventory/*
├── verify.py / export.py / audit_repo.py
└── adapters/              one module per source family, independent of each other
    ├── ai.py              Claude Code, Codex CLI, Zed agent threads, detection of other agents
    ├── git_repos.py       repository discovery, metadata, commit history (no source code)
    ├── shells.py          zsh/bash/fish/… histories, zoxide
    ├── browsers.py        Firefox family, Chromium family, Safari (detection)
    ├── editors.py         Zed, Neovim/Vim, VS Code family (VS Code, VSCodium, Cursor, Windsurf), detection
    ├── devtools.py        Homebrew/Linuxbrew receipts, pacman/apt logs, cargo, npm, VMs, containers
    └── docs.py            documentation inventory, archive listings
collector/imports/         account exports and archives, written to <data-root>/imports/<source>/<id>/
    ├── store.py           shared layout: raw/, restricted/{native,parsed}/, manifest, checksums, report
    ├── google_takeout.py  YouTube + My Activity (JSON and HTML exports)
    ├── chatgpt.py         ChatGPT data export
    ├── claude_code.py     Claude Code transcripts from archives / copied folders
    ├── github.py          REST commits, gh pull-request JSON, security log
    ├── documents.py       documents from archives / folders, macOS AppleDouble metadata
    └── school42.py        42 campus attendance
tests/                     unittest suite, fictitious fixtures only
```

## Adapter contract
* Locate data only through `platform_env` (never hard-code a path or a personal name).
* Absent source → a `Source` with status `not_found`; unreadable → `inaccessible` (logged, never bypassed).
* Read sources with `open(..., "rb")` only; SQLite only through `ctx.sqlite_snapshot` (byte copy of db+wal to a temp dir,
  consolidated with the backup API). Git only through read-only commands with `GIT_OPTIONAL_LOCKS=0`, `gc.auto=0`, `maintenance.auto=false`.
* Write only through `ctx.handle` / `ctx.write_derived` / `place_*` into the data directory.
* External commands run through `common.run`, with HOME/XDG pointed to a throw-away sandbox (several CLIs write state on
  `--version`); what they wrote is listed in `inventory/subprocess_side_effects.json`. Commands known to write into the real
  home even so (`npm`, `pip list`) are not used; container CLIs are only called if a daemon already runs.
* An adapter crash is caught, logged (`inventory/errors.jsonl`) and does not stop the other adapters.

## OS support matrix (data locations)

| Source | macOS | Linux |
|---|---|---|
| Claude Code / Codex | `~/.claude`, `~/.codex` | same |
| Zed | `~/Library/Application Support/Zed` | `$XDG_DATA_HOME/zed` |
| Firefox | `~/Library/Application Support/Firefox/Profiles` | `~/.mozilla/firefox`, snap, flatpak, LibreWolf, Zen |
| Chromium family | `~/Library/Application Support/<vendor>` (often TCC-blocked) | `$XDG_CONFIG_HOME/{google-chrome,chromium,BraveSoftware,…}`, snap, flatpak |
| Safari | `~/Library/Safari` (TCC-blocked → detection only) | — |
| VS Code family | `~/Library/Application Support/{Code,Cursor,…}` | `$XDG_CONFIG_HOME/{Code,Cursor,…}` |
| Neovim | `$XDG_STATE_HOME/nvim` | same |
| zoxide | `~/Library/Application Support/zoxide` | `$XDG_DATA_HOME/zoxide` |
| Package history | Homebrew receipts | pacman.log, apt history.log, Linuxbrew receipts |
