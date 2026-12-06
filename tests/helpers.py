"""Fixture builders. All data here is FICTITIOUS. Fake secrets are assembled at runtime so that the
source code itself never contains a string matching a secret pattern (keeps `audit-repo` clean)."""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import tempfile

FAKE_GH_TOKEN = "gh" + "p_" + "Z" * 36
FAKE_AWS = "AK" + "IA" + "ABCDEFGHIJKLMNOP"
FAKE_EMAIL = "dev.alice@example.org"
FAKE_NAME = "Alice Example"


def w(path, data, mode="w"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, mode) as f:
        f.write(data)
    return path


def make_home() -> str:
    home = tempfile.mkdtemp(prefix="le-home-")
    # git identity (fake global config)
    w(os.path.join(home, ".gitconfig"), f"[user]\n\tname = {FAKE_NAME}\n\temail = {FAKE_EMAIL}\n")
    # Claude Code transcript + history
    proj = os.path.join(home, ".claude", "projects", "-home-alice-proj")
    sess = [
        {"type": "user", "sessionId": "s1", "cwd": "/home/alice/proj", "timestamp": "2024-01-10T10:00:00.000Z",
         "message": {"role": "user", "content": "Explain the borrow checker"}},
        {"type": "assistant", "sessionId": "s1", "timestamp": "2024-01-10T10:00:05.123Z",
         "message": {"id": "m1", "model": "claude-test", "content": [{"type": "text", "text": "Sure"},
                                                                    {"type": "tool_use", "name": "Read", "input": {}}],
                     "usage": {"input_tokens": 10, "output_tokens": 5}}},
        {"type": "assistant", "sessionId": "s1", "timestamp": "2024-01-10T10:00:06Z",
         "message": {"id": "m1", "model": "claude-test", "content": [], "usage": {"input_tokens": 10, "output_tokens": 7}}},
        {"type": "user", "sessionId": "s1", "timestamp": "2024-01-10T10:00:07Z",
         "message": {"role": "user", "content": [{"type": "tool_result", "content": "token=" + FAKE_GH_TOKEN}]}},
        {"type": "user", "sessionId": "s1", "isMeta": True, "timestamp": "2024-01-10T10:00:08Z", "message": {"content": "meta"}},
        {"type": "user", "sessionId": "s1", "timestamp": "2024-01-10T10:01:00Z",
         "message": {"content": "<command-name>/clear</command-name>"}},
        {"type": "ai-title", "aiTitle": "Borrow checker", "sessionId": "s1"},
    ]
    w(os.path.join(proj, "s1.jsonl"), "\n".join(json.dumps(x) for x in sess) + "\n")
    w(os.path.join(proj, "s1", "subagents", "a1.jsonl"),
      json.dumps({"type": "user", "timestamp": "2024-01-10T10:02:00Z", "message": {"content": "sub task"}}) + "\n")
    w(os.path.join(home, ".claude", "history.jsonl"),
      json.dumps({"display": "hello", "timestamp": 1704880800000, "project": "/home/alice/proj"}) + "\n")
    w(os.path.join(home, ".claude", "shell-snapshots", "snap.sh"), "export SECRET=nope\n")
    # Codex rollout
    roll = [
        {"timestamp": "2024-02-01T09:00:00.1234567Z", "type": "session_meta", "payload": {"id": "c1", "cwd": "/home/alice/x", "cli_version": "0.0.1"}},
        {"timestamp": "2024-02-01T09:00:01Z", "type": "turn_context", "payload": {"model": "gpt-test"}},
        {"timestamp": "2024-02-01T09:00:02Z", "type": "response_item", "payload": {"type": "message", "role": "user",
                                                                                   "content": [{"type": "input_text", "text": "<environment_context>x"}]}},
        {"timestamp": "2024-02-01T09:00:03Z", "type": "response_item", "payload": {"type": "message", "role": "user",
                                                                                   "content": [{"type": "input_text", "text": "write a parser"}]}},
        {"timestamp": "2024-02-01T09:00:04Z", "type": "response_item", "payload": {"type": "function_call", "name": "shell"}},
        {"timestamp": "2024-02-01T09:00:05Z", "type": "response_item", "payload": {"type": "message", "role": "assistant", "content": []}},
    ]
    w(os.path.join(home, ".codex", "sessions", "2024", "02", "01", "rollout-c1.jsonl"), "\n".join(json.dumps(x) for x in roll) + "\n")
    w(os.path.join(home, ".codex", "history.jsonl"), json.dumps({"session_id": "c1", "ts": 1706778000, "text": "write a parser"}) + "\n")
    w(os.path.join(home, ".codex", "auth.json"), json.dumps({"token": "x"}))
    # shells
    w(os.path.join(home, ".zsh_history"), ": 1704880800:0;git status\n: 1704880900:3;cargo build --release\n"
                                          f": 1704881000:0;curl -H 'Authorization: Bearer {'A' * 30}' https://api.example.org\n")
    w(os.path.join(home, ".bash_history"), "#1704880800\nmake re\nls -la\n")
    # docs
    w(os.path.join(home, "notes", "rust.md"), "# Ownership notes\nbody\n")
    w(os.path.join(home, "notes", "LICENSE.md"), "MIT\n")
    w(os.path.join(home, "private", "contrat-travail.md"), "# Secret contract\n")
    w(os.path.join(home, "thirdparty", "backup.md"), "# someone else's data\n")
    # ssh key must never be read
    w(os.path.join(home, ".ssh", "id_ed25519"), "-----BEGIN OPENSSH " + "PRIVATE KEY-----\nfake\n-----END OPENSSH " + "PRIVATE KEY-----\n")
    # Firefox profile (Linux layout)
    prof = os.path.join(home, ".mozilla", "firefox", "abcd.default-release")
    os.makedirs(prof)
    make_places(os.path.join(prof, "places.sqlite"))
    # Chromium profile (Linux layout)
    cprof = os.path.join(home, ".config", "chromium", "Default")
    os.makedirs(cprof)
    make_chrome_history(os.path.join(cprof, "History"))
    return home


