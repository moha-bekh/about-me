"""Command-line interface: python3 -m collector <command> [options]

Commands print counts, paths and statuses only — never the content of collected histories.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys

from . import SCHEMA_VERSION, __version__
from . import config as config_mod
from .common import iso, now, write_json
from .machine import describe, machine_id
from .platform_env import (Env, agent_locations, chromium_roots, detect, firefox_profile_roots, fish_history,
                           nvim_state, obsidian_config, safari_dir, vscode_family, zed_dir, zoxide_db)


def _env_and_root(args) -> tuple[Env, str]:
    env = detect(home=args.home) if getattr(args, "home", None) else detect()
    root = os.path.realpath(args.data_root or config_mod.default_data_root(env.home))
    return env, root


def _p(obj):
    print(json.dumps(obj, indent=2, ensure_ascii=False, default=str))


# ------------------------------------------------------------------ doctor
def cmd_doctor(args) -> int:
    env, root = _env_and_root(args)
    checks = []

    def chk(name, ok, detail=""):
        checks.append({"check": name, "ok": bool(ok), "detail": detail})

    chk("python >= 3.8", sys.version_info >= (3, 8), sys.version.split()[0])
    chk("os supported", env.system in ("darwin", "linux"), f"{env.system} {env.arch} {env.distro.get('PRETTY_NAME', '')}".strip())
    chk("git available", shutil.which("git"), shutil.which("git") or "git not found: repository adapter will report errors")
    chk("sqlite3 module", __import__("sqlite3").sqlite_version, __import__("sqlite3").sqlite_version)
    chk("not running as root", os.geteuid() != 0, "the collector must run as the user owning the data")
    try:
        os.makedirs(root, mode=0o700, exist_ok=True)
        t = os.path.join(root, ".doctor-write-test")
        with open(t, "w") as f:
            f.write("ok")
        os.remove(t)
        chk("data root writable", True, root)
    except OSError as e:
        chk("data root writable", False, f"{root}: {e}")
    code_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    chk("data root outside code repository", not os.path.realpath(root).startswith(os.path.realpath(code_dir) + os.sep), root)
    try:
        du = shutil.disk_usage(root)
        chk("free space >= 2 GiB", du.free >= 2 * 1024 ** 3, f"{du.free / 1024 ** 3:.1f} GiB free at data root")
    except OSError as e:
        chk("free space", False, str(e))
    if env.is_42:
        chk("42 campus hint", True, "home quota is small on 42 machines: consider --data-root on a larger volume "
                                    "(e.g. goinfre — but goinfre is local to one workstation and may be wiped)")
    mid, method = machine_id(env, root)
    chk("machine id", True, f"{mid} ({method})")
    if env.is_mac:
        for name, p in (("Safari (TCC)", safari_dir(env)), ("Chrome (TCC)", chromium_roots(env)["Google Chrome"])):
            if p and os.path.exists(p):
                try:
                    os.listdir(p)
                    chk(f"{name} readable", True, p)
                except PermissionError:
                    chk(f"{name} readable", False, "blocked by macOS privacy protection — will be reported, not bypassed")
    cfgp = os.path.join(root, "config.json")
    chk("local config", True, cfgp if os.path.exists(cfgp) else "absent (defaults used) — see config.example.json")
    _p({"collector_version": __version__, "schema_version": SCHEMA_VERSION, "home": env.home, "data_root": root, "checks": checks})
    return 0 if all(c["ok"] for c in checks if not c["check"].endswith("readable")) else 1


# ---------------------------------------------------------------- discover
def _scan(path: str, limit=200000) -> dict:
    """Existence / file count / size, without reading file contents and without following symlinks."""
    if os.path.islink(path):
        return {"exists": True, "symlink": True}
    if not os.path.exists(path):
        return {"exists": False}
    if os.path.isfile(path):
        return {"exists": True, "files": 1, "bytes": os.path.getsize(path)}
    n = b = 0
    try:
        for dp, dns, fns in os.walk(path, followlinks=False):
            for fn in fns:
                try:
                    b += os.lstat(os.path.join(dp, fn)).st_size
                except OSError:
                    pass
                n += 1
                if n >= limit:
                    return {"exists": True, "files": n, "bytes": b, "truncated_scan": True}
    except PermissionError as e:
        return {"exists": True, "error": f"permission denied ({e.__class__.__name__})"}
    if n == 0:
        try:
            os.listdir(path)
        except PermissionError:
            return {"exists": True, "error": "permission denied (OS privacy protection?)"}
    return {"exists": True, "files": n, "bytes": b}


def _home_rel(env: Env, path: str) -> str:
    """Unique, user-name-free label for a location: ~/relative/path when under home."""
    rel = os.path.relpath(path, env.home)
    return path if rel.startswith("..") else "~/" + rel


def discover_locations(env: Env) -> dict[str, dict[str, str]]:
    h = env.h
    loc = {
        "ai-agents": {"Claude Code transcripts": h(".claude", "projects"), "Claude Code prompt history": h(".claude", "history.jsonl"),
                      "Codex sessions": h(".codex", "sessions"), "Codex archived sessions": h(".codex", "archived_sessions"),
                      "Codex prompt history": h(".codex", "history.jsonl"), "Zed agent threads": os.path.join(zed_dir(env), "threads")},
        "shells": {"zsh (.zsh_history)": h(".zsh_history"), "zsh (.zhistory)": h(".zhistory"), "bash": h(".bash_history"),
                   "fish": fish_history(env), "zoxide": zoxide_db(env)},
        "editors": {"Zed": os.path.join(zed_dir(env), "db"), "Neovim state": nvim_state(env), "Vim viminfo": h(".viminfo"),
                    **{n: p for n, p in vscode_family(env).items()}},
        "browsers": {**{f"Firefox ({_home_rel(env, r)})": r for r in firefox_profile_roots(env)},
                     **chromium_roots(env), **({"Safari": safari_dir(env)} if safari_dir(env) else {})},
        "documentation": {"Obsidian config": obsidian_config(env)},
        "development-tools": {"cargo installs": h(".cargo", ".crates2.json"), "npm logs": h(".npm", "_logs")},
    }
    loc["ai-agents"].update({f"{k} (detect)": v for k, vs in agent_locations(env).items() for v in vs[:1]})
    return loc


def cmd_discover(args) -> int:
    env, root = _env_and_root(args)
    mid, method = machine_id(env, root)
    res = {"schema_version": SCHEMA_VERSION, "machine_id": mid, "generated_at": iso(now()), "os": env.system,
           "arch": env.arch, "locations": {}}
    for cat, items in discover_locations(env).items():
        res["locations"][cat] = {name: {"path": p, **_scan(p)} for name, p in items.items()}
    from .adapters.git_repos import discover as git_discover
    from .core import Ctx
    out = os.path.join(root, mid)
    os.makedirs(os.path.join(out, "inventory"), mode=0o700, exist_ok=True)
    ctx = Ctx(out, "dry-run", mid, env=env, cfg=config_mod.load(root))
    repos = git_discover(ctx, None)
    res["git_repositories"] = {"total": len(repos), "vendored_or_third_party_paths": sum(1 for r in repos if r["vendored"]),
                               "by_kind": {k: sum(1 for r in repos if r["kind"] == k) for k in sorted({r["kind"] for r in repos})},
                               "paths": [r["rel"] for r in repos if not r["vendored"]]}
    write_json(os.path.join(out, "inventory", "discovery.json"), res)
    import shutil as _sh
    _sh.rmtree(ctx.tmp, ignore_errors=True)
    if args.json:
        _p(res)
    else:
        print(f"machine {mid}  {env.system}/{env.arch}  home={env.home}")
        for cat, items in res["locations"].items():
            print(f"\n[{cat}]")
            for name, r in items.items():
                if r.get("exists"):
                    extra = r.get("error") or (f"{r.get('files', 0)} files, {r.get('bytes', 0) / 1048576:.1f} MiB" if "files" in r else "symlink")
                    print(f"  + {name:38s} {extra}")
                elif args.all:
                    print(f"  - {name:38s} absent")
        g = res["git_repositories"]
        print(f"\n[git] {g['total']} repositories ({g['vendored_or_third_party_paths']} vendored/third-party paths)")
        print(f"\nwritten: {os.path.join(out, 'inventory', 'discovery.json')}")
    return 0


# ----------------------------------------------------------------- collect
def cmd_collect(args) -> int:
    env, root = _env_and_root(args)
    from .runner import run_collect
    s = run_collect(env, root, dry_run=args.dry_run, skip=set(filter(None, (args.skip or "").split(","))),
                    only=set(filter(None, (args.only or "").split(","))), quiet=args.quiet)
    return 0 if s else 1


def _data_dir(args) -> str:
    env, root = _env_and_root(args)
    if getattr(args, "dir", None):
        out = os.path.realpath(args.dir)
        if not (out + os.sep).startswith(root + os.sep):
            print(f"--dir must be inside the data root {root}", file=sys.stderr)
            sys.exit(2)
        if os.path.isdir(out):
            return out
    mid, _ = machine_id(env, root)
    out = os.path.realpath(args.dir) if getattr(args, "dir", None) else os.path.join(root, args.machine or mid)
    if not os.path.isdir(out):
        print(f"no data directory {out} — run `python3 -m collector collect` first", file=sys.stderr)
        sys.exit(2)
    return out


def cmd_verify(args) -> int:
    from .verify import verify_dir
    r = verify_dir(_data_dir(args))
    if args.json:
        _p(r)
    else:
        c = r["checksums"]
        print(f"data dir      : {r['data_dir']}")
        print(f"checksums     : listed={c.get('listed')} mismatch={len(c.get('mismatch', []))} missing={len(c.get('missing', []))} unlisted={c.get('unlisted_count')}")
        print(f"manifest      : artefacts={r['manifest'].get('artefacts')} bad={len(r['manifest'].get('mismatch_or_missing', []))}")
        print(f"permissions   : loose={r['permissions']['count']} dir_mode={r['permissions']['data_dir_mode']}")
        print(f"schema        : expected={r['schema']['expected']} incompatible={r['schema']['incompatible']}")
        for k in ("mismatch", "missing"):
            for x in c.get(k, [])[:20]:
                print(f"  {k}: {x}")
        print("RESULT        :", "OK" if r["ok"] else "FAILED")
    return 0 if r["ok"] else 1


def cmd_report(args) -> int:
    from .report import generate_reports
    out = _data_dir(args)
    generate_reports(out, None)
    from .runner import write_checksums
    write_checksums(out)
    print(f"reports regenerated in {os.path.join(out, 'reports')} (checksums updated)")
    return 0


def cmd_export(args) -> int:
    from .export import build_export
    env, root = _env_and_root(args)
    r = build_export(_data_dir(args), config_mod.load(root), include_high_risk=args.include_high_risk,
                     include_file_inventory=args.include_file_inventory, dest_dir=args.output)
    _p(r)
    return 0


def cmd_audit_repo(args) -> int:
    from .audit_repo import audit
    env, root = _env_and_root(args)
    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    r = audit(repo, env.home, config_mod.load(root), extra=args.marker or [])
    if args.json:
        _p(r)
    else:
        print(f"repo {r['repo']}: {r['files_scanned']} files scanned, markers: {', '.join(r['markers_checked'])}")
        print(f"git: {r['git']}" if not r["git"].get("history_findings") else f"git: {r['git']['commits']} commits, "
              f"{len(r['git']['history_findings'])} findings in history")
        for f in r["findings"]:
            print(f"  {f['kind']:34s} {f['file']}:{f['line'] or '-'}")
        print("RESULT:", "CLEAN" if r["clean"] else "FINDINGS (see above)")
    return 0 if r["clean"] else 1


def cmd_import_takeout(args) -> int:
    from .imports.google_takeout import import_takeout
    env, root = _env_and_root(args)
    zips = [os.path.realpath(z) for z in args.zips]
    missing = [z for z in zips if not os.path.isfile(z)]
    if missing:
        print("missing archive(s): " + ", ".join(missing), file=sys.stderr)
        return 2
    s = import_takeout(zips, root, args.account, dry_run=args.dry_run, cfg=config_mod.load(root))
    if args.json:
        _p({k: v for k, v in s.items() if k != "inventories"})
        return 0
    yt, ma = s.get("youtube", {}), s.get("my_activity", {})
    print(f"account {s['account_id']} — {s['archives']} archive(s){' (dry-run, nothing written)' if args.dry_run else ''}")
    print(f"  youtube watch: {yt.get('watch_user', 0)} user views ({yt.get('watch_ads_excluded', 0)} ads excluded), "
          f"{yt.get('watch_technical', 0)} technical; search: {yt.get('search_user', 0)} ({yt.get('search_technical', 0)} technical); "
          f"subscriptions: {yt.get('subscriptions', 0)} ({yt.get('subscriptions_technical', 0)} technical)")
    for prod, m in ma.items():
        print(f"  my activity / {prod}: {m['user']} entries, {m['technical_or_ai']} kept")
    for w in s.get("warnings", []):
        print(f"  WARNING: {w}")
    if s.get("redactions"):
        print(f"  redactions: {s['redactions']}")
    if not args.dry_run:
        print(f"  data: {s['data_dir']} (report: reports/IMPORT_REPORT.md)")
    return 0


def cmd_import_backup(args) -> int:
    from .runner import run_backup
    env, root = _env_and_root(args)
    r = run_backup(env, root, args.root, args.label, dry_run=args.dry_run, excluded=args.exclude or [],
                   high=args.high_sensitivity or [], quiet=args.quiet)
    return 0 if r else 1


def cmd_import_chatgpt(args) -> int:
    from .imports.chatgpt import import_chatgpt
    env, root = _env_and_root(args)
    zips = [os.path.realpath(z) for z in args.zips]
    missing = [z for z in zips if not os.path.isfile(z)]
    if missing:
        print("missing archive(s): " + ", ".join(missing), file=sys.stderr)
        return 2
    s = import_chatgpt(zips, root, args.account, dry_run=args.dry_run)
    if args.json:
        _p(s)
        return 0
    a = s["user_activity"]
    print(f"account {s['account_id']} — chatgpt{' (dry-run, nothing written)' if args.dry_run else ''}")
    print(f"  conversations: {s['conversations']} ; user messages: {s['user_messages']} ; assistant: {s['assistant_messages']} "
          f"(reasoning {s['reasoning_messages']}) ; period {a['first_activity']} -> {a['last_activity']} ({a['distinct_active_days']} days)")
    print(f"  web search msgs: {s['messages_with_web_search']} ; code blocks: {s['code_blocks']} ; images: {s['images']} ; "
          f"library files: {s['library_files']} ; shared: {s['shared_conversations']}")
    print(f"  models: {s['models']}")
    for w in s["warnings"]:
        print(f"  WARNING: {w}")
    if s["redactions"]:
        print(f"  redactions: {s['redactions']}")
    if not args.dry_run:
        print(f"  data: {s['data_dir']} (report: reports/IMPORT_REPORT.md)")
    return 0


def cmd_import_42(args) -> int:
    from .imports.school42 import import_42_attendance
    env, root = _env_and_root(args)
    files = [os.path.realpath(f) for f in args.files]
    missing = [f for f in files if not os.path.isfile(f)]
    if missing:
        print("missing file(s): " + ", ".join(missing), file=sys.stderr)
        return 2
    s = import_42_attendance(files, root, args.login, dry_run=args.dry_run)
    if args.json:
        _p(s)
        return 0
    print(f"42 attendance {s['account_id']}{' (dry-run, nothing written)' if args.dry_run else ''} — {s['measures']}")
    print(f"  sessions: {s['sessions']} (invalid {s['sessions_invalid']}) {s['first_session']} -> {s['last_session']}")
    print(f"  days with presence: {s['days_with_presence']} ; hours: {s['hours_total_from_sessions']} ; per year: {s['hours_per_year']}")
    print(f"  check vs API daily totals: {s['days_compared_with_api']} days compared, {s['days_mismatching_api']} mismatches")
    for w in s["warnings"]:
        print(f"  WARNING: {w}")
    if not args.dry_run:
        print(f"  data: {s['data_dir']} (report: reports/IMPORT_REPORT.md)")
    return 0


def _inputs(paths, dirs_ok=False):
    out = [os.path.realpath(x) for x in paths]
    missing = [x for x in out if not (os.path.isfile(x) or (dirs_ok and os.path.isdir(x)))]
    if missing:
        print("missing input(s): " + ", ".join(missing), file=sys.stderr)
    return out, missing


def cmd_import_claude_ai(args) -> int:
    from .imports.claude_ai import import_claude_ai
    env, root = _env_and_root(args)
    zips = [os.path.realpath(z) for z in args.zips]
    missing = [z for z in zips if not os.path.isfile(z)]
    if missing:
        print("missing archive(s): " + ", ".join(missing), file=sys.stderr)
        return 2
    s = import_claude_ai(zips, root, args.account, dry_run=args.dry_run)
    if args.json:
        _p(s)
        return 0
    a = s["user_activity"]
    print(f"account {s['account_id']} — claude.ai{' (dry-run, nothing written)' if args.dry_run else ''}")
    print(f"  conversations: {s['conversations']} ; user messages: {s['user_messages']} ; assistant: {s['assistant_messages']} "
          f"(thinking {s['thinking_blocks']}, tool uses {s['tool_uses']}) ; period {a['first_activity']} -> {a['last_activity']} "
          f"({a['distinct_active_days']} days)")
    print(f"  projects: {s['projects']} ; memory files: {s['memory_files']} ; artifact files: {s['artifact_files']}")
    for w in s["warnings"]:
        print(f"  WARNING: {w}")
    if s["redactions"]:
        print(f"  redactions: {s['redactions']}")
    return 0


def cmd_import_claude_code(args) -> int:
    from .imports.claude_code import import_claude_code
    env, root = _env_and_root(args)
    srcs, missing = _inputs(args.sources, dirs_ok=True)
    if missing:
        return 2
    s = import_claude_code(srcs, root, args.label, dry_run=args.dry_run, local_claude_dir=os.path.join(env.home, ".claude"))
    if args.json:
        _p(s)
        return 0
    a, g = s["user_prompt_activity"], s["sessions"]
    print(f"claude-code archive '{s['label']}'{' (dry-run, nothing written)' if args.dry_run else ''}")
    print(f"  main sessions: {g.get('main_sessions', 0)} ; subagent transcripts: {g.get('subagent_transcripts', 0)} ; "
          f"user prompts: {g.get('user_prompts', 0)} ; assistant messages: {g.get('assistant_messages', 0)} ; "
          f"tool calls: {g.get('tool_calls', 0)}")
    print(f"  prompts {a['first_activity']} -> {a['last_activity']} ({a['distinct_active_days']} days) ; "
          f"already in local ~/.claude: {s['sessions_also_in_local_claude']}")
    for w in s["warnings"]:
        print(f"  WARNING: {w}")
    if s["redactions"]:
        print(f"  redactions: {s['redactions']}")
    if not args.dry_run:
        print(f"  data: {s['data_dir']} (report: reports/IMPORT_REPORT.md)")
    return 0


def cmd_import_github(args) -> int:
    from .imports.github import import_github
    env, root = _env_and_root(args)
    files, missing = _inputs(args.files)
    if missing:
        return 2
    s = import_github(files, root, args.account, dry_run=args.dry_run)
    if args.json:
        _p(s)
        return 0
    print(f"github {s['account_id']}{' (dry-run, nothing written)' if args.dry_run else ''}")
    for i in s["inputs"]:
        print(f"  {i['file']}: {i['kind']} ({i['records']})")
    print(f"  commits: {s['commits']} ; pull requests: {s['pull_requests']} {s['pull_requests_by_state']} ; "
          f"security log: {s['security_log_events']} events, {s['repo_events']} repository events")
    for w in s["warnings"]:
        print(f"  WARNING: {w}")
    if not args.dry_run:
        print(f"  data: {s['data_dir']} (report: reports/IMPORT_REPORT.md)")
    return 0


def cmd_import_documents(args) -> int:
    from .imports.documents import import_documents
    env, root = _env_and_root(args)
    srcs, missing = _inputs(args.sources, dirs_ok=True)
    if missing:
        return 2
    s = import_documents(srcs, root, args.label, dry_run=args.dry_run,
                         max_bytes=config_mod.load(root).get("doc_copy_max_bytes", 2 * 1024 * 1024))
    if args.json:
        _p(s)
        return 0
    print(f"documents '{s['label']}'{' (dry-run, nothing written)' if args.dry_run else ''}: {s['documents']} documents "
          f"({s['text_documents']} text, {s['copied']} copied, {s['words']} words) ; macOS metadata: "
          f"{s['with_macos_metadata']} {s['quarantine_agents'] or ''}")
    for w in s["warnings"]:
        print(f"  WARNING: {w}")
    if not args.dry_run:
        print(f"  data: {s['data_dir']} (report: reports/IMPORT_REPORT.md)")
    return 0


def cmd_profile(args) -> int:
    from .profile import write_profile
    env, root = _env_and_root(args)
    site_src = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "site")
    r = write_profile(root, config_mod.load(root), site_src=site_src, content=getattr(args, "content", None))
    if args.json:
        _p(r["profile"])
        return 0
    t = r["profile"]["totals"]
    print(f"profile: {t.get('commits', 0)} commits, {t.get('projects', 0)} projects, "
          f"{t.get('claude_sessions', 0) + t.get('codex_sessions', 0)} agent sessions, "
          f"{r['profile']['hidden_projects']} project(s) hidden")
    print(f"  data: {r['dir']}/profile.json")
    if r["site"]:
        print(f"  page: {r['site']}/index.html (local draft — review project names before publishing anything)")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python3 -m collector", description="about-me collector (local, read-only)")
    ap.add_argument("--version", action="version", version=f"collector {__version__} (schema {SCHEMA_VERSION})")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--data-root", help="private data root (default $ABOUT_ME_DATA_ROOT, ~/about-me-data, or legacy ~/learning-engine-data)")
    common.add_argument("--home", help=argparse.SUPPRESS)  # tests / fixtures only
    common.add_argument("--json", action="store_true", help="machine-readable output")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("doctor", parents=[common], help="check environment, permissions, data root").set_defaults(fn=cmd_doctor)
    d = sub.add_parser("discover", parents=[common], help="locate sources (existence/counts/sizes only)")
    d.add_argument("--all", action="store_true", help="also list absent locations")
    d.set_defaults(fn=cmd_discover)
    c = sub.add_parser("collect", parents=[common], help="collect (or --dry-run) into <data-root>/<machine-id>/")
    c.add_argument("--dry-run", action="store_true", help="hash/parse/measure everything, copy nothing")
    c.add_argument("--skip", help="comma list of adapters or groups to skip (ai,git,shells,browsers,editors,devtools,docs,...)")
    c.add_argument("--only", help="comma list of adapters or groups to run")
    c.add_argument("--quiet", action="store_true")
    c.set_defaults(fn=cmd_collect)
    for name, fn, hlp in (("verify", cmd_verify, "verify checksums, manifest, permissions, schema"),
                          ("report", cmd_report, "regenerate reports from inventory")):
        p = sub.add_parser(name, parents=[common], help=hlp)
        p.add_argument("--machine", help="machine id (default: this machine)")
        if name == "verify":
            p.add_argument("--dir", help="any data directory under the data root (e.g. imports/google-takeout/<account-id>)")
        p.set_defaults(fn=fn)
    e = sub.add_parser("export", parents=[common], help="build a shareable archive (sensitive/unverified data excluded)")
    e.add_argument("--machine")
    e.add_argument("--include-high-risk", action="store_true", help="include high-risk raw/ artefacts (after manual review!)")
    e.add_argument("--include-file-inventory", action="store_true", help="include inventory/files.jsonl (all file paths)")
    e.add_argument("--output", help="directory for the archive (default <data-dir>/exports)")
    e.set_defaults(fn=cmd_export)
    a = sub.add_parser("audit-repo", parents=[common], help="check the code repository for personal data / secrets")
    a.add_argument("--marker", action="append", help="additional string that must not appear (repeatable)")
    a.set_defaults(fn=cmd_audit_repo)
    t = sub.add_parser("import-takeout", parents=[common], help="import Google Takeout zip(s) for one Google account")
    t.add_argument("zips", nargs="+", help="takeout-*.zip files (read only, never extracted to disk)")
    t.add_argument("--account", required=True, help="Google account address (stored locally only; hashed into the account id)")
    t.add_argument("--dry-run", action="store_true", help="parse and count, write nothing")
    t.set_defaults(fn=cmd_import_takeout)
    b = sub.add_parser("import-backup", parents=[common],
                       help="collect a backup / external-disk folder of old dev directories (git history + documents)")
    b.add_argument("root", help="backup directory (read only)")
    b.add_argument("--label", required=True, help="name of this backup (letters, digits, . _ -)")
    b.add_argument("--exclude", action="append", help="path relative to root never to read (repeatable)")
    b.add_argument("--high-sensitivity", action="append", help="path relative to root: documents metadata-only (repeatable)")
    b.add_argument("--dry-run", action="store_true")
    b.add_argument("--quiet", action="store_true")
    b.set_defaults(fn=cmd_import_backup)
    g = sub.add_parser("import-chatgpt", parents=[common], help="import a ChatGPT data export zip for one account")
    g.add_argument("zips", nargs="+", help="ChatGPT export zip(s) (read only, never extracted to disk)")
    g.add_argument("--account", required=True, help="account address (stored locally only; hashed into the account id)")
    g.add_argument("--dry-run", action="store_true")
    g.set_defaults(fn=cmd_import_chatgpt)
    ca = sub.add_parser("import-claude-ai", parents=[common], help="import a claude.ai data export (manifest zips) for one account")
    ca.add_argument("zips", nargs="+", help="claude.ai export zips: conversations-000.zip, projects-000.zip… (read only)")
    ca.add_argument("--account", required=True, help="account address (stored locally only; hashed into the account id)")
    ca.add_argument("--dry-run", action="store_true")
    ca.set_defaults(fn=cmd_import_claude_ai)
    q = sub.add_parser("import-42-attendance", parents=[common], help="import 42 campus attendance (dashboard API JSON / xlsx)")
    q.add_argument("files", nargs="+", help="saved API response(s) (.json) and/or dashboard export (.xlsx)")
    q.add_argument("--login", required=True, help="42 login (stored locally only; hashed into the account id)")
    q.add_argument("--dry-run", action="store_true")
    q.set_defaults(fn=cmd_import_42)
    cc = sub.add_parser("import-claude-code", parents=[common],
                        help="import Claude Code transcripts from archives (.tar[.gz]/.zip) or copied folders")
    cc.add_argument("sources", nargs="+", help="archives or directories holding Claude Code project folders (read only)")
    cc.add_argument("--label", required=True, help="name of this import (letters, digits, . _ -)")
    cc.add_argument("--dry-run", action="store_true")
    cc.set_defaults(fn=cmd_import_claude_code)
    gh = sub.add_parser("import-github", parents=[common],
                        help="import GitHub exports: REST commit lists, gh pull-request JSON, security log export")
    gh.add_argument("files", nargs="+", help=".json / .jsonl / .json.gz files (format detected from content)")
    gh.add_argument("--account", required=True, help="GitHub login (stored locally only; hashed into the account id)")
    gh.add_argument("--dry-run", action="store_true")
    gh.set_defaults(fn=cmd_import_github)
    dc = sub.add_parser("import-documents", parents=[common],
                        help="import documents (roadmaps, notes…) from archives or folders, with macOS metadata")
    dc.add_argument("sources", nargs="+", help="archives (.tar[.gz]/.zip) or directories (read only)")
    dc.add_argument("--label", required=True, help="name of this import (letters, digits, . _ -)")
    dc.add_argument("--dry-run", action="store_true")
    dc.set_defaults(fn=cmd_import_documents)
    pf = sub.add_parser("profile", parents=[common],
                        help="build public-profile aggregates (profile.json) and a local about-me page from the data root")
    pf.add_argument("--content", help="hand-written page content (default: $ABOUT_ME_CONTENT or ~/.config/about-me/content.js; "
                    "falls back to the fictitious site/content.js)")
    pf.set_defaults(fn=cmd_profile)
    args = ap.parse_args(argv)
    from .common import cleanup_subprocess_home, configure_subprocess_home
    configure_subprocess_home(detect(home=args.home).home if args.home else detect().home)
    try:
        return args.fn(args)
    finally:
        cleanup_subprocess_home()
