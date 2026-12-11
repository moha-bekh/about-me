"""Claude Code transcripts from an archive or a copied folder (another machine, an old path, a project backup).

Input: .tar / .tar.gz / .tgz / .tar.xz / .tar.bz2 / .zip archives or directories holding Claude Code project folders
(the content of ~/.claude/projects, or a whole ~/.claude). Transcripts are found anywhere inside:
  <project-dir>/<session-uuid>.jsonl                    main session
  <project-dir>/<session-uuid>/subagents/[workflows/<wf>/]*.jsonl   sub-agent transcripts
Archives are read in place (never extracted to disk) and copied byte-exact to restricted/native/; directories are read
in place and not copied. The same session found in several inputs is counted once (largest file wins: transcripts are
append-only).

Outputs (<data-root>/imports/claude-code/<label>/):
  raw/claude-code/sessions_index.jsonl   per-transcript metrics (no message content), same fields as `collect`
  raw/claude-code/user_prompts.jsonl     human-typed prompts of main sessions, secret-redacted (HIGH risk)
  raw/claude-code/daily_counts.jsonl     prompts / assistant messages per day (UTC)
"""
from __future__ import annotations

import collections
import json
import os
import re
import tarfile
import zipfile

from .. import SCHEMA_VERSION, __version__
from ..adapters.ai import _user_prompt_text, claude_session_metrics
from ..common import Activity, iso, jsonl_bytes, norm_ts, now, redact_obj
from .store import AccountStore

_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
ARCHIVE_EXTS = (".tar", ".tar.gz", ".tgz", ".tar.xz", ".tar.bz2", ".zip")
LABEL = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def classify_transcript(path: str) -> tuple[str, str, str] | None:
    """(kind, project_dir, session_uuid) of a transcript path, or None if it is not one."""
    parts = [p for p in path.replace("\\", "/").split("/") if p not in ("", ".")]
    if not parts or not parts[-1].endswith(".jsonl"):
        return None
    stem = parts[-1][:-6]
    if len(parts) >= 2 and _UUID.match(stem) and parts[-2] != "subagents":
        return "main_session", parts[-2], stem
    # <session>/subagents/agent-*.jsonl and <session>/subagents/workflows/<wf>/agent-*.jsonl (workflow journals skipped)
    for i in range(len(parts) - 2, 1, -1):
        if parts[i] == "subagents" and _UUID.match(parts[i - 1]):
            if parts[-1] == "journal.jsonl":
                return None
            return "subagent", parts[i - 2], parts[i - 1]
    return None


def _members(src: str):
    """Yield (path, size, opener) for every regular file of an archive or directory."""
    if os.path.isdir(src):
        for dp, dns, fns in os.walk(src):
            dns.sort()
            for fn in sorted(fns):
                p = os.path.join(dp, fn)
                if os.path.isfile(p) and not os.path.islink(p):
                    yield os.path.relpath(p, src), os.path.getsize(p), (lambda p=p: open(p, "rb"))
    elif src.endswith(".zip"):
        with zipfile.ZipFile(src) as z:
            for i in z.infolist():
                if not i.is_dir():
                    yield i.filename, i.file_size, (lambda i=i: z.open(i))
    else:
        with tarfile.open(src) as t:
            for m in t:
                if m.isfile():
                    yield m.name, m.size, (lambda m=m: t.extractfile(m))


def _prompts(lines, session_id, project_dir) -> list[dict]:
    out = []
    for raw in lines:
        try:
            d = json.loads(raw)
        except Exception:
            continue
        if d.get("type") != "user" or d.get("isMeta"):
            continue
        txt = _user_prompt_text(d.get("message", {}))
        if txt is None or txt.lstrip().startswith(("<command-name>", "<local-command", "<command-message>")):
            continue
        out.append({"session_id": d.get("sessionId") or session_id, "project_dir": project_dir,
                    "time": iso(norm_ts(d.get("timestamp"))), "cwd": d.get("cwd"), "text": txt})
    return out


