"""Development-tool traces (installed tools, install history, VMs, containers). Read-only, no network, no daemon start.

Commands that WRITE into $HOME as a side effect are forbidden here. Known offenders, deliberately avoided:
  * `npm ...`  writes ~/.npm/_logs/*.log (and rotates older logs away) -> package.json files are read instead
  * `pip list` may write caches / self-check state                    -> importlib.metadata in an isolated interpreter
  * `docker`/`orb` CLI may start a VM / daemon (socket activation)      -> only called if a daemon process already runs
"""
from __future__ import annotations

import glob
import json
import os
import re

from ..common import iso, jsonl_bytes, norm_ts, redact_text, run
from ..core import Ctx, Source
from ..platform_env import brew_prefixes, system_package_logs

PY_DISTS = ("import json,importlib.metadata as m;"
            "print(json.dumps(sorted({(d.metadata['Name'] or '?'):d.version for d in m.distributions()}.items())))")


def collect_inventory(ctx: Ctx):
    s = Source(ctx, "devtools/inventory", "development-tools", "various", "tool_inventory", "-",
               "text/json", "read-only CLI queries (no network, no daemon start) + small metadata files", "low")
    cmds = {"cargo_install_list.txt": ["cargo", "install", "--list"],
            "rustup_toolchain_list.txt": ["rustup", "toolchain", "list"],
            "python3_installed_distributions.json": ["python3", "-I", "-c", PY_DISTS],
            "limactl_list.json": ["limactl", "list", "--json"], "colima_list.txt": ["colima", "list"]}
    if ctx.env.is_mac:
        cmds["xcode_select.txt"] = ["xcode-select", "-p"]
    if ctx.env.is_linux:
        cmds["pacman_explicit_packages.txt"] = ["pacman", "-Qe"]
        cmds["flatpak_list.txt"] = ["flatpak", "list", "--app", "--columns=application,version"]
    results = {}
    for name, cmd in cmds.items():
        if not __import__("shutil").which(cmd[0]):
            results[name] = "tool absent"
            continue
        out = run(cmd, timeout=120, source_id=s.id)
        results[name] = out is not None
        if out is not None:
            ctx.write_derived(s, f"raw/development-tools/{name}", redact_text(out).encode(), f"command output: {' '.join(cmd[:3])}")
            s.d["record_count"] += out.count("\n")
    npm_rows = []
    roots = ["/opt/homebrew/lib/node_modules", "/usr/local/lib/node_modules", "/usr/lib/node_modules",
             os.path.join(ctx.home, ".npm-global", "lib", "node_modules"), os.path.join(ctx.home, ".local", "lib", "node_modules")]
    for root in roots:
        for pj in glob.glob(os.path.join(root, "*", "package.json")) + glob.glob(os.path.join(root, "@*", "*", "package.json")):
            try:
                with open(pj, "rb") as f:
                    d = json.loads(f.read())
                npm_rows.append({"name": d.get("name"), "version": d.get("version"), "prefix": root,
                                 "dir_mtime": iso(norm_ts(os.stat(os.path.dirname(pj)).st_mtime))})
            except Exception as e:
                s.error("npm_pkg", e, pj, "warning")
    results["npm_global_packages.jsonl"] = len(npm_rows)
    ctx.write_derived(s, "raw/development-tools/npm_global_packages.jsonl", jsonl_bytes(npm_rows),
                      "read from global node_modules/*/package.json (npm CLI not invoked)")
    q = (1,)  # pgrep rc=1: no matching process, an answer rather than an error
    running = run(["pgrep", "-x", "OrbStack"], quiet_rc=q) or run(["pgrep", "-x", "dockerd"], quiet_rc=q) \
        or run(["pgrep", "-f", "colima daemon"], quiet_rc=q) or run(["pgrep", "-x", "podman"], quiet_rc=q)
    if running and __import__("shutil").which("docker"):
        for name, cmd in {"docker_ps_all.jsonl": ["docker", "ps", "-a", "--no-trunc", "--format", "{{json .}}"],
                          "docker_images.jsonl": ["docker", "images", "--format", "{{json .}}"],
                          "docker_volumes.jsonl": ["docker", "volume", "ls", "--format", "{{json .}}"]}.items():
            out = run(cmd, timeout=60, source_id=s.id)
            results[name] = out is not None
            if out is not None:
                ctx.write_derived(s, f"raw/development-tools/{name}", redact_text(out).encode(), f"command output: {' '.join(cmd[:3])}")
    else:
        results["docker"] = "skipped: no container daemon running (never started on purpose)"
    s.metrics = {"commands": results}
    s.set(status="collected" if ctx.collect else "inventoried", completeness="current state (installed tools), not history")


