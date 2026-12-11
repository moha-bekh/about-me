"""GitHub exports for one account: REST commit lists, `gh pr list/view --json` pull requests, security log export.

Each input file is recognised by its content (never by its name):
  * commits      a JSON list of REST commit objects (`sha` + `commit`), e.g. GET /repos/{o}/{r}/commits?author=…
  * pull requests  `gh … --json` output: a list of PR objects, or {"prs": [...]} (number + createdAt / created_at)
  * security log   Settings > Security log > Export (JSON or JSONL, optionally .gz): records with @timestamp + action
Inputs are read only and copied byte-exact to restricted/native/.

Outputs (<data-root>/imports/github/<account-id>/):
  raw/github/commits.jsonl            repo, sha, dates, author login, subject (secret-redacted), size of the message
  raw/github/pull_requests.jsonl      repo, number, title, state, dates, merged by, counts (commits, files, lines,
                                      comments, reviews) — never bodies, comments or review text
  raw/github/repo_events.jsonl        repository lifecycle from the security log (create, rename, transfer, visibility…)
  raw/github/security_log_daily.jsonl security-log events per day and category
  restricted/parsed/*.all.jsonl       full normalised records (bodies, comments, user agents, token hashes)
"""
from __future__ import annotations

import collections
import gzip
import json
import os
import re

from .. import SCHEMA_VERSION, __version__
from ..common import Activity, iso, jsonl_bytes, norm_ts, now, redact_obj, redact_text
from .store import AccountStore

REPO_ACTIONS = re.compile(r"^(repo\.(create|destroy|rename|transfer|transfer_outgoing|transfer_start|access|archived|"
                          r"unarchived|pages_create|pages_destroy|pages_public|pages_private|update_default_branch|"
                          r"add_member|remove_member)|repository_invitation\.(create|accept|cancel|reject)|"
                          r"org\.(add_member|remove_member|create))$")
_REPO_IN_URL = re.compile(r"github\.com/(?:repos/)?([^/\s]+/[^/\s]+?)/(?:pull|commits?|issues)/")


def _load(path: str):
    """Parsed JSON value of a .json/.jsonl file (optionally gzip). JSONL -> list."""
    with open(path, "rb") as f:
        data = f.read()
    if data[:2] == b"\x1f\x8b":
        data = gzip.decompress(data)
    text = data.decode("utf-8-sig")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return [json.loads(line) for line in text.splitlines() if line.strip()]


def detect(value) -> str:
    if isinstance(value, dict):
        for k in ("prs", "pull_requests", "pullRequests"):
            if isinstance(value.get(k), list):
                return "pull_requests"
        return "unknown"
    if not isinstance(value, list) or not value or not isinstance(value[0], dict):
        return "empty" if value == [] else "unknown"
    x = value[0]
    if "sha" in x and isinstance(x.get("commit"), dict):
        return "commits"
    if "number" in x and ("createdAt" in x or "created_at" in x):
        return "pull_requests"
    if "@timestamp" in x and "action" in x:
        return "security_log"
    return "unknown"


def _repo_of(url: str | None) -> str | None:
    m = _REPO_IN_URL.search(url or "")
    return m.group(1) if m else None


def _login(o) -> str | None:
    return o.get("login") if isinstance(o, dict) else None


def norm_commit(c: dict) -> dict:
    cm = c.get("commit") or {}
    msg = cm.get("message") or ""
    a, k = cm.get("author") or {}, cm.get("committer") or {}
    return {"repo": _repo_of(c.get("url")) or _repo_of(c.get("html_url")), "sha": c.get("sha"),
            "authored_at": iso(norm_ts(a.get("date"))), "committed_at": iso(norm_ts(k.get("date"))),
            "author_login": _login(c.get("author")), "committer_login": _login(c.get("committer")),
            "subject": msg.split("\n", 1)[0], "message_lines": len(msg.splitlines()), "parents": len(c.get("parents") or []),
            "verified": (cm.get("verification") or {}).get("verified")}


