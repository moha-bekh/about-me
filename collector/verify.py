"""`verify`: integrity of a data directory (checksums, manifest, permissions, schema versions)."""
from __future__ import annotations

import json
import os
import stat

from . import SCHEMA_VERSION
from .common import sha256_file


def verify_dir(out: str) -> dict:
    res = {"data_dir": out, "ok": True, "checksums": {}, "manifest": {}, "permissions": {}, "schema": {}}
    ck = os.path.join(out, "checksums.sha256")
    listed = set()
    bad, missing = [], []
    if not os.path.exists(ck):
        res["ok"] = False
        res["checksums"]["error"] = "checksums.sha256 missing (run collect first)"
    else:
        with open(ck) as f:
            for line in f:
                line = line.rstrip("\n")
                if not line:
                    continue
                sha, rel = line.split("  ", 1)
                rel = rel[2:] if rel.startswith("./") else rel
                listed.add(rel)
                p = os.path.join(out, rel)
                if not os.path.exists(p):
                    missing.append(rel)
                elif sha256_file(p) != sha:
                    bad.append(rel)
        extra = []
        for dp, dns, fns in os.walk(out):
            rel_dp = os.path.relpath(dp, out)
            dns[:] = [d for d in dns if d not in (".tmp", "__pycache__") and not (rel_dp == "." and d in ("exports", "dry-run"))]
            for fn in fns:
                rel = os.path.relpath(os.path.join(dp, fn), out)
                if rel != "checksums.sha256" and fn != ".DS_Store" and rel not in listed:
                    extra.append(rel)
        res["checksums"] = {"listed": len(listed), "mismatch": bad, "missing": missing, "unlisted_files": extra[:200],
                            "unlisted_count": len(extra)}
        if bad or missing:
            res["ok"] = False
    mp = os.path.join(out, "manifest.json")
    if os.path.exists(mp):
        with open(mp) as f:
            man = json.load(f)
        mbad = [a["path"] for a in man.get("artefacts", [])
                if not os.path.exists(os.path.join(out, a["path"])) or sha256_file(os.path.join(out, a["path"])) != a["sha256"]]
        res["manifest"] = {"artefacts": len(man.get("artefacts", [])), "mismatch_or_missing": mbad}
        if mbad:
            res["ok"] = False
        leaked = [a["path"] for a in man.get("artefacts", []) if a["path"].startswith("restricted/") and a.get("privacy_scope") != "restricted"]
        res["manifest"]["restricted_scope_errors"] = leaked
        if leaked:
            res["ok"] = False
    loose = []
    for dp, dns, fns in os.walk(out):
        for n in dns + fns:
            p = os.path.join(dp, n)
            if os.path.islink(p):
                continue
            mode = os.stat(p).st_mode
            if mode & (stat.S_IRWXG | stat.S_IRWXO):
                loose.append(os.path.relpath(p, out))
    res["permissions"] = {"group_or_other_accessible": loose[:100], "count": len(loose),
                          "data_dir_mode": oct(os.stat(out).st_mode & 0o777)}
    if loose:
        res["ok"] = False
    versions = {}
    for rel in ("machine.json", "manifest.json", "inventory/sources.json", "inventory/coverage.json", "inventory/repositories.json"):
        p = os.path.join(out, rel)
        if os.path.exists(p):
            with open(p) as f:
                versions[rel] = json.load(f).get("schema_version")
    major = SCHEMA_VERSION.split(".")[0]
    res["schema"] = {"expected": SCHEMA_VERSION, "found": versions,
                     "incompatible": [k for k, v in versions.items() if not v or str(v).split(".")[0] != major]}
    if res["schema"]["incompatible"]:
        res["ok"] = False
    return res
