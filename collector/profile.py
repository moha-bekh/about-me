"""Public-profile aggregates: what an about-me page or a portfolio can show, built from the data root.

Reads every machine directory (<data-root>/m-*/) and every import (<data-root>/imports/*/*/) and keeps only
aggregates: counts per month / weekday / hour, per project and per language, model and tool names, technical channel
and documentation-domain names, public pull requests. Never: prompt or message text, commit subjects or bodies,
visited URLs or page titles, file paths, e-mail addresses.

Output (<data-root>/profile/): profile.json, profile.data.js (same data as `window.PROFILE = …` so the page opens from
disk), and site/ (a copy of the page in this repository's site/ folder, with the data next to it).
Project names can be hidden or renamed with the `profile` key of config.json before anything is shown to anyone.
"""
from __future__ import annotations

import collections
import datetime as dt
import glob
import json
import os
import shutil

from . import SCHEMA_VERSION, __version__
from .common import iso, now, norm_ts

LANG_BY_EXT = {
    ".rs": "Rust", ".c": "C", ".h": "C", ".cc": "C++", ".cpp": "C++", ".hpp": "C++", ".go": "Go", ".py": "Python",
    ".ts": "TypeScript", ".tsx": "TypeScript", ".js": "JavaScript", ".jsx": "JavaScript", ".mjs": "JavaScript",
    ".zig": "Zig", ".sh": "Shell", ".bash": "Shell", ".zsh": "Shell", ".s": "Assembly", ".asm": "Assembly",
    ".S": "Assembly", ".bpf.c": "eBPF C", ".java": "Java", ".kt": "Kotlin", ".swift": "Swift", ".lua": "Lua",
    ".html": "HTML", ".css": "CSS", ".scss": "CSS", ".svelte": "Svelte", ".vue": "Vue", ".sql": "SQL",
    ".md": "Markdown", ".nix": "Nix", ".tf": "Terraform", ".dockerfile": "Docker", ".cu": "CUDA", ".php": "PHP",
}
NOT_CODE = {"Markdown"}
GENERATED_MARKERS = ("/vendor/", "/third_party/", "/node_modules/", "/dist/", "/build/", ".min.js", ".lock",
                     "package-lock.json", "pnpm-lock.yaml", "/target/")
MAX_FILE_LINES = 5000   # one file changing more than this in one commit = generated / imported, not written
PRIVATE_DOMAIN = ("localhost", "127.", "0.0.0.0", "auth.", "docs.google.", "drive.google.", "mail.", "accounts.",
                  "login.", "signin.", "console.", "admin.", "adm.", "profile.intra.", "profile-v3.intra.")


def _lang(path: str) -> str | None:
    p = path.lower()
    if p.endswith(".bpf.c"):
        return "eBPF C"
    if os.path.basename(p) == "dockerfile":
        return "Docker"
    ext = os.path.splitext(path)[1]
    return LANG_BY_EXT.get(ext) or LANG_BY_EXT.get(ext.lower())


def _jsonl(path: str):
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            if line.strip():
                try:
                    yield json.loads(line)
                except json.JSONDecodeError:
                    continue


def _month(t) -> str | None:
    d = norm_ts(t) if not isinstance(t, dt.datetime) else t
    return d.strftime("%Y-%m") if d else None


def _project_names(repos: list[dict]) -> dict:
    """repo id -> project name: worktrees/submodules/nested repos belong to their top repository."""
    by_id = {r["id"]: r for r in repos}
    by_gitdir = {os.path.realpath(r["git_dir"]): r for r in repos if r.get("git_dir")}
    out = {}
    for r in repos:
        top, seen = r, set()
        while top["id"] not in seen:
            seen.add(top["id"])
            if top.get("kind") == "worktree" and top.get("common_dir") and os.path.realpath(top["common_dir"]) in by_gitdir:
                top = by_gitdir[os.path.realpath(top["common_dir"])]
            elif top.get("parent_repo") in by_id:
                top = by_id[top["parent_repo"]]
            else:
                break
        out[r["id"]] = top.get("name") or os.path.basename(top.get("path", "").rstrip("/")) or "?"
    return out