def norm_pr(p: dict) -> dict:
    files = p.get("files") or []
    commits = p.get("commits") or []
    return {"repo": _repo_of(p.get("url") or p.get("html_url")), "number": p.get("number"), "title": p.get("title"),
            "state": p.get("state"), "author_login": _login(p.get("author") or p.get("user")),
            "created_at": iso(norm_ts(p.get("createdAt") or p.get("created_at"))),
            "merged_at": iso(norm_ts(p.get("mergedAt") or p.get("merged_at"))),
            "closed_at": iso(norm_ts(p.get("closedAt") or p.get("closed_at"))),
            "merged_by": _login(p.get("mergedBy") or p.get("merged_by")), "head_ref": p.get("headRefName"),
            "commits": len(commits) if isinstance(commits, list) else commits,
            "commit_authors": sorted({_login(a) for c in commits if isinstance(c, dict) for a in c.get("authors") or []
                                      if _login(a)}) if isinstance(commits, list) else None,
            "files": len(files) if isinstance(files, list) else files,
            "additions": sum(f.get("additions") or 0 for f in files) if isinstance(files, list) else p.get("additions"),
            "deletions": sum(f.get("deletions") or 0 for f in files) if isinstance(files, list) else p.get("deletions"),
            "comments": len(p.get("comments") or []) if isinstance(p.get("comments"), list) else p.get("comments"),
            "reviews": len(p.get("reviews") or []) if isinstance(p.get("reviews"), list) else None,
            "review_states": dict(collections.Counter(r.get("state") for r in p.get("reviews") or [] if isinstance(r, dict))),
            "closing_issues": len(p.get("closingIssuesReferences") or [])}


def norm_event(e: dict) -> dict:
    out = {"time": iso(norm_ts(e.get("@timestamp") or e.get("created_at"))), "action": e.get("action"),
           "actor": e.get("actor"), "repo": e.get("repo"), "org": e.get("org"),
           "operation_type": e.get("operation_type")}
    for k in ("old_name", "repo_was", "new_nwo", "previous_visibility", "visibility", "public_repo", "owner", "user",
              "permission", "old_permission", "invitee", "inviter"):
        if k in e:
            out[k] = e[k]
    return out


