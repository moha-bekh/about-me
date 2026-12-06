"""Shell histories: zsh, bash, fish, others. Native copies -> restricted/, redacted parsed -> raw/."""
from __future__ import annotations

import collections
import os
import re

from ..common import Activity, iso, jsonl_bytes, norm_ts, redact_text
from ..core import Ctx, Source
from ..platform_env import fish_history, zoxide_db

CMD_CATEGORIES = {
    "git": r"(^|[\s;&|(])(git|gh|lazygit|tig)\b",
    "compilation": r"\b(make|cmake|ninja|meson|bazel|gcc|g\+\+|clang\+?\+?|cc|ld|nasm|cargo build|zig build|xcodebuild|swift build|swiftc)\b",
    "debugging": r"\b(gdb|lldb|valgrind|strace|ltrace|dtruss|dtrace|addr2line|objdump|readelf|otool|nm|hexdump|xxd|leaks|asan)\b",
    "rust": r"\b(cargo|rustc|rustup|rust-analyzer|clippy|rustfmt)\b",
    "c_cpp": r"\b(gcc|g\+\+|clang\+?\+?|clangd|cc|norminette)\b|\.(c|h|cpp|hpp)\b",
    "python": r"\b(python3?|pip3?|uv|uvx|poetry|pytest|ipython|jupyter|conda|virtualenv)\b",
    "javascript_typescript": r"\b(node|npm|npx|pnpm|yarn|bun|bunx|deno|tsc|vite|next|eslint|prettier|vitest|jest|turbo)\b",
    "linux_system": r"\b(apt|apt-get|dpkg|pacman|yay|systemctl|journalctl|dmesg|chmod|chown|mount|umount|lsblk|uname|sudo|ps|kill|pkill|htop|btop|top|launchctl|diskutil)\b",
    "kernel": r"\b(kernel|kfs|insmod|rmmod|modprobe|lsmod|grub|grub-mkrescue|vmlinuz|bzimage|multiboot|kbuild|menuconfig|xorriso)\b",
    "ebpf": r"\b(bpf|ebpf|bpftool|bpftrace|libbpf|xdp|bcc)\b",
    "networking": r"\b(curl|wget|ping|traceroute|nc|netcat|nmap|tcpdump|tshark|wireshark|dig|nslookup|ifconfig|netstat|ss|iptables|nft|tailscale|wg|iperf3?)\b",
    "containers": r"\b(docker|podman|docker-compose|orb|orbctl|colima|kubectl|k9s|helm|kind|minikube|nerdctl)\b",
    "virtualization": r"\b(qemu[\w-]*|utmctl|vagrant|virsh|limactl|lima|orb|colima|multipass|tart)\b",
    "ssh_remote": r"\b(ssh|scp|sftp|rsync|ssh-keygen|ssh-add|ssh-copy-id|mosh|sshfs)\b",
    "benchmarking": r"\b(hyperfine|bench|benchmark|criterion|wrk|oha|k6|perf stat|sysbench|stress-ng)\b",
    "profiling": r"\b(perf|flamegraph|samply|instruments|xctrace|massif|callgrind|cachegrind|heaptrack|pprof|py-spy|tracy)\b",
    "embedded": r"\b(stm32\w*|openocd|st-flash|st-info|st-util|arm-none-eabi[\w-]*|probe-rs|cargo-embed|cargo flash|minicom|picocom|platformio|pio|esptool|avrdude|dfu-util|stlink)\b",
    "fpga": r"\b(yosys|nextpnr[\w-]*|iverilog|verilator|vivado|quartus|gtkwave|ghdl|icestorm|apio|openfpgaloader)\b",
    "databases": r"\b(psql|postgres|pg_dump|mysql|sqlite3?|redis-cli|mongo|mongosh|prisma|duckdb|clickhouse)\b",
    "infrastructure": r"\b(terraform|tofu|ansible|ansible-playbook|pulumi|nix|nixos-rebuild|darwin-rebuild|home-manager|aws|gcloud|az|flyctl|vercel|netlify|wrangler|brew)\b",
    "tests": r"\b(test|tests|pytest|ctest|vitest|jest|nextest|cargo test|go test|npm test|bats)\b",
    "deployment": r"\b(deploy|vercel|netlify|wrangler|flyctl|docker push|kubectl apply|helm (?:upgrade|install)|git push)\b",
    "ai_agents": r"\b(claude|codex|gemini|aider|opencode|ollama|llm|cursor-agent)\b",
    "editors": r"\b(nvim|vim|vi|zed|code|cursor|emacs|nano|hx)\b",
}
CMD_RE = {k: re.compile(v) for k, v in CMD_CATEGORIES.items()}


