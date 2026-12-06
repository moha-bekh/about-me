"""`audit-repo`: check that the CODE repository contains no personal data, secret or real history.

Markers are computed at runtime from the local machine (user name, home path, hostname, git identity,
identities from the local config) and are never written anywhere. Findings report only file, line and
marker category, never the matched text.
"""
from __future__ import annotations

import os
import re
import socket
import subprocess

from .common import SECRET_PATTERNS, _subprocess_env, run

DATA_LIKE = re.compile(r"(?i)(\.(jsonl|sqlite3?|db|vscdb|zo)$|(^|/)\.?(zsh_|bash_|z)?history(\.jsonl)?$|(^|/)places\.sqlite$)")


def markers(home: str, cfg: dict, extra=()) -> dict[str, str]:
    m = {}
    user = os.environ.get("USER") or os.environ.get("LOGNAME")
    if user and len(user) >= 3:
        m["username"] = user
    m["home_path"] = home
    hn = socket.gethostname().split(".")[0]
    if hn and len(hn) >= 4 and hn.lower() not in ("localhost",):
        m["hostname"] = hn
    for k in ("user.email", "user.name"):
        v = (run(["git", "config", "--global", k]) or "").strip()
        if v and len(v) >= 3:
            m[f"git_{k}"] = v
    for i, v in enumerate(cfg.get("identity_emails", []) + cfg.get("identity_names", [])):
        m[f"config_identity_{i}"] = v
    for i, v in enumerate(extra):
        m[f"extra_{i}"] = v
    return m


def repo_files(repo: str) -> list[str]:
    out = run(["git", "-C", repo, "ls-files", "-z", "--cached", "--others", "--exclude-standard"])
    if out is None:
        files = []
        for dp, dns, fns in os.walk(repo):
            dns[:] = [d for d in dns if d not in (".git", "__pycache__")]
            files += [os.path.relpath(os.path.join(dp, f), repo) for f in fns]
        return files
    return [f for f in out.split("\0") if f]


def scan_text(text: str, mk: dict[str, str]) -> list[tuple[int, str]]:
    hits = []
    lows = {k: v.lower() for k, v in mk.items()}
    for n, line in enumerate(text.splitlines(), 1):
        ll = line.lower()
        for k, v in lows.items():
            if v in ll:
                hits.append((n, f"personal_marker:{k}"))
        for name, pat, _ in SECRET_PATTERNS:
            if name == "assignment_secret":
                continue  # too noisy on source code; dedicated token patterns below still apply
            if pat.search(line):
                hits.append((n, f"secret_pattern:{name}"))
    return hits


def audit(repo: str, home: str, cfg: dict, extra=()) -> dict:
    mk = markers(home, cfg, extra)
    findings = []
    files = repo_files(repo)
    for rel in files:
        p = os.path.join(repo, rel)
        if DATA_LIKE.search(rel):
            findings.append({"file": rel, "line": None, "kind": "data_like_file"})
        try:
            with open(p, "rb") as f:
                b = f.read()
        except OSError:
            continue
        if b"\0" in b[:4096]:
            findings.append({"file": rel, "line": None, "kind": "binary_file"})
            continue
        for n, kind in scan_text(b.decode("utf-8", "replace"), mk):
            findings.append({"file": rel, "line": n, "kind": kind})
    hist = {"commits": 0}
    has_git = os.path.isdir(os.path.join(repo, ".git"))
    if has_git:
        cnt = (run(["git", "-C", repo, "rev-list", "--all", "--count"]) or "0").strip()
        hist["commits"] = int(cnt) if cnt.isdigit() else 0
        if hist["commits"]:
            p = subprocess.run(["git", "-C", repo, "log", "--all", "-p", "--format=commit %H%n%an <%ae>%n%B"],
                               capture_output=True, env=_subprocess_env())
            hh = scan_text(p.stdout.decode("utf-8", "replace"), {k: v for k, v in mk.items()
                                                                 if not k.startswith("git_")})  # own authorship is expected
            hist["history_findings"] = [{"line_in_log": n, "kind": k} for n, k in hh]
    return {"repo": repo, "files_scanned": len(files), "markers_checked": sorted(mk.keys()), "findings": findings,
            "git": {"initialized": has_git, **hist}, "clean": not findings and not hist.get("history_findings")}
