"""Public-profile aggregates — fictitious data root only."""
import json
import os
import tempfile
import unittest

from collector.profile import build_profile, write_profile

SECRET = "PROMPT_TEXT_MUST_NOT_LEAK"


def _w(path, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        if isinstance(rows, list):
            f.write("\n".join(json.dumps(r) for r in rows) + "\n")
        else:
            json.dump(rows, f)


def _commit(h, date, path, added, user="confirmed", body=""):
    return {"hash": h, "author_date": date, "authored_by_user": user, "subject": "SUBJECT_" + h, "body": body,
            "files": [{"path": path, "added": added, "deleted": 1}], "lines_added": added, "lines_deleted": 1}


class ProfileTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        m = os.path.join(self.root, "m-test")
        _w(os.path.join(m, "manifest.json"), {"artefacts": []})
        repos = {"a": {"id": "a", "name": "tracer", "path": "/h/dev/tracer", "kind": "standard", "git_dir": "/h/dev/tracer/.git"},
                 "b": {"id": "b", "name": "tracer-wt", "path": "/h/dev/tracer-wt", "kind": "worktree",
                       "common_dir": "/h/dev/tracer/.git", "git_dir": "/h/dev/tracer/.git/worktrees/wt"},
                 "c": {"id": "c", "name": "lib", "path": "/h/dev/x/third_party/lib", "kind": "standard", "vendored": True},
                 "d": {"id": "d", "name": "secret-case", "path": "/h/secret-case", "kind": "standard"}}
        commits = {"a": [_commit("1", "2026-07-06T23:30:00+02:00", "src/main.rs", 10,
                                 body="Co-Authored-By: Claude <noreply@anthropic.com>"),
                         _commit("2", "2026-08-01T10:00:00+02:00", "src/gen.rs", 9000),      # generated: skipped
                         _commit("3", "2026-08-02T10:00:00+02:00", "a.py", 5, user="no")],   # someone else
                   "b": [_commit("1", "2026-07-06T23:30:00+02:00", "src/main.rs", 10)],      # same hash via worktree
                   "c": [_commit("9", "2026-07-07T10:00:00+02:00", "x.c", 3)],
                   "d": [_commit("8", "2026-07-08T10:00:00+02:00", "y.rs", 3)]}
        for rid, r in repos.items():
            _w(os.path.join(m, "raw", "git", rid, "repo.json"), r)
            _w(os.path.join(m, "raw", "git", rid, "commits.jsonl"), commits[rid])
        _w(os.path.join(m, "raw", "ai-agents", "claude-code", "_derived", "sessions_index.jsonl"),
           [{"kind": "main_session", "session_id": "s1", "user_prompts": 4, "first_activity": "2026-07-06T20:00:00Z",
             "models": {"claude-test": 3}, "tools": {"Bash": 2}, "tool_calls": 2, "title": SECRET}])
        imp = os.path.join(self.root, "imports", "claude-code", "old")
        _w(os.path.join(imp, "raw", "claude-code", "sessions_index.jsonl"),
           [{"kind": "main_session", "session_id": "s1", "user_prompts": 4, "first_activity": "2026-07-06T20:00:00Z"},
            {"kind": "main_session", "session_id": "s2", "user_prompts": 1, "first_activity": "2026-08-06T20:00:00Z"}])
        _w(os.path.join(imp, "raw", "claude-code", "user_prompts.jsonl"), [{"text": SECRET}])
        _w(os.path.join(m, "raw", "browsers", "ff.technical_visits.jsonl"),
           [{"visit_time": "2026-07-01T10:00:00Z", "domain": "man7.org", "class": "linux_docs", "url": "https://man7.org/" + SECRET},
            {"visit_time": "2026-07-01T11:00:00Z", "domain": "localhost", "class": "local_dev"}])
        self.cfg = {"identity_names": ["someone", "Some One"], "high_sensitivity_paths": ["secret-case"]}

    def test_aggregates(self):
        p = build_profile(self.root, self.cfg)
        t = p["totals"]
        self.assertEqual(t["commits"], 2)    # dedup by hash; others, vendored and sensitive repos excluded
        self.assertEqual(t["lines_added"], 10)
        self.assertEqual(t["lines_skipped_generated"], 9001)
        self.assertEqual(t["ai_coauthored_commits"], 1)
        self.assertEqual([x["name"] for x in p["projects"]], ["tracer"])   # worktree folded into its repository
        self.assertEqual(p["hidden_projects"], 1)
        self.assertEqual(p["rhythm"]["commits"][0][23], 1)     # Monday 23 h, author's local time
        self.assertEqual((t["claude_sessions"], t["claude_prompts"]), (2, 5))   # s1 counted once
        self.assertEqual([d["name"] for d in p["learning"]["doc_domains"]], ["man7.org"])
        self.assertEqual(p["person"], {"name": "Some One", "handle": "someone", "headline": None, "location": None, "links": {}})
        self.assertEqual(p["languages"][0]["name"], "Rust")

    def test_no_text_leaks_and_site_copy(self):
        site = os.path.join(self.root, "site-src")
        _w(os.path.join(site, "index.html"), {"x": 1})
        r = write_profile(self.root, self.cfg, site_src=site)
        with open(os.path.join(r["dir"], "profile.json")) as f:
            blob = f.read()
        for leaked in (SECRET, "SUBJECT_", "secret-case", "/h/dev", "man7.org/"):
            self.assertNotIn(leaked, blob)
        self.assertTrue(os.path.exists(os.path.join(r["site"], "profile.data.js")))
        self.assertEqual(os.stat(os.path.join(r["dir"], "profile.json")).st_mode & 0o077, 0)

    def test_content_file_replaces_the_example(self):
        site = os.path.join(self.root, "site-src")
        os.makedirs(site, exist_ok=True)
        with open(os.path.join(site, "content.js"), "w") as f:
            f.write("window.CONTENT = {example: true};")
        mine = os.path.join(self.root, "my-content.js")
        with open(mine, "w") as f:
            f.write("window.CONTENT = {mine: true};")
        r = write_profile(self.root, self.cfg, site_src=site, content=mine)
        with open(os.path.join(r["site"], "content.js")) as f:
            self.assertIn("mine", f.read())
        r = write_profile(self.root, self.cfg, site_src=site, content=os.path.join(self.root, "missing.js"))
        with open(os.path.join(r["site"], "content.js")) as f:
            self.assertIn("example", f.read())

    def test_content_template_is_usable(self):
        repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        tpl = os.path.join(repo, "content.example.js")
        with open(tpl, encoding="utf-8") as f:
            text = f.read()
        self.assertIn("window.CONTENT = {", text)
        for key in ("hide:", "devutils:", "projects:", "books:", 'group: "42"'):
            self.assertIn(key, text)
        site = os.path.join(self.root, "site-src")
        os.makedirs(site, exist_ok=True)
        with open(os.path.join(site, "content.js"), "w") as f:
            f.write("window.CONTENT = {example: true};")
        r = write_profile(self.root, self.cfg, site_src=site, content=tpl)
        with open(os.path.join(r["site"], "content.js"), encoding="utf-8") as f:
            self.assertEqual(f.read(), text)


if __name__ == "__main__":
    unittest.main()
