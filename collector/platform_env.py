"""OS / architecture detection and per-OS application data locations.

Every adapter asks this module where an application stores its data instead of hard-coding paths,
so the same adapter code runs on macOS and Linux. All functions are pure (they only build paths);
existence checks are done by the adapters.
"""
from __future__ import annotations

import os
import platform
from dataclasses import dataclass, field


@dataclass
class Env:
    home: str
    system: str            # "darwin" | "linux" | other (lower-case platform.system())
    arch: str              # normalised: "arm64" | "x86_64" | raw value
    distro: dict = field(default_factory=dict)
    is_42: bool = False

    # ------------------------------------------------------------ helpers
    def h(self, *parts) -> str:
        return os.path.join(self.home, *parts)

    @property
    def is_mac(self) -> bool:
        return self.system == "darwin"

    @property
    def is_linux(self) -> bool:
        return self.system == "linux"

    def xdg(self, var: str, default_rel: str) -> str:
        v = os.environ.get(var)
        if v and os.path.isabs(v) and not self._overridden_home:
            return v
        return self.h(default_rel)

    _overridden_home: bool = False

    @property
    def config_home(self) -> str:
        return self.xdg("XDG_CONFIG_HOME", ".config")

    @property
    def data_home(self) -> str:
        return self.xdg("XDG_DATA_HOME", ".local/share")

    @property
    def state_home(self) -> str:
        return self.xdg("XDG_STATE_HOME", ".local/state")

    @property
    def app_support(self) -> str:
        """macOS ~/Library/Application Support, Linux $XDG_CONFIG_HOME (Electron/Chromium convention)."""
        return self.h("Library", "Application Support") if self.is_mac else self.config_home


def _norm_arch(m: str) -> str:
    m = (m or "").lower()
    return {"aarch64": "arm64", "arm64": "arm64", "amd64": "x86_64", "x86_64": "x86_64"}.get(m, m)


def _read_os_release() -> dict:
    for p in ("/etc/os-release", "/usr/lib/os-release"):
        try:
            with open(p) as f:
                return {k: v.strip().strip('"') for k, v in (l.rstrip("\n").split("=", 1) for l in f if "=" in l)}
        except OSError:
            continue
    return {}


def detect(home: str | None = None, system: str | None = None) -> Env:
    """Detect the running environment. `home`/`system` can be forced (tests, fixtures)."""
    real_home = os.path.realpath(home or os.path.expanduser("~"))
    sysname = (system or platform.system()).lower()
    env = Env(home=real_home, system=sysname, arch=_norm_arch(platform.machine()))
    env._overridden_home = home is not None and os.path.realpath(home) != os.path.realpath(os.path.expanduser("~"))
    if sysname == "linux":
        env.distro = _read_os_release() if system is None else {}
        # 42 campus machines: goinfre/sgoinfre convention, no sudo; detection is a hint only.
        env.is_42 = any(os.path.exists(p) for p in ("/goinfre", "/sgoinfre")) or os.path.islink(env.h("goinfre"))
    return env


# ------------------------------------------------------------------ locations
def zed_dir(env: Env) -> str:
    return env.h("Library", "Application Support", "Zed") if env.is_mac else os.path.join(env.data_home, "zed")


def firefox_profile_roots(env: Env) -> list[str]:
    if env.is_mac:
        return [env.h("Library", "Application Support", "Firefox", "Profiles")]
    # Firefox >= 147 creates new Linux profiles under $XDG_CONFIG_HOME/mozilla/firefox; older ones stay in ~/.mozilla.
    return [os.path.join(env.config_home, "mozilla", "firefox"), env.h(".mozilla", "firefox"),
            env.h("snap", "firefox", "common", ".mozilla", "firefox"),
            env.h(".var", "app", "org.mozilla.firefox", ".mozilla", "firefox"),
            env.h(".librewolf"), env.h(".zen")]


def chromium_roots(env: Env) -> dict[str, str]:
    if env.is_mac:
        a = env.h("Library", "Application Support")
        return {"Google Chrome": os.path.join(a, "Google", "Chrome"), "Chromium": os.path.join(a, "Chromium"),
                "Brave": os.path.join(a, "BraveSoftware", "Brave-Browser"), "Microsoft Edge": os.path.join(a, "Microsoft Edge"),
                "Arc": os.path.join(a, "Arc", "User Data"), "Vivaldi": os.path.join(a, "Vivaldi")}
    c = env.config_home
    return {"Google Chrome": os.path.join(c, "google-chrome"), "Chromium": os.path.join(c, "chromium"),
            "Brave": os.path.join(c, "BraveSoftware", "Brave-Browser"), "Microsoft Edge": os.path.join(c, "microsoft-edge"),
            "Vivaldi": os.path.join(c, "vivaldi"),
            "Chromium (snap)": env.h("snap", "chromium", "common", "chromium"),
            "Google Chrome (flatpak)": env.h(".var", "app", "com.google.Chrome", "config", "google-chrome")}