def make_places(path):
    c = sqlite3.connect(path)
    c.executescript("""
      CREATE TABLE moz_places (id INTEGER PRIMARY KEY, url TEXT, title TEXT, visit_count INTEGER);
      CREATE TABLE moz_historyvisits (id INTEGER PRIMARY KEY, place_id INTEGER, visit_date INTEGER, visit_type INTEGER, source INTEGER);
    """)
    rows = [(1, "https://doc.rust-lang.org/book/ch04-01.html", "Ownership", 3),
            (2, "https://www.shopping-example.com/cart?item=1", "Cart", 1),
            (3, "https://github.com/login/oauth?code=SECRETCODE&state=xyz&lang=en", "GitHub", 1),
            (4, "https://claude.ai/chat/123", "Chat", 2)]
    c.executemany("INSERT INTO moz_places VALUES (?,?,?,?)", rows)
    us = 1704880800 * 1_000_000
    c.executemany("INSERT INTO moz_historyvisits (place_id, visit_date, visit_type, source) VALUES (?,?,?,?)",
                  [(1, us, 1, 0), (2, us + 1, 1, 0), (3, us + 2, 1, 4), (4, us + 3, 1, 0), (4, us + 4, 1, 0)])
    c.commit()
    c.close()


def make_chrome_history(path):
    c = sqlite3.connect(path)
    c.executescript("""
      CREATE TABLE urls (id INTEGER PRIMARY KEY, url TEXT, title TEXT, visit_count INTEGER, last_visit_time INTEGER);
      CREATE TABLE visits (id INTEGER PRIMARY KEY, url INTEGER, visit_time INTEGER, transition INTEGER);
    """)
    c.execute("INSERT INTO urls VALUES (1,'https://stackoverflow.com/questions/1','Q',1,0)")
    c.execute("INSERT INTO urls VALUES (2,'https://news-example.com/','News',1,0)")
    t = (1704880800 + 11644473600) * 1_000_000
    c.execute("INSERT INTO visits (url, visit_time, transition) VALUES (1, ?, 805306368)", (t,))
    c.execute("INSERT INTO visits (url, visit_time, transition) VALUES (2, ?, 1)", (t + 5,))
    c.commit()
    c.close()


def git(repo, *args, env=None):
    # auto-maintenance disabled: a detached background `git maintenance` would mutate the fixture mid-test
    subprocess.run(["git", "-c", "maintenance.auto=false", "-c", "gc.auto=0", "-C", repo, *args],
                   check=True, capture_output=True, env=env)


def make_repo(home, rel="dev/proj"):
    repo = os.path.join(home, rel)
    os.makedirs(repo)
    env = dict(os.environ, HOME=home, GIT_CONFIG_GLOBAL=os.path.join(home, ".gitconfig"), GIT_CONFIG_NOSYSTEM="1")
    git(repo, "init", "-q", "-b", "main", env=env)
    w(os.path.join(repo, "main.rs"), "fn main() {}\n")
    git(repo, "add", ".", env=env)
    git(repo, "commit", "-q", "-m", "init", env=dict(env, GIT_AUTHOR_DATE="2024-03-01T10:00:00Z", GIT_COMMITTER_DATE="2024-03-01T10:00:00Z"))
    w(os.path.join(repo, "lib.c"), "int x;\n")
    git(repo, "add", ".", env=env)
    git(repo, "commit", "-q", "-m", "add c\n\nCo-Authored-By: Claude <noreply@anthropic.com>",
        env=dict(env, GIT_AUTHOR_NAME="Bob Other", GIT_AUTHOR_EMAIL="bob@example.net",
                 GIT_AUTHOR_DATE="2024-03-02T10:00:00Z", GIT_COMMITTER_DATE="2024-03-02T10:00:00Z"))
    w(os.path.join(repo, "lib.c"), "int x;\nint y;\n")
    git(repo, "commit", "-q", "-am", "more\n\nCo-Authored-By: Claude <noreply@anthropic.com>",
        env=dict(env, GIT_AUTHOR_DATE="2024-04-02T10:00:00Z", GIT_COMMITTER_DATE="2024-04-02T10:00:00Z"))
    return repo
