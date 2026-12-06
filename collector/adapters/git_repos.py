"""Git repositories: discovery, metadata, commit history (no source code copied)."""
from __future__ import annotations

import collections
import json
import os
import re
import urllib.parse

from ..common import Activity, iso, jsonl_bytes, new_id, norm_ts, redact_text, run
from ..core import Ctx, Source
from ..platform_env import walk_prune_top

PRUNE_ANY = {"node_modules", ".venv", "venv", "__pycache__", "target", ".next", ".turbo", ".gradle", "Pods"}
PRUNE_REL = (".codex/packages", ".cargo/registry", ".local/share/Trash")

VENDOR_MARKERS = ("/.local/share/nvim/", "/.cargo/git/", "/.codex/", "/.claude/plugins/", "/tmux/plugins/",
                  "/checkouts/", "/external/", "/subprojects/", "/.tmp/", "/mason/", "/third_party/", "/vendor/")

EXT_LANG = {
    ".c": "C", ".h": "C/C++ header", ".cpp": "C++", ".cc": "C++", ".cxx": "C++", ".hpp": "C++", ".hh": "C++",
    ".rs": "Rust", ".py": "Python", ".js": "JavaScript", ".mjs": "JavaScript", ".cjs": "JavaScript",
    ".jsx": "JavaScript", ".ts": "TypeScript", ".tsx": "TypeScript", ".go": "Go", ".zig": "Zig",
    ".s": "Assembly", ".S": "Assembly", ".asm": "Assembly", ".sh": "Shell", ".bash": "Shell", ".zsh": "Shell",
    ".fish": "Shell", ".lua": "Lua", ".nix": "Nix", ".java": "Java", ".kt": "Kotlin", ".swift": "Swift",
    ".m": "Objective-C", ".mm": "Objective-C++", ".rb": "Ruby", ".php": "PHP", ".cs": "C#", ".scala": "Scala",
    ".hs": "Haskell", ".ml": "OCaml", ".ex": "Elixir", ".erl": "Erlang", ".clj": "Clojure", ".dart": "Dart",
    ".v": "Verilog", ".sv": "SystemVerilog", ".vhd": "VHDL", ".vhdl": "VHDL", ".ld": "Linker script",
    ".html": "HTML", ".css": "CSS", ".scss": "SCSS", ".vue": "Vue", ".svelte": "Svelte", ".astro": "Astro",
    ".sql": "SQL", ".md": "Markdown", ".mdx": "MDX", ".tex": "TeX", ".toml": "TOML", ".yaml": "YAML",
    ".yml": "YAML", ".json": "JSON", ".cmake": "CMake", ".mk": "Makefile", ".proto": "Protobuf",
    ".ipynb": "Jupyter", ".tf": "Terraform", ".dockerfile": "Dockerfile", ".bpf.c": "eBPF C",
}
NAME_LANG = {"Makefile": "Makefile", "CMakeLists.txt": "CMake", "Dockerfile": "Dockerfile", "Cargo.toml": "TOML",
             "meson.build": "Meson", "build.zig": "Zig", "flake.nix": "Nix", "Justfile": "Just"}


def lang_of(path: str) -> str | None:
    base = os.path.basename(path)
    if base in NAME_LANG:
        return NAME_LANG[base]
    if base.endswith(".bpf.c"):
        return "eBPF C"
    _, ext = os.path.splitext(base)
    return EXT_LANG.get(ext) or EXT_LANG.get(ext.lower())


def sanitize_url(u: str) -> str:
    u = u.strip()
    try:
        if "://" in u:
            p = urllib.parse.urlsplit(u)
            netloc = p.hostname or ""
            if p.port:
                netloc += f":{p.port}"
            if p.username and not p.password and p.username == "git":
                netloc = "git@" + netloc
            return urllib.parse.urlunsplit((p.scheme, netloc, p.path, "", ""))
    except Exception:
        pass
    return redact_text(u)


