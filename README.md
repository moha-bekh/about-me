# Learning Engine — collector (phase 00)

Local, read-only collector of historical developer-activity traces (AI agent sessions, Git history,
shell histories, editors, browser history, documentation, development tools) for one user on one machine.
The same code runs on every machine; each machine writes into its own private data directory.

* **Code** (this repository, versionable): `~/learning-engine-collector/`
* **Data** (private, never versioned): `~/learning-engine-data/<machine-id>/` (override with `--data-root` or `$LE_DATA_ROOT`)

Python 3 standard library only. Nothing is installed, nothing is sent over the network, no `sudo`.

## Quick start (any machine)

```sh
git clone <your-remote>/learning-engine-collector.git ~/learning-engine-collector
cd ~/learning-engine-collector
python3 -m collector doctor             # environment, permissions, data root, machine id
python3 -m collector discover           # where sources are (counts / sizes only)
python3 -m collector collect --dry-run  # full analysis, copies nothing
python3 -m collector collect            # collect into ~/learning-engine-data/<machine-id>/
python3 -m collector verify             # checksums, manifest, permissions, schema
python3 -m collector report             # regenerate reports/
python3 -m collector export             # shareable archive, sensitive/unverified data excluded
python3 -m unittest discover -s tests -t .   # test suite (fictitious data only)
```

Optional personal settings (identities, excluded paths…) go in `~/learning-engine-data/config.json`
— copy `config.example.json`. That file is outside the repository on purpose.

## Platform status

| Platform | Status |
|---|---|
| macOS 27 arm64 (MacBook Air M1) | tested: unit tests, end-to-end tests, real dry-run + collection |
| Arch Linux x86_64 | tested in a local Arch VM (OrbStack, x86_64): unit + end-to-end tests, real doctor/discover/collect/verify/export |
| Arch Linux aarch64 | tested in a local Arch VM: unit + end-to-end tests |
| Linux x86_64 VPS (Debian/Ubuntu…) | **not tested yet** — apt history parser is unit-tested only |
| 42 campus Linux (no sudo) | **not tested yet** — designed for it (no sudo, user-only paths, `--data-root` for small home quotas) |
| Python 3.8 – 3.13 | targeted (no 3.9+ syntax), **only 3.14/3.15 actually tested** |

See [docs/COMMANDS.md](docs/COMMANDS.md), [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md),
[docs/SCHEMA.md](docs/SCHEMA.md), [docs/PRIVACY.md](docs/PRIVACY.md).