def _assistant_times(lines) -> dict:
    """First timestamp of each distinct assistant message id."""
    seen = {}
    for raw in lines:
        try:
            d = json.loads(raw)
        except Exception:
            continue
        if d.get("type") == "assistant":
            mid = (d.get("message") or {}).get("id") or d.get("uuid")
            seen.setdefault(mid, d.get("timestamp"))
    return seen


def import_claude_code(sources: list[str], data_root: str, label: str, dry_run: bool = False,
                       local_claude_dir: str | None = None) -> dict:
    if not LABEL.match(label):
        raise ValueError("label: letters, digits, . _ - only (max 64)")
    st = AccountStore(data_root, "claude-code", label, dry_run, dirname=label)
    archives = [s for s in sources if os.path.isfile(s)]
    dirs = [s for s in sources if os.path.isdir(s)]
    inputs = st.archives(archives, exts=ARCHIVE_EXTS) + dirs
    best: dict[tuple, dict] = {}   # (project_dir, session, kind, file name) -> {"size", "src", "member"}
    inv, warnings = [], []
    for src in inputs:
        if os.path.isfile(src):
            st.keep_native(src)
        n_files = n_tr = 0
        other = collections.Counter()
        try:
            for path, size, _ in _members(src):
                n_files += 1
                c = classify_transcript(path)
                if not c:
                    other[os.path.splitext(path)[1] or "(none)"] += 1
                    continue
                n_tr += 1
                key = (c[1], c[2], c[0], os.path.basename(path))
                if key not in best or size > best[key]["size"]:
                    best[key] = {"size": size, "src": src, "member": path, "kind": c[0], "project_dir": c[1], "session": c[2]}
        except (tarfile.TarError, zipfile.BadZipFile, OSError) as e:
            warnings.append(f"{os.path.basename(src)}: unreadable ({type(e).__name__})")
            continue
        inv.append({"input": os.path.basename(src.rstrip("/")), "type": "directory" if os.path.isdir(src) else "archive",
                    "files": n_files, "transcripts": n_tr, "other_files_by_ext": dict(other.most_common(12))})
        if n_tr == 0:
            warnings.append(f"{os.path.basename(src.rstrip('/'))}: no Claude Code transcript found")

    rows, prompts = [], []
    act_p, act_a = Activity(), Activity()
    daily = collections.defaultdict(lambda: {"user_prompts": 0, "assistant_messages": 0})
    agg, models, tools, tok = collections.Counter(), collections.Counter(), collections.Counter(), collections.Counter()
    by_src = collections.defaultdict(list)
    for b in best.values():
        by_src[b["src"]].append(b)
    for src, items in by_src.items():
        wanted = {b["member"]: b for b in items}
        for path, _size, opener in _members(src):
            b = wanted.get(path)
            if not b:
                continue
            with opener() as f:
                lines = f.read().splitlines()
            try:
                mtr, _ = claude_session_metrics(path, lines=lines)
            except Exception as e:  # one broken transcript never stops the import
                warnings.append(f"{path}: parse error ({type(e).__name__})")
                continue
            mtr.update({"kind": b["kind"], "project_dir": b["project_dir"], "file": path,
                        "input": os.path.basename(src.rstrip("/"))})
            mtr["session_id"] = mtr["session_id"] or b["session"]
            rows.append(mtr)
            if b["kind"] == "main_session":
                agg["main_sessions"] += 1
                agg["user_prompts"] += mtr["user_prompts"]
                ps = _prompts(lines, b["session"], b["project_dir"])
                prompts += ps
                for p in ps:
                    t = norm_ts(p["time"])
                    act_p.add(t)
                    if p["time"]:
                        daily[p["time"][:10]]["user_prompts"] += 1
            else:
                agg["subagent_transcripts"] += 1
            for ts in _assistant_times(lines).values():
                t = norm_ts(ts)
                act_a.add(t)
                if t:
                    daily[iso(t)[:10]]["assistant_messages"] += 1
            agg["slash_commands"] += mtr["slash_commands"]
            agg["assistant_messages"] += mtr["assistant_messages"]
            agg["tool_calls"] += mtr["tool_calls"]
            models.update(mtr["models"])
            tools.update(mtr["tools"])
            tok.update(mtr["token_usage"])
    rows.sort(key=lambda r: (r["first_activity"] or "", r["file"]))
    prompts.sort(key=lambda p: (p["time"] or "", p["session_id"] or ""))

    main_ids = {r["session_id"] for r in rows if r["kind"] == "main_session"}
    local_ids = set()
    if local_claude_dir and os.path.isdir(os.path.join(local_claude_dir, "projects")):
        for d in os.listdir(os.path.join(local_claude_dir, "projects")):
            pd = os.path.join(local_claude_dir, "projects", d)
            if os.path.isdir(pd):
                local_ids |= {f[:-6] for f in os.listdir(pd) if f.endswith(".jsonl")}
    red = {}
    st.put("raw/claude-code/sessions_index.jsonl", jsonl_bytes(rows),
           "per-transcript metrics computed from the archive (no message content)", "exportable", "medium")
    st.put("raw/claude-code/user_prompts.jsonl", jsonl_bytes(redact_obj(prompts, red)),
           "human-typed prompts of main sessions, secret-redacted", "exportable", "high")
    st.put("raw/claude-code/daily_counts.jsonl", jsonl_bytes([{"day": d, **v} for d, v in sorted(daily.items())]),
           "user prompts / distinct assistant messages per day (UTC)", "exportable", "low")
    summary = {
        "schema_version": SCHEMA_VERSION, "collector_version": __version__, "source": "claude-code-archive",
        "label": label, "imported_at": iso(now()), "dry_run": dry_run, "inputs": inv, "warnings": warnings,
        "sessions": dict(agg), "projects": dict(collections.Counter(r["project_dir"] for r in rows
                                                                    if r["kind"] == "main_session").most_common()),
        "models": dict(models.most_common()), "tools_top20": dict(tools.most_common(20)), "token_usage_sum": dict(tok),
        "user_prompt_activity": act_p.to_dict(), "assistant_activity": act_a.to_dict(),
        "sessions_also_in_local_claude": len(main_ids & local_ids), "redactions": red,
        "definitions": "same as `collect` (claude-code/projects): user_prompt = type=user record, not isMeta, not a "
                       "tool_result, not a slash command; assistant_message = distinct message.id"}
    a = summary["user_prompt_activity"]
    md = "\n".join([
        f"# Import Claude Code (archive) — `{label}`\n", f"Importé le {summary['imported_at']}.\n",
        "- Entrées : " + ", ".join(f"{i['input']} ({i['transcripts']} transcriptions / {i['files']} fichiers)" for i in inv),
        f"- Sessions principales : {agg['main_sessions']} ; transcriptions de sous-agents : {agg['subagent_transcripts']}.",
        f"- Prompts utilisateur : {agg['user_prompts']} ; messages assistant : {agg['assistant_messages']} ; "
        f"appels d'outils : {agg['tool_calls']}.",
        f"- Période des prompts : {a['first_activity']} → {a['last_activity']} ({a['distinct_active_days']} jours distincts).",
        f"- Sessions déjà présentes dans le ~/.claude local : {summary['sessions_also_in_local_claude']}.",
        "- Modèles : " + (", ".join(f"{k} ({v})" for k, v in summary["models"].items()) or "—"),
        f"- Secrets masqués : {red or 'aucun'}.", "", "## Avertissements\n"] + ([f"- {w}" for w in warnings] or ["- Aucun."]) + [
        "", "## Limites\n",
        "- Dates en UTC. Un prompt n'est pas une durée de travail.",
        "- Les prompts (raw/claude-code/user_prompts.jsonl) sont à haut risque : exclus de tout export par défaut.",
        "- Les réponses de l'assistant et les sorties d'outils restent dans la copie de l'archive (restricted/native/)."]) + "\n"
    st.finalize(summary, md)
    summary["data_dir"] = st.base
    return summary
