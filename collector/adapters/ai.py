"""AI agents: Claude Code, OpenAI Codex CLI, Zed agent threads, other agents detection."""
from __future__ import annotations

import collections
import glob
import json
import os
import shutil

from ..common import Activity, iso, jsonl_bytes, norm_ts, redact_obj, run
from ..core import Ctx, Source
from ..platform_env import agent_locations, zed_dir

# Other agents: locations come from platform_env.agent_locations(env) (per OS).


class _nullctx:
    def __init__(self, it):
        self.it = it

    def __enter__(self):
        return self.it

    def __exit__(self, *a):
        return False


def _user_prompt_text(msg) -> str | None:
    """Return the human-typed text of a Claude 'user' record, or None for tool results/meta."""
    c = msg.get("content") if isinstance(msg, dict) else None
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        if any(isinstance(x, dict) and x.get("type") == "tool_result" for x in c):
            return None
        texts = [x.get("text", "") for x in c if isinstance(x, dict) and x.get("type") == "text"]
        return "\n".join(texts) if texts else None
    return None


def claude_session_metrics(path: str, lines=None) -> dict:
    """Metrics of one Claude Code transcript. `lines` (iterable of bytes) replaces reading `path` (archive members)."""
    m = {"file": path, "session_id": None, "cwd": None, "versions": set(), "git_branches": set(),
         "user_prompts": 0, "slash_commands": 0, "meta_user_records": 0, "tool_results": 0,
         "assistant_messages": set(), "models": collections.Counter(), "tools": collections.Counter(),
         "usage": {}, "title": None, "first": None, "last": None, "records": 0, "parse_errors": 0,
         "sidechain_records": 0, "entrypoints": set()}
    act = Activity()
    with (open(path, "rb") if lines is None else _nullctx(lines)) as f:
        for raw in f:
            if not raw.strip():
                continue
            m["records"] += 1
            try:
                d = json.loads(raw)
            except Exception:
                m["parse_errors"] += 1
                continue
            t = d.get("type")
            act.add(norm_ts(d.get("timestamp")))
            m["session_id"] = m["session_id"] or d.get("sessionId")
            m["cwd"] = m["cwd"] or d.get("cwd")
            if d.get("version"):
                m["versions"].add(d["version"])
            if d.get("gitBranch"):
                m["git_branches"].add(d["gitBranch"])
            if d.get("entrypoint"):
                m["entrypoints"].add(d["entrypoint"])
            if d.get("isSidechain"):
                m["sidechain_records"] += 1
            if t == "ai-title" and d.get("aiTitle"):
                m["title"] = d["aiTitle"]
            elif t == "user":
                if d.get("isMeta"):
                    m["meta_user_records"] += 1
                    continue
                txt = _user_prompt_text(d.get("message", {}))
                if txt is None:
                    m["tool_results"] += 1
                elif txt.lstrip().startswith(("<command-name>", "<local-command", "<command-message>")):
                    m["slash_commands"] += 1
                else:
                    m["user_prompts"] += 1
            elif t == "assistant":
                msg = d.get("message", {}) or {}
                mid = msg.get("id") or d.get("uuid")
                m["assistant_messages"].add(mid)
                if msg.get("model"):
                    m["models"][msg["model"]] += 0  # counted per unique message below
                    m.setdefault("_model_by_msg", {})[mid] = msg["model"]
                for c in msg.get("content") or []:
                    if isinstance(c, dict) and c.get("type") == "tool_use":
                        m["tools"][c.get("name", "?")] += 1
                u = msg.get("usage")
                if isinstance(u, dict):
                    m["usage"][mid] = u   # last occurrence wins (streamed chunks repeat usage)
    for mid, model in m.pop("_model_by_msg", {}).items():
        m["models"][model] += 1
    tok = collections.Counter()
    for u in m["usage"].values():
        for k in ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"):
            v = u.get(k)
            if isinstance(v, int):
                tok[k] += v
    return {
        "file": path, "session_id": m["session_id"], "cwd": m["cwd"], "title": m["title"],
        "first_activity": iso(act.first), "last_activity": iso(act.last),
        "records": m["records"], "parse_errors": m["parse_errors"],
        "user_prompts": m["user_prompts"], "slash_commands": m["slash_commands"],
        "tool_results": m["tool_results"], "meta_user_records": m["meta_user_records"],
        "assistant_messages": len(m["assistant_messages"]), "models": dict(m["models"]),
        "tool_calls": sum(m["tools"].values()), "tools": dict(m["tools"].most_common()),
        "token_usage": dict(tok), "claude_code_versions": sorted(m["versions"]),
        "git_branches": sorted(m["git_branches"]), "entrypoints": sorted(m["entrypoints"]),
        "sidechain_records": m["sidechain_records"],
    }, act