def discover(ctx: Ctx, src: Source) -> list[dict]:
    repos = []
    prune_top = walk_prune_top(ctx.env) - {".cargo"}  # ~/.cargo/git/checkouts are listed as vendored
    prune_paths = {os.path.join(ctx.home, p) for p in PRUNE_REL}
    for dp, dns, fns in os.walk(ctx.home, followlinks=False):
        if dp == ctx.home:
            dns[:] = [d for d in dns if d not in prune_top]
        dns[:] = [d for d in dns if d not in PRUNE_ANY and os.path.join(dp, d) not in prune_paths
                  and not ctx.is_excluded(os.path.join(dp, d))]
        is_repo = False
        if ".git" in dns or ".git" in fns:
            g = os.path.join(dp, ".git")
            kind = "standard"
            if os.path.isfile(g):
                try:
                    with open(g, "rb") as f:
                        gd = f.read().decode("utf-8", "replace").strip()
                    kind = "worktree" if "/worktrees/" in gd else "submodule"
                except OSError:
                    kind = "gitfile"
            repos.append({"path": dp, "kind": kind})
            is_repo = True
            if ".git" in dns:
                dns.remove(".git")
        elif {"HEAD", "objects", "refs"} <= set(dns) | set(fns) and os.path.isfile(os.path.join(dp, "HEAD")):
            try:
                with open(os.path.join(dp, "config"), "rb") as f:
                    if b"bare = true" in f.read():
                        repos.append({"path": dp, "kind": "bare"})
                        dns[:] = []
            except OSError:
                pass
        _ = is_repo
    for r in repos:
        p = r["path"] + "/"
        r["vendored"] = any(m in p for m in VENDOR_MARKERS)
        r["name"] = os.path.basename(r["path"])
        r["rel"] = os.path.relpath(r["path"], ctx.home)
    for r in repos:  # nested: parent repo
        parents = [o["path"] for o in repos if o is not r and r["path"].startswith(o["path"] + "/")]
        r["parent_repo"] = os.path.relpath(max(parents, key=len), ctx.home) if parents else None
        if r["kind"] == "standard" and r["parent_repo"]:
            r["kind"] = "nested"
    return repos


def git(repo, *args, timeout=300, quiet_rc=()):
    return run(["git", "-c", "core.fsmonitor=false", "-c", "gc.auto=0", "-c", "maintenance.auto=false",
                "-c", "log.showSignature=false", "-c", "color.ui=never",
                "-c", "core.quotepath=off", "-C", repo, *args], timeout=timeout, source_id="git", quiet_rc=quiet_rc)


AI_TRAILER = re.compile(r"(?im)^(co-authored-by|generated-by|assisted-by):.*\b(claude|anthropic|codex|openai|chatgpt|copilot|gemini|cursor|aider|devin)\b")
FMT = "%x1e%H%x1f%P%x1f%an%x1f%ae%x1f%aI%x1f%cn%x1f%ce%x1f%cI%x1f%D%x1f%s%x1f%b%x1d"


def parse_log(out: str, with_numstat: bool) -> list[dict]:
    commits = []
    for chunk in out.split("\x1e")[1:]:
        head, _, tail = chunk.partition("\x1d")
        f = head.split("\x1f")
        if len(f) < 11:
            continue
        c = {"hash": f[0], "parents": f[1].split() if f[1] else [], "author_name": f[2], "author_email": f[3],
             "author_date": f[4], "committer_name": f[5], "committer_email": f[6], "committer_date": f[7],
             "refs": f[8] or None, "subject": redact_text(f[9]), "body": redact_text(f[10].strip()) or None}
        c["is_merge"] = len(c["parents"]) > 1
        if with_numstat:
            files, add, dele, binary = [], 0, 0, 0
            for line in tail.strip("\n").splitlines():
                parts = line.split("\t")
                if len(parts) != 3:
                    continue
                a, d_, path = parts
                if a == "-" or d_ == "-":
                    binary += 1
                    files.append({"path": path, "binary": True})
                    continue
                a, d_ = int(a), int(d_)
                add += a
                dele += d_
                files.append({"path": path, "added": a, "deleted": d_})
            c.update({"files_changed": len(files), "lines_added": add, "lines_deleted": dele,
                      "binary_files": binary, "files": files})
        commits.append(c)
    return commits


