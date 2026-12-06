"""Collection pipeline (used by `collect` and `collect --dry-run`)."""
from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import time
import traceback

from . import SCHEMA_VERSION, __version__
from . import config as config_mod
from .adapters import REGISTRY, docs
from .common import (ERRORS, PERIOD_START, cleanup_subprocess_home, configure_subprocess_home, iso, now, sha256_file,
                     subprocess_side_effects, write_json, write_jsonl)
from .core import Ctx, Source
from .machine import describe, machine_id, write_machine_json
from .platform_env import Env

# Paths (relative to $HOME) never read, whatever the machine. Generic: no personal names here.
EXCLUDED_ALWAYS = {
    ".ssh": "SSH keys and known_hosts", ".gnupg": "GPG private keys", ".password-store": "pass password store",
    ".config/gh": "GitHub CLI tokens (hosts.yml)", ".docker/config.json": "registry credentials",
    ".kube": "cluster credentials", ".aws": "cloud credentials", ".config/gcloud": "cloud credentials", ".azure": "cloud credentials",
    ".netrc": "credentials", ".git-credentials": "credentials", ".pypirc": "credentials", ".npmrc": "may contain registry tokens",
    ".codex/auth.json": "Codex credentials", ".claude/backups": "contains oauth account data", ".claude/.credentials.json": "Claude credentials",
    ".local/share/keyrings": "keyrings", "Library/Keychains": "keychains", "Library/Cookies": "cookies",
    ".orbstack": "VM runtime state / keys", ".colima/_lima/_config": "lima user SSH keys",
    "<browser profiles>/{logins.json,key4.db,cookies.sqlite,formhistory.sqlite,Login Data,Cookies,Web Data,sessionstore*}":
        "browser credentials, cookies, form data and sessions",
    "<any app>/*secret*token*, */ssh-identity*": "secrets / identities stored by applications",
}


def data_dir(data_root: str, mid: str) -> str:
    return os.path.join(data_root, mid)


def ensure_layout(out: str):
    for d in ("raw/ai-agents", "raw/git", "raw/shells", "raw/editors", "raw/documentation", "raw/browsers",
              "raw/development-tools", "restricted", "inventory", "reports", "exports", "state"):
        os.makedirs(os.path.join(out, d), mode=0o700, exist_ok=True)
    os.chmod(out, 0o700)
    gi = os.path.join(out, ".gitignore")
    if not os.path.exists(gi):
        with open(gi, "w") as f:
            f.write("# Private collected data: must never be versioned.\n*\n")
    root_gi = os.path.join(os.path.dirname(out), ".gitignore")
    if not os.path.exists(root_gi):
        with open(root_gi, "w") as f:
            f.write("# Learning Engine private data root: never version anything here.\n*\n")


def migrate_legacy(env: Env, out: str) -> dict | None:
    """Import a pre-0.2 single-directory collection (~/learning-engine-collection) without touching it:
    its files are copied byte-for-byte to <out>/legacy/<name>/ and its machine id is recorded as an alias."""
    legacy = os.path.join(env.home, "learning-engine-collection")
    mj = os.path.join(legacy, "machine.json")
    if not os.path.exists(mj):
        return None
    dest = os.path.join(out, "legacy", "learning-engine-collection")
    copied = 0
    from .common import place_copy
    for dp, dns, fns in os.walk(legacy, followlinks=False):
        dns[:] = [d for d in dns if d not in ("__pycache__", ".tmp")]
        for fn in fns:
            p = os.path.join(dp, fn)
            if os.path.islink(p) or fn == ".DS_Store":
                continue
            place_copy(p, os.path.join(dest, os.path.relpath(p, legacy)), sha256_file(p))
            copied += 1
    try:
        with open(mj) as f:
            old_id = json.load(f).get("machine_id")
    except Exception:
        old_id = None
    return {"legacy_dir": legacy, "copied_files": copied, "copied_to": os.path.relpath(dest, out), "legacy_machine_id": old_id,
            "note": "legacy directory left untouched; it can be deleted by the user once this copy is checked"}