def collect_claude(ctx: Ctx):
    base = os.path.join(ctx.home, ".claude")
    if not os.path.isdir(base):
        Source(ctx, "claude-code", "ai-agents", "Claude Code", "agent", base, "-", "-", "-").set(status="not_found")
        return
    ver = (run(["claude", "--version"], timeout=20) or "").strip()

    # --- transcripts
    s = Source(ctx, "claude-code/projects", "ai-agents", "Claude Code", "agent_transcripts",
               os.path.join(base, "projects"), "jsonl (+ txt/json/md side files)",
               "file copy; JSONL string values scanned for secrets and redacted in raw/, native copy kept in restricted/ when redacted",
               "high", notes=f"claude --version: {ver}. One main .jsonl per session in projects/<encoded-cwd>/; "
                             "<session>/subagents/*.jsonl are sub-agent transcripts; <session>/tool-results/ hold large tool outputs.")
    sessions, subagents = [], []
    for p in sorted(ctx.walk_files(os.path.join(base, "projects"))):
        rel = os.path.relpath(p, base)
        kind = "jsonl" if p.endswith(".jsonl") else ("json" if p.endswith(".json") else "text")
        if p.endswith((".png", ".jpg", ".jpeg", ".gif", ".webp", ".pdf")):
            kind = "binary"
        ctx.handle(s, p, f"ai-agents/claude-code/{rel}", "raw_redacted" if kind != "binary" else "raw_exact", kind)
        if p.endswith(".jsonl"):
            parts = rel.split(os.sep)
            (sessions if len(parts) == 3 else subagents).append(p)
    rows = []
    agg = collections.Counter()
    models = collections.Counter()
    tools = collections.Counter()
    tok = collections.Counter()
    for p in sessions + subagents:
        try:
            mtr, _ = claude_session_metrics(p)
        except Exception as e:
            s.error("parse", e, p)
            continue
        mtr["kind"] = "main_session" if p in sessions else "subagent"
        mtr["project_dir"] = os.path.relpath(p, os.path.join(base, "projects")).split(os.sep)[0]
        mtr["file"] = os.path.relpath(p, ctx.home)
        rows.append(mtr)
        if mtr["kind"] == "main_session":
            agg["main_sessions"] += 1
            agg["conversations_with_user_prompt"] += 1 if mtr["user_prompts"] > 0 else 0
        else:
            agg["subagent_transcripts"] += 1
        agg["user_prompts"] += mtr["user_prompts"] if mtr["kind"] == "main_session" else 0
        agg["slash_commands"] += mtr["slash_commands"]
        agg["assistant_messages"] += mtr["assistant_messages"]
        agg["tool_calls"] += mtr["tool_calls"]
        models.update(mtr["models"])
        tools.update(mtr["tools"])
        tok.update(mtr["token_usage"])
    s.metrics = {"sessions": dict(agg), "models": dict(models.most_common()), "tools_top30": dict(tools.most_common(30)),
                 "token_usage_sum": dict(tok), "projects": sorted({r["project_dir"] for r in rows}),
                 "definitions": {
                     "main_session": "one top-level transcript file projects/<dir>/<uuid>.jsonl",
                     "conversation": "main session with at least one human-typed prompt",
                     "user_prompt": "type=user record, not isMeta, not a tool_result, not a slash/local command",
                     "assistant_message": "distinct message.id among type=assistant records",
                     "token_usage": "sum over distinct assistant message ids of message.usage (last occurrence)"}}
    s.set(status="collected" if ctx.collect else "inventoried", completeness="partial",
          notes=s.d["notes"] + " Only sessions still present on this machine; "
                "Claude Code may delete old transcripts (cleanupPeriodDays, default 30 days) — see DATA_QUALITY.")
    ctx.write_derived(s, "raw/ai-agents/claude-code/_derived/sessions_index.jsonl", jsonl_bytes(rows),
                      "derived: per-session metrics computed from transcripts (no message content)", "medium")

    # --- prompt history
    h = Source(ctx, "claude-code/history", "ai-agents", "Claude Code", "prompt_history",
               os.path.join(base, "history.jsonl"), "jsonl", "copy with secret redaction", "high",
               notes="Every prompt typed in the Claude Code REPL (display text + pasted contents refs), all projects.")
    p = os.path.join(base, "history.jsonl")
    if os.path.exists(p):
        ctx.handle(h, p, "ai-agents/claude-code/history.jsonl", "raw_redacted", "jsonl")
        h.set(status="collected" if ctx.collect else "inventoried", completeness="partial (local REPL prompts only)")
    else:
        h.set(status="not_found")

    # --- small files
    st = Source(ctx, "claude-code/stats", "ai-agents", "Claude Code", "usage_metrics",
                os.path.join(base, "stats-cache.json"), "json", "byte-exact copy", "low")
    p = os.path.join(base, "stats-cache.json")
    if os.path.exists(p):
        ctx.handle(st, p, "ai-agents/claude-code/stats-cache.json", "raw_redacted", "json")
        st.set(status="collected" if ctx.collect else "inventoried", completeness="cache (may be stale)")
    else:
        st.set(status="not_found")

    # --- ~/.claude.json : extract only per-project usage metrics, never oauth/user ids/mcp env
    cj = os.path.join(ctx.home, ".claude.json")
    c = Source(ctx, "claude-code/claude.json-metrics", "ai-agents", "Claude Code", "usage_metrics", cj, "json",
               "selective extraction (per-project last-session metrics, startup counters); oauthAccount, userID, "
               "machineID, mcpServers and caches are NOT extracted", "medium")
    if os.path.exists(cj) and ctx.check_readable(c, cj):
        try:
            ctx.snapshot(cj)
            with open(cj, "rb") as f:
                d = json.loads(f.read())
            keep_top = {k: d.get(k) for k in ("numStartups", "firstStartTime", "firstStartVersion",
                                               "claudeCodeFirstTokenDate", "installMethod", "skillUsage",
                                               "pluginUsage", "promptQueueUseCount", "btwUseCount") if k in d}
            projects = {}
            for path, pv in (d.get("projects") or {}).items():
                entry = {k: v for k, v in pv.items() if k.startswith("last") and k not in ("lastSessionId",)}
                entry.update({"hasTrustDialogAccepted": pv.get("hasTrustDialogAccepted"),
                              "allowedTools_count": len(pv.get("allowedTools") or [])})
                projects[path] = entry
            out = redact_obj({"top_level": keep_top, "projects": projects}, c.redactions)
            c.activity.add(norm_ts(d.get("firstStartTime")))
            c.d["record_count"] = len(projects)
            ctx.file_record(c, cj, "selectively_extracted")
            c.set(status="collected" if ctx.collect else "inventoried", completeness="snapshot (last session per project only)")
            c.transform("selective key extraction")
            ctx.write_derived(c, "raw/ai-agents/claude-code/_derived/claude_json_metrics.json",
                              json.dumps(out, ensure_ascii=False, indent=2).encode(), "selective extraction of usage metrics")
        except Exception as e:
            c.error("extract", e, cj)

    # --- paste cache (raw pasted content: restricted only)
    pc = Source(ctx, "claude-code/paste-cache", "ai-agents", "Claude Code", "pasted_content",
                os.path.join(base, "paste-cache"), "text", "byte-exact copy to restricted/ only", "high",
                notes="Content pasted into prompts; may include third-party or secret material.")
    for p in ctx.walk_files(os.path.join(base, "paste-cache")):
        ctx.handle(pc, p, f"ai-agents/claude-code/{os.path.relpath(p, base)}", "restricted_exact", "text")
    pc.set(status="collected" if ctx.collect else "inventoried", completeness="cache")

    # --- file-history: metadata only (snapshots of edited source files)
    fh = Source(ctx, "claude-code/file-history", "ai-agents", "Claude Code", "file_edit_snapshots",
                os.path.join(base, "file-history"), "binary/text snapshots", "metadata only (contains source code)", "medium",
                notes="Per-session backups of files edited by Claude; source code, not copied (phase-00 rule: no full source copy).")
    for p in ctx.walk_files(os.path.join(base, "file-history")):
        ctx.handle(fh, p, "", "metadata_only")
    fh.set(status="metadata_only")

    # --- memory / skills / plugins (inventory)
    for sub, desc in (("skills", "installed/user skills"), ("plugins", "installed plugins (third-party code)")):
        sp = os.path.join(base, sub)
        if os.path.isdir(sp):
            x = Source(ctx, f"claude-code/{sub}", "ai-agents", "Claude Code", "configuration", sp, "dir",
                       "metadata only", "low", notes=desc)
            n = sum(1 for _ in ctx.walk_files(sp))
            x.set(status="metadata_only", file_count=n, notes=desc + f"; {n} files, not copied")

    for sub, reason in (("backups", "backups of ~/.claude.json (contain oauthAccount / account identifiers)"),
                        ("shell-snapshots", "shell environment snapshots (may contain exported secrets)"),
                        ("session-env", "per-session environment (may contain secrets)"),
                        ("sessions", "runtime session state incl. .key files"),
                        ("cache", "application cache"), ("telemetry", "telemetry queue")):
        sp = os.path.join(base, sub)
        if os.path.exists(sp):
            Source(ctx, f"claude-code/{sub}", "ai-agents", "Claude Code", "excluded", sp, "-", "excluded", "high"
                   if "secret" in reason or "oauth" in reason or ".key" in reason else "low").set(status="excluded", notes=reason)
    return s