def program_of(cmd: str) -> str | None:
    toks = cmd.strip().split()
    while toks and (re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", toks[0]) or toks[0] in ("sudo", "time", "env", "nohup", "exec", "command", "builtin", "noglob")):
        toks = toks[1:]
    return os.path.basename(toks[0]) if toks else None


def categorize(cmd: str) -> list[str]:
    return [k for k, r in CMD_RE.items() if r.search(cmd)]


def zsh_unmetafy(b: bytes) -> bytes:
    out = bytearray()
    i = 0
    while i < len(b):
        c = b[i]
        if c == 0x83 and i + 1 < len(b):
            out.append(b[i + 1] ^ 0x20)
            i += 2
        else:
            out.append(c)
            i += 1
    return bytes(out)


def parse_zsh(data: bytes) -> list[tuple]:
    text = zsh_unmetafy(data).decode("utf-8", "replace")
    entries, buf = [], []
    for line in text.split("\n"):
        buf.append(line)
        if line.endswith("\\") and not line.endswith("\\\\"):
            continue
        entry = "\n".join(buf)
        buf = []
        if not entry.strip():
            continue
        m = re.match(r"^: (\d{9,11}):(\d+);(.*)$", entry, re.S)
        if m:
            entries.append((int(m[1]), int(m[2]), m[3]))
        else:
            entries.append((None, None, entry))
    return entries


def parse_bash(data: bytes) -> list[tuple]:
    entries, ts = [], None
    for line in data.decode("utf-8", "replace").split("\n"):
        if re.match(r"^#\d{9,11}$", line):
            ts = int(line[1:])
            continue
        if line.strip():
            entries.append((ts, None, line))
            ts = None
    return entries


def parse_fish(data: bytes) -> list[tuple]:
    entries, cur = [], None
    for line in data.decode("utf-8", "replace").split("\n"):
        if line.startswith("- cmd: "):
            if cur:
                entries.append(cur)
            cur = [None, None, line[7:].replace("\\n", "\n").replace("\\\\", "\\")]
        elif line.strip().startswith("when:") and cur:
            try:
                cur[0] = int(line.split(":", 1)[1])
            except ValueError:
                pass
    if cur:
        entries.append(cur)
    return [tuple(e) for e in entries]


SHELL_FILES = [
    ("zsh", "~/.zhistory", parse_zsh), ("zsh", "~/.zsh_history", parse_zsh), ("bash", "~/.bash_history", parse_bash),
("sh", "~/.sh_history", parse_bash),
    ("ksh", "~/.ksh_history", parse_bash), ("tcsh", "~/.history", parse_bash),
    ("python", "~/.python_history", parse_bash), ("node", "~/.node_repl_history", parse_bash),
    ("sqlite", "~/.sqlite_history", parse_bash), ("psql", "~/.psql_history", parse_bash),
    ("mysql", "~/.mysql_history", parse_bash), ("lldb", "~/.lldb/lldb-widehistory", parse_bash),
    ("gdb", "~/.gdb_history", parse_bash), ("less", "~/.local/state/lesshst", None),
]


def collect_shells(ctx: Ctx):
    totals = collections.Counter()
    files = [(sh, os.path.join(ctx.home, p[2:]) if p.startswith("~/") else p, fn) for sh, p, fn in SHELL_FILES]
    files.append(("fish", fish_history(ctx.env), parse_fish))
    nu = (os.path.join(ctx.env.app_support, "nushell", "history.txt") if ctx.env.is_mac
          else os.path.join(ctx.env.config_home, "nushell", "history.txt"))
    files.append(("nushell", nu, parse_bash))
    for shell, path, parser in files:
        key = f"shell/{shell}/{os.path.basename(path)}"
        if not os.path.exists(path):
            continue
        s = Source(ctx, key, "shells", shell, "command_history", path, "text",
                   "native byte copy to restricted/; parsed, secret-redacted JSONL + redacted text to raw/", "high")
        if parser is None:
            s.set(status="excluded", notes="pager search history: not relevant / may contain searched secrets")
            continue
        if not ctx.check_readable(s, path):
            s.set(status="inaccessible")
            continue
        rec = ctx.handle(s, path, f"shells/{os.path.basename(path)}", "restricted_exact", "binary")
        with open(path, "rb") as f:
            data = f.read()
        entries = parser(data)
        rows, counter = [], {}
        cats, progs = collections.Counter(), collections.Counter()
        act = Activity()
        for i, (ts, dur, cmd) in enumerate(entries):
            red = redact_text(cmd, counter)
            c = categorize(cmd)
            pg = program_of(cmd)
            cats.update(c)
            if pg:
                progs[pg] += 1
            d = norm_ts(ts) if ts else None
            act.add(d)
            rows.append({"index": i, "ts": iso(d), "duration_s": dur, "command": red, "program": pg,
                         "categories": c, "redacted": red != cmd})
        s.activity.merge(act)
        s.d["record_count"] = len(rows)
        for k, v in counter.items():
            s.redactions[k] = s.redactions.get(k, 0) + v
        s.metrics = {"commands": len(rows), "with_timestamp": act.count, "categories": dict(cats.most_common()),
                     "top_programs": dict(progs.most_common(40)),
                     "categories_note": "regex heuristics on the command line; a command may match several categories"}
        totals["commands"] += len(rows)
        notes = []
        if act.count == 0:
            notes.append("no per-command timestamps (EXTENDED_HISTORY / HISTTIMEFORMAT not enabled)")
        if len(rows) and any(abs(len(rows) - k) <= max(5, k // 100) for k in (500, 1000, 2000, 5000, 10000, 50000, 100000)):
            notes.append(f"{len(rows)} entries: close to a typical HISTSIZE/SAVEHIST limit — history is probably truncated "
                         "(oldest commands dropped by the shell)")
        s.set(status="collected" if ctx.collect else "inventoried",
              completeness="truncated/partial" if notes else "partial", notes="; ".join(notes))
        s.transform("parsed (zsh unmetafy / bash #ts), secret redaction, heuristic categorisation")
        base = os.path.basename(path).lstrip(".")
        ctx.write_derived(s, f"raw/shells/{shell}_{base}.commands.jsonl", jsonl_bytes(rows),
                          "parsed commands, secret-redacted, categorised")
        ctx.write_derived(s, f"raw/shells/{shell}_{base}.redacted.txt",
                          ("\n".join(r["command"] for r in rows) + "\n").encode(), "secret-redacted plain list, original order")
        _ = rec
    zs = os.path.join(ctx.home, ".zsh_sessions")  # macOS Terminal.app
    if os.path.isdir(zs):
        s = Source(ctx, "shell/zsh_sessions", "shells", "Terminal.app (zsh sessions)", "terminal_session_history", zs,
                   "text", "native copy to restricted/", "high",
                   notes="macOS Terminal per-window session history (restored sessions)")
        for p in ctx.walk_files(zs):
            ctx.handle(s, p, f"shells/zsh_sessions/{os.path.basename(p)}", "restricted_exact", "text")
        s.set(status="collected" if ctx.collect else "inventoried", completeness="partial")
    for other in (".xonsh_history", ".local/share/atuin", ".histdb"):
        if os.path.exists(os.path.join(ctx.home, other)):
            Source(ctx, f"shell/detect/{other}", "shells", other, "detection", os.path.join(ctx.home, other), "-",
                   "detected, not parsed", "high").set(status="found_not_collected")
    zo = zoxide_db(ctx.env)
    if os.path.exists(zo):
        s = Source(ctx, "shell/zoxide", "shells", "zoxide", "directory_frecency_db", zo, "binary (bincode)",
                   "byte-exact copy to raw/ (high risk: lists every visited directory; excluded from export unless approved)", "high",
                   notes="Visited directories with frecency score and last-access epoch; native binary format, not decoded in phase 00.")
        ctx.handle(s, zo, "shells/zoxide/db.zo", "raw_exact", "binary")
        s.set(status="collected" if ctx.collect else "inventoried", completeness="aged (zoxide evicts low-score entries)")
    return totals
