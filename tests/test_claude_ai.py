"""claude.ai export importer — fictitious export only."""
import json
import os
import tempfile
import unittest
import zipfile

from collector.imports.claude_ai import import_claude_ai

FAKE_TOKEN = "ghp_" + "c" * 36
ROOT = "00000000-0000-4000-8000-000000000000"


def _msg(uid, parent, sender, text, t, extra=()):
    content = [{"type": "text", "text": text}] + list(extra)
    return {"uuid": uid, "text": text, "content": content, "sender": sender, "created_at": t, "updated_at": t,
            "attachments": [], "files": [], "parent_message_uuid": parent}


def _export(dirpath):
    msgs = [
        _msg("h1", ROOT, "human", "How does sched_ext load a BPF scheduler? " + FAKE_TOKEN, "2026-01-02T10:00:00Z"),
        _msg("a1", "h1", "assistant", "SECRET_ANSWER_TEXT", "2026-01-02T10:00:05Z",
             [{"type": "thinking", "thinking": "SECRET_THOUGHT"}, {"type": "tool_use", "name": "web_search", "input": {}}]),
        _msg("a1b", "h1", "assistant", "abandoned regeneration", "2026-01-02T09:59:59Z"),
        _msg("h2", "a1", "human", "and the fallback to EEVDF?", "2026-01-03T08:00:00Z"),
        _msg("a2", "h2", "assistant", "answer two", "2026-01-03T08:00:04Z"),
    ]
    conv = [{"uuid": "c1", "name": "sched_ext question", "summary": "", "created_at": "2026-01-02T10:00:00Z",
             "updated_at": "2026-01-03T08:00:04Z", "account": {"uuid": "acc"}, "chat_messages": msgs}]
    zc = os.path.join(dirpath, "conversations-000.zip")
    with zipfile.ZipFile(zc, "w") as z:
        z.writestr("conversations.json", json.dumps(conv))
    zp = os.path.join(dirpath, "projects-000.zip")
    with zipfile.ZipFile(zp, "w") as z:
        z.writestr("projects/p1.json", json.dumps({"uuid": "p1", "name": "Private project", "created_at": "2026-01-01T00:00:00Z",
                                                   "updated_at": "2026-01-01T00:00:00Z", "docs": [{"x": 1}, {"x": 2}]}))
    zl = os.path.join(dirpath, "light_metadata-000.zip")
    with zipfile.ZipFile(zl, "w") as z:
        z.writestr("users.json", json.dumps([{"uuid": "u", "full_name": "Someone", "email_address": "someone@example.org"}]))
        z.writestr("login_history.json", json.dumps({"login_events": []}))
    return [zc, zp, zl]


def _read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


class ClaudeAITests(unittest.TestCase):
    def test_import(self):
        tmp = tempfile.mkdtemp()
        zips = _export(tmp)
        root = os.path.join(tmp, "data")
        s = import_claude_ai(zips, root, "someone@example.org")
        self.assertEqual(s["conversations"], 1)
        self.assertEqual(s["user_messages"], 2)
        self.assertEqual(s["assistant_messages"], 2)  # the abandoned regeneration is not on the displayed branch
        self.assertEqual(s["thinking_blocks"], 1)
        self.assertEqual(s["tool_uses"], 1)
        self.assertEqual(s["projects"], 1)
        self.assertEqual(s["project_documents"], 2)
        self.assertEqual(s["user_activity"]["first_activity"][:10], "2026-01-02")
        base = s["data_dir"]
        prompts = _read(os.path.join(base, "raw", "claude-ai", "user_prompts.jsonl"))
        self.assertIn("sched_ext", prompts)
        self.assertNotIn(FAKE_TOKEN, prompts)  # secret redacted
        raw = "".join(_read(os.path.join(dp, f)) for dp, _, fs in os.walk(os.path.join(base, "raw")) for f in fs)
        for leak in ("SECRET_ANSWER_TEXT", "SECRET_THOUGHT", "someone@example.org", "Private project"):
            self.assertNotIn(leak, raw)
        days = [json.loads(line) for line in _read(os.path.join(base, "raw", "claude-ai", "daily_counts.jsonl")).splitlines()]
        self.assertEqual([d["day"] for d in days], ["2026-01-02", "2026-01-03"])
        self.assertEqual(sum(d["user_messages"] for d in days), 2)
        restricted = _read(os.path.join(base, "restricted", "parsed", "messages.all.jsonl"))
        self.assertIn("abandoned regeneration", restricted)
        self.assertTrue(os.path.isfile(os.path.join(base, "restricted", "native", "light_metadata-000.zip")))

    def test_dry_run_writes_nothing(self):
        tmp = tempfile.mkdtemp()
        zips = _export(tmp)
        root = os.path.join(tmp, "data")
        s = import_claude_ai(zips, root, "someone@example.org", dry_run=True)
        self.assertEqual(s["conversations"], 1)
        self.assertFalse(os.path.exists(os.path.join(root, "imports")))

    def test_missing_conversations_warns(self):
        tmp = tempfile.mkdtemp()
        zips = _export(tmp)[1:]
        s = import_claude_ai(zips, os.path.join(tmp, "data"), "someone@example.org", dry_run=True)
        self.assertEqual(s["conversations"], 0)
        self.assertTrue(any("conversations" in w for w in s["warnings"]))


if __name__ == "__main__":
    unittest.main()
