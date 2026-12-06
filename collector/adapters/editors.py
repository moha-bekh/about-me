"""Editors / IDE traces: Zed, Neovim, VS Code family (VS Code, VSCodium, Cursor, Windsurf), detection of others."""
from __future__ import annotations

import glob
import json
import os
import shutil
import urllib.parse

from ..common import iso, jsonl_bytes, norm_ts, redact_obj
from ..core import Ctx, Source
from ..platform_env import jetbrains_dirs, nvim_state, vscode_family, zed_dir


def collect_zed(ctx: Ctx):
    zd = zed_dir(ctx.env)
    zdb = os.path.join(zd, "db", "0-stable", "db.sqlite")
    s = Source(ctx, "editor/zed/workspace-db", "editors", "Zed", "editor_workspaces", zdb, "sqlite",
               "sqlite snapshot to restricted/; workspace/editor/terminal/thread tables exported (redacted) to raw/; "
               "kv_store tables not exported", "medium")
    if not os.path.exists(zdb):
        s.set(status="not_found")
        return
    con, td = ctx.sqlite_snapshot(s, zdb, "editors/zed/0-stable.db.sqlite")
    if con is not None:
        try:
            tables = {"workspaces": ("timestamp",), "editors": (), "terminals": (), "items": (), "toolchains": (),
                      "recent_navigation_history": (), "markdown_previews": (), "image_viewers": (),
                      "sidebar_threads": ("updated_at", "created_at"), "trusted_worktrees": (), "remote_connections": (),
                      "breakpoints": (), "command_invocations": ("last_invoked",)}
            counts = {}
            for t, tsc in tables.items():
                try:
                    con.execute(f'select 1 from "{t}" limit 1')
                except Exception:
                    continue
                counts[t] = ctx.sqlite_export(s, con, t, f"editors/zed/{t}.jsonl", tsc)
            s.metrics = {"exported_rows": counts}
        finally:
            con.close()
            shutil.rmtree(td, ignore_errors=True)
    s.set(status="collected" if ctx.collect else "inventoried", completeness="current state only (Zed keeps last workspaces)")
    zg = os.path.join(zd, "db", "0-global", "db.sqlite")
    if os.path.exists(zg):
        g = Source(ctx, "editor/zed/global-db", "editors", "Zed", "editor_global_state", zg, "sqlite",
                   "sqlite snapshot to restricted/ only (global kv store)", "medium")
        con, td = ctx.sqlite_snapshot(g, zg, "editors/zed/0-global.db.sqlite")
        if con is not None:
            con.close()
            shutil.rmtree(td, ignore_errors=True)
        g.set(status="collected" if ctx.collect else "inventoried", completeness="snapshot")
    for sub, why in (("languages", "language servers (binaries)"), ("extensions", "installed extensions (code)"),
                     ("prettier", "tooling"), ("node", "tooling"), ("hang_traces", "crash/hang profiler traces"),
                     ("external_agents", "agent registry cache")):
        p = os.path.join(zd, sub)
        if os.path.exists(p):
            Source(ctx, f"editor/zed/{sub}", "editors", "Zed", "excluded", p, "-", "excluded", "low").set(status="excluded", notes=why)


def collect_neovim(ctx: Ctx):
    st = nvim_state(ctx.env)
    if not os.path.isdir(st):
        Source(ctx, "editor/neovim", "editors", "Neovim", "editor_history", st, "-", "-", "-").set(status="not_found")
        return
    n = Source(ctx, "editor/neovim/shada", "editors", "Neovim", "editor_history", os.path.join(st, "shada"),
               "ShaDa (msgpack)", "byte-exact copy to restricted/ (contains command-line, search and register history)", "high",
               notes="ShaDa holds file marks/jumplist with timestamps, cmdline & search history, registers (may contain yanked secrets).")
    for p in ctx.walk_files(os.path.join(st, "shada")):
        ctx.handle(n, p, f"editors/neovim/shada/{os.path.basename(p)}", "restricted_exact", "binary")
    n.set(status="collected" if ctx.collect else "inventoried", completeness="bounded by 'shada' option limits")
    ss = Source(ctx, "editor/neovim/sessions", "editors", "Neovim", "editor_sessions", os.path.join(st, "sessions"),
                "vim script", "copy with secret redaction", "medium", notes="session files (e.g. persistence.nvim): open buffers per project")
    for p in ctx.walk_files(os.path.join(st, "sessions")):
        ctx.handle(ss, p, f"editors/neovim/sessions/{os.path.basename(p)}", "raw_redacted", "text")
    ss.set(status="collected" if ctx.collect else "inventoried", completeness="last session per project")
    un = Source(ctx, "editor/neovim/undo", "editors", "Neovim", "undo_history", os.path.join(st, "undo"),
                "binary undo files", "metadata only (contain file content)", "medium")
    for p in ctx.walk_files(os.path.join(st, "undo")):
        ctx.handle(un, p, "", "metadata_only")
    un.set(status="metadata_only", notes="persistent undo files: filename encodes edited path, mtime = last edit. Content not copied.")
    lg = Source(ctx, "editor/neovim/logs", "editors", "Neovim", "logs", st, "text", "metadata only", "low")
    for name in ("lsp.log", "nvim.log", "mason.log", "log"):
        p = os.path.join(st, name)
        if os.path.isfile(p):
            ctx.handle(lg, p, "", "metadata_only")
    lg.set(status="metadata_only", notes="tool logs; not activity history")
    if os.path.isdir(os.path.join(st, "swap")):
        Source(ctx, "editor/neovim/swap", "editors", "Neovim", "excluded", os.path.join(st, "swap"), "-", "excluded", "medium").set(
            status="excluded", notes="swap files contain unsaved buffer content")
    vi = os.path.join(ctx.home, ".viminfo")
    if os.path.exists(vi):
        v = Source(ctx, "editor/vim/viminfo", "editors", "Vim", "editor_history", vi, "text",
                   "byte-exact copy to restricted/ (cmdline/search/register history)", "high")
        ctx.handle(v, vi, "editors/vim/viminfo", "restricted_exact", "text")
        v.set(status="collected" if ctx.collect else "inventoried", completeness="bounded by 'viminfo' option")


