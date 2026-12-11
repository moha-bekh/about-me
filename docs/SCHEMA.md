# Data layout and schema — version 1.0.0

`SCHEMA_VERSION` (collector/__init__.py) is written in every JSON document. MAJOR changes = incompatible layout.
`verify` refuses documents whose MAJOR differs.

```
<data_root>/                       default ~/about-me-data (legacy ~/learning-engine-data if present)  (.gitignore: *)
├── config.json                    local user config (optional, see config.example.json)
└── <machine-id>/                  m-<20 hex>, sha256(salt + platform UUID)
    ├── machine.json               environment description, machine id, previous ids
    ├── manifest.json              run metadata + every collected artefact (path, sha256, size, source_id,
    │                              source_path, source_sha256, transformation, privacy_scope, privacy_risk, write_status)
    ├── checksums.sha256           sha256 of every file (exports/ and dry-run/ excluded) — `shasum -a 256 -c` / `sha256sum -c`
    ├── raw/<category>/            exportable candidates: secret-redacted copies (native format) + derived JSONL
    ├── restricted/native/…        byte-exact native copies needing review (full browser DBs, shell histories,
    │                              originals of redacted files, SQLite snapshots); restricted/documentation/ (doc copies)
    ├── inventory/
    │   ├── sources.json           one record per logical source (see below)
    │   ├── repositories.json      identities + one record per Git repository
    │   ├── files.jsonl            one line per source file examined (path, size, mtime, birthtime, sha256, status…)
    │   ├── coverage.json          activity per month per source over the period (2023-11 → today)
    │   ├── errors.jsonl           errors / warnings / inaccessible sources
    │   ├── source_integrity.json  sources re-checked after the run (unchanged / changed by their app / missing)
    │   ├── subprocess_side_effects.json
    │   └── discovery.json         output of `discover`
    ├── reports/                   SUMMARY, COLLECTION_REPORT, DATA_QUALITY, PRIVACY_REPORT, NEXT_STEPS
    ├── exports/                   archives produced by `export`
    ├── legacy/                    byte copy of a pre-0.2 single-directory collection, if one existed
    └── dry-run/                   output of `collect --dry-run`
```

## Source record (`inventory/sources.json` → `sources[]`)

| Field | Meaning |
|---|---|
| `id` | deterministic `src-<16 hex>` (uuid5 of machine id + key) — stable across runs |
| `key` | human key, e.g. `codex/sessions`, `browser/firefox/<profile>` |
| `category` | `ai-agents`, `git`, `shells`, `editors`, `documentation`, `browsers`, `development-tools`, `excluded`, `meta` |
| `application`, `source_type`, `origin_path`, `format`, `machine_id` | origin |
| `status` | `collected`, `inventoried` (dry-run), `metadata_only`, `excluded`, `inaccessible`, `not_found`, `found_not_collected`, `not_applicable`, `error` |
| `collection_method`, `transformations[]` | how data were obtained / transformed |
| `privacy_risk` | `low`, `medium`, `high`, `critical` — drives the export policy |
| `completeness` | free text (truncation, retention limits…) |
| `file_count`, `size_bytes`, `record_count` | volumes |
| `first_activity`, `last_activity`, `timestamped_records`, `records_without_timestamp`, `incoherent_timestamps`, `distinct_active_days`, `records_per_month`, `records_before_period_start` | **activity dates found inside the data** |
| `filesystem_mtime_min/max` | filesystem dates, kept separate from activity dates |
| `redactions` | count of secret replacements by pattern |
| `metrics` | source-specific computed metrics (with their definitions) |
| `errors[]`, `notes`, `destinations[]`, `collected_at` | |

Merging several machines: concatenate `sources[]` / artefacts keyed by `machine_id`; ids are unique per machine.