def collect_homebrew(ctx: Ctx):
    prefixes = [p for p in brew_prefixes(ctx.env) if os.path.isdir(os.path.join(p, "Cellar"))]
    hb = Source(ctx, "devtools/homebrew-receipts", "development-tools", "Homebrew", "install_history",
                "; ".join(brew_prefixes(ctx.env)), "json", "extraction of name/version/time/on_request from INSTALL_RECEIPT.json", "low",
                notes="Only receipts are read (prefix may be outside $HOME but belongs to the user).")
    if not prefixes:
        hb.set(status="not_found")
        return
    rows = []
    for pre in prefixes:
        for p in glob.glob(os.path.join(pre, "Cellar", "*", "*", "INSTALL_RECEIPT.json")):
            try:
                with open(p, "rb") as f:
                    d = json.loads(f.read())
                t = norm_ts(d.get("time"))
                hb.activity.add(t)
                parts = p.split(os.sep)
                rows.append({"prefix": pre, "formula": parts[-3], "version": parts[-2], "installed_at": iso(t),
                             "installed_on_request": d.get("installed_on_request"), "installed_as_dependency": d.get("installed_as_dependency")})
            except Exception as e:
                hb.error("receipt", e, p, "warning")
        for p in glob.glob(os.path.join(pre, "Caskroom", "*", "*")):
            if os.path.isdir(p) and not p.endswith(".metadata"):
                rows.append({"prefix": pre, "cask": p.split(os.sep)[-2], "version": p.split(os.sep)[-1],
                             "installed_at_fs_mtime": iso(norm_ts(os.stat(p).st_mtime))})
    hb.d["record_count"] = len(rows)
    ctx.write_derived(hb, "raw/development-tools/homebrew_install_receipts.jsonl",
                      jsonl_bytes(sorted(rows, key=lambda r: r.get("installed_at") or r.get("installed_at_fs_mtime") or "")),
                      "extracted fields from INSTALL_RECEIPT.json; casks: directory mtime")
    hb.set(status="collected" if ctx.collect else "inventoried", completeness="current installs only (uninstalled formulae leave no receipt)")


PACMAN_RE = re.compile(r"^\[(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2})?(?:[+-]\d{4}|Z)?)\] \[ALPM\] (installed|upgraded|removed|downgraded|reinstalled) (\S+) \((.*?)\)")


def parse_pacman_log(text: str) -> list[dict]:
    rows = []
    for line in text.splitlines():
        m = PACMAN_RE.match(line)
        if m:
            ts = m.group(1)
            if re.search(r"[+-]\d{4}$", ts):
                ts = ts[:-2] + ":" + ts[-2:]
            rows.append({"ts": iso(norm_ts(ts)) or ts, "action": m.group(2), "package": m.group(3), "version": m.group(4)})
    return rows


def parse_apt_history(text: str) -> list[dict]:
    rows, cur = [], {}
    for line in text.splitlines():
        if line.startswith("Start-Date:"):
            cur = {"start": line.split(":", 1)[1].strip()}
        elif line.startswith("Commandline:"):
            cur["commandline"] = redact_text(line.split(":", 1)[1].strip())
        elif line.split(":", 1)[0] in ("Install", "Upgrade", "Remove", "Purge"):
            k, v = line.split(":", 1)
            cur.setdefault("actions", {})[k.lower()] = len(re.findall(r"\), |\)$", v.strip())) or 1
        elif line.startswith("End-Date:") and cur:
            rows.append(cur)
            cur = {}
    return rows


def collect_system_package_logs(ctx: Ctx):
    for mgr, path in system_package_logs(ctx.env):
        if not os.path.exists(path):
            continue
        s = Source(ctx, f"devtools/syslog/{mgr}", "development-tools", mgr, "install_history", path, "text",
                   "read-only parse of a world-readable system log; native copy to restricted/, parsed JSONL to raw/", "low",
                   notes="System-wide log (all users of the machine). Rotated/compressed older logs are not read.")
        if not os.access(path, os.R_OK):
            s.set(status="inaccessible", notes="not readable without elevated privileges (sudo not used)")
            continue
        try:
            with open(path, "rb") as f:
                data = f.read()
            ctx.snapshot(path)
            text = data.decode("utf-8", "replace")
            rows = parse_pacman_log(text) if mgr == "pacman" else parse_apt_history(text) if path.endswith("history.log") else []
            for r in rows:
                s.activity.add(norm_ts(r.get("ts") or r.get("start", "").replace("  ", " ")))
            s.d["record_count"] = len(rows)
            s.d["file_count"] = 1
            s.d["size_bytes"] = len(data)
            ctx.file_record(s, path, "parsed")
            if ctx.collect:
                from ..common import place_bytes
                dest = ctx.abs(f"restricted/native/development-tools/{mgr}/{os.path.basename(path)}")
                st, sha = place_bytes(data, dest)
                ctx.manifest_add(s, dest, sha, path, None, "none (byte-exact copy)", "low", st)
            ctx.write_derived(s, f"raw/development-tools/{mgr}_history.jsonl", jsonl_bytes(rows), "parsed package actions")
            s.set(status="collected" if ctx.collect else "inventoried", completeness="current log file only (logrotate)")
        except Exception as e:
            s.error("syslog", e, path)