def coverage(src_dicts: list, mid: str) -> dict:
    """Coverage computed from source records (works for full and partial/carried-over inventories)."""
    months = []
    d = dt.date(PERIOD_START.year, PERIOD_START.month, 1)
    today = dt.date.today()
    while d <= today:
        months.append(d.strftime("%Y-%m"))
        d = (d.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
    out = {"schema_version": SCHEMA_VERSION, "machine_id": mid, "period_start": PERIOD_START.date().isoformat(),
           "period_end": today.isoformat(), "months_in_period": len(months),
           "note": "Activity months come from timestamps INSIDE the data (Git: commits attributed to the user only). "
                   "Filesystem dates are reported separately and never used as activity dates.", "sources": {}}
    gm = {}
    for s in src_dicts:
        per = s.get("records_per_month") or {}
        if not s.get("timestamped_records") and not s.get("records_without_timestamp") and s["status"] not in ("collected", "inventoried"):
            continue
        covered = [m for m in months if per.get(m)]
        out["sources"][s["key"]] = {
            "source_id": s["id"], "status": s["status"], "first_activity": s.get("first_activity"), "last_activity": s.get("last_activity"),
            "timestamped_records": s.get("timestamped_records", 0), "records_without_timestamp": s.get("records_without_timestamp", 0),
            "months_covered_in_period": len(covered), "months_uncovered_in_period": [m for m in months if m not in covered],
            "records_before_period": s.get("records_before_period_start", 0), "records_per_month": per,
            "filesystem_mtime_range": [s["filesystem_mtime_min"], s["filesystem_mtime_max"]] if s.get("filesystem_mtime_min") else None,
            "carried_over_from_previous_run": s.get("carried_over_from_previous_run", False),
        }
        for m, n in per.items():
            gm.setdefault(m, {})[s["key"]] = n
    out["months_matrix"] = {m: gm.get(m, {}) for m in months}
    out["months_without_any_activity"] = [m for m in months if not gm.get(m)]
    return out


def verify_integrity(ctx: Ctx, started: float) -> dict:
    res = {"schema_version": SCHEMA_VERSION, "checked": 0, "unchanged": 0, "changed": [], "missing": []}
    for p, snap in ctx.integrity.items():
        res["checked"] += 1
        try:
            st = os.stat(p)
        except FileNotFoundError:
            res["missing"].append(p)
            continue
        if st.st_size == snap["size"] and st.st_mtime_ns == snap["mtime_ns"]:
            res["unchanged"] += 1
            continue
        if sha256_file(p) == snap["sha256"]:
            res["unchanged"] += 1
            continue
        res["changed"].append({"path": p, "size_before": snap["size"], "size_after": st.st_size,
                               "mtime_after": iso(dt.datetime.fromtimestamp(st.st_mtime, dt.timezone.utc)),
                               "modified_during_run": st.st_mtime >= started,
                               "explanation": "written by its owning application while the collection ran (live log/DB); "
                                              "the collector never opens sources for writing"})
    return res


def write_checksums(out: str) -> int:
    lines = []
    for dp, dns, fns in os.walk(out):
        rel_dp = os.path.relpath(dp, out)
        dns[:] = sorted(d for d in dns if d not in (".tmp", "__pycache__") and not (rel_dp == "." and d == "exports"))
        for fn in sorted(fns):
            p = os.path.join(dp, fn)
            rel = os.path.relpath(p, out)
            if rel == "checksums.sha256" or fn.endswith(".tmp-le") or fn == ".DS_Store":
                continue
            lines.append(f"{sha256_file(p)}  ./{rel}")
    tmp = os.path.join(out, "checksums.sha256.tmp-le")
    with open(tmp, "w") as f:
        f.write("\n".join(lines) + "\n")
    os.chmod(tmp, 0o600)
    os.replace(tmp, os.path.join(out, "checksums.sha256"))
    return len(lines)


def _carry_over(inv: str, src_dicts: list, files: list, repos_doc: dict):
    def load(name):
        try:
            with open(os.path.join(inv, name)) as f:
                return json.load(f)
        except Exception:
            return {}
    ran = {d["key"] for d in src_dicts}
    prev = load("sources.json").get("sources", [])
    carried = [dict(d, carried_over_from_previous_run=True) for d in prev if d["key"] not in ran]
    carried_ids = {d["id"] for d in carried}
    old_files = []
    try:
        with open(os.path.join(inv, "files.jsonl")) as f:
            old_files = [json.loads(l) for l in f if l.strip()]
    except OSError:
        pass
    files = files + [r for r in old_files if r.get("source_id") in carried_ids]
    if repos_doc["repositories"] is None:
        pr = load("repositories.json")
        repos_doc = {"identities": pr.get("identities", []), "repositories": pr.get("repositories", [])}
    return src_dicts + carried, files, repos_doc


def run_collect(env: Env, data_root: str, dry_run: bool, skip: set[str] = frozenset(), only: set[str] = frozenset(),
                quiet: bool = False) -> dict:
    os.umask(0o077)
    ERRORS.items.clear()
    os.makedirs(data_root, mode=0o700, exist_ok=True)
    configure_subprocess_home(env.home)
    cfg = config_mod.load(data_root)
    mid, method = machine_id(env, data_root)
    out = data_dir(data_root, mid)
    started = time.time()
    t0 = iso(now())
    say = (lambda *a: None) if quiet else (lambda *a: print(*a, flush=True))
    mode = "dry-run" if dry_run else "collect"
    if dry_run:
        # dry-run: everything is computed, nothing is copied; inventory/reports go to a separate area.
        out_run = os.path.join(out, "dry-run")
    else:
        out_run = out
    os.makedirs(out_run, mode=0o700, exist_ok=True)
    ensure_layout(out) if not dry_run else os.makedirs(os.path.join(out_run, "inventory"), mode=0o700, exist_ok=True)
    legacy = None if dry_run else migrate_legacy(env, out)
    info = describe(env, data_root, mid, method)
    if legacy and legacy.get("legacy_machine_id"):
        info["previous_machine_ids"] = [legacy["legacy_machine_id"]]
    write_machine_json(os.path.join(out_run, "machine.json"), info)
    ctx = Ctx(out_run, "collect" if not dry_run else "dry-run", mid, env=env, cfg=cfg)

    def step(name, group, fn, *a):
        if name in skip or group in skip or (only and name not in only and group not in only):
            say(f"[skip] {name}")
            return None
        t = time.time()
        say(f"[run ] {name} ...")
        try:
            r = fn(*a)
        except Exception as e:
            ERRORS.add("adapter:" + name, "adapter", traceback.format_exc()[-1500:])
            say(f"[FAIL] {name}: {type(e).__name__} (see inventory/errors.jsonl)")
            return None
        say(f"[done] {name} ({time.time() - t:.1f}s)")
        return r

    for name, group, fn, platforms in REGISTRY:
        if env.system not in platforms:
            Source(ctx, f"adapter/{name}", "meta", name, "adapter", "-", "-", "not applicable on this OS", "-").set(
                status="not_applicable", notes=f"adapter only for {', '.join(platforms)}")
            continue
        if name == "documents":
            roots = [r["path"] for r in getattr(ctx, "repos", [])]
            step(name, group, docs.collect_docs, ctx, roots)
        else:
            step(name, group, fn, ctx)
    for rel, why in EXCLUDED_ALWAYS.items():
        present = "<" not in rel and os.path.exists(os.path.join(env.home, rel))
        Source(ctx, f"excluded/{rel}", "excluded", "-", "credentials_or_runtime", os.path.join(env.home, rel) if "<" not in rel else rel,
               "-", "never read (rule: no keys/tokens/cookies/auth files)", "critical").set(
            status="excluded", notes=why + ("" if "<" in rel or present else " (not present)"))

    for s in ctx.sources:  # an adapter that forgot to set a final status is a bug: make it visible
        if s.d["status"] == "pending":
            s.set(status="error", notes=(s.d.get("notes") or "") + " [internal: adapter left status pending]")
    integrity = verify_integrity(ctx, started)
    inv = os.path.join(out_run, "inventory")
    meta = {"schema_version": SCHEMA_VERSION, "machine_id": mid, "mode": mode, "generated_at": iso(now())}
    src_dicts = [s.to_dict() for s in ctx.sources]
    files = list(ctx.files)
    repos_doc = {"identities": getattr(ctx, "identities", None), "repositories": getattr(ctx, "repos", None)}
    if skip or only:
        # partial run: carry over the inventory of adapters that did not run, so inventory stays complete
        src_dicts, files, repos_doc = _carry_over(inv, src_dicts, files, repos_doc)
    write_json(os.path.join(inv, "sources.json"), {**meta, "partial_run": bool(skip or only), "sources": src_dicts})
    write_json(os.path.join(inv, "repositories.json"), {**meta, "identities": repos_doc["identities"] or [],
                                                         "repositories": repos_doc["repositories"] or []})
    write_jsonl(os.path.join(inv, "files.jsonl"), files)
    write_json(os.path.join(inv, "coverage.json"), coverage(src_dicts, mid))
    write_jsonl(os.path.join(inv, "errors.jsonl"), ERRORS.items)
    write_json(os.path.join(inv, "source_integrity.json"), integrity)
    write_json(os.path.join(inv, "subprocess_side_effects.json"), {
        "schema_version": SCHEMA_VERSION,
        "note": "files written by external CLIs during this run; they landed in a throw-away sandbox HOME, not in the real home",
        "files": subprocess_side_effects()})
    cleanup_subprocess_home()
    run_meta = {"schema_version": SCHEMA_VERSION, "collector_version": __version__, "machine_id": mid, "mode": mode,
                "os": env.system, "architecture": env.arch, "started_at": t0, "finished_at": iso(now()),
                "duration_s": round(time.time() - started, 1), "network_used": False, "sudo_used": False,
                "sources_opened_for_writing": False, "legacy_migration": legacy}
    from .report import generate_reports
    generate_reports(out_run, run_meta)
    prev_manifest = {}
    mp = os.path.join(out_run, "manifest.json")
    if os.path.exists(mp) and not dry_run:
        try:
            with open(mp) as f:
                prev_manifest = json.load(f)
        except Exception:
            prev_manifest = {}
    # keep artefacts of previous runs whose files still exist (sources may disappear: their copies are preserved)
    cur = {m["path"]: m for m in ctx.manifest}
    kept = [m for m in prev_manifest.get("artefacts", []) if m["path"] not in cur and os.path.exists(os.path.join(out_run, m["path"]))]
    for m in kept:
        m["write_status"] = "retained_from_previous_run"
    artefacts = sorted(list(cur.values()) + kept, key=lambda m: m["path"])
    write_json(mp, {**run_meta, "data_dir": out_run,
                    "layout": {"raw/": "exportable candidates (secret-redacted where needed)",
                               "restricted/": "native copies needing manual review; never exported",
                               "inventory/": "metadata", "reports/": "human reports", "state/": "collector state",
                               "exports/": "export archives (excluded from checksums)", "legacy/": "imported pre-0.2 collection"},
                    "artefacts_count": len(artefacts), "artefacts_bytes": sum(m["size"] for m in artefacts),
                    "artefacts": artefacts})
    n_ck = write_checksums(out_run)
    shutil.rmtree(os.path.join(out_run, ".tmp"), ignore_errors=True)
    summary = {"mode": mode, "machine_id": mid, "data_dir": out_run, "sources": len(ctx.sources),
               "artefacts_written_this_run": sum(1 for m in ctx.manifest if m["write_status"] not in ("unchanged", "retained_from_previous_run")),
               "artefacts_total": len(ctx.manifest), "files_inventoried": len(ctx.files),
               "errors": len(ERRORS.items), "sources_changed_during_run": len(integrity["changed"]),
               "checksummed_files": n_ck, "duration_s": run_meta["duration_s"]}
    say(json.dumps(summary, indent=2))
    return summary


def run_backup(env: Env, data_root: str, root: str, label: str, dry_run: bool = False, excluded=(), high=(),
               quiet: bool = False) -> dict:
    """Collect a backup / external-disk directory of old dev folders.

    The backup root is treated as a pseudo-home: the git and documents adapters run on it unchanged
    (read-only, metadata + commit history; text documents copied to restricted/ only; no source code copied).
    Output: <data_root>/imports/backups/<label>/ — never merged into a machine directory.
    """
    import dataclasses
    import re as _re
    from .adapters import git_repos
    if not _re.fullmatch(r"[A-Za-z0-9._-]{1,64}", label):
        raise ValueError("label: letters, digits, . _ - only")
    root = os.path.realpath(root)
    if not os.path.isdir(root):
        raise FileNotFoundError(root)
    os.umask(0o077)
    ERRORS.items.clear()
    os.makedirs(data_root, mode=0o700, exist_ok=True)
    benv = dataclasses.replace(env, home=root)
    configure_subprocess_home(env.home)
    cfg = dict(config_mod.load(data_root))
    # home-relative path rules do not apply inside a backup root: only the ones given for this backup
    cfg["excluded_paths"] = list(excluded)
    cfg["high_sensitivity_paths"] = list(high)
    base = os.path.join(data_root, "imports", "backups", label)
    out_run = os.path.join(base, "dry-run") if dry_run else base
    for d in (os.path.join(data_root, "imports"), os.path.join(data_root, "imports", "backups"), base, out_run):
        os.makedirs(d, mode=0o700, exist_ok=True)
        os.chmod(d, 0o700)
    for d in ("inventory", "reports") + (() if dry_run else ("raw/git", "restricted")):
        os.makedirs(os.path.join(out_run, d), mode=0o700, exist_ok=True)
    say = (lambda *a: None) if quiet else (lambda *a: print(*a, flush=True))
    started, t0 = time.time(), iso(now())
    mode = "dry-run" if dry_run else "collect"
    mid = f"backup-{label}"
    ctx = Ctx(out_run, mode, mid, env=benv, cfg=cfg)
    for name, fn in (("git", git_repos.collect_git),
                     ("documents", lambda c: docs.collect_docs(c, [r["path"] for r in getattr(c, "repos", [])]))):
        t = time.time()
        say(f"[run ] {name} ...")
        try:
            fn(ctx)
            say(f"[done] {name} ({time.time() - t:.1f}s)")
        except Exception:
            ERRORS.add("adapter:" + name, "adapter", traceback.format_exc()[-1500:])
            say(f"[FAIL] {name} (see inventory/errors.jsonl)")
    for s in ctx.sources:
        if s.d["status"] == "pending":
            s.set(status="error", notes=(s.d.get("notes") or "") + " [internal: adapter left status pending]")
    integrity = verify_integrity(ctx, started)
    inv = os.path.join(out_run, "inventory")
    meta = {"schema_version": SCHEMA_VERSION, "machine_id": mid, "mode": mode, "generated_at": iso(now())}
    src_dicts = [s.to_dict() for s in ctx.sources]
    write_json(os.path.join(inv, "sources.json"), {**meta, "sources": src_dicts})
    write_json(os.path.join(inv, "repositories.json"), {**meta, "identities": getattr(ctx, "identities", None) or [],
                                                         "repositories": getattr(ctx, "repos", None) or []})
    write_jsonl(os.path.join(inv, "files.jsonl"), ctx.files)
    write_json(os.path.join(inv, "coverage.json"), coverage(src_dicts, mid))
    write_jsonl(os.path.join(inv, "errors.jsonl"), ERRORS.items)
    write_json(os.path.join(inv, "source_integrity.json"), integrity)
    write_json(os.path.join(inv, "subprocess_side_effects.json"), {"schema_version": SCHEMA_VERSION,
                                                                   "files": subprocess_side_effects()})
    cleanup_subprocess_home()
    write_json(os.path.join(out_run, "backup.json"), {
        "schema_version": SCHEMA_VERSION, "kind": "backup", "label": label, "root": root,
        "collected_from_machine": machine_id(env, data_root)[0], "collected_at": t0,
        "excluded_paths": list(excluded), "high_sensitivity_paths": list(high),
        "note": "filesystem dates of a copied backup reflect the copy, not the work: only dates inside the data "
                "(git commits, reflogs) are activity dates"})
    prev = {}
    mp = os.path.join(out_run, "manifest.json")
    if os.path.exists(mp) and not dry_run:
        with open(mp) as f:
            prev = json.load(f)
    cur = {m["path"]: m for m in ctx.manifest}
    kept = [dict(m, write_status="retained_from_previous_run") for m in prev.get("artefacts", [])
            if m["path"] not in cur and os.path.exists(os.path.join(out_run, m["path"]))]
    artefacts = sorted(list(cur.values()) + kept, key=lambda m: m["path"])
    write_json(mp, {"schema_version": SCHEMA_VERSION, "collector_version": __version__, "kind": "backup-import",
                    "label": label, "mode": mode, "started_at": t0, "finished_at": iso(now()), "network_used": False,
                    "sudo_used": False, "sources_opened_for_writing": False, "artefacts_count": len(artefacts),
                    "artefacts": artefacts})
    _backup_report(out_run, ctx, label, integrity)
    for dp, dns, _ in os.walk(out_run):
        for d in dns:
            os.chmod(os.path.join(dp, d), 0o700)
    n_ck = write_checksums(out_run)
    shutil.rmtree(os.path.join(out_run, ".tmp"), ignore_errors=True)
    summary = {"mode": mode, "label": label, "data_dir": out_run, "sources": len(ctx.sources),
               "artefacts_written_this_run": len(ctx.manifest), "files_inventoried": len(ctx.files),
               "errors": len(ERRORS.items), "sources_changed_during_run": len(integrity["changed"]),
               "checksummed_files": n_ck, "duration_s": round(time.time() - started, 1)}
    say(json.dumps(summary, indent=2))
    return summary


def _backup_report(out: str, ctx: Ctx, label: str, integrity: dict):
    repos = getattr(ctx, "repos", None) or []
    srcs = [s.to_dict() for s in ctx.sources]
    g = next((d for d in srcs if d["key"] == "git/repositories"), {})
    doc = next((d for d in srcs if d["key"] == "documentation/inventory"), {})
    m = g.get("metrics") or {}
    L = [f"# Import de sauvegarde `{label}`\n",
         f"- Dépôts Git : {len(repos)} (dont sans aucun commit : {sum(1 for r in repos if not r.get('head_commit'))}).",
         f"- Commits lus (tous auteurs) : {g.get('record_count')}.",
         f"- Commits attribués à l'utilisateur (confirmed + probable) : {g.get('timestamped_records')}, "
         f"{g.get('first_activity')} → {g.get('last_activity')} ({g.get('distinct_active_days')} jours distincts).",
         "- Métriques Git : " + ", ".join(f"{k}={v}" for k, v in m.items() if isinstance(v, int)),
         f"- Documents inventoriés : {doc.get('file_count')} (copiés dans restricted/ si texte ≤ 2 Mio et non sensibles).",
         f"- Fichiers inventoriés : {len(ctx.files)} ; avertissements/erreurs : {len(ERRORS.items)} ; "
         f"sources modifiées pendant la lecture : {len(integrity.get('changed', []))}.",
         "", "## Limites\n",
         "- Les dates de fichiers d'une sauvegarde copiée sont celles de la copie : seules les dates internes "
         "(commits, reflogs) sont des dates d'activité.",
         "- Les dépôts clonés (cours, projets tiers) contiennent surtout des commits d'autres auteurs : seuls les commits "
         "attribués comptent comme activité de l'utilisateur.",
         "- Pas de dédoublonnage avec les autres collectes (machines, autres sauvegardes) : fusion par hash de commit "
         "dans une phase ultérieure.",
         "- Aucun code source copié ; les documents texte vont dans restricted/ uniquement."]
    p = os.path.join(out, "reports", "BACKUP_REPORT.md")
    with open(p, "w") as f:
        f.write("\n".join(L) + "\n")
    os.chmod(p, 0o600)
