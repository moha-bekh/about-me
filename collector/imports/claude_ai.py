"""claude.ai data-export importer (the zips listed in the export manifest: conversations-000.zip, projects-000.zip,
memories-000.zip, frames-000.zip, light_metadata-000.zip).

Handled: conversations.json (every message with sender, content blocks and parent_message_uuid). projects/*.json
are counted only (dates, number of documents). memories, frames (artifacts) and light_metadata (users.json identity,
login_history.json) are kept only inside the byte-exact zip copy, never parsed into outputs.

Outputs:
  raw/claude-ai/conversations.jsonl   per conversation: dates, counts, block types, tools used (no text; name redacted)
  raw/claude-ai/user_prompts.jsonl    human messages of the displayed branch, secret-redacted (HIGH risk)
  raw/claude-ai/daily_counts.jsonl    user / assistant messages per day (displayed branch)
  restricted/parsed/messages.all.jsonl   every message normalised, incl. assistant text and abandoned branches
  restricted/native/<zip>            byte-exact copies
An assistant answer is not knowledge acquired by the user: answers stay in restricted/.
"""
from __future__ import annotations

import collections
import datetime as dt
import json
import re
import zipfile

from .. import SCHEMA_VERSION, __version__
from ..common import Activity, iso, jsonl_bytes, now, redact_obj, redact_text
from .store import AccountStore

def _ts(v) -> dt.datetime | None:
    try:
        return dt.datetime.fromisoformat(str(v).replace("Z", "+00:00")) if v else None
    except ValueError:
        return None


def _text_of(m: dict) -> str:
    """Visible text a sender wrote: the 'text' blocks (falls back to the message-level text)."""
    parts = [b.get("text") for b in m.get("content") or [] if isinstance(b, dict) and b.get("type") == "text"
             and isinstance(b.get("text"), str)]
    return "\n".join(parts) if parts else (m.get("text") or "")


def _displayed_branch(msgs: list[dict]) -> set:
    """claude.ai keeps edited / regenerated branches. The branch shown is taken as the path from the most recent
    message back to the root (the export has no 'current leaf' field)."""
    by_id = {m.get("uuid"): m for m in msgs}
    if not msgs:
        return set()
    leaf = max(msgs, key=lambda m: m.get("created_at") or "")
    seen, n = set(), leaf.get("uuid")
    while n and n in by_id and n not in seen:
        seen.add(n)
        n = by_id[n].get("parent_message_uuid")
    return seen


def parse_conversations(data: bytes) -> tuple[list[dict], list[dict]]:
    convs = json.loads(data)
    conv_rows, rows = [], []
    for c in convs if isinstance(convs, list) else []:
        cid = c.get("uuid")
        msgs = [m for m in c.get("chat_messages") or [] if isinstance(m, dict)]
        branch = _displayed_branch(msgs)
        senders, blocks, tools = collections.Counter(), collections.Counter(), collections.Counter()
        files = 0
        times = []
        for m in msgs:
            sender = m.get("sender")
            role = "user" if sender == "human" else sender
            kinds = collections.Counter(b.get("type") for b in m.get("content") or [] if isinstance(b, dict))
            on_branch = m.get("uuid") in branch
            t = _ts(m.get("created_at"))
            rows.append({"conversation_id": cid, "id": m.get("uuid"), "parent": m.get("parent_message_uuid"), "role": role,
                         "time": iso(t), "on_current_branch": on_branch, "blocks": dict(kinds),
                         "attachments": len(m.get("attachments") or []) + len(m.get("files") or []), "text": _text_of(m)})
            if not on_branch:
                continue
            senders[role] += 1
            blocks.update(kinds)
            for b in m.get("content") or []:
                if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name"):
                    tools[b["name"]] += 1
            files += len(m.get("attachments") or []) + len(m.get("files") or [])
            if t:
                times.append(t)
        conv_rows.append({
            "conversation_id": cid, "title": c.get("name"),
            "created": iso(_ts(c.get("created_at"))), "updated": iso(_ts(c.get("updated_at"))),
            "first_message": iso(min(times)) if times else None, "last_message": iso(max(times)) if times else None,
            "messages_total": len(msgs), "messages_current_branch": sum(senders.values()),
            "user_messages": senders.get("user", 0), "assistant_messages": senders.get("assistant", 0),
            "thinking_blocks": blocks.get("thinking", 0), "tool_uses": blocks.get("tool_use", 0), "tools": dict(tools),
            "attachments": files, "has_branches": len(msgs) > len(branch)})
    return conv_rows, rows


