"""Documentation / learning traces inventory + archives listing.
Inventory goes to inventory/files.jsonl; text copies go to restricted/documentation/ only."""
from __future__ import annotations

import collections
import os
import re
import tarfile
import zipfile

from ..common import UID, Activity, fs_time, sha256_file
from ..core import Ctx, Source
from ..platform_env import obsidian_config, walk_prune_top

DOC_EXT = {".md", ".markdown", ".mdx", ".txt", ".org", ".rst", ".adoc", ".tex", ".pdf", ".ipynb", ".excalidraw",
           ".canvas", ".docx", ".odt", ".pptx", ".key", ".pages", ".typ", ".drawio"}
TEXT_EXT = {".md", ".markdown", ".mdx", ".txt", ".org", ".rst", ".adoc", ".tex", ".canvas", ".typ"}
EXTRA_PRUNE_TOP = {".codex", ".homebrew", ".swiftpm", ".vscode", ".cursor", ".zed"}
PRUNE_ANY = {"node_modules", ".git", ".venv", "venv", "__pycache__", "target", ".next", "dist", "build", ".turbo",
             "checkouts", "external", "subprojects", ".tmp", "Pods", "vendor", "third_party"}
PRUNE_REL = {".claude/plugins", ".claude/projects", ".claude/file-history", ".claude/paste-cache", ".claude/cache",
             ".claude/backups", ".local/share/nvim", ".local/state", "dotfiles/config/tmux/plugins",
             "mac-dotfiles/config/tmux/plugins"}
HIGH_SENS_WORDS = re.compile(r"(?i)(contrat|contract|convention|mail|facture|invoice|salaire|payslip|passport|cni|rib|iban|juriste|grief|medical|cv[_\-. ])")
BOILERPLATE = re.compile(r"(?i)^(license|licence|copying|changelog|code_of_conduct|security|contributing|authors|notice)(\.|$)")


def classify(rel: str, name: str) -> str:
    n = name.lower()
    if n == "claude.md":
        return "agent_instructions:CLAUDE.md"
    if n == "agents.md":
        return "agent_instructions:AGENTS.md"
    if n in ("gemini.md", ".cursorrules", "copilot-instructions.md"):
        return "agent_instructions:other"
    if n == "skill.md":
        return "agent_skill"
    if BOILERPLATE.match(n):
        return "boilerplate"
    if n.startswith("readme"):
        return "readme"
    if "/adr/" in rel.lower() or "/decisions/" in rel.lower() or re.match(r"^\d{3,4}-", n):
        return "adr_decision_record"
    if re.search(r"todo", n):
        return "todo"
    if re.search(r"roadmap|plan|milestone", n):
        return "roadmap_plan"
    if re.search(r"bench", rel.lower()):
        return "benchmark_report"
    if re.search(r"rapport|report|synthese|synthesis|analysis|audit|research|etude|summary", n):
        return "report"
    if re.search(r"brief|prompt", n):
        return "agent_brief"
    if "/study/" in rel.lower() or re.search(r"notes?|cours|course|revision|fiche|lesson|module", rel.lower()):
        return "notes_learning"
    if n.endswith(".pdf"):
        return "pdf_document"
    if "/docs/" in rel.lower():
        return "project_documentation"
    return "other_document"


def first_heading(path: str) -> str | None:
    try:
        with open(path, "rb") as f:
            head = f.read(4096).decode("utf-8", "replace")
        for line in head.splitlines():
            if line.startswith("#"):
                return line.lstrip("#").strip()[:120] or None
    except OSError:
        return None
    return None