def _uri_to_path(u: str | None) -> str | None:
    if not u:
        return None
    try:
        p = urllib.parse.urlsplit(u)
        return urllib.parse.unquote(p.path) if p.scheme == "file" else u
    except Exception:
        return u


def collect_vscode_family(ctx: Ctx):
    """workspaceStorage/*/workspace.json -> opened folders/workspaces (with dir mtime);
    User/History/*/entries.json -> local file-history metadata (resource + timestamps; snapshot contents NOT copied);
    state.vscdb (sqlite) -> restricted/ snapshot only (may contain extension/AI-chat state and tokens)."""
    for name, root in vscode_family(ctx.env).items():
        key = "editor/" + name.lower().replace(" ", "-")
        if not os.path.isdir(root):
            Source(ctx, key, "editors", name, "editor_workspaces", root, "-", "-", "-").set(status="not_found")
            continue
        s = Source(ctx, key, "editors", name, "editor_workspaces", root, "json + sqlite",
                   "workspace.json and History/entries.json metadata exported (redacted) to raw/; global state.vscdb "
                   "snapshot to restricted/ only; file snapshots, caches and secrets storage NOT read", "medium")
        ws_rows, hist_rows = [], []
        for wj in glob.glob(os.path.join(root, "User", "workspaceStorage", "*", "workspace.json")):
            if not ctx.check_readable(s, wj):
                continue
            try:
                with open(wj, "rb") as f:
                    d = json.loads(f.read())
                st = os.stat(os.path.dirname(wj))
                ctx.snapshot(wj)
                ws_rows.append({"folder": _uri_to_path(d.get("folder")), "workspace": _uri_to_path(d.get("workspace")),
                                "storage_dir_mtime": iso(norm_ts(st.st_mtime))})
                ctx.file_record(s, wj, "parsed")
            except Exception as e:
                s.error("workspace.json", e, wj, "warning")
        for ej in glob.glob(os.path.join(root, "User", "History", "*", "entries.json")):
            if not ctx.check_readable(s, ej):
                continue
            try:
                with open(ej, "rb") as f:
                    d = json.loads(f.read())
                ctx.snapshot(ej)
                for e in d.get("entries", []):
                    t = norm_ts(e.get("timestamp"))
                    s.activity.add(t)
                    hist_rows.append({"resource": _uri_to_path(d.get("resource")), "timestamp": iso(t),
                                      "source": e.get("source")})
                ctx.file_record(s, ej, "parsed")
            except Exception as e:
                s.error("entries.json", e, ej, "warning")
        counter = {}
        ws_rows = redact_obj(ws_rows, counter)
        hist_rows = redact_obj(hist_rows, counter)
        s.redactions.update(counter)
        s.d["record_count"] = len(ws_rows) + len(hist_rows)
        slug = key.split("/")[1]
        ctx.write_derived(s, f"raw/editors/{slug}/workspaces.jsonl", jsonl_bytes(ws_rows), "parsed workspace.json (paths only)")
        ctx.write_derived(s, f"raw/editors/{slug}/local_history_entries.jsonl", jsonl_bytes(hist_rows),
                          "parsed User/History/*/entries.json (resource, timestamp, source); file snapshots not copied")
        gs = os.path.join(root, "User", "globalStorage", "state.vscdb")
        if os.path.exists(gs):
            con, td = ctx.sqlite_snapshot(s, gs, f"editors/{slug}/globalStorage.state.vscdb")
            if con is not None:
                con.close()
                shutil.rmtree(td, ignore_errors=True)
        s.metrics = {"workspaces": len(ws_rows), "local_history_entries": len(hist_rows)}
        s.set(status="collected" if ctx.collect else "inventoried",
              completeness="workspaceStorage is pruned by the editor; local history limited by workbench.localHistory settings")


def detect_others(ctx: Ctx):
    cands = {"Emacs": [os.path.join(ctx.home, ".emacs.d"), os.path.join(ctx.env.config_home, "emacs")],
             "JetBrains": jetbrains_dirs(ctx.env), "Helix": [os.path.join(ctx.env.config_home, "helix")],
             "Sublime Text": [os.path.join(ctx.env.app_support, "Sublime Text"), os.path.join(ctx.env.config_home, "sublime-text")]}
    if ctx.env.is_mac:
        cands["Xcode"] = [os.path.join(ctx.home, "Library", "Developer", "Xcode")]
    for name, paths in cands.items():
        hits = [p for p in paths if os.path.exists(p)]
        Source(ctx, f"editor/detect/{name}", "editors", name, "editor_detection", "; ".join(paths), "-", "existence check", "-").set(
            status="found_not_collected" if hits else "not_found",
            notes=("present; no collector in this version: " + ", ".join(hits)) if hits else "not present")


def collect_editors(ctx: Ctx):
    collect_zed(ctx)
    collect_neovim(ctx)
    collect_vscode_family(ctx)
    detect_others(ctx)
