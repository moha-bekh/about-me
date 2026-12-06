"""Source adapters. Each adapter is independent: it locates its data through platform_env (per OS),
must tolerate absent sources (status "not_found"), and never writes outside the data directory.

REGISTRY entries: (name, module group, function, platforms). `platforms` = OS names the adapter applies to.
"""
from . import ai, browsers, devtools, docs, editors, git_repos, shells

ALL = ("darwin", "linux")

REGISTRY = [
    ("claude-code", "ai", ai.collect_claude, ALL),
    ("codex", "ai", ai.collect_codex, ALL),
    ("zed-agent", "ai", ai.collect_zed_ai, ALL),
    ("other-agents", "ai", ai.detect_other_agents, ALL),
    ("git", "git", git_repos.collect_git, ALL),
    ("shells", "shells", shells.collect_shells, ALL),
    ("firefox", "browsers", browsers.collect_firefox, ALL),
    ("chromium", "browsers", browsers.collect_chromium, ALL),
    ("safari", "browsers", browsers.collect_safari, ("darwin",)),
    ("editors", "editors", editors.collect_editors, ALL),
    ("devtools", "devtools", devtools.collect_devtools, ALL),
    ("documents", "docs", None, ALL),          # needs repository roots: wired in runner
    ("archives", "docs", docs.collect_archives, ALL),
]
GROUPS = sorted({g for _, g, _, _ in REGISTRY})
