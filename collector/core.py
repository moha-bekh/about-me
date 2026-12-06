"""Collection context: source registry, file handling strategies, manifest, integrity."""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import tempfile

from . import SCHEMA_VERSION
from .common import (ERRORS, UID, Activity, inside, iso, jsonl_bytes, might_contain_secret,
                     new_id, now, norm_ts, place_bytes, place_copy, place_file, redact_obj, redact_text,
                     sha256_file, stat_info)

TS_KEYS = ("timestamp", "ts", "created_at", "createdAt", "updated_at", "time", "date")


class Source:
    """A logical source (one application data store, possibly many files)."""

    def __init__(self, ctx, key: str, category: str, application: str, source_type: str, origin: str,
                 fmt: str, method: str, privacy: str, notes: str = ""):
        self.id = new_id("src", f"{ctx.machine_id}:{key}")
        self.key = key
        self.d = {
            "id": self.id, "key": key, "category": category, "application": application,
            "source_type": source_type, "machine_id": ctx.machine_id, "origin_path": origin,
            "format": fmt, "status": "pending", "collection_method": method,
            "transformations": [], "privacy_risk": privacy, "completeness": "unknown",
            "file_count": 0, "size_bytes": 0, "record_count": 0, "collected_at": iso(now()),
            "destinations": [], "notes": notes, "errors": [],
        }
        self.activity = Activity()
        self.fs_mtimes: list[str] = []
        self.redactions: dict[str, int] = {}
        self.metrics: dict = {}
        ctx.sources.append(self)

    def set(self, **kw):
        self.d.update(kw)
        return self

    def transform(self, t: str):
        if t not in self.d["transformations"]:
            self.d["transformations"].append(t)

    def dest(self, rel: str):
        if rel not in self.d["destinations"]:
            self.d["destinations"].append(rel)

    def error(self, stage: str, err, path=None, severity="error"):
        ERRORS.add(self.id, stage, err, path, severity)
        self.d["errors"].append(f"{stage}: {str(err)[:300]}")

    def to_dict(self) -> dict:
        d = dict(self.d)
        d.update(self.activity.to_dict())
        if self.fs_mtimes:
            d["filesystem_mtime_min"] = min(self.fs_mtimes)
            d["filesystem_mtime_max"] = max(self.fs_mtimes)
        d["redactions"] = self.redactions
        if self.metrics:
            d["metrics"] = self.metrics
        return d


