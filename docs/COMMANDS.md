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
python3 -m collector collect --data-root /path/with/space/about-me-data

# refresh later
git pull && python3 -m collector collect && python3 -m collector verify

# prepare a shareable archive after reviewing raw/
python3 -m collector export
```

## Exit codes
`0` success · `1` check failed (doctor/verify/audit-repo) · `2` no data directory yet.

## import-takeout — Google Takeout (per account)

```sh
python3 -m collector import-takeout ~/Downloads/<dir>/takeout-*.zip --account <google-address> --dry-run
python3 -m collector import-takeout ~/Downloads/<dir>/takeout-*.zip --account <google-address>
python3 -m collector verify --dir <data-root>/imports/google-takeout/<account-id>
```

- Zips are read in place (never extracted to disk, never modified) and copied byte-for-byte to `restricted/native/`.
- Output: `<data-root>/imports/google-takeout/<account-id>/` (`account-id` = salted hash of the address).
- Parsed: YouTube watch/search history, subscriptions, playlists; any "My Activity" product (e.g. Gemini Apps).
  Histories are read in JSON or HTML (French and English exports); when both exist, JSON wins.
- HTML dates carry the zone label Google printed (e.g. `CET`); it is used for the UTC conversion. Google prints a single
  label for a whole export, so summer dates labelled `CET` may be 1 h off: the report says how many.
- YouTube "Vous avez consulté / Viewed" entries (community posts) are counted apart (`posts_viewed`), not as videos.
- `raw/` keeps technical items only (heuristic) + daily counts; full normalised records go to `restricted/parsed/`.
  Ads are excluded; messages, uploaded videos and channel settings are never parsed.
- Re-running is idempotent; importing new zips for the same account adds to the same directory.
- Import directories are not included by `export` yet.
- Optional config key `youtube_technical_channels`: extra channel titles to classify as technical.

## import-backup — backups / external disks of old dev folders

```sh
python3 -m collector import-backup /Volumes/<disk>/backup/dev --label <name> --dry-run
python3 -m collector import-backup /Volumes/<disk>/backup/dev --label <name> [--exclude rel/path] [--high-sensitivity rel/path]
python3 -m collector verify --dir <data-root>/imports/backups/<name>
```

- The backup root is treated as a pseudo-home: the `git` and `documents` adapters run on it unchanged (read only).
- Output: `<data-root>/imports/backups/<label>/` — kept apart from machine directories (no merge, no dedup yet).
- Git: commit history + attribution (same identity rules as `collect`); no source code copied.
- Documents: inventory; text documents ≤ 2 MiB copied byte-exact to `restricted/documentation/` (never `raw/`);
  `--high-sensitivity` paths are metadata-only, `--exclude` paths are never read.
- Filesystem dates of a copied backup are copy dates: only dates inside the data (commits, reflogs) count as activity.

## import-chatgpt — ChatGPT data export (per account)

```sh
python3 -m collector import-chatgpt ~/Downloads/<dir>/<export>.zip --account <address> [--dry-run]
python3 -m collector verify --dir <data-root>/imports/chatgpt/<account-id>
```

- Zip read in place, copied byte-exact to `restricted/native/` (attachments never extracted).
- `raw/chatgpt/`: per-conversation metrics (no text), user prompts (secret-redacted, high risk, never exported by
  default), daily counts. Assistant answers, reasoning summaries and abandoned branches: `restricted/parsed/` only.
- `user.json` / `user_settings.json` (e-mail, birth date) are never parsed.
- Counts use the displayed branch of each conversation (`current_node` path).

## import-claude-ai — claude.ai data export (per account)

The export arrives as a `manifest-*.json` listing one download link per zip (`conversations-000.zip`,
`projects-000.zip`, `memories-000.zip`, `frames-000.zip`, `light_metadata-000.zip`). Each link expires 24 h after
the export and may work only once: open each in the browser logged in to that account, then import the zips.

```sh
python3 -m collector import-claude-ai <dir>/*-000.zip --account <address> [--dry-run]
python3 -m collector verify --dir <data-root>/imports/claude-ai/<account-id>
```

- Zips read in place, copied byte-exact to `restricted/native/`.
- `raw/claude-ai/`: per-conversation metrics (no text), human prompts (secret-redacted, high risk, never exported by
  default), daily counts. Assistant text, thinking and abandoned branches: `restricted/parsed/` only.
- Projects are counted (dates, number of documents); memories, artifacts and `light_metadata` (identity, login
  history) are never parsed.
- The displayed branch is inferred as the path from each conversation's latest message to its root.
- The profile counts these prompts with the other web assistants (Gemini, ChatGPT), and the knowledge map reads them
  as questions.

## import-42-attendance — 42 campus presence (badge)

Save the dashboard API response in the browser (logged in) — copy the *response* only, never headers/HAR (cookies):
`https://dash.42paris.fr/api/v1/attendance/attendance/me?start=<ISO>&end=<ISO>&includeEntries=true`

```sh
python3 -m collector import-42-attendance ~/Downloads/<dir>/me.json [dashboard.xlsx] --login <42-login>
```

- Measures badge presence on campus (building access control): not cluster logtime, not work time.
- The dashboard's `.xlsx` export (sheets Monthly / Daily / Entries) is parsed like the API JSON; give either or both.
- Hours per day are recomputed from sessions (exact duplicates removed, overlaps merged, cut at local midnight)
  and checked against the API's daily totals. ISO durations in months/years are never converted (ambiguous).
- Output: `<data-root>/imports/42-attendance/<account-id>/raw/42/{sessions,daily,monthly}.jsonl`.

## import-claude-code — Claude Code transcripts from archives or copied folders

```sh
python3 -m collector import-claude-code <archive.tar.gz|.zip|folder>... --label <name> [--dry-run]
python3 -m collector verify --dir <data-root>/imports/claude-code/<name>
```

- For transcripts no longer in `~/.claude` (another machine, an old path, a project archive). Transcripts are found
  anywhere inside: `<project>/<session>.jsonl`, `<project>/<session>/subagents/[workflows/<wf>/]agent-*.jsonl`.
- Archives are read in place and copied byte-exact to `restricted/native/`; folders are read in place, not copied.
- A session present in several inputs is counted once (largest copy wins). The report says how many sessions are
  also in this machine's `~/.claude` (those are already covered by `collect`).
- `raw/claude-code/`: per-transcript metrics (same definitions as `collect`), user prompts (secret-redacted, high
  risk), daily counts. Assistant answers and tool outputs stay in the archive copy.

## import-github — GitHub API exports and security log

```sh
python3 -m collector import-github <files>.json[.gz] --account <github-login> [--dry-run]
```

- Format detected from content: REST commit lists (`sha` + `commit`), `gh … --json` pull requests (list or
  `{"prs": [...]}`), security log export (JSON/JSONL, optionally gzip). Unrecognised files are reported, not imported.
- `raw/github/`: commits (metadata + subject line), pull requests (metadata and counts: commits, files, lines,
  comments, reviews), repository lifecycle events (create, rename, transfer, visibility…), security-log events per day.
- Bodies, comments, review text, user agents, token hashes and key fingerprints: `restricted/parsed/` only.

## import-documents — roadmaps, notes and other documents from archives or folders

```sh
python3 -m collector import-documents <archive.tar|.zip|folder>... --label <name> [--dry-run]
```

- Every file inventoried (size, sha256, date recorded by the archive); text documents ≤ `doc_copy_max_bytes` copied
  byte-exact to `restricted/documents/` (never `raw/`).
- macOS AppleDouble companions (`._name`, e.g. from `tar --mac-metadata`) are decoded into metadata of their file:
  extended-attribute names, and the quarantine record (agent such as `sharingd` = AirDrop, and arrival time).

## profile — public-profile aggregates and a local about-me page

```sh
python3 -m collector profile
# -> <data-root>/profile/profile.json, profile.data.js, site/index.html (open it in a browser)
```

- Aggregates only (counts per month / weekday / hour, per project and language, model, tool, channel and
  documentation-domain names, merged public PRs). Never prompts, messages, URLs, page titles, commit subjects or paths.
- Projects under `high_sensitivity_paths` are never shown. Optional `profile` key in config.json:
  `{"name", "handle", "headline", "location", "links", "hidden_projects": [...], "rename_projects": {"old": "new"},
  "hide_terms": ["word"]}` (hide_terms: case-insensitive; any project or merged PR whose name, repo or title contains one is dropped).
- Also: time invested (42 presence hours; technical-video hours *estimated* from gaps between views, as a range,
  since Takeout has no durations) and a knowledge map: ~40 notions matched in what was watched, searched, read and
  asked (learned) and in commits and coding-agent prompts (practised) — counts, first months and projects only.
- Hand-written text (tools, projects, books, words to hide) comes from `~/.config/about-me/content.js`
  (or `$ABOUT_ME_CONTENT`, or `--content`); start from `content.example.js`. The tools section is hidden when it has no tools.
- The page (`site/` in this repository) is a local draft: review it before publishing anything.