def import_github(files: list[str], data_root: str, account: str, dry_run: bool = False) -> dict:
    st = AccountStore(data_root, "github", account, dry_run)
    commits, prs, events = {}, {}, {}
    full_prs, inv, warnings = {}, [], []
    for path in st.archives(files, exts=(".json", ".jsonl", ".gz")):
        try:
            value = _load(path)
        except Exception as e:
            warnings.append(f"{os.path.basename(path)}: not JSON/JSONL ({type(e).__name__})")
            continue
        kind = detect(value)
        records = value if isinstance(value, list) else next((value[k] for k in ("prs", "pull_requests", "pullRequests")
                                                              if isinstance(value.get(k), list)), [])
        inv.append({"file": os.path.basename(path), "kind": kind, "records": len(records) if kind != "unknown" else None})
        if kind == "unknown":
            warnings.append(f"{os.path.basename(path)}: format not recognised (not imported)")
            continue
        st.keep_native(path)
        for r in records:
            if kind == "commits":
                c = norm_commit(r)
                commits[(c["repo"], c["sha"])] = c
            elif kind == "pull_requests":
                p = norm_pr(r)
                key = (p["repo"], p["number"])
                prs[key] = p
                full_prs[key] = r
            elif kind == "security_log":
                events[r.get("_document_id") or json.dumps(r, sort_keys=True)] = r
    red = {}
    c_rows = sorted(commits.values(), key=lambda c: (c["authored_at"] or "", c["sha"] or ""))
    p_rows = sorted(prs.values(), key=lambda p: (p["created_at"] or "", p["repo"] or "", p["number"] or 0))
    e_all = sorted(events.values(), key=lambda e: str(e.get("@timestamp") or e.get("created_at") or ""))
    e_norm = [norm_event(e) for e in e_all]
    repo_events = [e for e in e_norm if REPO_ACTIONS.match(e["action"] or "")]
    daily = collections.defaultdict(collections.Counter)
    for e in e_norm:
        if e["time"]:
            daily[e["time"][:10]][(e["action"] or "?").split(".")[0]] += 1
    for c in c_rows:
        c["subject"] = redact_text(c["subject"], red)
    for p in p_rows:
        p["title"] = redact_text(p["title"] or "", red) or None
    if c_rows:
        st.put("raw/github/commits.jsonl", jsonl_bytes(c_rows), "REST commits: metadata + subject line (secret-redacted)",
               "exportable", "low")
    if p_rows:
        st.put("raw/github/pull_requests.jsonl", jsonl_bytes(p_rows), "pull requests: metadata and counts, no bodies",
               "exportable", "low")
        st.put("restricted/parsed/pull_requests.all.jsonl", jsonl_bytes([full_prs[k] for k in sorted(
            full_prs, key=lambda k: (k[0] or "", k[1] or 0))]), "pull requests as exported (bodies, comments, reviews)",
               "restricted", "medium")
    if e_all:
        st.put("raw/github/repo_events.jsonl", jsonl_bytes(repo_events),
               "security log: repository lifecycle events only (no IP, user agent or token data)", "exportable", "medium")
        st.put("raw/github/security_log_daily.jsonl",
               jsonl_bytes([{"day": d, "total": sum(c.values()), **dict(sorted(c.items()))} for d, c in sorted(daily.items())]),
               "security-log events per day and category", "exportable", "low")
        st.put("restricted/parsed/security_log.all.jsonl", jsonl_bytes(e_all), "security log as exported (incl. user agents, "
               "token hashes, key fingerprints)", "restricted", "high")
    act_c, act_e = Activity(), Activity()
    for c in c_rows:
        act_c.add(norm_ts(c["authored_at"]))
    for e in e_norm:
        act_e.add(norm_ts(e["time"]))
    summary = {
        "schema_version": SCHEMA_VERSION, "collector_version": __version__, "source": "github", "account_id": st.aid,
        "imported_at": iso(now()), "dry_run": dry_run, "inputs": inv, "warnings": warnings,
        "commits": len(c_rows), "commits_by_repo": dict(collections.Counter(c["repo"] for c in c_rows).most_common()),
        "commit_activity": act_c.to_dict(),
        "pull_requests": len(p_rows), "pull_requests_by_state": dict(collections.Counter(p["state"] for p in p_rows)),
        "pull_requests_by_repo": dict(collections.Counter(p["repo"] for p in p_rows).most_common()),
        "security_log_events": len(e_norm), "security_log_actions_top": dict(collections.Counter(
            e["action"] for e in e_norm).most_common(15)),
        "repo_events": len(repo_events), "repo_event_actions": dict(collections.Counter(e["action"] for e in repo_events)),
        "security_log_activity": act_e.to_dict(), "redactions": red}
    ce, sa = summary["commit_activity"], summary["security_log_activity"]
    md = "\n".join([
        f"# Import GitHub — compte `{st.aid}`\n", f"Importé le {summary['imported_at']}.\n",
        "- Fichiers : " + (", ".join(f"{i['file']} ({i['kind']}, {i['records']})" for i in inv) or "—"),
        f"- Commits : {summary['commits']} ({ce['first_activity']} → {ce['last_activity']}) ; par dépôt : "
        + (", ".join(f"{k} ({v})" for k, v in summary["commits_by_repo"].items()) or "—"),
        f"- Pull requests : {summary['pull_requests']} {summary['pull_requests_by_state'] or ''} ; par dépôt : "
        + (", ".join(f"{k} ({v})" for k, v in summary["pull_requests_by_repo"].items()) or "—"),
        f"- Journal de sécurité : {summary['security_log_events']} événements ({sa['first_activity']} → "
        f"{sa['last_activity']}), dont {summary['repo_events']} sur le cycle de vie des dépôts.",
        f"- Secrets masqués : {red or 'aucun'}.", "", "## Avertissements\n"] + ([f"- {w}" for w in warnings] or ["- Aucun."]) + [
        "", "## Limites\n",
        "- Un export d'API est une photographie à sa date : il ne contient pas les dépôts supprimés ou devenus inaccessibles.",
        "- raw/ ne garde ni corps de PR, ni commentaires, ni agents utilisateurs, ni empreintes de jetons ou de clés "
        "(restricted/ uniquement)."]) + "\n"
    st.finalize(summary, md)
    summary["data_dir"] = st.base
    return summary
