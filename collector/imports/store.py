"""Shared storage for account-export importers (ChatGPT, Claude.ai, …).

Layout: <data_root>/imports/<source>/<account-id>/{raw,restricted/native,restricted/parsed,inventory,reports}
manifest.json keeps artefacts of earlier runs whose files still exist; checksums.sha256 covers everything.
"""
from __future__ import annotations

import hashlib
import json
import os

from .. import SCHEMA_VERSION, __version__
from ..common import iso, now, place_bytes, place_copy, sha256_file, write_json


def account_id(email: str) -> str:
    return "acct-" + hashlib.sha256(("learning-engine/account/v1:" + email.strip().lower()).encode()).hexdigest()[:12]


class AccountStore:
    def __init__(self, data_root: str, source: str, account: str, dry_run: bool = False, dirname: str | None = None):
        """`dirname` replaces the hashed account id as directory name (label-based imports: archives, backups)."""
        self.aid = dirname or account_id(account)
        self.account = account
        self.source = source
        self.dry_run = dry_run
        self.base = os.path.join(data_root, "imports", source, self.aid)
        self.manifest: list[dict] = []
        if not dry_run:
            for d in ("raw", "restricted/native", "restricted/parsed", "inventory", "reports"):
                os.makedirs(os.path.join(self.base, d), mode=0o700, exist_ok=True)
            for d in (os.path.join(data_root, "imports"), os.path.dirname(self.base), self.base):
                os.chmod(d, 0o700)

    @property
    def native_dir(self) -> str:
        return os.path.join(self.base, "restricted", "native")

    def archives(self, given: list[str], exts: tuple = (".zip",)) -> list[str]:
        """Given archives + those already preserved for this account (dedup by content hash)."""
        out, seen = [], set()
        prev = sorted(os.path.join(self.native_dir, f) for f in os.listdir(self.native_dir)) if os.path.isdir(self.native_dir) else []
        for zp in list(given) + [p for p in prev if p.endswith(exts)]:
            h = sha256_file(zp)
            if h not in seen:
                seen.add(h)
                out.append(zp)
        return out

    def keep_native(self, zp: str):
        if self.dry_run or os.path.dirname(os.path.realpath(zp)) == os.path.realpath(self.native_dir):
            return
        zsha = sha256_file(zp)
        dest = os.path.join(self.native_dir, os.path.basename(zp))
        st, sha = place_copy(zp, dest, zsha)
        self.manifest.append({"path": os.path.relpath(dest, self.base), "sha256": sha, "size": os.path.getsize(dest),
                              "source_path": zp, "source_sha256": zsha, "transformation": "none (byte-exact copy)",
                              "privacy_scope": "restricted", "privacy_risk": "high", "write_status": st,
                              "collected_at": iso(now())})

    def put(self, rel: str, data: bytes, transformation: str, scope: str, risk: str):
        if self.dry_run:
            return
        st, sha = place_bytes(data, os.path.join(self.base, rel))
        self.manifest.append({"path": rel, "sha256": sha, "size": len(data), "transformation": transformation,
                              "privacy_scope": scope, "privacy_risk": risk, "write_status": st, "collected_at": iso(now())})

    def finalize(self, summary: dict, report_md: str):
        if self.dry_run:
            return
        write_json(os.path.join(self.base, "account.json"), {
            "schema_version": SCHEMA_VERSION, "account_id": self.aid, "account": self.account, "source": self.source,
            "note": "local only — never exported"})
        write_json(os.path.join(self.base, "inventory", f"import-{iso(now()).replace(':', '')}.json"), summary)
        mp = os.path.join(self.base, "manifest.json")
        prev = []
        if os.path.exists(mp):
            with open(mp) as f:
                prev = json.load(f).get("artefacts", [])
        cur = {m["path"]: m for m in self.manifest}
        arte = sorted(list(cur.values()) + [dict(m, write_status="retained_from_previous_run") for m in prev
                                            if m["path"] not in cur and os.path.exists(os.path.join(self.base, m["path"]))],
                      key=lambda m: m["path"])
        write_json(mp, {"schema_version": SCHEMA_VERSION, "collector_version": __version__, "kind": "account-import",
                        "source": self.source, "account_id": self.aid, "updated_at": iso(now()), "artefacts": arte})
        rp = os.path.join(self.base, "reports", "IMPORT_REPORT.md")
        with open(rp, "w") as f:
            f.write(report_md)
        os.chmod(rp, 0o600)
        for dp, dns, _ in os.walk(self.base):
            for d in dns:
                os.chmod(os.path.join(dp, d), 0o700)
        from ..runner import write_checksums
        write_checksums(self.base)
