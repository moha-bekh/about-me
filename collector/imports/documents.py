"""Documents from an archive or a folder (roadmaps, notes, idea files…), e.g. a `tar --mac-metadata` of ~/dev/ideas.

Every file is inventoried (path, size, sha256, date recorded by the archive / filesystem). Text documents up to
doc_copy_max_bytes are copied byte-exact to restricted/documents/ (never raw/). macOS AppleDouble companions (`._name`)
are not documents: their extended attributes are decoded into metadata of the file they describe — names, plus the
quarantine record (download / AirDrop agent and time), the only value of an attribute that is kept.

Outputs (<data-root>/imports/documents/<label>/):
  raw/documents/inventory.jsonl      one row per document: metadata, line/word counts, first Markdown heading
  restricted/documents/<path>        byte-exact text copies
  restricted/native/<archive>        byte-exact copy of each archive (folders are read in place, not copied)
Dates of a copied file are copy dates unless the archive preserved them: they are reported, never taken as activity.
"""
from __future__ import annotations

import collections
import datetime as dt
import hashlib
import os
import re
import struct

from .. import SCHEMA_VERSION, __version__
from ..common import UTC, iso, jsonl_bytes, now, redact_text
from .claude_code import ARCHIVE_EXTS, LABEL, _members
from .store import AccountStore

TEXT_EXTS = {".md", ".markdown", ".txt", ".rst", ".org", ".adoc", ".tex", ".csv", ".tsv", ".json", ".yaml", ".yml",
             ".toml", ".html", ".htm", ".xml", ".ini", ".cfg", ".conf", ".sh", ".py", ".rs", ".go", ".c", ".h", ".js",
             ".ts", ".sql", ".log", ""}
SKIP_NAMES = {".DS_Store", "Thumbs.db", "desktop.ini"}


def appledouble_xattrs(data: bytes) -> dict[str, bytes]:
    """Extended attributes stored in an AppleDouble file (`._name`), {} if none / not AppleDouble."""
    if len(data) < 26 or data[:4] != b"\x00\x05\x16\x07":
        return {}
    i = data.find(b"ATTR")
    if i < 0 or len(data) < i + 36:
        return {}
    count = struct.unpack(">H", data[i + 34:i + 36])[0]
    out, pos = {}, i + 36
    for _ in range(count):
        if pos + 11 > len(data):
            break
        off, length, _flags, nlen = struct.unpack(">IIHB", data[pos:pos + 11])
        name = data[pos + 11:pos + 11 + nlen].rstrip(b"\x00").decode("utf-8", "replace")
        out[name] = data[off:off + length]   # offsets are relative to the start of the file
        pos = (pos + 11 + nlen + 3) & ~3
    return out


def quarantine(value: bytes) -> dict | None:
    """com.apple.quarantine = 'flags;hex-epoch;agent;uuid' -> {time, agent}."""
    try:
        parts = value.decode("utf-8", "replace").rstrip("\x00").split(";")
        t = dt.datetime.fromtimestamp(int(parts[1], 16), UTC)
        return {"time": iso(t), "agent": parts[2] or None}
    except Exception:
        return None


def _times(src: str) -> dict:
    """Modification time recorded for each member of an archive (or the filesystem for a folder)."""
    import tarfile
    import zipfile
    out = {}
    if os.path.isdir(src):
        for dp, _, fns in os.walk(src):
            for fn in fns:
                p = os.path.join(dp, fn)
                out[os.path.relpath(p, src)] = iso(dt.datetime.fromtimestamp(os.lstat(p).st_mtime, UTC))
    elif src.endswith(".zip"):
        with zipfile.ZipFile(src) as z:
            for i in z.infolist():
                out[i.filename] = iso(dt.datetime(*i.date_time))  # zip times are local, no zone
    else:
        with tarfile.open(src) as t:
            for m in t:
                out[m.name] = iso(dt.datetime.fromtimestamp(m.mtime, UTC))
    return out


