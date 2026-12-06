# Commands

All commands: `python3 -m collector <command> [--data-root DIR] [--json]`, run from the repository root.
Output is limited to counts, paths and statuses — never the content of collected histories.

| Command | Writes | Purpose |
|---|---|---|
| `doctor` | nothing (a write test in the data root) | Python/OS/arch, git, data-root writability and location (must be outside the repo), free space, machine id, OS-protected sources (macOS TCC), 42 hint. Exit 1 if a blocking check fails. |
| `discover` | `<data>/<id>/inventory/discovery.json` | Existence, file count and size of every known source location for this OS, plus Git repositories found. No file content is read. `--all` also lists absent locations. |
| `collect --dry-run` | `<data>/<id>/dry-run/` (inventory + reports only) | Everything a collection does (hashing, parsing, metrics, coverage) except copying data. |
| `collect` | `<data>/<id>/` | Collection. Incremental and idempotent (see below). `--only git,shells` / `--skip browsers` accept adapter names or groups (`ai, git, shells, browsers, editors, devtools, docs`; adapters: `claude-code, codex, zed-agent, other-agents, git, shells, firefox, chromium, safari, editors, devtools, documents, archives`). |
| `verify` | nothing | Re-hashes every file listed in `checksums.sha256`, checks manifest hashes, permissions (no group/other access), schema versions. Exit 1 on failure. `--machine ID` to check another machine's directory. |
| `report` | `reports/*.md`, `checksums.sha256` | Regenerate the Markdown reports from `inventory/`. |
| `export` | `<data>/<id>/exports/*.tar.gz` | Shareable archive. Excludes by default: `restricted/`, `legacy/`, unverified files, high-risk sources (AI transcripts, prompt and shell histories…) unless approved in `config.json` (`export_approved_sources`) or `--include-high-risk`. Home path → `~`; machine.json user/host/home hashed; third-party Git identities hashed. `--include-file-inventory` adds `files.jsonl`. |
| `audit-repo` | nothing | Scans this repository (files + Git history) for personal markers computed at runtime (user name, home path, host name, git identity, config identities, `--marker X`), secret patterns and data-like files. Prints file:line and category only. Exit 1 on findings. |

## Incremental / idempotent behaviour

* An artefact whose content did not change is not rewritten (`write_status: unchanged`).
* An append-only source that grew (prompt histories, transcripts) is rewritten and marked `appended` — the old copy is a prefix, nothing is lost.
* Any other change keeps the previous artefact in a sibling `_previous/<sha12>__<name>` (the 3 most recent versions are kept): if a source is truncated by its application, older collected data survive.
* Artefacts whose source disappeared stay on disk and in the manifest (`retained_from_previous_run`).
* The machine id is derived from the platform UUID, so re-runs (and re-clones of the repo) land in the same directory.

## Typical workflows

```sh
# 42 machine: small home quota -> data on a bigger volume you own (beware: goinfre is per-workstation and wiped)
python3 -m collector collect --data-root /path/with/space/learning-engine-data

# refresh later
git pull && python3 -m collector collect && python3 -m collector verify

# prepare a shareable archive after reviewing raw/
python3 -m collector export
```

## Exit codes
`0` success · `1` check failed (doctor/verify/audit-repo) · `2` no data directory yet.