def collect_docs(ctx: Ctx, repo_roots: list[str]):
    s = Source(ctx, "documentation/inventory", "documentation", "filesystem", "documents", ctx.home + " (recursive, pruned)",
               "md/txt/pdf/ipynb/…", "inventory (metadata + sha256); text documents ≤2 MiB copied byte-exact to restricted/documentation/ "
               "(never to raw/); high-sensitivity paths are metadata-only", "medium")
    roots = sorted(repo_roots, key=len, reverse=True)
    prune_top = walk_prune_top(ctx.env) | EXTRA_PRUNE_TOP
    high_dirs = tuple(p.rstrip("/") + "/" for p in ctx.cfg.get("high_sensitivity_paths", []))
    max_copy = int(ctx.cfg.get("doc_copy_max_bytes", 2 * 1024 * 1024))
    kinds, exts = collections.Counter(), collections.Counter()
    copied = 0
    for dp, dns, fns in os.walk(ctx.home, followlinks=False):
        relp = os.path.relpath(dp, ctx.home)
        if dp == ctx.home:
            dns[:] = [d for d in dns if d not in prune_top]
        dns[:] = [d for d in dns if d not in PRUNE_ANY and os.path.normpath(os.path.join(relp, d)) not in PRUNE_REL
                  and not ctx.is_excluded(os.path.join(dp, d))]
        for fn in fns:
            ext = os.path.splitext(fn)[1].lower()
            if ext not in DOC_EXT:
                continue
            p = os.path.join(dp, fn)
            if os.path.islink(p):
                continue
            try:
                st = os.lstat(p)
            except OSError as e:
                s.error("stat", e, p)
                continue
            if st.st_uid != UID:
                continue
            rel = os.path.relpath(p, ctx.home)
            kind = classify(rel, fn)
            high = (bool(high_dirs) and (rel + "/").startswith(high_dirs)) or bool(HIGH_SENS_WORDS.search(fn))
            repo = next((os.path.relpath(r, ctx.home) for r in roots if p.startswith(r + os.sep)), None)
            try:
                sha = sha256_file(p)
            except OSError as e:
                s.error("read", e, p)
                ctx.file_record(s, p, "inaccessible")
                continue
            ctx.snapshot(p, sha)
            rec = ctx.file_record(s, p, "inventoried", sha256=sha, doc_kind=kind, extension=ext, in_repository=repo,
                                  sensitivity="high" if high else "medium",
                                  title=None if high or ext not in TEXT_EXT else first_heading(p))
            s.d["file_count"] += 1
            s.d["size_bytes"] += st.st_size
            s.fs_mtimes.append(fs_time(st.st_mtime))
            kinds[kind] += 1
            exts[ext] += 1
            if ext in TEXT_EXT:
                try:
                    with open(p, "rb") as f:
                        rec["lines"] = f.read().count(b"\n")
                except OSError:
                    pass
            if ctx.collect and ext in TEXT_EXT and not high and kind != "boilerplate" and st.st_size <= max_copy:
                from ..common import place_copy
                dest = ctx.abs(f"restricted/documentation/{rel}")
                status, dsha = place_copy(p, dest, sha)
                ctx.manifest_add(s, dest, dsha, p, sha, "none (byte-exact copy)", "medium", status)
                rec["status"] = "collected_restricted"
                rec["destination"] = ctx.rel(dest)
                copied += 1
            elif high:
                rec["status"] = "metadata_only_high_sensitivity"
    s.d["record_count"] = s.d["file_count"]
    s.metrics = {"documents": s.d["file_count"], "by_kind": dict(kinds.most_common()), "by_extension": dict(exts.most_common()),
                 "copied_to_restricted": copied,
                 "note": "dates for documents are filesystem dates (mtime/birthtime), NOT activity dates; birthtimes on this "
                         "machine are bounded by the 2026-10 setup / clone date"}
    s.set(status="collected" if ctx.collect else "inventoried", completeness="local filesystem only")

    # Obsidian config
    oj = obsidian_config(ctx.env)
    if os.path.exists(oj):
        o = Source(ctx, "documentation/obsidian", "documentation", "Obsidian", "notes_app_config", oj, "json",
                   "byte-exact copy (vault list only); app Cookies/IndexedDB/Local Storage NOT read", "low",
                   notes="Vault list. Vault content itself is inventoried by documentation/inventory.")
        ctx.handle(o, oj, "documentation/obsidian/obsidian.json", "raw_redacted", "json")
        o.set(status="collected" if ctx.collect else "inventoried", completeness="snapshot")


def collect_archives(ctx: Ctx):
    """List (never extract) archives that may hold older history."""
    s = Source(ctx, "archives/listing", "documentation", "filesystem", "archives", ctx.home + " (depth ≤ 3)",
               "tar.gz/zip", "member listing only (names, sizes, mtimes); archives are NOT extracted or copied", "high",
               notes="Potential historical sources (e.g. exported agent data, evidence bundles) to examine manually.")
    rows = []
    tops = [ctx.home] + [os.path.join(ctx.home, d) for d in sorted(os.listdir(ctx.home))
                         if os.path.isdir(os.path.join(ctx.home, d)) and not os.path.islink(os.path.join(ctx.home, d))
                         and not d.startswith(".") and d not in walk_prune_top(ctx.env)]
    for top in tops:
        if ctx.is_excluded(top):
            continue
        for p in ctx.walk_files(top, prune_names=PRUNE_ANY | {"Library", ".Trash"}, max_depth=2 if top != ctx.home else 0):
            if ctx.is_excluded(p) or not p.endswith((".tar.gz", ".tgz", ".tar", ".zip", ".tar.zst", ".tar.xz")) or os.path.islink(p):
                continue
            st = os.lstat(p)
            r = {"path": os.path.relpath(p, ctx.home), "size": st.st_size, "mtime": fs_time(st.st_mtime)}
            try:
                acts = Activity()
                tops = collections.Counter()
                n = 0
                if p.endswith(".zip"):
                    with zipfile.ZipFile(p) as z:
                        for i in z.infolist():
                            n += 1
                            tops[i.filename.split("/")[0]] += 1
                            try:
                                import datetime as _dt
                                acts.add(_dt.datetime(*i.date_time, tzinfo=_dt.timezone.utc))
                            except Exception:
                                pass
                elif not p.endswith(".zst"):
                    with tarfile.open(p, "r:*") as t:
                        for m in t:
                            n += 1
                            tops[m.name.lstrip("./").split("/")[0]] += 1
                            from ..common import norm_ts
                            acts.add(norm_ts(m.mtime))
                r.update({"members": n, "top_level_entries": dict(tops.most_common(15)),
                          "member_mtime_min": acts.to_dict()["first_activity"], "member_mtime_max": acts.to_dict()["last_activity"]})
            except Exception as e:
                r["error"] = str(e)[:200]
                s.error("archive_list", e, p, "warning")
            rows.append(r)
            ctx.file_record(s, p, "listed_not_extracted", archive_members=r.get("members"))
            s.d["file_count"] += 1
            s.d["size_bytes"] += st.st_size
    s.metrics = {"archives": rows}
    s.set(status="metadata_only", completeness="listing")
    for rel in ctx.cfg.get("excluded_paths", []):
        p = os.path.join(ctx.home, rel)
        Source(ctx, f"excluded/config/{rel}", "documentation", "filesystem", "excluded", p, "-", "not traversed", "high").set(
            status="excluded", notes="excluded_paths in local config (e.g. data belonging to third parties)"
                                     + ("" if os.path.exists(p) else " — path not present"))
