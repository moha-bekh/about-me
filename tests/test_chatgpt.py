"""ChatGPT export importer — fictitious export only."""
import json
import os
import tempfile
import unittest
import zipfile

from collector.imports.chatgpt import import_chatgpt

FAKE_TOKEN = "ghp_" + "b" * 36


def _node(nid, parent, role, text, t, ctype="text", model=None):
    return {"id": nid, "parent": parent, "message": {
        "id": nid, "author": {"role": role}, "create_time": t, "content": {"content_type": ctype, "parts": [text]},
        "metadata": {"model_slug": model} if model else {}}}


def _export(path):
    mapping = {
        "root": {"id": "root", "parent": None, "message": None},
        "u1": _node("u1", "root", "user", "How do I use mmap? token " + FAKE_TOKEN, 1704103200),
        "a1": _node("a1", "u1", "assistant", "SECRET_ANSWER_TEXT", 1704103205, model="gpt-test"),
        "a1b": _node("a1b", "u1", "assistant", "abandoned regeneration", 1704103210, model="gpt-test"),
        "u2": _node("u2", "a1", "user", "and munmap?", 1704189600),
        "a2": _node("a2", "u2", "assistant", "reasoning", 1704189601, ctype="thoughts", model="gpt-test"),
    }
    conv = [{"conversation_id": "c1", "id": "c1", "title": "mmap help", "create_time": 1704103200, "update_time": 1704189601,
             "current_node": "a2", "default_model_slug": "gpt-test", "is_archived": False, "is_study_mode": False,
             "mapping": mapping}]
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("conversations.json", json.dumps(conv))
        z.writestr("user.json", json.dumps({"email": "someone@example.org", "birth_year": 1990}))
        z.writestr("library_files.json", json.dumps([{"file_extension": "pdf", "deleted_at": None}]))
        z.writestr("shared_conversations.json", "[]")
        z.writestr("file_0001.dat", b"\x89PNG fake")


class ChatGPTTests(unittest.TestCase):
    def test_split_conversation_files(self):
        tmp = tempfile.mkdtemp()
        zp = os.path.join(tmp, "split.zip")
        _export(zp)
        with zipfile.ZipFile(zp) as z:
            conv = json.loads(z.read("conversations.json"))
        c2 = dict(conv[0], conversation_id="c2", id="c2")
        zp2 = os.path.join(tmp, "split2.zip")
        with zipfile.ZipFile(zp2, "w") as z:
            z.writestr("conversations-000.json", json.dumps(conv))
            z.writestr("conversations-001.json", json.dumps([c2]))
        s = import_chatgpt([zp2], os.path.join(tmp, "d"), "x@example.org")
        self.assertEqual(s["conversations"], 2)
        self.assertEqual(s["warnings"], [])

    def test_import(self):
        tmp = tempfile.mkdtemp()
        zp = os.path.join(tmp, "export.zip")
        _export(zp)
        root = os.path.join(tmp, "data")
        s = import_chatgpt([zp], root, "someone@example.org", dry_run=True)
        self.assertFalse(os.path.exists(root))
        s = import_chatgpt([zp], root, "someone@example.org")
        self.assertEqual(s["conversations"], 1)
        self.assertEqual(s["user_messages"], 2)
        self.assertEqual(s["assistant_messages"], 2)            # abandoned branch not counted
        self.assertEqual(s["conversations_with_branches"], 1)
        self.assertEqual(s["reasoning_messages"], 1)
        self.assertEqual(s["user_activity"]["distinct_active_days"], 2)
        raw = ""
        for dp, _, fns in os.walk(os.path.join(s["data_dir"], "raw")):
            for fn in fns:
                raw += open(os.path.join(dp, fn)).read()
        self.assertNotIn(FAKE_TOKEN, raw)
        self.assertNotIn("SECRET_ANSWER_TEXT", raw)             # assistant answers stay restricted
        self.assertNotIn("someone@example.org", raw)
        self.assertNotIn("1990", raw)
        self.assertIn("munmap", raw)
        restricted = open(os.path.join(s["data_dir"], "restricted", "parsed", "messages.all.jsonl")).read()
        self.assertIn("abandoned regeneration", restricted)
        self.assertEqual(os.stat(s["data_dir"]).st_mode & 0o077, 0)
        s2 = import_chatgpt([zp], root, "someone@example.org")
        m = json.load(open(os.path.join(s["data_dir"], "manifest.json")))
        self.assertTrue(all(a["write_status"] == "unchanged" for a in m["artefacts"]))


if __name__ == "__main__":
    unittest.main()
