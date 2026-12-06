"""Stable machine identifier + environment description.

machine_id = "m-" + first 20 hex of sha256("learning-engine/machine/v1:" + platform UUID)
  * macOS : IOPlatformUUID (ioreg)       * Linux : /etc/machine-id or /var/lib/dbus/machine-id
The raw platform identifier is never stored; only its salted hash. If no platform identifier is
readable, a random id is generated once and persisted in <data_root>/.machine-ids/<hostname>.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import platform
import re
import shutil
import socket
import sys
import uuid

from . import SCHEMA_VERSION, __version__
from .common import iso, now, run
from .platform_env import Env

SALT = "learning-engine/machine/v1:"


def platform_uuid(env: Env) -> tuple[str | None, str]:
    if env.is_mac:
        out = run(["ioreg", "-rd1", "-c", "IOPlatformExpertDevice"], timeout=10) or ""
        m = re.search(r'"IOPlatformUUID"\s*=\s*"([0-9A-Fa-f-]+)"', out)
        if m:
            return m.group(1), "macos:IOPlatformUUID"
    for p in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
        try:
            with open(p) as f:
                v = f.read().strip()
            if v:
                return v, f"linux:{p}"
        except OSError:
            continue
    return None, "none"


def derive_id(raw: str) -> str:
    return "m-" + hashlib.sha256((SALT + raw).encode()).hexdigest()[:20]


def machine_id(env: Env, data_root: str) -> tuple[str, str]:
    forced = os.environ.get("LE_MACHINE_ID")
    if forced:
        return forced, "env:LE_MACHINE_ID"
    raw, method = platform_uuid(env)
    if raw:
        return derive_id(raw), method
    store = os.path.join(data_root, ".machine-ids")
    os.makedirs(store, mode=0o700, exist_ok=True)
    p = os.path.join(store, socket.gethostname().split(".")[0] or "unknown")
    if os.path.exists(p):
        with open(p) as f:
            return f.read().strip(), "persisted-random"
    mid = "m-" + uuid.uuid4().hex[:20]
    with open(p, "w") as f:
        f.write(mid)
    return mid, "persisted-random"


TOOLS = {"git": ["git", "--version"], "cc": ["cc", "--version"], "gcc": ["gcc", "--version"], "clang": ["clang", "--version"],
         "make": ["make", "--version"], "cmake": ["cmake", "--version"], "rustc": ["rustc", "--version"],
         "cargo": ["cargo", "--version"], "python3": ["python3", "--version"], "node": ["node", "--version"],
         "npm": ["npm", "--version"], "go": ["go", "version"], "zig": ["zig", "version"], "docker": ["docker", "--version"],
         "podman": ["podman", "--version"], "qemu": ["qemu-system-x86_64", "--version"], "brew": ["brew", "--version"],
         "pacman": ["pacman", "--version"], "apt": ["apt", "--version"], "gh": ["gh", "--version"], "gdb": ["gdb", "--version"],
         "lldb": ["lldb", "--version"], "valgrind": ["valgrind", "--version"], "perf": ["perf", "--version"],
         "tmux": ["tmux", "-V"], "nvim": ["nvim", "--version"], "vim": ["vim", "--version"], "zed": ["zed", "--version"],
         "code": ["code", "--version"], "cursor": ["cursor", "--version"], "emacs": ["emacs", "--version"],
         "claude": ["claude", "--version"], "codex": ["codex", "--version"], "gemini": ["gemini", "--version"],
         "aider": ["aider", "--version"], "opencode": ["opencode", "--version"], "ollama": ["ollama", "--version"],
         "arm-none-eabi-gcc": ["arm-none-eabi-gcc", "--version"], "openocd": ["openocd", "--version"],
         "yosys": ["yosys", "-V"], "bpftrace": ["bpftrace", "--version"], "colima": ["colima", "version"],
         "limactl": ["limactl", "--version"], "orb": ["orb", "version"]}
AI_TOOLS = ("claude", "codex", "gemini", "aider", "opencode", "ollama", "cursor")


def describe(env: Env, data_root: str, mid: str, method: str, with_versions: bool = True) -> dict:
    info = {
        "schema_version": SCHEMA_VERSION, "collector_version": __version__,
        "machine_id": mid, "machine_id_method": method,
        "label": f"{env.system}-{env.arch}-{socket.gethostname().split('.')[0]}",
        "generated_at": iso(now()), "os": env.system, "architecture": env.arch,
        "kernel_release": platform.release(), "hostname": socket.gethostname(), "user": os.environ.get("USER") or os.environ.get("LOGNAME"),
        "uid": os.getuid(), "home": env.home, "python": sys.version.split()[0],
        "timezone": "/".join(os.path.realpath("/etc/localtime").split("zoneinfo/")[-1:]) if os.path.exists("/etc/localtime") else None,
        "utc_offset_now": dt.datetime.now().astimezone().strftime("%z"), "is_42_campus_hint": env.is_42,
    }
    if env.is_mac:
        info["macos"] = {k: (run(["sw_vers", f"-{k}"]) or "").strip() for k in ("productName", "productVersion", "buildVersion")}
        info["hardware_model"] = (run(["sysctl", "-n", "hw.model"]) or "").strip()
        info["cpu"] = (run(["sysctl", "-n", "machdep.cpu.brand_string"]) or "").strip()
    elif env.is_linux:
        info["distro"] = {k: env.distro.get(k) for k in ("ID", "NAME", "VERSION_ID", "PRETTY_NAME", "BUILD_ID") if env.distro.get(k)}
        try:
            with open("/proc/cpuinfo") as f:
                m = re.search(r"model name\s*:\s*(.+)", f.read())
                info["cpu"] = m.group(1).strip() if m else None
        except OSError:
            pass
        # systemd-detect-virt prints "none" and exits 1 on bare metal: an answer, not an error
        info["virtualization_hint"] = (run(["systemd-detect-virt"], timeout=5, quiet_rc=(1,)) or "").strip() or None
    info["cpu_count"] = os.cpu_count()
    try:
        du = shutil.disk_usage(os.path.dirname(data_root) if not os.path.exists(data_root) else data_root)
        info["disk_data_root"] = {"total_bytes": du.total, "free_bytes": du.free}
    except OSError:
        pass
    try:
        with open("/etc/shells") as f:
            shells = [l.strip() for l in f if l.startswith("/")]
    except OSError:
        shells = []
    info["shells"] = {"login_shell": os.environ.get("SHELL"), "available": shells}
    if with_versions:
        tools = {}
        for name, cmd in TOOLS.items():
            if shutil.which(cmd[0]):
                out = run(cmd, timeout=15)
                tools[name] = {"path": shutil.which(cmd[0]), "version": out.strip().splitlines()[0] if out and out.strip() else None}
        info["dev_tools"] = tools
        info["ai_agents_installed"] = {k: v for k, v in tools.items() if k in AI_TOOLS}
        apps = []
        for d in ("/Applications", os.path.join(env.home, "Applications"), "/usr/share/applications",
                  os.path.join(env.home, ".local/share/applications")):
            try:
                apps += sorted(a for a in os.listdir(d) if a.endswith((".app", ".desktop")))
            except OSError:
                pass
        info["applications"] = apps
    return info


def write_machine_json(path: str, info: dict):
    prev = {}
    if os.path.exists(path):
        try:
            with open(path) as f:
                prev = json.load(f)
        except Exception:
            prev = {}
    info["first_collection_at"] = prev.get("first_collection_at") or info["generated_at"]
    info["previous_machine_ids"] = sorted(set(prev.get("previous_machine_ids", [])) | set(info.get("previous_machine_ids", [])))
    from .common import write_json
    write_json(path, info)