def build_profile(data_root: str, cfg: dict | None = None) -> dict:
    cfg = cfg or {}
    pcfg = cfg.get("profile") or {}
    hidden = set(pcfg.get("hidden_projects") or [])
    sensitive = [x.strip("/") for x in cfg.get("high_sensitivity_paths") or [] if x.strip("/")]
    auto_hidden = set()
    rename = pcfg.get("rename_projects") or {}
    hide_terms = [t.lower() for t in pcfg.get("hide_terms") or [] if t]   # e.g. a company name: projects and PRs dropped

    def _masked(*names):
        return any(t in (x or "").lower() for t in hide_terms for x in names)
    months = collections.defaultdict(collections.Counter)
    rhythm = [[0] * 24 for _ in range(7)]
    langs = collections.Counter()
    projects: dict[str, dict] = {}
    seen_commits, days = set(), set()
    totals = collections.Counter()
    sources = []
    repo_project, hidden_ids = {}, set()

    # ---------------------------------------------------------------- git (every machine)
    machines = sorted(d for d in glob.glob(os.path.join(data_root, "m-*")) if os.path.isfile(os.path.join(d, "manifest.json")))
    for mdir in machines:
        sources.append(f"machine:{os.path.basename(mdir)}")
        repos = []
        for rj in glob.glob(os.path.join(mdir, "raw", "git", "*", "repo.json")):
            with open(rj, encoding="utf-8") as f:
                r = json.load(f)
            r["_dir"] = os.path.dirname(rj)
            repos.append(r)
        names = _project_names(repos)
        for r in sorted(repos, key=lambda r: (r.get("kind") != "standard", r.get("path", ""))):
            if r.get("vendored") or r.get("category") == "third_party_vendored":
                continue
            pname = rename.get(names[r["id"]], names[r["id"]])
            repo_project[r["id"]] = pname
            if names[r["id"]] in hidden or pname in hidden or _masked(names[r["id"]], pname):
                hidden_ids.add(r["id"])
                continue
            if any(x in (r.get("path") or "") for x in sensitive):   # config high_sensitivity_paths: never shown
                auto_hidden.add(pname)
                hidden_ids.add(r["id"])
                continue
            for c in _jsonl(os.path.join(r["_dir"], "commits.jsonl")):
                if c.get("authored_by_user") != "confirmed" or c.get("hash") in seen_commits:
                    continue
                seen_commits.add(c["hash"])
                try:
                    local = dt.datetime.fromisoformat(c["author_date"])
                except (KeyError, ValueError, TypeError):
                    continue
                utc = local.astimezone(dt.timezone.utc)
                m = utc.strftime("%Y-%m")
                months[m]["commits"] += 1
                rhythm[local.weekday()][local.hour] += 1
                days.add(local.date().isoformat())
                added = deleted = 0
                code_files = []
                for fch in c.get("files") or []:
                    if not isinstance(fch, dict):
                        continue
                    fp = "/" + (fch.get("path") or "")
                    a, d = fch.get("added") or 0, fch.get("deleted") or 0
                    if a + d > MAX_FILE_LINES or any(g in fp for g in GENERATED_MARKERS):
                        totals["lines_skipped_generated"] += a + d
                        continue
                    lg = _lang(fp)
                    if lg and lg not in NOT_CODE:
                        added, deleted = added + a, deleted + d
                        code_files.append((lg, a + d))
                totals["commits"] += 1
                totals["lines_added"] += added
                totals["lines_deleted"] += deleted
                body = (c.get("body") or "").lower()
                ai = "co-authored-by:" in body and any(k in body for k in ("claude", "codex", "copilot", "openai",
                                                                            "anthropic", "gemini", "cursor"))
                totals["ai_coauthored_commits"] += ai
                p = projects.setdefault(pname, {"name": pname, "commits": 0, "lines_added": 0, "lines_deleted": 0,
                                                "first": None, "last": None, "days": set(), "langs": collections.Counter(),
                                                "ai_coauthored": 0, "repos": set(), "months": collections.Counter()})
                p["commits"] += 1
                p["lines_added"] += added
                p["lines_deleted"] += deleted
                p["ai_coauthored"] += ai
                p["repos"].add(r["id"])
                p["days"].add(local.date().isoformat())
                p["months"][m] += 1
                ts = iso(utc)
                p["first"] = min(p["first"] or ts, ts)
                p["last"] = max(p["last"] or ts, ts)
                for lg, n in code_files:
                    langs[lg] += n
                    p["langs"][lg] += n

    # ---------------------------------------------------------------- AI agents
    models, tools = collections.Counter(), collections.Counter()
    seen_sessions = set()

    def claude_rows(path, origin):
        for s in _jsonl(path):
            if s.get("kind") != "main_session" or not s.get("session_id") or s["session_id"] in seen_sessions:
                if s.get("kind") == "subagent":
                    totals["claude_subagent_transcripts"] += 1
                continue
            seen_sessions.add(s["session_id"])
            m = _month(s.get("first_activity"))
            totals["claude_sessions"] += 1
            totals["claude_prompts"] += s.get("user_prompts") or 0
            totals["agent_tool_calls"] += s.get("tool_calls") or 0
            if m:
                months[m]["agent_prompts"] += s.get("user_prompts") or 0
                months[m]["agent_sessions"] += 1
            models.update(s.get("models") or {})
            tools.update(s.get("tools") or {})

    for mdir in machines:
        claude_rows(os.path.join(mdir, "raw", "ai-agents", "claude-code", "_derived", "sessions_index.jsonl"), "machine")
        for s in _jsonl(os.path.join(mdir, "raw", "ai-agents", "codex", "_derived", "sessions_index.jsonl")):
            sid = (s.get("session_meta") or {}).get("id")
            if sid in seen_sessions:
                continue
            seen_sessions.add(sid)
            m = _month(s.get("first_activity"))
            totals["codex_sessions"] += 1
            totals["codex_prompts"] += s.get("user_messages") or 0
            totals["agent_tool_calls"] += s.get("tool_calls") or 0
            if m:
                months[m]["agent_prompts"] += s.get("user_messages") or 0
                months[m]["agent_sessions"] += 1
            models.update(s.get("models") or {})
            tools.update(s.get("tools") or {})
    for idir in sorted(glob.glob(os.path.join(data_root, "imports", "claude-code", "*"))):
        sources.append(f"import:claude-code/{os.path.basename(idir)}")
        claude_rows(os.path.join(idir, "raw", "claude-code", "sessions_index.jsonl"), "import")
    for idir in sorted(glob.glob(os.path.join(data_root, "imports", "chatgpt", "*"))):
        sources.append("import:chatgpt")
        for d in _jsonl(os.path.join(idir, "raw", "chatgpt", "daily_counts.jsonl")):
            months[d["day"][:7]]["chat_prompts"] += d.get("user_messages") or 0
            totals["chatgpt_prompts"] += d.get("user_messages") or 0
    for idir in sorted(glob.glob(os.path.join(data_root, "imports", "claude-ai", "*"))):
        sources.append("import:claude-ai")
        for d in _jsonl(os.path.join(idir, "raw", "claude-ai", "daily_counts.jsonl")):
            months[d["day"][:7]]["chat_prompts"] += d.get("user_messages") or 0
            totals["claude_ai_prompts"] += d.get("user_messages") or 0

    # ---------------------------------------------------------------- learning: Takeout, browser
    channels, doc_domains, doc_classes = collections.Counter(), collections.Counter(), collections.Counter()
    for idir in sorted(glob.glob(os.path.join(data_root, "imports", "google-takeout", "*"))):
        sources.append("import:google-takeout")
        for d in _jsonl(os.path.join(idir, "raw", "youtube", "watch_history.daily_counts.jsonl")):
            if d.get("day"):
                months[d["day"][:7]]["videos_technical"] += d.get("technical") or 0
                totals["videos_technical"] += d.get("technical") or 0
                totals["videos_total"] += d.get("total") or 0
        for v in _jsonl(os.path.join(idir, "raw", "youtube", "watch_history.technical.jsonl")):
            if v.get("channel"):
                channels[v["channel"]] += 1
        for g in glob.glob(os.path.join(idir, "raw", "my_activity", "*.prompts.jsonl")):
            for p in _jsonl(g):
                m = _month(p.get("time"))
                if m:
                    months[m]["chat_prompts"] += 1
                totals["gemini_prompts"] += 1
    for mdir in machines:
        for f in glob.glob(os.path.join(mdir, "raw", "browsers", "*.technical_visits.jsonl")):
            for v in _jsonl(f):
                m = _month(v.get("visit_time"))
                if m:
                    months[m]["docs_visits"] += 1
                totals["docs_visits"] += 1
                if (v.get("domain") and v.get("class") not in ("local_dev", "learning_platform", "other_docs_subdomain")
                        and not v["domain"].startswith(PRIVATE_DOMAIN)):
                    doc_domains[v["domain"]] += 1
                if v.get("class") and v["class"] != "local_dev":
                    doc_classes[v["class"]] += 1

    # ---------------------------------------------------------------- open source (GitHub import)
    prs = {}
    for idir in sorted(glob.glob(os.path.join(data_root, "imports", "github", "*"))):
        sources.append("import:github")
        for p in _jsonl(os.path.join(idir, "raw", "github", "pull_requests.jsonl")):
            if (p.get("state") == "MERGED" or p.get("merged_at")) and not _masked(p.get("repo"), p.get("title")):
                prs[(p.get("repo"), p.get("number"))] = {k: p.get(k) for k in (
                    "repo", "number", "title", "merged_at", "additions", "deletions", "files", "reviews")}
    totals["prs_merged"] = len(prs)

    # ---------------------------------------------------------------- shape
    allm = sorted(m for m in months if m >= "2000")
    month_rows = []
    if allm:
        y, mo = map(int, allm[0].split("-"))
        while f"{y:04d}-{mo:02d}" <= allm[-1]:
            k = f"{y:04d}-{mo:02d}"
            month_rows.append({"month": k, **{f: months[k].get(f, 0) for f in (
                "commits", "agent_prompts", "agent_sessions", "chat_prompts", "videos_technical", "docs_visits")}})
            mo += 1
            if mo == 13:
                y, mo = y + 1, 1
    code_total = sum(langs.values()) or 1
    proj_rows = []
    for p in projects.values():
        lt = sum(p["langs"].values()) or 1
        proj_rows.append({"name": p["name"], "commits": p["commits"], "lines_added": p["lines_added"],
                          "lines_deleted": p["lines_deleted"], "first": p["first"], "last": p["last"],
                          "active_days": len(p["days"]), "repositories": len(p["repos"]),
                          "ai_coauthored_share": round(p["ai_coauthored"] / p["commits"], 3) if p["commits"] else 0,
                          "languages": [{"name": k, "share": round(v / lt, 3)} for k, v in p["langs"].most_common(4)],
                          "months": dict(sorted(p["months"].items()))})
    proj_rows.sort(key=lambda p: -p["commits"])
    totals["active_days"] = len(days)
    totals["projects"] = len(proj_rows)
    first = min((p["first"] for p in proj_rows if p["first"]), default=None)
    last = max((p["last"] for p in proj_rows if p["last"]), default=None)
    from .knowledge import build_knowledge, school_time, video_time
    knowledge = build_knowledge(data_root, machines, repo_project, hidden_ids)
    time_invested = {"school": school_time(data_root, cfg.get("school_hours_floor")), "videos": video_time(data_root)}
    if time_invested["school"]:
        sources.append("import:42-attendance")
    names = cfg.get("identity_names") or []
    return {
        "knowledge": knowledge, "time": time_invested,
        "schema": "about-me/profile/1", "schema_version": SCHEMA_VERSION, "collector_version": __version__,
        "generated_at": iso(now()), "sources": sorted(set(sources)),
        "person": {"name": pcfg.get("name") or next((n for n in names if " " in n), names[0] if names else None),
                   "handle": pcfg.get("handle") or next((n for n in names if " " not in n), None),
                   "headline": pcfg.get("headline"), "location": pcfg.get("location"), "links": pcfg.get("links") or {}},
        "period": {"first_commit": first, "last_commit": last,
                   "first_month": month_rows[0]["month"] if month_rows else None,
                   "last_month": month_rows[-1]["month"] if month_rows else None},
        "totals": dict(totals), "months": month_rows,
        "rhythm": {"rows": "Monday..Sunday", "cols": "hour 0..23 (author's local time)", "commits": rhythm},
        "languages": [{"name": k, "lines_changed": v, "share": round(v / code_total, 3)} for k, v in langs.most_common(12)],
        "projects": proj_rows,
        "agents": {"models": dict(models.most_common(8)), "tools": dict(tools.most_common(12))},
        "learning": {"channels": [{"name": k, "videos": v} for k, v in channels.most_common(12)],
                     "doc_domains": [{"name": k, "visits": v} for k, v in doc_domains.most_common(12)],
                     "doc_classes": dict(doc_classes.most_common())},
        "open_source": sorted(prs.values(), key=lambda p: p.get("merged_at") or ""),
        "definitions": {
            "commits": "distinct commits authored by a confirmed identity (config identity_emails / git user.email), "
                       "vendored and third-party repositories excluded",
            "agent_prompts": "human-typed prompts in Claude Code / Codex sessions, counted in the month the session started",
            "chat_prompts": "prompts sent to web assistants (Gemini, ChatGPT) from account exports",
            "videos_technical": "YouTube views classified as technical (keyword / channel heuristic)",
            "docs_visits": "browser visits to technical documentation domains",
            "rhythm": "commits by weekday and hour of the author's local time",
            "ai_coauthored": "commit message has a Co-Authored-By trailer naming an AI assistant",
            "languages": "lines added + deleted in the user's commits, by file extension; vendored, generated and "
                         "lock files, and any single file changing more than 5000 lines in one commit, are left out",
            "lines": "same filter as languages (code files only)"},
        "hidden_projects": len(hidden | auto_hidden),
    }