def collect_misc(ctx: Ctx):
    cg = Source(ctx, "devtools/cargo", "development-tools", "Cargo", "install_metadata", os.path.join(ctx.home, ".cargo"),
                "toml/json", "byte-exact copy", "low", notes="crates installed with `cargo install`; registry cache and git checkouts NOT copied")
    found = False
    for name in (".crates.toml", ".crates2.json"):
        p = os.path.join(ctx.home, ".cargo", name)
        if os.path.exists(p):
            found = True
            ctx.handle(cg, p, f"development-tools/cargo/{name.lstrip('.')}", "raw_redacted", "json" if name.endswith("json") else "text")
    cg.set(status=("collected" if ctx.collect else "inventoried") if found else "not_found", completeness="current installs")

    logs = sorted(glob.glob(os.path.join(ctx.home, ".npm", "_logs", "*.log")))
    nl = Source(ctx, "devtools/npm-logs", "development-tools", "npm", "command_logs", os.path.join(ctx.home, ".npm", "_logs"), "text",
                "copy with secret redaction", "medium", notes="npm keeps only the last ~10 debug logs (logs-max)")
    for p in logs:
        ctx.handle(nl, p, f"development-tools/npm/_logs/{os.path.basename(p)}", "raw_redacted", "text")
        b = os.path.basename(p)  # YYYY-MM-DDTHH_MM_SS_mmmZ-debug-0.log
        nl.activity.add(norm_ts(b[:10] + "T" + b[11:19].replace("_", ":") + "Z") if len(b) > 19 else None)
    nl.set(status=("collected" if ctx.collect else "inventoried") if logs else "not_found", completeness="rolling window (last ~10 runs)")

    vm = Source(ctx, "devtools/vms", "development-tools", "Lima/Colima/UTM/libvirt", "vm_inventory",
                "~/.lima, ~/.colima/_lima, UTM container, ~/.local/share/libvirt", "yaml/plist", "metadata only (names, mtimes)", "low")
    rows = []
    for p in glob.glob(os.path.join(ctx.home, ".colima", "_lima", "*")) + glob.glob(os.path.join(ctx.home, ".lima", "*")):
        if os.path.isdir(p) and not os.path.basename(p).startswith("_"):
            rows.append({"engine": "lima", "name": os.path.basename(p), "dir_mtime": iso(norm_ts(os.stat(p).st_mtime)),
                         "has_lima_yaml": os.path.exists(os.path.join(p, "lima.yaml"))})
    for p in glob.glob(os.path.join(ctx.home, ".local", "share", "libvirt", "images", "*")) + \
            glob.glob(os.path.join(ctx.home, ".config", "libvirt", "qemu", "*.xml")):
        rows.append({"engine": "libvirt", "name": os.path.basename(p), "mtime": iso(norm_ts(os.stat(p).st_mtime))})
    if ctx.env.is_mac:
        utm = os.path.join(ctx.home, "Library", "Containers", "com.utmapp.UTM", "Data", "Documents")
        try:
            rows += [{"engine": "utm", "name": p} for p in os.listdir(utm)]
        except PermissionError:
            vm.error("access", "UTM documents container blocked by macOS privacy protection (TCC); not bypassed", utm, "warning")
        except FileNotFoundError:
            pass
    vm.metrics = {"vms": rows}
    vm.d["record_count"] = len(rows)
    ctx.write_derived(vm, "raw/development-tools/virtual_machines.jsonl", jsonl_bytes(rows), "metadata listing")
    vm.set(status=("collected" if ctx.collect else "inventoried") if rows or vm.d["errors"] else "not_found",
           completeness="partial (UTM inaccessible)" if vm.d["errors"] else "listing")

    h = ctx.home
    for name, paths in {"WakaTime": [".wakatime.cfg", ".wakatime", ".wakatime.db"],
                        "ActivityWatch": ["Library/Application Support/activitywatch", ".local/share/activitywatch"],
                        "Jupyter": [".jupyter", ".ipython", "Library/Jupyter", ".local/share/jupyter"],
                        "Go": ["go"], "pnpm": ["Library/pnpm", ".local/share/pnpm", ".pnpm-store"], "Yarn": [".yarn", ".yarnrc"],
                        "Podman": [".local/share/containers", ".config/containers"], "Vagrant": [".vagrant.d"],
                        "Docker CLI config": [".docker/config.json"], "Kubernetes": [".kube/config"],
                        "GitHub CLI": [".config/gh/hosts.yml"]}.items():
        hits = [os.path.join(h, p) for p in paths if os.path.exists(os.path.join(h, p))]
        sensitive = name in ("Docker CLI config", "Kubernetes", "GitHub CLI")
        Source(ctx, f"devtools/detect/{name}", "development-tools", name, "detection", "; ".join("~/" + p for p in paths), "-",
               "existence check", "high" if sensitive else "-").set(
            status=("excluded" if sensitive and hits else "found_not_collected" if hits else "not_found"),
            notes=("credentials/config: excluded by rule" if sensitive and hits else ("present: " + ", ".join(hits)) if hits else "not present"))


def collect_devtools(ctx: Ctx):
    collect_inventory(ctx)
    collect_homebrew(ctx)
    collect_system_package_logs(ctx)
    collect_misc(ctx)