def codex_rollout_metrics(path: str) -> tuple[dict, Activity]:
    act = Activity()
    meta, models, tools = {}, collections.Counter(), collections.Counter()
    user_msgs = injected = assistant = reasoning = turns = aborted = compacted = 0
    last_usage = None
    records = bad = 0
    with open(path, "rb") as f:
        for raw in f:
            if not raw.strip():
                continue
            records += 1
            try:
                d = json.loads(raw)
            except Exception:
                bad += 1
                continue
            act.add(norm_ts(d.get("timestamp")))
            t = d.get("type")
            p = d.get("payload") if isinstance(d.get("payload"), dict) else {}
            pt = p.get("type")
            if t == "session_meta":
                meta = {k: p.get(k) for k in ("id", "timestamp", "cwd", "cli_version", "originator", "model_provider", "source")}
                g = p.get("git")
                if isinstance(g, dict):
                    meta["git_branch"] = g.get("branch")
            elif t == "turn_context":
                if p.get("model"):
                    models[p["model"]] += 1
                turns += 1
            elif t == "compacted":
                compacted += 1
            elif t == "response_item":
                if pt == "message":
                    role = p.get("role")
                    if role == "user":
                        txt = " ".join(c.get("text", "") for c in p.get("content") or [] if isinstance(c, dict))
                        if txt.lstrip().startswith(("<environment_context", "<user_instructions", "# AGENTS.md",
                                                    "<turn_aborted", "<subagent", "<permissions")):
                            injected += 1
                        else:
                            user_msgs += 1
                    elif role == "assistant":
                        assistant += 1
                elif pt in ("custom_tool_call", "function_call", "local_shell_call"):
                    tools[p.get("name") or pt] += 1
                elif pt == "reasoning":
                    reasoning += 1
            elif t == "event_msg":
                if pt == "token_count" and isinstance(p.get("info"), dict):
                    last_usage = p["info"].get("total_token_usage") or last_usage
                elif pt == "turn_aborted":
                    aborted += 1
    return {"session_meta": meta, "records": records, "parse_errors": bad, "user_messages": user_msgs,
            "injected_context_messages": injected, "assistant_messages": assistant, "reasoning_items": reasoning,
            "turns": turns, "turns_aborted": aborted, "compactions": compacted, "models": dict(models),
            "tool_calls": sum(tools.values()), "tools": dict(tools.most_common()),
            "final_total_token_usage": last_usage,
            "first_activity": iso(act.first), "last_activity": iso(act.last)}, act


