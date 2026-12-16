# about-me — collector

*Formerly "Learning Engine — collector (phase 00)".*

Local, read-only collector of one person's learning and developer-activity traces (AI agent sessions, Git history,
shell histories, editors, browser history, documentation, development tools) on each machine, plus importers for
account exports and archives (Google Takeout, ChatGPT, Claude Code archives, GitHub, documents, backups, 42 attendance).
The same code runs on every machine; each machine writes into its own private data directory.

* **Code** (this repository, versionable): any clone, e.g. `~/about-me/`
* **Data** (private, never versioned): `~/about-me-data/<machine-id>/` (override with `--data-root` or `$ABOUT_ME_DATA_ROOT`).
  A machine that already has `~/learning-engine-data/` keeps using it (and `$LE_DATA_ROOT` is still honoured): nothing is moved.

Python 3 standard library only. Nothing is installed, nothing is sent over the network, no `sudo`.

## Quick start (any machine)

```sh
git clone <your-remote>/about-me.git ~/about-me
cd ~/about-me
python3 -m collector doctor             # environment, permissions, data root, machine id
python3 -m collector discover           # where sources are (counts / sizes only)
python3 -m collector collect --dry-run  # full analysis, copies nothing
python3 -m collector collect            # collect into <data-root>/<machine-id>/
python3 -m collector verify             # checksums, manifest, permissions, schema
python3 -m collector report             # regenerate reports/
python3 -m collector export             # shareable archive, sensitive/unverified data excluded
python3 -m unittest discover -s tests -t .   # test suite (fictitious data only)
```

Optional personal settings (identities, excluded paths…) go in `<data-root>/config.json`
— copy `config.example.json`. That file is outside the repository on purpose.

## Your own about-me page

```sh
python3 -m collector collect                 # your traces on this machine (repeat on each machine)
python3 -m collector import-takeout <zip>    # optional: account exports (see docs/COMMANDS.md)
python3 -m collector profile                 # -> <data-root>/profile/site/index.html
```

1. **Identities.** In `<data-root>/config.json`, list every e-mail you have committed with
   (`identity_emails`: old addresses, 42 cluster addresses, GitHub noreply). Commits signed by other
   addresses are not counted as yours.
2. **Text.** The numbers are measured; your tools, projects and books are written by hand in
   `~/.config/about-me/content.js`. Start from the template:
   `mkdir -p ~/.config/about-me && cp content.example.js ~/.config/about-me/content.js`
3. Run `profile` again and open `<data-root>/profile/site/index.html`.

Everything stays on your machine: the data root is never versioned, and nothing is sent anywhere.
Read [docs/PRIVACY.md](docs/PRIVACY.md) before sharing the generated page.

## Platform status

| Platform | Status |
|---|---|
| macOS 27 arm64 (MacBook Air M1) | tested: unit tests, end-to-end tests, real dry-run + collection |
| Arch Linux x86_64 | tested on bare metal (Python 3.14) and in a local Arch VM (OrbStack): unit + end-to-end tests, real doctor/discover/collect/verify/export, real imports (Takeout HTML, Claude Code archive, GitHub, documents) |
| Arch Linux aarch64 | tested in a local Arch VM: unit + end-to-end tests |
| Linux x86_64 VPS (Debian/Ubuntu…) | **not tested yet** — apt history parser is unit-tested only |
| 42 campus Linux (no sudo) | **not tested yet** — designed for it (no sudo, user-only paths, `--data-root` for small home quotas) |
| Python 3.8 – 3.13 | targeted (no 3.9+ syntax), **only 3.14/3.15 actually tested** |

See [docs/COMMANDS.md](docs/COMMANDS.md), [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md),
[docs/SCHEMA.md](docs/SCHEMA.md), [docs/PRIVACY.md](docs/PRIVACY.md).