def default_content_path() -> str:
    """Hand-written page content (descriptions, links, books): kept outside the repository and the data root."""
    return os.environ.get("ABOUT_ME_CONTENT") or os.path.join(
        os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "about-me", "content.js")


def write_profile(data_root: str, cfg: dict, site_src: str | None = None, content: str | None = None) -> dict:
    prof = build_profile(data_root, cfg)
    out = os.path.join(data_root, "profile")
    os.makedirs(out, mode=0o700, exist_ok=True)
    data = json.dumps(prof, ensure_ascii=False, indent=1)
    for name, text in (("profile.json", data), ("profile.data.js", "window.PROFILE = " + data + ";\n")):
        p = os.path.join(out, name)
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(p, 0o600)
    site = None
    if site_src and os.path.isdir(site_src):
        site = os.path.join(out, "site")
        if os.path.isdir(site):
            shutil.rmtree(site)
        shutil.copytree(site_src, site)
        shutil.copy2(os.path.join(out, "profile.data.js"), os.path.join(site, "profile.data.js"))
        content = content or default_content_path()
        if os.path.isfile(content):   # otherwise the page uses the fictitious site/content.js
            shutil.copy2(content, os.path.join(site, "content.js"))
        for dp, dns, fns in os.walk(site):
            os.chmod(dp, 0o700)
            for fn in fns:
                os.chmod(os.path.join(dp, fn), 0o600)
    return {"dir": out, "site": site, "profile": prof}
