"""`export`: build a shareable archive from a data directory.

Default policy (conservative):
  * never include restricted/ or legacy/;
  * include raw/ artefacts only if: privacy scope "exportable", checksum verified, and privacy risk low/medium —
    high-risk sources (AI transcripts, prompt histories, shell histories...) need `--include-high-risk` or the
    source key listed in config.export_approved_sources (= reviewed by the user);
  * inventory: coverage.json, sources.json; repositories.json with third-party author emails replaced by hashes;
    files.jsonl (full path list) only with --include-file-inventory;
  * machine.json: home, user, hostname replaced by salted hashes;
  * home directory prefix replaced by "~" in exported JSON metadata.
An export_manifest.json inside the archive lists every included and excluded artefact with the reason.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import tarfile

from . import SCHEMA_VERSION
from .common import iso, now, sha256_file
from .verify import verify_dir

LOW_RISK = ("low", "medium")


def _h(v: str) -> str:
    return "h:" + hashlib.sha256(("learning-engine/export:" + v).encode()).hexdigest()[:12]


def _home_variants(home: str) -> list[str]:
    v = [home] if home else []
    if home.startswith("/private/"):          # macOS: /var, /tmp are symlinks into /private
        v.append(home[len("/private"):])
    return v


def _scrub(obj, home: str):
    if isinstance(obj, str):
        for h in _home_variants(home):
            obj = obj.replace(h, "~")
        return obj
    if isinstance(obj, list):
        return [_scrub(x, home) for x in obj]
    if isinstance(obj, dict):
        return {k: _scrub(v, home) for k, v in obj.items()}
    return obj


def build_export(out: str, cfg: dict, include_high_risk=False, include_file_inventory=False, dest_dir=None) -> dict:
    ver = verify_dir(out)
    bad = set(ver.get("checksums", {}).get("mismatch", [])) | set(ver.get("manifest", {}).get("mismatch_or_missing", []))
    with open(os.path.join(out, "manifest.json")) as f:
        man = json.load(f)
    with open(os.path.join(out, "machine.json")) as f:
        machine = json.load(f)
    home = machine.get("home") or ""
    sources = {}
    sp = os.path.join(out, "inventory", "sources.json")
    if os.path.exists(sp):
        with open(sp) as f:
            sources = {s["id"]: s for s in json.load(f).get("sources", [])}
    approved = set(cfg.get("export_approved_sources", []))
    included, excluded = [], []
    for a in man.get("artefacts", []):
        p = a["path"]
        key = sources.get(a.get("source_id"), {}).get("key")
        reason = None
        if not p.startswith("raw/"):
            reason = "restricted/legacy/other area: never exported"
        elif a.get("privacy_scope") != "exportable":
            reason = "privacy scope not exportable"
        elif p in bad or not os.path.exists(os.path.join(out, p)) or sha256_file(os.path.join(out, p)) != a["sha256"]:
            reason = "not verified (checksum mismatch or missing)"
        elif a.get("privacy_risk") not in LOW_RISK and not include_high_risk and key not in approved:
            reason = f"privacy risk '{a.get('privacy_risk')}' — needs review (config export_approved_sources) or --include-high-risk"
        (excluded if reason else included).append({"path": p, "source_key": key, "privacy_risk": a.get("privacy_risk"),
                                                     **({"reason": reason} if reason else {})})
    dest_dir = dest_dir or os.path.join(out, "exports")
    os.makedirs(dest_dir, mode=0o700, exist_ok=True)
    ts = iso(now()).replace(":", "").replace("-", "")
    name = f"learning-engine-export-{man.get('machine_id')}-{ts}.tar.gz"
    target = os.path.join(dest_dir, name)

    def add_bytes(tar, arc, data: bytes):
        ti = tarfile.TarInfo(arc)
        ti.size = len(data)
        ti.mode = 0o600
        ti.mtime = int(now().timestamp())
        tar.addfile(ti, io.BytesIO(data))

    root = f"learning-engine-export-{man.get('machine_id')}"
    m2 = dict(machine)
    for k in ("home", "user", "hostname"):
        if m2.get(k):
            m2[k] = _h(str(m2[k]))
    m2.pop("applications", None)
    meta_files = {"machine.json": _scrub(m2, home)}
    for rel in ("inventory/coverage.json", "inventory/sources.json"):
        p = os.path.join(out, rel)
        if os.path.exists(p):
            with open(p) as f:
                meta_files[rel] = _scrub(json.load(f), home)
    rp = os.path.join(out, "inventory", "repositories.json")
    if os.path.exists(rp):
        with open(rp) as f:
            rj = json.load(f)
        for i in rj.get("identities", []):
            if i.get("match") == "other":
                i["author_name"], i["author_email"] = _h(i["author_name"]), _h(i["author_email"])
        meta_files["inventory/repositories.json"] = _scrub(rj, home)
    with tarfile.open(target, "w:gz") as tar:
        for rel, obj in meta_files.items():
            add_bytes(tar, f"{root}/{rel}", (json.dumps(obj, ensure_ascii=False, indent=2) + "\n").encode())
        if include_file_inventory and os.path.exists(os.path.join(out, "inventory", "files.jsonl")):
            with open(os.path.join(out, "inventory", "files.jsonl"), "rb") as f:
                add_bytes(tar, f"{root}/inventory/files.jsonl", _scrub(f.read().decode(), home).encode())
        for rel in sorted(os.listdir(os.path.join(out, "reports"))) if os.path.isdir(os.path.join(out, "reports")) else []:
            with open(os.path.join(out, "reports", rel), "rb") as f:
                add_bytes(tar, f"{root}/reports/{rel}", _scrub(f.read().decode("utf-8", "replace"), home).encode())
        for it in included:
            src = os.path.join(out, it["path"])
            if it["path"].endswith((".json", ".jsonl", ".txt", ".md", ".log")):
                with open(src, "rb") as f:
                    data = f.read()
                for hv in _home_variants(home):
                    if hv.encode() in data:
                        data = data.replace(hv.encode(), b"~")
                        it["transformation"] = "home directory prefix replaced by ~"
                add_bytes(tar, f"{root}/{it['path']}", data)
            else:
                tar.add(src, arcname=f"{root}/{it['path']}", recursive=False)
        em = {"schema_version": SCHEMA_VERSION, "machine_id": man.get("machine_id"), "created_at": iso(now()),
              "policy": {"include_high_risk": include_high_risk, "include_file_inventory": include_file_inventory,
                         "approved_sources": sorted(approved)},
              "verify_ok": ver["ok"], "included": included, "excluded": excluded}
        add_bytes(tar, f"{root}/export_manifest.json", (json.dumps(em, ensure_ascii=False, indent=2) + "\n").encode())
    os.chmod(target, 0o600)
    return {"archive": target, "included": len(included), "excluded": len(excluded), "verify_ok": ver["ok"],
            "size_bytes": os.path.getsize(target)}
