"""Shared helpers for the Learning Engine phase-00 collector.

Design rules enforced here:
  * source files are only ever opened in binary read mode ("rb");
  * SQLite sources are never opened in place: they are copied byte-for-byte
    (db + -wal + -shm) to a private temp dir and only the copy is opened;
  * every destination write goes through `place_bytes` / `place_copy`, which
    are idempotent (unchanged content is not rewritten) and never silently
    destroy a previous collected version (it is moved to `_previous/`).
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import uuid

UID = os.getuid()
UTC = dt.timezone.utc
PERIOD_START = dt.datetime(2023, 11, 1, tzinfo=UTC)
_FRAC = re.compile(r"(\.\d{1,9})")


def now() -> dt.datetime:
    return dt.datetime.now(UTC)


def iso(d: dt.datetime | None) -> str | None:
    return d.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z") if d else None


def fs_time(t: float) -> str:
    return iso(dt.datetime.fromtimestamp(t, UTC))


# --------------------------------------------------------------------------
# Errors
# --------------------------------------------------------------------------
class ErrorLog:
    def __init__(self):
        self.items: list[dict] = []

    def add(self, source_id: str, stage: str, error, path: str | None = None, severity: str = "error"):
        self.items.append({
            "ts": iso(now()), "source_id": source_id, "stage": stage, "severity": severity,
            "path": path, "error": str(error)[:2000],
        })


ERRORS = ErrorLog()


# --------------------------------------------------------------------------
# Hashing / stat
# --------------------------------------------------------------------------
def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def stat_info(path: str) -> dict:
    st = os.lstat(path)
    d = {
        "size": st.st_size,
        "mtime": fs_time(st.st_mtime),
        "mtime_ns": st.st_mtime_ns,
        "owner_uid": st.st_uid,
    }
    bt = getattr(st, "st_birthtime", None)
    if bt:
        d["birthtime"] = fs_time(bt)
    return d


def inside(path: str, root: str) -> bool:
    rp = os.path.realpath(path)
    root = os.path.realpath(root)
    return rp == root or rp.startswith(root + os.sep)


# --------------------------------------------------------------------------
# Timestamps
# --------------------------------------------------------------------------
_MIN_EPOCH = 946684800      # 2000-01-01
_MAX_EPOCH = 4102444800     # 2100-01-01


def norm_ts(v) -> dt.datetime | None:
    """Normalise an epoch (s/ms/us/ns) or ISO-8601 string to an aware datetime."""
    try:
        if isinstance(v, bool):
            return None
        if isinstance(v, (int, float)):
            x = float(v)
            if x > 1e17:
                x /= 1e9
            elif x > 1e14:
                x /= 1e6
            elif x > 1e11:
                x /= 1e3
            if _MIN_EPOCH <= x <= _MAX_EPOCH:
                return dt.datetime.fromtimestamp(x, UTC)
            return None
        if isinstance(v, str) and len(v) >= 10 and v[:4].isdigit() and v[4] == "-":
            s = v.strip().replace("Z", "+00:00").replace(" ", "T", 1)
            # Python < 3.11 only accepts 3 or 6 fractional digits: normalise to 6.
            s = _FRAC.sub(lambda m: (m.group(1) + "000000")[:7], s, count=1)
            d = dt.datetime.fromisoformat(s)
            if d.tzinfo is None:
                d = d.replace(tzinfo=UTC)
            return d
    except Exception:
        return None
    return None


class Activity:
    """Accumulates activity timestamps found *inside* the data (not fs dates)."""

    def __init__(self):
        self.first = None
        self.last = None
        self.count = 0
        self.missing = 0
        self.incoherent = 0
        self.months: dict[str, int] = {}
        self.days: set[str] = set()

    def add(self, d: dt.datetime | None):
        if d is None:
            self.missing += 1
            return
        if d > now() + dt.timedelta(days=1) or d.year < 2000:
            self.incoherent += 1
            return
        self.count += 1
        if self.first is None or d < self.first:
            self.first = d
        if self.last is None or d > self.last:
            self.last = d
        m = d.strftime("%Y-%m")
        self.months[m] = self.months.get(m, 0) + 1
        self.days.add(d.strftime("%Y-%m-%d"))

    def merge(self, o: "Activity"):
        for attr in ("count", "missing", "incoherent"):
            setattr(self, attr, getattr(self, attr) + getattr(o, attr))
        for d in (o.first, o.last):
            if d is not None:
                if self.first is None or d < self.first:
                    self.first = d
                if self.last is None or d > self.last:
                    self.last = d
        for k, v in o.months.items():
            self.months[k] = self.months.get(k, 0) + v
        self.days |= o.days

    def to_dict(self) -> dict:
        return {
            "first_activity": iso(self.first), "last_activity": iso(self.last),
            "timestamped_records": self.count, "records_without_timestamp": self.missing,
            "incoherent_timestamps": self.incoherent, "distinct_active_days": len(self.days),
            "records_per_month": dict(sorted(self.months.items())),
            "records_before_period_start": sum(v for k, v in self.months.items() if k < "2023-11"),
        }


# --------------------------------------------------------------------------
# Secret redaction
# --------------------------------------------------------------------------
SECRET_PATTERNS: list[tuple[str, re.Pattern, str]] = [
    ("private_key_block", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?(-----END [A-Z0-9 ]*PRIVATE KEY-----|$)", re.S), "[REDACTED:private_key]"),
    ("anthropic_key", re.compile(r"sk-ant-[A-Za-z0-9_\-]{20,}"), "[REDACTED:anthropic_key]"),
    ("openai_key", re.compile(r"\bsk-(?:proj-|svcacct-)?[A-Za-z0-9_\-]{32,}"), "[REDACTED:openai_key]"),
    ("github_token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,})"), "[REDACTED:github_token]"),
    ("gitlab_token", re.compile(r"\bglpat-[A-Za-z0-9_\-]{20,}"), "[REDACTED:gitlab_token]"),
    ("aws_access_key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"), "[REDACTED:aws_key]"),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}"), "[REDACTED:google_key]"),
    ("slack_token", re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}"), "[REDACTED:slack_token]"),
    ("stripe_key", re.compile(r"\b[sr]k_live_[A-Za-z0-9]{20,}"), "[REDACTED:stripe_key]"),
    ("npm_token", re.compile(r"\bnpm_[A-Za-z0-9]{36}\b"), "[REDACTED:npm_token]"),
    ("tailscale_key", re.compile(r"\btskey-[A-Za-z0-9\-]{20,}"), "[REDACTED:tailscale_key]"),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}"), "[REDACTED:jwt]"),
    ("bearer_token", re.compile(r"(?i)(\bbearer\s+)[A-Za-z0-9._~+/\-]{20,}=*"), r"\1[REDACTED:bearer]"),
    ("url_credentials", re.compile(r"(?i)\b([a-z][a-z0-9+.\-]*://)[^/\s:@'\"<>]+:[^/\s@'\"<>]+@"), r"\1[REDACTED:userinfo]@"),
    ("assignment_secret", re.compile(
        r"(?i)\b((?:[A-Z0-9_]*_)?(?:password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key|client[_-]?secret|auth[_-]?key)\b[\"']?\s*[=:]\s*[\"']?)"
        r"(?=[A-Za-z0-9_\-./+=]*\d)(?=[A-Za-z0-9_\-./+=]*[A-Za-z])[A-Za-z0-9_\-./+=]{12,}"), r"\1[REDACTED:assignment]"),
]


def redact_text(s: str, counter: dict | None = None) -> str:
    if not s:
        return s
    for name, pat, repl in SECRET_PATTERNS:
        s2, n = pat.subn(repl, s)
        if n:
            s = s2
            if counter is not None:
                counter[name] = counter.get(name, 0) + n
    return s


def redact_obj(o, counter: dict):
    if isinstance(o, str):
        return redact_text(o, counter)
    if isinstance(o, list):
        return [redact_obj(x, counter) for x in o]
    if isinstance(o, dict):
        return {k: redact_obj(v, counter) for k, v in o.items()}
    return o


_QUICK = re.compile(r"PRIVATE KEY|sk-|gh[pousr]_|github_pat_|glpat-|AKIA|ASIA|AIza|xox|_live_|npm_|tskey-|eyJ|(?i:bearer)|://[^/\s]*:[^/\s]*@|(?i:password|passwd|pwd|secret|token|api.?key|access.?key|auth.?key)")


def might_contain_secret(s: str) -> bool:
    return bool(_QUICK.search(s))


# --------------------------------------------------------------------------
# Idempotent placement in the collection
# --------------------------------------------------------------------------
PREVIOUS_KEEP = 3  # previous versions kept per artefact (oldest pruned first)


def _retire(dest: str, old_sha: str):
    prev = os.path.join(os.path.dirname(dest), "_previous")
    os.makedirs(prev, mode=0o700, exist_ok=True)
    base = os.path.basename(dest)
    target = os.path.join(prev, f"{old_sha[:12]}__{base}")
    if os.path.exists(target):
        os.remove(dest)
    else:
        os.replace(dest, target)
    olds = sorted((p for p in os.listdir(prev) if p.endswith("__" + base) and len(p) == 14 + len(base)),
                  key=lambda p: os.stat(os.path.join(prev, p)).st_mtime_ns)
    for p in olds[:-PREVIOUS_KEEP]:
        os.remove(os.path.join(prev, p))


def _is_prefix_file(old_path: str, new_path_or_bytes) -> bool:
    """True if the old artefact is a byte prefix of the new content (append-only growth)."""
    osz = os.path.getsize(old_path)
    if isinstance(new_path_or_bytes, bytes):
        if len(new_path_or_bytes) < osz:
            return False
        with open(old_path, "rb") as f:
            return hashlib.sha256(f.read()).digest() == hashlib.sha256(new_path_or_bytes[:osz]).digest()
    if os.path.getsize(new_path_or_bytes) < osz:
        return False
    h1, h2 = hashlib.sha256(), hashlib.sha256()
    with open(old_path, "rb") as a, open(new_path_or_bytes, "rb") as b:
        left = osz
        while left:
            n = min(left, 1 << 20)
            h1.update(a.read(n))
            h2.update(b.read(n))
            left -= n
    return h1.digest() == h2.digest()


def place_bytes(data: bytes, dest: str) -> tuple[str, str]:
    """Write bytes to dest unless identical content already present. Returns (status, sha).
    Append-only growth -> "appended" (old content is a prefix, nothing lost, no _previous copy)."""
    sha = sha256_bytes(data)
    os.makedirs(os.path.dirname(dest), mode=0o700, exist_ok=True)
    if os.path.exists(dest):
        old = sha256_file(dest)
        if old == sha:
            return "unchanged", sha
        if _is_prefix_file(dest, data):
            status = "appended"
        else:
            _retire(dest, old)
            status = "updated"
    else:
        status = "new"
    tmp = dest + ".tmp-le"
    with open(tmp, "wb") as f:
        f.write(data)
    os.chmod(tmp, 0o600)
    os.replace(tmp, dest)
    return status, sha


def place_file(tmp_path: str, dest: str) -> tuple[str, str]:
    """Move an already-written private temp file to dest (idempotent)."""
    sha = sha256_file(tmp_path)
    os.makedirs(os.path.dirname(dest), mode=0o700, exist_ok=True)
    if os.path.exists(dest):
        old = sha256_file(dest)
        if old == sha:
            os.remove(tmp_path)
            return "unchanged", sha
        if _is_prefix_file(dest, tmp_path):
            status = "appended"
        else:
            _retire(dest, old)
            status = "updated"
    else:
        status = "new"
    os.chmod(tmp_path, 0o600)
    os.replace(tmp_path, dest)
    return status, sha


def place_copy(src: str, dest: str, src_sha: str | None = None) -> tuple[str, str]:
    """Byte-exact copy of a source file (read-only on the source)."""
    os.makedirs(os.path.dirname(dest), mode=0o700, exist_ok=True)
    if src_sha and os.path.exists(dest) and sha256_file(dest) == src_sha:
        return "unchanged", src_sha
    tmp = dest + ".tmp-le"
    with open(src, "rb") as fi, open(tmp, "wb") as fo:
        shutil.copyfileobj(fi, fo, 1 << 20)
    st = os.stat(src)
    os.utime(tmp, ns=(st.st_atime_ns, st.st_mtime_ns))
    return place_file(tmp, dest)


def write_json(path: str, obj):
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    tmp = path + ".tmp-le"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2, sort_keys=False, default=str)
        f.write("\n")
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def write_jsonl(path: str, rows):
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    tmp = path + ".tmp-le"
    n = 0
    with open(tmp, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False, default=str) + "\n")
            n += 1
    os.chmod(tmp, 0o600)
    status, sha = place_file(tmp, path)
    return n, status, sha


def jsonl_bytes(rows) -> bytes:
    return "".join(json.dumps(r, ensure_ascii=False, default=str) + "\n" for r in rows).encode()


# --------------------------------------------------------------------------
# Subprocess (read-only commands only)
# --------------------------------------------------------------------------
SAFE_ENV = dict(os.environ)
SAFE_ENV.update({
    "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C", "LANG": "C",
    "HOMEBREW_NO_AUTO_UPDATE": "1", "HOMEBREW_NO_ANALYTICS": "1", "HOMEBREW_NO_ENV_HINTS": "1",
    "HOMEBREW_NO_INSTALL_FROM_API": "1", "NO_COLOR": "1", "PAGER": "cat", "GIT_PAGER": "cat",
    "PYTHONDONTWRITEBYTECODE": "1", "GH_NO_UPDATE_NOTIFIER": "1", "NPM_CONFIG_UPDATE_NOTIFIER": "false",
})

# ---------------------------------------------------------------------------------------------
# Subprocess HOME sandbox. Many CLIs write state as a side effect of a harmless query
# (`gh --version` -> ~/.local/state/gh, `nvim --version` -> nvim.log, brew/python caches...).
# Every subprocess therefore runs with HOME/XDG_* pointing to a throw-away directory; only the
# locations a tool needs to READ are passed explicitly (git global config, cargo/rustup/lima homes).
# Whatever lands in the sandbox is reported (inventory/subprocess_side_effects.json), never in $HOME.
# ---------------------------------------------------------------------------------------------
_SANDBOX = {"dir": None, "real_home": os.path.realpath(os.path.expanduser("~"))}


def configure_subprocess_home(real_home: str, sandbox_parent: str | None = None) -> str:
    import tempfile
    cleanup_subprocess_home()
    sb = tempfile.mkdtemp(prefix="le-sandbox-home-", dir=sandbox_parent)
    _SANDBOX["dir"], _SANDBOX["real_home"] = sb, os.path.realpath(real_home)
    return sb


def _subprocess_env() -> dict:
    env = dict(SAFE_ENV)
    sb, rh = _SANDBOX["dir"], _SANDBOX["real_home"]
    if not sb:
        return env
    env.update({"HOME": sb, "XDG_CONFIG_HOME": os.path.join(sb, ".config"), "XDG_DATA_HOME": os.path.join(sb, ".local/share"),
                "XDG_STATE_HOME": os.path.join(sb, ".local/state"), "XDG_CACHE_HOME": os.path.join(sb, ".cache"),
                "TMPDIR": os.path.join(sb, "tmp")})
    os.makedirs(env["TMPDIR"], exist_ok=True)
    if "GIT_CONFIG_GLOBAL" not in SAFE_ENV:
        for cand in (os.path.join(rh, ".gitconfig"), os.path.join(rh, ".config", "git", "config")):
            if os.path.exists(cand):
                env["GIT_CONFIG_GLOBAL"] = cand
                break
        else:
            env["GIT_CONFIG_GLOBAL"] = os.devnull
    for var, rel in (("CARGO_HOME", ".cargo"), ("RUSTUP_HOME", ".rustup"), ("LIMA_HOME", ".lima"),
                     ("COLIMA_HOME", ".colima"), ("DOCKER_CONFIG", ".docker")):
        if var not in SAFE_ENV and os.path.isdir(os.path.join(rh, rel)):
            env[var] = os.path.join(rh, rel)
    return env


def subprocess_side_effects() -> list[str]:
    sb = _SANDBOX["dir"]
    if not sb or not os.path.isdir(sb):
        return []
    out = []
    for dp, dns, fns in os.walk(sb):
        for fn in fns:
            out.append(os.path.relpath(os.path.join(dp, fn), sb))
    return sorted(out)


def cleanup_subprocess_home():
    if _SANDBOX["dir"]:
        shutil.rmtree(_SANDBOX["dir"], ignore_errors=True)
        _SANDBOX["dir"] = None


def _cmd_summary(cmd: list[str], cwd: str | None) -> tuple[str, str | None]:
    """Short, content-free description of a command for errors.jsonl: drops `-c key=value` config pairs,
    moves `-C dir` into the path field, keeps the program + first 4 remaining tokens (the subcommand)."""
    shown, path, i = [], cwd, 0
    while i < len(cmd):
        if cmd[i] in ("-c", "-C") and i + 1 < len(cmd) and i > 0:
            if cmd[i] == "-C":
                path = cmd[i + 1]
            i += 2
            continue
        shown.append(cmd[i])
        i += 1
    return " ".join(shown[:5]), path


def run(cmd: list[str], cwd: str | None = None, timeout: int = 120, source_id: str = "-",
        quiet_rc: tuple = ()) -> str | None:
    """Run a read-only command; None on failure. Return codes in quiet_rc are expected answers
    (e.g. `git symbolic-ref -q` on a detached HEAD, `pgrep` with no match), not errors: their
    stdout is returned and no warning is logged."""
    try:
        p = subprocess.run(cmd, cwd=cwd, env=_subprocess_env(), capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL)
        if p.returncode in quiet_rc:
            return p.stdout.decode("utf-8", "replace")
        if p.returncode != 0:
            what, path = _cmd_summary(cmd, cwd)
            ERRORS.add(source_id, "command", f"{what} -> rc={p.returncode}: {p.stderr.decode('utf-8', 'replace')[:300]}", path, "warning")
            return None
        return p.stdout.decode("utf-8", "replace")
    except FileNotFoundError:
        return None
    except Exception as e:
        what, path = _cmd_summary(cmd, cwd)
        ERRORS.add(source_id, "command", f"{what}: {e}", path, "warning")
        return None


def new_id(prefix: str, key: str) -> str:
    """Deterministic id: stable across runs on the same machine for the same key."""
    return f"{prefix}-{uuid.uuid5(uuid.NAMESPACE_URL, key).hex[:16]}"
