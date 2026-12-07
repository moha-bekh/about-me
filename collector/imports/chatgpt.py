"""ChatGPT data-export importer (the zip e-mailed by "Settings > Data controls > Export data").

Handled: conversations.json (conversation tree: every node, plus the branch actually shown = current_node path),
library_files.json, shared_conversations.json (metadata). user.json / user_settings.json hold identity data
(e-mail, birth date): kept only inside the byte-exact zip copy, never parsed into outputs.

Outputs:
  raw/chatgpt/conversations.jsonl    per conversation: dates, models, counts, features used (no text; title redacted)
  raw/chatgpt/user_prompts.jsonl     user messages, secret-redacted (HIGH risk: never exported by default)
  raw/chatgpt/daily_counts.jsonl     user / assistant messages per day
  restricted/parsed/messages.all.jsonl   every node normalised, incl. assistant answers and reasoning summaries
  restricted/native/<zip>            byte-exact copy (attachments stay there, never extracted)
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
        return dt.datetime.fromtimestamp(float(v), dt.timezone.utc) if v else None
    except (TypeError, ValueError, OverflowError):
        return None


def _text_of(content: dict) -> tuple[str, int]:
    """Concatenated text parts + number of non-text parts (images, files…)."""
    texts, other = [], 0
    for p in content.get("parts") or []:
        if isinstance(p, str):
            texts.append(p)
        else:
            other += 1
    if not texts and isinstance(content.get("text"), str):
        texts.append(content["text"])
    return "\n".join(texts), other


def _current_branch(mapping: dict, current: str | None) -> set:
    seen, n = set(), current
    while n and n in mapping and n not in seen:
        seen.add(n)
        n = mapping[n].get("parent")
    return seen


def parse_conversations(data: bytes) -> tuple[list[dict], list[dict]]:
    convs = json.loads(data)
    conv_rows, msgs = [], []
    for c in convs if isinstance(convs, list) else []:
        mapping = c.get("mapping") or {}
        branch = _current_branch(mapping, c.get("current_node"))
        cid = c.get("conversation_id") or c.get("id")
        roles, ctypes, models = collections.Counter(), collections.Counter(), collections.Counter()
        attach = images = code_blocks = searches = 0
        times = []
        for nid, node in mapping.items():
            m = node.get("message")
            if not m:
                continue
            role = (m.get("author") or {}).get("role")
            content = m.get("content") or {}
            ctype = content.get("content_type")
            meta = m.get("metadata") or {}
            text, non_text = _text_of(content)
            t = _ts(m.get("create_time"))
            hidden = bool(meta.get("is_visually_hidden_from_conversation"))
            on_branch = nid in branch
            msgs.append({"conversation_id": cid, "id": m.get("id") or nid, "parent": node.get("parent"), "role": role,
                         "content_type": ctype, "time": iso(t), "model": meta.get("model_slug"), "on_current_branch": on_branch,
                         "hidden": hidden, "non_text_parts": non_text, "attachments": len(meta.get("attachments") or []),
                         "text": text})
            if hidden or not on_branch:
                continue
            roles[role] += 1
            ctypes[ctype] += 1
            if meta.get("model_slug"):
                models[meta["model_slug"]] += 1
            attach += len(meta.get("attachments") or [])
            images += sum(1 for p in content.get("parts") or [] if isinstance(p, dict) and "image" in str(p.get("content_type")))
            code_blocks += len(meta.get("code_blocks") or [])
            searches += 1 if meta.get("search_result_groups") else 0
            if t:
                times.append(t)
        conv_rows.append({
            "conversation_id": cid, "title": c.get("title"),
            "created": iso(_ts(c.get("create_time"))), "updated": iso(_ts(c.get("update_time"))),
            "first_message": iso(min(times)) if times else None, "last_message": iso(max(times)) if times else None,
            "default_model": c.get("default_model_slug"), "models": dict(models),
            "nodes_total": sum(1 for n in mapping.values() if n.get("message")), "messages_current_branch": sum(roles.values()),
            "user_messages": roles.get("user", 0), "assistant_messages": roles.get("assistant", 0),
            "tool_messages": roles.get("tool", 0), "reasoning_messages": ctypes.get("thoughts", 0) + ctypes.get("reasoning_recap", 0),
            "attachments": attach, "images": images, "code_blocks": code_blocks, "messages_with_web_search": searches,
            "is_archived": c.get("is_archived"), "is_study_mode": c.get("is_study_mode"),
            "has_branches": sum(1 for n in mapping.values() if n.get("message")) >
                            sum(1 for b in branch if (mapping.get(b) or {}).get("message"))})
    return conv_rows, msgs


def import_chatgpt(zips: list[str], data_root: str, account: str, dry_run: bool = False) -> dict:
    st = AccountStore(data_root, "chatgpt", account, dry_run)
    convs, msgs, inv, warnings = {}, {}, [], []
    library, shared = [], []
    for zp in st.archives(zips):
        st.keep_native(zp)
        with zipfile.ZipFile(zp) as z:
            names = set(z.namelist())
            inv.append({"archive": zp.rsplit("/", 1)[-1], "members": len(names),
                        "attachments": sum(1 for n in names if n.endswith(".dat")),
                        "attachments_bytes": sum(i.file_size for i in z.infolist() if i.filename.endswith(".dat"))})
            conv_files = sorted(n for n in names if re.fullmatch(r"conversations(-\d+)?\.json", n))
            if not conv_files:
                warnings.append(f"{zp.rsplit('/', 1)[-1]}: no conversations*.json (not a ChatGPT export?)")
                continue
            inv[-1]["conversation_files"] = len(conv_files)
            cr, mr = [], []
            for cf in conv_files:  # large exports are split into conversations-000.json, -001, …
                a, b = parse_conversations(z.read(cf))
                cr += a
                mr += b
            for r in cr:  # newer export of the same conversation wins
                old = convs.get(r["conversation_id"])
                if not old or (r["updated"] or "") >= (old["updated"] or ""):
                    convs[r["conversation_id"]] = r
            for m in mr:
                msgs[(m["conversation_id"], m["id"])] = m
            if "library_files.json" in names:
                try:
                    library = json.loads(z.read("library_files.json"))
                except Exception:
                    pass
            if "shared_conversations.json" in names:
                try:
                    shared = json.loads(z.read("shared_conversations.json"))
                except Exception:
                    pass
    conv_rows = sorted(convs.values(), key=lambda r: r["created"] or "")
    msg_rows = sorted(msgs.values(), key=lambda m: (m["time"] or "", m["conversation_id"]))
    visible = [m for m in msg_rows if m["on_current_branch"] and not m["hidden"]]
    users = [m for m in visible if m["role"] == "user" and (m["text"] or "").strip()]
    act_u, act_a = Activity(), Activity()
    daily = collections.defaultdict(lambda: {"user_messages": 0, "assistant_messages": 0})
    for m in visible:
        t = dt.datetime.fromisoformat(m["time"].replace("Z", "+00:00")) if m["time"] else None
        (act_u if m["role"] == "user" else act_a).add(t)
        if m["time"] and m["role"] in ("user", "assistant"):
            daily[m["time"][:10]][m["role"] + "_messages"] += 1
    red = {}
    conv_out = []
    for r in conv_rows:
        r = dict(r)
        r["title"] = redact_text(r["title"] or "", red) or None
        conv_out.append(r)
    prompts = [{"conversation_id": m["conversation_id"], "id": m["id"], "time": m["time"], "content_type": m["content_type"],
                "non_text_parts": m["non_text_parts"], "attachments": m["attachments"], "text": m["text"]} for m in users]
    prompts = redact_obj(prompts, red)
    lib_ext = collections.Counter((f.get("file_extension") or "?").lower() for f in library if not f.get("deleted_at"))
    st.put("raw/chatgpt/conversations.jsonl", jsonl_bytes(conv_out), "per-conversation metrics; titles secret-redacted; no message text",
           "exportable", "medium")
    st.put("raw/chatgpt/user_prompts.jsonl", jsonl_bytes(prompts), "user messages of the displayed branch, secret-redacted",
           "exportable", "high")
    st.put("raw/chatgpt/daily_counts.jsonl", jsonl_bytes([{"day": d, **v} for d, v in sorted(daily.items())]),
           "messages per day (displayed branch)", "exportable", "low")
    st.put("restricted/parsed/messages.all.jsonl", jsonl_bytes(msg_rows), "every conversation node normalised (incl. assistant text, "
           "reasoning summaries, abandoned branches)", "restricted", "high")
    st.put("restricted/parsed/library_files.jsonl", jsonl_bytes(library), "library_files.json as JSONL", "restricted", "high")
    st.put("restricted/parsed/shared_conversations.jsonl", jsonl_bytes(shared), "shared_conversations.json as JSONL", "restricted", "medium")
    models = collections.Counter()
    for r in conv_rows:
        models.update(r["models"])
    summary = {
        "schema_version": SCHEMA_VERSION, "collector_version": __version__, "source": "chatgpt", "account_id": st.aid,
        "imported_at": iso(now()), "dry_run": dry_run, "archives": inv, "warnings": warnings,
        "conversations": len(conv_rows), "conversations_archived": sum(1 for r in conv_rows if r["is_archived"]),
        "conversations_with_branches": sum(1 for r in conv_rows if r["has_branches"]),
        "nodes_total": len(msg_rows), "user_messages": act_u.count + act_u.missing, "user_prompts_with_text": len(users),
        "assistant_messages": act_a.count + act_a.missing,
        "reasoning_messages": sum(r["reasoning_messages"] for r in conv_rows),
        "messages_with_web_search": sum(r["messages_with_web_search"] for r in conv_rows),
        "code_blocks": sum(r["code_blocks"] for r in conv_rows), "images": sum(r["images"] for r in conv_rows),
        "models": dict(models.most_common()), "library_files": sum(lib_ext.values()), "library_file_extensions": dict(lib_ext.most_common(15)),
        "shared_conversations": len(shared), "user_activity": act_u.to_dict(), "redactions": red,
        "note": "counts use the displayed branch of each conversation (current_node path); regenerated/edited branches are "
                "kept in restricted/parsed with on_current_branch=false"}
    a = summary["user_activity"]
    md = "\n".join([
        f"# Import ChatGPT — compte `{st.aid}`\n", f"Importé le {summary['imported_at']}.\n",
        f"- Conversations : {summary['conversations']} (archivées : {summary['conversations_archived']}, avec branches : "
        f"{summary['conversations_with_branches']}).",
        f"- Messages utilisateur : {summary['user_messages']} ; réponses assistant : {summary['assistant_messages']} "
        f"(dont étapes de raisonnement : {summary['reasoning_messages']}).",
        f"- Période des messages utilisateur : {a['first_activity']} → {a['last_activity']} ({a['distinct_active_days']} jours distincts).",
        f"- Messages avec recherche web : {summary['messages_with_web_search']} ; blocs de code : {summary['code_blocks']} ; "
        f"images : {summary['images']}.",
        "- Modèles : " + (", ".join(f"{k} ({v})" for k, v in summary["models"].items()) or "—"),
        f"- Fichiers de bibliothèque : {summary['library_files']} ; conversations partagées : {summary['shared_conversations']}.",
        f"- Secrets masqués : {red or 'aucun'}.", "", "## Avertissements\n"] + ([f"- {w}" for w in warnings] or ["- Aucun."]) + [
        "", "## Limites\n",
        "- Une réponse de l'assistant n'est pas une connaissance acquise ; un message n'est pas une durée.",
        "- L'export ne contient que les conversations non supprimées au moment de l'export.",
        "- user.json / user_settings.json (identité) et les pièces jointes restent dans la copie du zip, non analysés.",
        "- Les prompts (raw/chatgpt/user_prompts.jsonl) sont à haut risque : exclus de tout export par défaut."]) + "\n"
    st.finalize(summary, md)
    summary["data_dir"] = st.base
    return summary