def collect_codex(ctx: Ctx):
    base = os.path.join(ctx.home, ".codex")
    if not os.path.isdir(base):
        Source(ctx, "codex", "ai-agents", "OpenAI Codex CLI", "agent", base, "-", "-", "-").set(status="not_found")
        return
    ver = (run(["codex", "--version"], timeout=20) or "").strip()
    s = Source(ctx, "codex/sessions", "ai-agents", "OpenAI Codex CLI", "agent_transcripts",
               os.path.join(base, "sessions") + " + archived_sessions", "jsonl (rollout files)",
               "file copy; secret redaction in raw/, native copy in restricted/ when redacted", "high",
               notes=f"{ver}. sessions/YYYY/MM/DD/rollout-*.jsonl and archived_sessions/.")
    files = sorted(glob.glob(os.path.join(base, "sessions", "**", "*.jsonl"), recursive=True)) + \
        sorted(glob.glob(os.path.join(base, "archived_sessions", "*.jsonl")))
    rows = []
    agg = collections.Counter()
    models, tools = collections.Counter(), collections.Counter()
    titles = {}
    idx = os.path.join(base, "session_index.jsonl")
    if os.path.exists(idx):
        with open(idx, "rb") as f:
            for raw in f:
                try:
                    o = json.loads(raw)
                    titles[o.get("id")] = o.get("thread_name")
                except Exception:
                    pass
    for p in files:
        rel = os.path.relpath(p, base)
        ctx.handle(s, p, f"ai-agents/codex/{rel}", "raw_redacted", "jsonl")
        try:
            mtr, _ = codex_rollout_metrics(p)
        except Exception as e:
            s.error("parse", e, p)
            continue
        mtr["file"] = os.path.relpath(p, ctx.home)
        mtr["archived"] = "archived_sessions" in rel
        mtr["title"] = titles.get(mtr["session_meta"].get("id"))
        rows.append(mtr)
        agg["sessions"] += 1
        agg["sessions_archived"] += int(mtr["archived"])
        agg["conversations_with_user_message"] += int(mtr["user_messages"] > 0)
        agg["user_messages"] += mtr["user_messages"]
        agg["assistant_messages"] += mtr["assistant_messages"]
        agg["turns"] += mtr["turns"]
        agg["tool_calls"] += mtr["tool_calls"]
        models.update(mtr["models"])
        tools.update(mtr["tools"])
    s.metrics = {"sessions": dict(agg), "models_by_turn": dict(models.most_common()), "tools_top30": dict(tools.most_common(30)),
                 "definitions": {"session": "one rollout-*.jsonl file", "user_message": "response_item/message role=user, excluding injected context blocks (environment_context, AGENTS.md, user_instructions...)",
                                 "turns": "turn_context records", "models_by_turn": "model declared in each turn_context"}}
    s.set(status="collected" if ctx.collect else "inventoried", completeness="partial (only rollouts still present locally)")
    ctx.write_derived(s, "raw/ai-agents/codex/_derived/sessions_index.jsonl", jsonl_bytes(rows),
                      "derived: per-session metrics (no message content)", "medium")

    for name, desc in (("history.jsonl", "prompt history (all sessions)"), ("session_index.jsonl", "thread titles index")):
        p = os.path.join(base, name)
        x = Source(ctx, f"codex/{name}", "ai-agents", "OpenAI Codex CLI", "prompt_history" if "history" in name else "index",
                   p, "jsonl", "copy with secret redaction", "high" if "history" in name else "medium", notes=desc)
        if os.path.exists(p):
            ctx.handle(x, p, f"ai-agents/codex/{name}", "raw_redacted", "jsonl")
            x.set(status="collected" if ctx.collect else "inventoried", completeness="partial")
        else:
            x.set(status="not_found")

    small = Source(ctx, "codex/misc", "ai-agents", "OpenAI Codex CLI", "usage_metrics", base,
                   "json/rules/png", "byte-exact copy (secret-scanned)", "low",
                   notes="slash_command_usage.json, version.json, rules/ (approved command rules), generated_images/")
    for name in ("slash_command_usage.json", "version.json"):
        p = os.path.join(base, name)
        if os.path.exists(p):
            ctx.handle(small, p, f"ai-agents/codex/{name}", "raw_redacted", "json")
    for sub in ("rules", "generated_images"):
        for p in ctx.walk_files(os.path.join(base, sub)):
            kind = "text" if sub == "rules" else "binary"
            ctx.handle(small, p, f"ai-agents/codex/{os.path.relpath(p, base)}",
                       "raw_redacted" if kind == "text" else "raw_exact", kind)
    small.set(status="collected" if ctx.collect else "inventoried", completeness="snapshot")

    # sqlite stores
    db = Source(ctx, "codex/sqlite", "ai-agents", "OpenAI Codex CLI", "agent_state_db", base,
                "sqlite", "byte copy of db+wal to temp, consolidated snapshot to restricted/, selected tables exported (redacted) to raw/",
                "high", notes="state_5 (threads), thread_history_1 (projection of rollout items: duplicate of sessions), "
                              "goals_1, memories_1, logs_2 (application logs), queue_1")
    exports = {
        "state_5.sqlite": [("threads", ("created_at", "updated_at")), ("thread_spawn_edges", ()), ("thread_read_receipts", ())],
        "goals_1.sqlite": [("thread_goals", ("created_at", "updated_at"))],
        "memories_1.sqlite": [("consolidation_progress", ())],
        "thread_history_1.sqlite": [("thread_turns", ("started_at", "completed_at", "created_at"))],
        "logs_2.sqlite": [],
        "queue_1.sqlite": [],
    }
    for name, tables in exports.items():
        p = os.path.join(base, name)
        if not os.path.exists(p):
            continue
        con, td = ctx.sqlite_snapshot(db, p, f"ai-agents/codex/{name}")
        if con is None:
            continue
        try:
            counts = {}
            for (t,) in con.execute("select name from sqlite_master where type='table'").fetchall():
                counts[t] = con.execute(f'select count(*) from "{t}"').fetchone()[0]
            db.metrics.setdefault("table_row_counts", {})[name] = counts
            for t, tsc in tables:
                ctx.sqlite_export(db, con, t, f"ai-agents/codex/_sqlite_exports/{name.split('.')[0]}.{t}.jsonl", tsc)
        except Exception as e:
            db.error("sqlite", e, p)
        finally:
            con.close()
            shutil.rmtree(td, ignore_errors=True)
    db.set(status="collected" if ctx.collect else "inventoried", completeness="snapshot",
           notes=db.d["notes"] + " logs_2 and thread_history_1 kept in restricted/ only (logs may carry tokens; history duplicates rollouts).")

    for sub, reason in (("auth.json", "authentication credentials"), ("installation_id", "installation identifier"),
                        ("shell_snapshots", "shell environment snapshots (may contain secrets)"),
                        ("packages", "binary packages (1.6 GB)"), ("cache", "cache"), ("plugins", "third-party plugins"),
                        ("models_cache.json", "remote model catalogue cache"), ("app-server-daemon", "daemon runtime"),
                        ("app-server-control", "daemon runtime"), ("tui-thread-reference-capabilities", "TUI runtime capability cache (unknown format, per-thread)"),
                        ("config.toml", "configuration (symlink to dotfiles)"), ("skills", "installed skills (third-party/instructions)")):
        p = os.path.join(base, sub)
        if os.path.exists(p) or os.path.islink(p):
            Source(ctx, f"codex/{sub}", "ai-agents", "OpenAI Codex CLI", "excluded", p, "-", "excluded",
                   "high" if sub in ("auth.json", "shell_snapshots") else "low").set(status="excluded", notes=reason)