def import_claude_ai(zips: list[str], data_root: str, account: str, dry_run: bool = False) -> dict:
    st = AccountStore(data_root, "claude-ai", account, dry_run)
    convs, msgs, inv, warnings = {}, {}, [], []
    projects = {}
    other = collections.Counter()
    for zp in st.archives(zips):
        st.keep_native(zp)
        with zipfile.ZipFile(zp) as z:
            names = set(z.namelist())
            inv.append({"archive": zp.rsplit("/", 1)[-1], "members": len(names)})
            conv_files = sorted(n for n in names if re.fullmatch(r"conversations(-\d+)?\.json", n))
            for cf in conv_files:
                cr, mr = parse_conversations(z.read(cf))
                for r in cr:  # newer export of the same conversation wins
                    old = convs.get(r["conversation_id"])
                    if not old or (r["updated"] or "") >= (old["updated"] or ""):
                        convs[r["conversation_id"]] = r
                for m in mr:
                    msgs[(m["conversation_id"], m["id"])] = m
            for n in sorted(names):
                if re.fullmatch(r"projects/[^/]+\.json", n):
                    try:
                        p = json.loads(z.read(n))
                    except Exception:
                        continue
                    if isinstance(p, dict):
                        projects[p.get("uuid") or n] = {"created": p.get("created_at"), "updated": p.get("updated_at"),
                                                         "documents": len(p.get("docs") or []),
                                                         "is_starter_project": p.get("is_starter_project")}
                elif n.startswith("memories/"):
                    other["memory_files"] += 1
                elif n.startswith("artifacts/"):
                    other["artifact_files"] += 1
                elif n in ("users.json", "login_history.json"):
                    other["identity_files"] += 1
            if not conv_files and not any(n.startswith(("projects/", "memories/", "artifacts/")) or n in
                                          ("users.json", "login_history.json") for n in names):
                warnings.append(f"{zp.rsplit('/', 1)[-1]}: no known claude.ai export member (not a claude.ai export?)")
    if not convs:
        warnings.append("no conversations.json found: download conversations-000.zip from the export manifest")
    conv_rows = sorted(convs.values(), key=lambda r: r["created"] or "")
    msg_rows = sorted(msgs.values(), key=lambda m: (m["time"] or "", m["conversation_id"] or ""))
    visible = [m for m in msg_rows if m["on_current_branch"]]
    users = [m for m in visible if m["role"] == "user" and (m["text"] or "").strip()]
    act_u, act_a = Activity(), Activity()
    daily = collections.defaultdict(lambda: {"user_messages": 0, "assistant_messages": 0})
    for m in visible:
        t = _ts(m["time"])
        (act_u if m["role"] == "user" else act_a).add(t)
        if m["time"] and m["role"] in ("user", "assistant"):
            daily[m["time"][:10]][m["role"] + "_messages"] += 1
    red = {}
    conv_out = []
    for r in conv_rows:
        r = dict(r)
        r["title"] = redact_text(r["title"] or "", red) or None
        conv_out.append(r)
    prompts = [{"conversation_id": m["conversation_id"], "id": m["id"], "time": m["time"], "attachments": m["attachments"],
                "text": m["text"]} for m in users]
    prompts = redact_obj(prompts, red)
    st.put("raw/claude-ai/conversations.jsonl", jsonl_bytes(conv_out), "per-conversation metrics; names secret-redacted; no message text",
           "exportable", "medium")
    st.put("raw/claude-ai/user_prompts.jsonl", jsonl_bytes(prompts), "human messages of the displayed branch, secret-redacted",
           "exportable", "high")
    st.put("raw/claude-ai/daily_counts.jsonl", jsonl_bytes([{"day": d, **v} for d, v in sorted(daily.items())]),
           "messages per day (displayed branch)", "exportable", "low")
    st.put("restricted/parsed/messages.all.jsonl", jsonl_bytes(msg_rows), "every message normalised (incl. assistant text, "
           "abandoned branches)", "restricted", "high")
    tools = collections.Counter()
    for r in conv_rows:
        tools.update(r["tools"])
    summary = {
        "schema_version": SCHEMA_VERSION, "collector_version": __version__, "source": "claude-ai", "account_id": st.aid,
        "imported_at": iso(now()), "dry_run": dry_run, "archives": inv, "warnings": warnings,
        "conversations": len(conv_rows), "conversations_with_branches": sum(1 for r in conv_rows if r["has_branches"]),
        "messages_total": len(msg_rows), "user_messages": act_u.count + act_u.missing, "user_prompts_with_text": len(users),
        "assistant_messages": act_a.count + act_a.missing,
        "thinking_blocks": sum(r["thinking_blocks"] for r in conv_rows), "tool_uses": sum(r["tool_uses"] for r in conv_rows),
        "tools": dict(tools.most_common(20)), "projects": len(projects),
        "project_documents": sum(p["documents"] for p in projects.values()),
        "memory_files": other["memory_files"], "artifact_files": other["artifact_files"],
        "user_activity": act_u.to_dict(), "redactions": red,
        "note": "counts use the displayed branch of each conversation (path from its latest message to the root); "
                "edited / regenerated branches are kept in restricted/parsed with on_current_branch=false"}
    a = summary["user_activity"]
    md = "\n".join([
        f"# Import claude.ai — compte `{st.aid}`\n", f"Importé le {summary['imported_at']}.\n",
        f"- Conversations : {summary['conversations']} (avec branches : {summary['conversations_with_branches']}).",
        f"- Messages utilisateur : {summary['user_messages']} ; réponses assistant : {summary['assistant_messages']} "
        f"(blocs de réflexion : {summary['thinking_blocks']} ; appels d'outils : {summary['tool_uses']}).",
        f"- Période des messages utilisateur : {a['first_activity']} → {a['last_activity']} ({a['distinct_active_days']} jours distincts).",
        f"- Projets : {summary['projects']} ({summary['project_documents']} documents) ; fichiers de mémoire : "
        f"{summary['memory_files']} ; fichiers d'artefacts : {summary['artifact_files']} (copiés, non analysés).",
        f"- Secrets masqués : {red or 'aucun'}.", "", "## Avertissements\n"] + ([f"- {w}" for w in warnings] or ["- Aucun."]) + [
        "", "## Limites\n",
        "- Une réponse de l'assistant n'est pas une connaissance acquise ; un message n'est pas une durée.",
        "- La branche affichée est déduite (chemin depuis le dernier message) : l'export ne la donne pas.",
        "- users.json / login_history.json (identité), mémoires et artefacts restent dans la copie des zips, non analysés.",
        "- Les prompts (raw/claude-ai/user_prompts.jsonl) sont à haut risque : exclus de tout export par défaut."]) + "\n"
    st.finalize(summary, md)
    summary["data_dir"] = st.base
    return summary