class Ctx:
    """Run context shared by all adapters.
    out   : <data_root>/<machine_id>  (private data directory, never inside the code repository)
    mode  : "dry-run" (hash + parse + metrics, no copy) | "collect"
    env   : platform_env.Env (home, OS, arch)   cfg: local config (config.py)"""

    def __init__(self, out: str, mode: str, machine_id: str, env=None, cfg=None):
        from .config import DEFAULTS
        from .platform_env import detect
        self.env = env or detect()
        self.home = self.env.home
        self.cfg = cfg or dict(DEFAULTS)
        self.schema_version = SCHEMA_VERSION
        self.out = out
        self.mode = mode
        self.collect = mode == "collect"
        self.machine_id = machine_id
        self.sources: list[Source] = []
        self.files: list[dict] = []        # inventory/files.jsonl
        self.manifest: list[dict] = []     # collected artefacts
        self.integrity: dict[str, dict] = {}  # source path -> pre snapshot
        excl = [os.path.join(self.home, p) for p in self.cfg.get("excluded_paths", [])]
        self.excluded_roots = [os.path.realpath(p) for p in excl]
        self.tmp = os.path.join(out, ".tmp")
        os.makedirs(self.tmp, mode=0o700, exist_ok=True)

    # ------------------------------------------------------------------ paths
    def rel(self, p: str) -> str:
        return os.path.relpath(p, self.out)

    def abs(self, rel: str) -> str:
        return os.path.join(self.out, rel)

    def home_rel(self, p: str) -> str:
        return os.path.relpath(p, self.home)

    # -------------------------------------------------------------- snapshots
    def snapshot(self, path: str, sha: str | None = None) -> dict:
        st = os.stat(path)
        snap = {"size": st.st_size, "mtime_ns": st.st_mtime_ns, "sha256": sha or sha256_file(path)}
        self.integrity.setdefault(path, snap)
        return snap

    # ------------------------------------------------------------ file record
    def file_record(self, src: Source, path: str, status: str, **extra) -> dict:
        rec = {"source_id": src.id, "category": src.d["category"], "application": src.d["application"],
               "path": path, "status": status}
        try:
            rec.update(stat_info(path))
            rec.pop("mtime_ns", None)
        except OSError as e:
            rec["stat_error"] = str(e)
        rec.update(extra)
        self.files.append(rec)
        return rec

    def manifest_add(self, src: Source, dest_abs: str, sha: str, source_path: str | None,
                     source_sha: str | None, transformation: str, privacy: str, status: str):
        rel = self.rel(dest_abs)
        src.dest(os.path.dirname(rel) + "/")
        self.manifest.append({
            "path": rel, "sha256": sha, "size": os.path.getsize(dest_abs), "source_id": src.id,
            "source_path": source_path, "source_sha256": source_sha, "transformation": transformation,
            "privacy_scope": "restricted" if rel.startswith("restricted/") else "exportable",
            "privacy_risk": privacy, "write_status": status, "collected_at": iso(now()),
        })

    # --------------------------------------------------------------- guards
    def is_excluded(self, path: str) -> bool:
        rp = os.path.realpath(path)
        return any(rp == r or rp.startswith(r + os.sep) for r in self.excluded_roots)

    def check_readable(self, src: Source, path: str) -> bool:
        if self.is_excluded(path):
            self.file_record(src, path, "skipped_excluded_by_config")
            return False
        if os.path.islink(path):
            target = os.path.realpath(path)
            if not inside(target, self.home):
                src.error("symlink", f"symlink leaves home, not followed -> {target}", path, "warning")
                self.file_record(src, path, "skipped_symlink_outside_home")
                return False
            self.file_record(src, path, "skipped_symlink_duplicate", symlink_target=target)
            return False
        try:
            st = os.lstat(path)
        except OSError as e:
            src.error("stat", e, path)
            return False
        if st.st_uid != UID:
            self.file_record(src, path, "skipped_other_owner")
            return False
        if not os.access(path, os.R_OK):
            src.error("access", "not readable (permission)", path)
            self.file_record(src, path, "inaccessible")
            return False
        return True

    # ===================================================== handling strategies
    def handle(self, src: Source, path: str, dest_rel: str, strategy: str, kind: str = "binary",
               privacy: str | None = None) -> dict | None:
        """strategy: raw_exact | raw_redacted | restricted_exact | metadata_only
        kind: jsonl | json | text | binary"""
        privacy = privacy or src.d["privacy_risk"]
        if not self.check_readable(src, path):
            return None
        try:
            sha = sha256_file(path)
            self.snapshot(path, sha)
            st = stat_info(path)
        except OSError as e:
            src.error("read", e, path)
            self.file_record(src, path, "error", error=str(e))
            return None
        src.d["file_count"] += 1
        src.d["size_bytes"] += st["size"]
        src.fs_mtimes.append(st["mtime"])
        info = {"records": None}
        act = Activity()
        redacted_data = None
        counter: dict[str, int] = {}

        if kind in ("jsonl", "json", "text"):
            with open(path, "rb") as f:
                data = f.read()
            if kind == "jsonl":
                redacted_data, info = self._process_jsonl(data, act, counter, strategy == "raw_redacted")
            elif kind == "json":
                redacted_data, info = self._process_json(data, act, counter, strategy == "raw_redacted")
            else:
                txt = data.decode("utf-8", "replace")
                info = {"records": txt.count("\n")}
                if strategy == "raw_redacted" and might_contain_secret(txt):
                    t2 = redact_text(txt, counter)
                    redacted_data = t2.encode() if t2 != txt else None
        src.activity.merge(act)
        if info.get("records"):
            src.d["record_count"] += info["records"]
        for k, v in counter.items():
            src.redactions[k] = src.redactions.get(k, 0) + v

        rec = self.file_record(src, path, "inventoried", sha256=sha, format=kind,
                               records=info.get("records"), parse_errors=info.get("parse_errors"),
                               redactions=sum(counter.values()) or None,
                               first_activity=iso(act.first), last_activity=iso(act.last))
        if not self.collect or strategy == "metadata_only":
            rec["status"] = "metadata_only" if strategy == "metadata_only" else "inventoried"
            return rec

        try:
            if strategy == "raw_exact":
                dest = self.abs(f"raw/{dest_rel}")
                status, dsha = place_copy(path, dest, sha)
                self.manifest_add(src, dest, dsha, path, sha, "none (byte-exact copy)", privacy, status)
            elif strategy == "restricted_exact":
                dest = self.abs(f"restricted/native/{dest_rel}")
                status, dsha = place_copy(path, dest, sha)
                self.manifest_add(src, dest, dsha, path, sha, "none (byte-exact copy)", privacy, status)
            elif strategy == "raw_redacted":
                dest = self.abs(f"raw/{dest_rel}")
                if redacted_data is None:
                    status, dsha = place_copy(path, dest, sha)
                    self.manifest_add(src, dest, dsha, path, sha, "none (byte-exact copy; secret scan clean)", privacy, status)
                else:
                    status, dsha = place_bytes(redacted_data, dest)
                    src.transform("secret redaction (string values matching secret patterns replaced by [REDACTED:type])")
                    self.manifest_add(src, dest, dsha, path, sha, f"secret redaction ({sum(counter.values())} replacements)", privacy, status)
                    ndest = self.abs(f"restricted/native/{dest_rel}")
                    s2, n2 = place_copy(path, ndest, sha)
                    self.manifest_add(src, ndest, n2, path, sha, "none (byte-exact native copy of a file that needed redaction)", "high", s2)
            rec["status"] = "collected"
            rec["destination"] = self.rel(dest)
        except Exception as e:
            src.error("copy", e, path)
            rec["status"] = "error"
        return rec

    def _process_jsonl(self, data: bytes, act: Activity, counter: dict, redact: bool):
        lines = data.split(b"\n")
        out = []
        n = bad = 0
        changed = False
        for raw in lines:
            if not raw.strip():
                out.append(raw)
                continue
            n += 1
            try:
                obj = json.loads(raw)
            except Exception:
                bad += 1
                if redact:
                    s = raw.decode("utf-8", "replace")
                    s2 = redact_text(s, counter)
                    if s2 != s:
                        changed = True
                        raw = s2.encode()
                out.append(raw)
                continue
            act.add(self._find_ts(obj))
            if redact and might_contain_secret(raw.decode("utf-8", "replace")):
                c2: dict = {}
                obj2 = redact_obj(obj, c2)
                if c2:
                    for k, v in c2.items():
                        counter[k] = counter.get(k, 0) + v
                    raw = json.dumps(obj2, ensure_ascii=False, separators=(",", ":")).encode()
                    changed = True
            out.append(raw)
        return (b"\n".join(out) if changed else None), {"records": n, "parse_errors": bad or None}

    def _process_json(self, data: bytes, act: Activity, counter: dict, redact: bool):
        try:
            obj = json.loads(data)
        except Exception:
            return None, {"records": None, "parse_errors": 1}
        stack = [obj]
        seen = 0
        while stack and seen < 200000:
            o = stack.pop()
            seen += 1
            if isinstance(o, dict):
                for k, v in o.items():
                    if k in TS_KEYS and not isinstance(v, (dict, list)):
                        act.add(norm_ts(v))
                    elif isinstance(v, (dict, list)):
                        stack.append(v)
            elif isinstance(o, list):
                stack.extend(x for x in o if isinstance(x, (dict, list)))
        recs = len(obj) if isinstance(obj, (list, dict)) else 1
        if redact:
            c2: dict = {}
            obj2 = redact_obj(obj, c2)
            if c2:
                for k, v in c2.items():
                    counter[k] = counter.get(k, 0) + v
                return json.dumps(obj2, ensure_ascii=False, indent=2).encode(), {"records": recs}
        return None, {"records": recs}

    @staticmethod
    def _find_ts(obj):
        if not isinstance(obj, dict):
            return None
        for k in TS_KEYS:
            if k in obj:
                d = norm_ts(obj[k])
                if d:
                    return d
        p = obj.get("payload")
        if isinstance(p, dict):
            for k in TS_KEYS:
                if k in p:
                    d = norm_ts(p[k])
                    if d:
                        return d
        return None

    # ------------------------------------------------------------- sqlite
    def sqlite_snapshot(self, src: Source, path: str, dest_rel: str | None):
        """Copy db(+wal,+shm) byte-for-byte into a private temp dir, open the copy,
        consolidate it with the SQLite backup API. Returns (connection, tmpdir) or (None, None).
        If collecting and dest_rel given, the consolidated db is stored under restricted/native/."""
        if not self.check_readable(src, path):
            return None, None
        td = tempfile.mkdtemp(dir=self.tmp)
        base = os.path.join(td, os.path.basename(path))
        try:
            sha = sha256_file(path)
            self.snapshot(path, sha)
            st = stat_info(path)
            src.d["file_count"] += 1
            src.d["size_bytes"] += st["size"]
            src.fs_mtimes.append(st["mtime"])
            for suffix in ("", "-wal", "-shm", "-journal"):
                p = path + suffix
                if os.path.exists(p):
                    with open(p, "rb") as fi, open(base + suffix, "wb") as fo:
                        shutil.copyfileobj(fi, fo, 1 << 20)
                    if suffix:
                        src.d["size_bytes"] += os.path.getsize(p)
            work = sqlite3.connect(base)
            cons_path = os.path.join(td, "consolidated.sqlite")
            cons = sqlite3.connect(cons_path)
            work.backup(cons)
            work.close()
            ok = cons.execute("PRAGMA integrity_check").fetchone()[0]
            rec = self.file_record(src, path, "inventoried", sha256=sha, format="sqlite",
                                   sqlite_integrity=ok, wal_present=os.path.exists(path + "-wal"))
            if ok != "ok":
                src.error("sqlite_integrity", f"integrity_check on snapshot: {ok}", path, "warning")
            if self.collect and dest_rel:
                cons.close()
                dest = self.abs(f"restricted/native/{dest_rel}")
                tmpc = cons_path + ".place"
                shutil.copyfile(cons_path, tmpc)
                status, dsha = place_file(tmpc, dest)
                src.transform("SQLite snapshot: db+wal copied byte-for-byte, consolidated with sqlite3 backup API")
                self.manifest_add(src, dest, dsha, path, sha, "sqlite consolidated snapshot (WAL merged)", "high", status)
                rec["status"] = "collected"
                rec["destination"] = self.rel(dest)
                cons = sqlite3.connect(cons_path)
            cons.row_factory = sqlite3.Row
            return cons, td
        except Exception as e:
            src.error("sqlite_snapshot", e, path)
            self.file_record(src, path, "error", error=str(e))
            shutil.rmtree(td, ignore_errors=True)
            return None, None

    def sqlite_export(self, src: Source, con, table: str, dest_rel: str, ts_cols=(), redact=True,
                      exclude_cols=(), limit=500000) -> int:
        """Export one table as JSONL (blob columns decoded as UTF-8 when textual, else size only)."""
        try:
            cur = con.execute(f'SELECT * FROM "{table}" LIMIT {limit}')
        except Exception as e:
            src.error("sqlite_export", f"{table}: {e}")
            return 0
        cols = [c[0] for c in cur.description]
        rows = []
        counter: dict = {}
        for r in cur:
            o = {}
            for c, v in zip(cols, r):
                if c in exclude_cols:
                    continue
                if isinstance(v, (bytes, memoryview)):
                    b = bytes(v)
                    try:
                        s = b.decode("utf-8")
                        o[c] = s if len(b) < 65536 and s.isprintable() else {"_blob_bytes": len(b)}
                    except UnicodeDecodeError:
                        o[c] = {"_blob_bytes": len(b)}
                else:
                    o[c] = v
            for c in ts_cols:
                if c in o:
                    src.activity.add(norm_ts(o[c]))
            rows.append(redact_obj(o, counter) if redact else o)
        for k, v in counter.items():
            src.redactions[k] = src.redactions.get(k, 0) + v
        src.d["record_count"] += len(rows)
        if self.collect:
            dest = self.abs(f"raw/{dest_rel}")
            status, sha = place_bytes(jsonl_bytes(rows), dest)
            src.transform(f"table export to JSONL ({table})" + (", redacted" if redact else ""))
            self.manifest_add(src, dest, sha, None, None, f"sqlite table '{table}' exported to JSONL", src.d["privacy_risk"], status)
        return len(rows)

    # -------------------------------------------------------------- derived
    def write_derived(self, src: Source, dest_rel: str, data: bytes, transformation: str, privacy=None):
        if not self.collect:
            return
        dest = self.abs(dest_rel)
        status, sha = place_bytes(data, dest)
        self.manifest_add(src, dest, sha, None, None, transformation, privacy or src.d["privacy_risk"], status)

    def walk_files(self, root: str, prune_names=(), max_depth=None):
        """os.walk without following symlinks; yields file paths."""
        root_depth = root.rstrip(os.sep).count(os.sep)
        for dp, dns, fns in os.walk(root, followlinks=False):
            dns[:] = [d for d in dns if d not in prune_names]
            if max_depth is not None and dp.count(os.sep) - root_depth >= max_depth:
                dns[:] = []
            for fn in fns:
                yield os.path.join(dp, fn)