def import_documents(sources: list[str], data_root: str, label: str, dry_run: bool = False,
                     max_bytes: int = 2 * 1024 * 1024) -> dict:
    if not LABEL.match(label):
        raise ValueError("label: letters, digits, . _ - only (max 64)")
    st = AccountStore(data_root, "documents", label, dry_run, dirname=label)
    inputs = st.archives([s for s in sources if os.path.isfile(s)], exts=ARCHIVE_EXTS) + [s for s in sources if os.path.isdir(s)]
    docs, meta, warnings = {}, {}, []
    red = {}
    for src in inputs:
        if os.path.isfile(src):
            st.keep_native(src)
        name = os.path.basename(src.rstrip("/"))
        times = _times(src)
        for path, size, opener in _members(src):
            base = os.path.basename(path)
            if base in SKIP_NAMES or "/__MACOSX/" in "/" + path:
                continue
            with opener() as f:
                data = f.read()
            if base.startswith("._"):
                x = appledouble_xattrs(data)
                if x:
                    target = os.path.join(os.path.dirname(path), base[2:])
                    m = {"xattrs": sorted(x)}
                    if "com.apple.quarantine" in x:
                        m["quarantine"] = quarantine(x["com.apple.quarantine"])
                    meta[(name, os.path.normpath(target))] = m
                continue
            ext = os.path.splitext(base)[1].lower()
            text = None
            if ext in TEXT_EXTS and b"\x00" not in data[:4096]:
                try:
                    text = data.decode("utf-8")
                except UnicodeDecodeError:
                    text = None
            row = {"input": name, "path": os.path.normpath(path), "size": size, "sha256": hashlib.sha256(data).hexdigest(),
                   "ext": ext or None, "mtime_recorded": times.get(path), "is_text": text is not None}
            if text is not None:
                h = re.search(r"^#{1,3}\s+(.+)$", text, re.M)
                row.update({"lines": text.count("\n") + (1 if text and not text.endswith("\n") else 0),
                            "words": len(text.split()), "markdown_headings": len(re.findall(r"^#{1,6}\s", text, re.M)),
                            "title": redact_text(h.group(1).strip(), red)[:200] if h else None,
                            "copied": size <= max_bytes})
                if size <= max_bytes:
                    st.put(f"restricted/documents/{name}/{row['path']}", data, "byte-exact copy of a text document",
                           "restricted", "medium")
            docs[(name, row["path"])] = row
    for key, m in meta.items():
        if key in docs:
            docs[key]["macos_metadata"] = m
        else:
            warnings.append(f"{key[0]}: AppleDouble metadata without its file ({key[1]})")
    rows = sorted(docs.values(), key=lambda r: (r["input"], r["path"]))
    st.put("raw/documents/inventory.jsonl", jsonl_bytes(rows), "document inventory (metadata, counts, first heading)",
           "exportable", "low")
    q = [r for r in rows if (r.get("macos_metadata") or {}).get("quarantine")]
    summary = {
        "schema_version": SCHEMA_VERSION, "collector_version": __version__, "source": "documents", "label": label,
        "imported_at": iso(now()), "dry_run": dry_run, "inputs": [os.path.basename(s.rstrip("/")) for s in inputs],
        "documents": len(rows), "text_documents": sum(1 for r in rows if r["is_text"]),
        "copied": sum(1 for r in rows if r.get("copied")), "words": sum(r.get("words") or 0 for r in rows),
        "by_ext": dict(collections.Counter(r["ext"] for r in rows).most_common()),
        "with_macos_metadata": sum(1 for r in rows if r.get("macos_metadata")),
        "quarantine_agents": dict(collections.Counter(r["macos_metadata"]["quarantine"]["agent"] for r in q)),
        "warnings": warnings, "redactions": red}
    md = "\n".join([
        f"# Import de documents — `{label}`\n", f"Importé le {summary['imported_at']}.\n",
        f"- Entrées : {', '.join(summary['inputs']) or '—'}.",
        f"- Documents : {summary['documents']} (texte : {summary['text_documents']}, copiés : {summary['copied']}, "
        f"{summary['words']} mots) ; extensions : {summary['by_ext']}.",
        f"- Métadonnées macOS (AppleDouble) : {summary['with_macos_metadata']} ; agents de quarantaine : "
        f"{summary['quarantine_agents'] or '—'}.", "", "## Documents\n"] +
        [f"- `{r['path']}` — {r['size']} o, daté {r['mtime_recorded']}"
         + (f", reçu le {r['macos_metadata']['quarantine']['time']} via {r['macos_metadata']['quarantine']['agent']}"
            if (r.get("macos_metadata") or {}).get("quarantine") else "") for r in rows[:200]] +
        ["", "## Avertissements\n"] + ([f"- {w}" for w in warnings] or ["- Aucun."]) + [
        "", "## Limites\n",
        "- La date d'un fichier est celle que l'archive ou le système de fichiers a conservée : une copie la remplace.",
        "- Les copies de texte sont dans restricted/ : jamais exportées."]) + "\n"
    st.finalize(summary, md)
    summary["data_dir"] = st.base
    return summary