def git_dirs(repo):
    gd = (git(repo, "rev-parse", "--absolute-git-dir") or "").strip()
    cd = (git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir") or "").strip()
    return gd or None, cd or gd or None


def read_reflogs(gitdir: str, common: str) -> list[dict]:
    rows = []
    seen = set()
    for base in {gitdir, common}:
        if not base:
            continue
        logs = os.path.join(base, "logs")
        if not os.path.isdir(logs):
            continue
        for dp, _, fns in os.walk(logs, followlinks=False):
            for fn in fns:
                p = os.path.join(dp, fn)
                if p in seen:
                    continue
                seen.add(p)
                ref = os.path.relpath(p, logs)
                try:
                    with open(p, "rb") as f:
                        for line in f.read().decode("utf-8", "replace").splitlines():
                            m = re.match(r"^([0-9a-f]{40,64}) ([0-9a-f]{40,64}) (.*?) <(.*?)> (\d+) ([+-]\d{4})\t?(.*)$", line)
                            if m:
                                rows.append({"ref": ref, "old": m[1], "new": m[2], "name": m[3], "email": m[4],
                                             "ts": iso(norm_ts(int(m[5]))), "tz": m[6], "message": redact_text(m[7])})
                except OSError:
                    pass
    return rows


def collect_git(ctx: Ctx):
    src = Source(ctx, "git/repositories", "git", "git", "vcs_history", ctx.home + " (recursive, pruned)",
                 "git object db (read via git CLI)", "git log/for-each-ref/reflog read-only (GIT_OPTIONAL_LOCKS=0); "
                 "metadata + commit history exported as JSONL, no source code copied", "medium")
    me_name = (run(["git", "config", "--global", "user.name"]) or "").strip()
    me_email = (run(["git", "config", "--global", "user.email"]) or "").strip().lower()
    conf_emails = {e.lower() for e in ctx.cfg.get("identity_emails", [])} | ({me_email} if me_email else set())
    conf_names = {n for n in ctx.cfg.get("identity_names", [])} | ({me_name} if me_name else set())
    probable_res = [re.compile(x, re.I) for x in ctx.cfg.get("identity_probable_patterns", [])]
    repos = discover(ctx, src)
    identities = collections.Counter()
    all_rows = []
    user_act = Activity()
    for r in repos:
        rid = new_id("repo", f"{ctx.machine_id}:{r['path']}")
        r["id"] = rid
        try:
            gd, cd = git_dirs(r["path"])
            r["git_dir"] = gd
            r["common_dir"] = cd
            if not gd:
                r["error"] = "not a usable git repository (dangling .git file / missing gitdir)"
                r["kind"] = "broken_gitfile"
                continue
            head = (git(r["path"], "symbolic-ref", "-q", "--short", "HEAD", quiet_rc=(1,)) or "").strip() or None
            r["head_branch"] = head
            r["head_commit"] = (git(r["path"], "rev-parse", "-q", "--verify", "HEAD", quiet_rc=(1,)) or "").strip() or None
            rem = {}
            for line in (git(r["path"], "remote", "-v") or "").splitlines():
                parts = line.split()
                if len(parts) >= 2:
                    rem.setdefault(parts[0], sanitize_url(parts[1]))
            r["remotes"] = rem
            refs = []
            for line in (git(r["path"], "for-each-ref", "--format=%(refname)%09%(objectname)%09%(creatordate:iso-strict)",
                             "refs/heads", "refs/remotes", "refs/tags") or "").splitlines():
                parts = line.split("\t")
                if len(parts) == 3:
                    refs.append({"ref": parts[0], "object": parts[1], "date": parts[2]})
            r["branches_local"] = [x["ref"][11:] for x in refs if x["ref"].startswith("refs/heads/")]
            r["branches_remote"] = [x["ref"][13:] for x in refs if x["ref"].startswith("refs/remotes/")]
            r["tags"] = [x["ref"][10:] for x in refs if x["ref"].startswith("refs/tags/")]
            cnt = (git(r["path"], "rev-list", "--all", "--count") or "0").strip()
            r["commit_count_all_refs"] = int(cnt) if cnt.isdigit() else None
            bare = r["kind"] == "bare"  # no work tree: status / stash are meaningless there
            st = None if bare else git(r["path"], "status", "--porcelain=v1", "--untracked-files=no", "--ignore-submodules=all")
            r["uncommitted_tracked_changes"] = len(st.splitlines()) if st is not None else None
            stash = []
            for line in ("" if bare else git(r["path"], "stash", "list", "--format=%H%x1f%gd%x1f%cI%x1f%gs") or "").splitlines():
                f = line.split("\x1f")
                if len(f) == 4:
                    stash.append({"hash": f[0], "ref": f[1], "date": f[2], "message": redact_text(f[3])})
            r["stash_count"] = len(stash)
            r["is_shallow"] = os.path.exists(os.path.join(cd or "", "shallow"))

            if r["vendored"] or (r["commit_count_all_refs"] or 0) > 20000:
                auth = [a for x in sorted(conf_emails | conf_names) if x for a in ("--author", re.escape(x))]
                out = (git(r["path"], "log", "--all", f"--format={FMT}", *auth, timeout=600) or "") if auth else ""
                commits = parse_log(out, False)
                fl = (git(r["path"], "log", "--all", "--format=%aI", "--reverse", "--max-count=1") or "").strip()
                ll = (git(r["path"], "log", "--all", "--format=%aI", "--max-count=1") or "").strip()
                r["first_commit_date"], r["last_commit_date"] = fl or None, ll or None
                r["history_extraction"] = "summary only (vendored/third-party or >20k commits): count, first/last dates, user-authored commits"
            else:
                out = git(r["path"], "log", "--all", "--date-order", f"--format={FMT}", "--numstat",
                          "--no-renames", timeout=900) or ""
                commits = parse_log(out, True)
                dates = sorted(c["author_date"] for c in commits)
                r["first_commit_date"] = dates[0] if dates else None
                r["last_commit_date"] = dates[-1] if dates else None
                r["history_extraction"] = "full (all refs, numstat per file)"
            for c in commits:
                identities[(c["author_name"], c["author_email"].lower())] += 1
            r["_commits"] = commits
            r["_stash"] = stash
            r["_refs"] = refs
            r["_reflog"] = read_reflogs(gd, cd) if gd else []
            r["reflog_entries"] = len(r["_reflog"])
            tracked = git(r["path"], "ls-files", "-z", timeout=120)
            langs = collections.Counter()
            nfiles = 0
            if tracked:
                for fp in tracked.split("\0"):
                    if fp:
                        nfiles += 1
                        lg = lang_of(fp)
                        if lg:
                            langs[lg] += 1
            r["tracked_files_head"] = nfiles
            r["languages_by_tracked_files"] = dict(langs.most_common(15))
        except Exception as e:
            src.error("repo", e, r["path"])
            r["error"] = str(e)

    # ---- identity attribution
    def match_level(name: str, email: str) -> str:
        if email in conf_emails:
            return "confirmed:email (git config --global user.email or config identity_emails)"
        if me_name and email.endswith("users.noreply.github.com") and me_name.lower() in email:
            return "confirmed:github_noreply_of_git_user_name"
        if name in conf_names:
            return "probable:same_name_as_git_user_name_or_config_identity_names"
        if any(r.search(name + " " + email) for r in probable_res):
            return "probable:config_identity_probable_patterns"
        return "other"

    ident_rows = []
    for (n, e), k in identities.most_common():
        ident_rows.append({"author_name": n, "author_email": e, "commits_all_repos": k, "match": match_level(n, e)})
    mine = {(x["author_name"], x["author_email"]) for x in ident_rows if x["match"].startswith(("confirmed", "probable"))}
    confirmed = {(x["author_name"], x["author_email"]) for x in ident_rows if x["match"].startswith("confirmed")}

    total_user = total_user_conf = total_commits = 0
    langs_user = collections.Counter()
    repo_rows = []
    for r in repos:
        commits = r.pop("_commits", [])
        stash, refs, reflog = r.pop("_stash", []), r.pop("_refs", []), r.pop("_reflog", [])
        ua = Activity()
        uc = ucc = add = dele = 0
        authors = collections.Counter()
        for c in commits:
            key = (c["author_name"], c["author_email"].lower())
            c["authored_by_user"] = "confirmed" if key in confirmed else ("probable" if key in mine else "no")
            authors[c["author_email"].lower()] += 1
            if c["authored_by_user"] != "no":
                ctx.__dict__.setdefault("_user_hashes", set()).add(c["hash"])
                uc += 1
                ucc += c["authored_by_user"] == "confirmed"
                d = norm_ts(c["author_date"])
                ua.add(d)
                user_act.add(d)
                src.activity.add(d)
                add += c.get("lines_added", 0)
                dele += c.get("lines_deleted", 0)
                for f in c.get("files", []):
                    lg = lang_of(f["path"])
                    if lg and not f.get("binary"):
                        langs_user[lg] += f.get("added", 0) + f.get("deleted", 0)
        if not r["vendored"]:
            total_commits += len(commits)
        total_user += uc
        total_user_conf += ucc
        r.update({
            "commits_extracted": len(commits), "commits_by_user": uc, "commits_by_user_confirmed": ucc,
            "commits_by_others": len(commits) - uc if r.get("history_extraction", "").startswith("full") else None,
            "distinct_author_emails": len(authors), "user_lines_added": add, "user_lines_deleted": dele,
            "user_first_commit": iso(ua.first), "user_last_commit": iso(ua.last),
            "user_active_days": len(ua.days), "user_commits_per_month": dict(sorted(ua.months.items())),
        })
        r["user_commits_with_ai_coauthor_trailer"] = sum(
            1 for c in commits if c["authored_by_user"] != "no" and AI_TRAILER.search(c.get("body") or ""))
        r["category"] = ("third_party_vendored" if r["vendored"] else
                         ("user_project" if uc > 0 else "project_without_user_commits"))
        repo_rows.append(r)
        if ctx.collect:
            d = f"raw/git/{r['rel'].replace('/', '__')}"
            meta = {k: v for k, v in r.items()}
            ctx.write_derived(src, f"{d}/repo.json", json.dumps(meta, ensure_ascii=False, indent=2).encode(),
                              "derived: repository metadata from git CLI")
            ctx.write_derived(src, f"{d}/commits.jsonl", jsonl_bytes(commits),
                              "derived: git log --all (+numstat) ; subjects/bodies secret-redacted")
            ctx.write_derived(src, f"{d}/refs.jsonl", jsonl_bytes(refs), "derived: git for-each-ref")
            if reflog:
                ctx.write_derived(src, f"{d}/reflog.jsonl", jsonl_bytes(reflog), "derived: parsed .git/logs (reflog)")
            if stash:
                ctx.write_derived(src, f"{d}/stash.jsonl", jsonl_bytes(stash), "derived: git stash list metadata")
    uniq_user = {c_hash for c_hash in ctx._user_hashes} if hasattr(ctx, "_user_hashes") else set()
    src.d["record_count"] = sum(r.get("commits_extracted", 0) for r in repo_rows)
    src.metrics = {
        "repositories_found": len(repos),
        "repositories_by_category": dict(collections.Counter(r["category"] for r in repo_rows)),
        "repositories_by_kind": dict(collections.Counter(r["kind"] for r in repo_rows)),
        "commits_in_non_vendored_repos": total_commits,
        "commits_attributed_to_user": total_user,
        "unique_commit_hashes_attributed_to_user": len(uniq_user),
        "user_commits_with_ai_coauthor_trailer": sum(r.get("user_commits_with_ai_coauthor_trailer", 0) for r in repo_rows),
        "activity_note": "source activity (coverage) = commits attributed to the user only", "commits_attributed_to_user_confirmed": total_user_conf,
        "user_commit_activity": user_act.to_dict(),
        "user_changed_lines_by_language": dict(langs_user.most_common(25)),
        "identity_rule": "confirmed = author email in {git config --global user.email} ∪ config.identity_emails, or GitHub noreply "
                         "address of git user.name; probable = author name equal to git user.name / config.identity_names, or "
                         "matching config.identity_probable_patterns",
        "note_duplicates": "the same commit can appear in several clones/submodules; per-repository counts are not deduplicated, unique_commit_hashes_attributed_to_user is",
    }
    src.set(status="collected" if ctx.collect else "inventoried", completeness="local clones only",
            file_count=len(repos))
    ctx.repos = repo_rows
    ctx.identities = ident_rows
    return repo_rows, ident_rows