def collect_zed_ai(ctx: Ctx):
    p = os.path.join(zed_dir(ctx.env), "threads", "threads.db")
    s = Source(ctx, "zed/agent-threads", "ai-agents", "Zed (agent panel)", "agent_transcripts", p, "sqlite (zstd/JSON blobs)",
               "sqlite snapshot to restricted/; thread list (id, summary, updated_at) exported to raw/", "high")
    if not os.path.exists(p):
        s.set(status="not_found")
        return
    con, td = ctx.sqlite_snapshot(s, p, "ai-agents/zed/threads.db")
    if con is None:
        s.set(status="error")
        return
    try:
        n = ctx.sqlite_export(s, con, "threads", "ai-agents/zed/threads.list.jsonl", ("updated_at",), exclude_cols=("data",))
        s.metrics = {"threads": n}
    finally:
        con.close()
        shutil.rmtree(td, ignore_errors=True)
    s.set(status="collected" if ctx.collect else "inventoried", completeness="snapshot",
          notes="Thread bodies are compressed blobs: preserved natively in restricted/, not decoded in phase 00.")


def detect_other_agents(ctx: Ctx):
    found = {}
    for name, paths in agent_locations(ctx.env).items():
        hits = [p for p in paths if os.path.exists(p)]
        found[name] = hits
        Source(ctx, f"agent-detect/{name}", "ai-agents", name, "agent_detection", "; ".join(paths), "-",
               "existence check of known storage locations", "-").set(
            status="found_not_collected" if hits else "not_found",
            notes=("present: " + ", ".join(hits)) if hits else "no known storage location present on this machine")
    sk = os.path.join(ctx.home, ".agents")
    if os.path.isdir(sk):
        n = sum(1 for _ in ctx.walk_files(sk))
        Source(ctx, "agents/skills", "ai-agents", "~/.agents (shared agent skills)", "configuration", sk, "md",
               "metadata only", "low").set(status="metadata_only", file_count=n,
                                            notes="Installed agent skills: instructions, not activity.")
    return found