def safari_dir(env: Env) -> str | None:
    return env.h("Library", "Safari") if env.is_mac else None


def vscode_family(env: Env) -> dict[str, str]:
    base = env.app_support
    return {"VS Code": os.path.join(base, "Code"), "VS Code Insiders": os.path.join(base, "Code - Insiders"),
            "VSCodium": os.path.join(base, "VSCodium"), "Cursor": os.path.join(base, "Cursor"),
            "Windsurf": os.path.join(base, "Windsurf")}


def jetbrains_dirs(env: Env) -> list[str]:
    if env.is_mac:
        return [env.h("Library", "Application Support", "JetBrains")]
    return [os.path.join(env.config_home, "JetBrains"), os.path.join(env.data_home, "JetBrains")]


def obsidian_config(env: Env) -> str:
    return os.path.join(env.app_support, "obsidian", "obsidian.json")


def zoxide_db(env: Env) -> str:
    if env.is_mac:
        return env.h("Library", "Application Support", "zoxide", "db.zo")
    return os.path.join(env.data_home, "zoxide", "db.zo")


def nvim_state(env: Env) -> str:
    return os.path.join(env.state_home, "nvim")


def fish_history(env: Env) -> str:
    return os.path.join(env.data_home, "fish", "fish_history")


def brew_prefixes(env: Env) -> list[str]:
    if env.is_mac:
        return ["/opt/homebrew", "/usr/local"]
    return ["/home/linuxbrew/.linuxbrew", env.h(".linuxbrew"), env.h(".brew"), env.h("homebrew"),
            env.h("goinfre", ".brew"), env.h("sgoinfre", ".brew")]


def system_package_logs(env: Env) -> list[tuple[str, str]]:
    """World-readable package-manager logs (install history). Read-only; never requires sudo."""
    if not env.is_linux:
        return []
    out = [("pacman", "/var/log/pacman.log")]
    for p in ("/var/log/apt/history.log", "/var/log/dpkg.log", "/var/log/dnf.log", "/var/log/zypp/history"):
        out.append((p.split("/")[3], p))
    return out


def walk_prune_top(env: Env) -> set[str]:
    """Top-level home directories never walked by repository / document discovery."""
    common = {".Trash", ".cache", ".npm", ".rustup", ".cargo", ".gradle", ".m2", ".nuget", ".conda", ".pyenv", ".nvm",
              ".bun", ".deno", ".orbstack", ".colima", ".lima", ".docker", ".gnupg", ".ssh", ".kube", "go",
              "about-me-data", "learning-engine-data", "learning-engine-collection", "Movies", "Music", "Pictures", "Videos",
              "snap", ".var", ".mozilla", ".steam", ".wine", "goinfre", "sgoinfre", "OrbStack"}
    if env.is_mac:
        common |= {"Library", "Applications"}
    return common


def agent_locations(env: Env) -> dict[str, list[str]]:
    a = env.app_support
    return {
        "Gemini CLI": [env.h(".gemini")],
        "Cursor": [env.h(".cursor"), os.path.join(a, "Cursor")],
        "GitHub Copilot": [os.path.join(env.config_home, "github-copilot"),
                           os.path.join(a, "Code", "User", "globalStorage", "github.copilot-chat")],
        "Windsurf / Codeium": [env.h(".codeium"), env.h(".windsurf"), os.path.join(a, "Windsurf")],
        "Aider": [env.h(".aider.chat.history.md"), env.h(".aider.input.history"), env.h(".aider")],
        "OpenCode": [os.path.join(env.data_home, "opencode"), os.path.join(env.config_home, "opencode"), env.h(".opencode")],
        "Continue": [env.h(".continue")],
        "Cline / Roo Code": [os.path.join(a, "Code", "User", "globalStorage", "saoudrizwan.claude-dev"),
                             os.path.join(a, "Code", "User", "globalStorage", "rooveterinaryinc.roo-cline")],
        "Ollama": [env.h(".ollama")],
        "LM Studio": [env.h(".lmstudio"), env.h(".cache", "lm-studio")],
        "Claude Desktop": [os.path.join(a, "Claude")],
        "ChatGPT Desktop": [os.path.join(a, "com.openai.chat")] if env.is_mac else [],
        "Amp": [os.path.join(env.config_home, "amp"), env.h(".amp")],
        "Goose": [os.path.join(env.config_home, "goose"), os.path.join(env.data_home, "goose")],
    }
