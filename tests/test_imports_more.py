"""Claude Code archives, GitHub exports, documents, Takeout HTML, data-root naming — fictitious data only."""
import gzip
import io
import json
import os
import struct
import tarfile
import tempfile
import unittest
import zipfile
from unittest import mock

from collector import config
from collector.imports.claude_code import classify_transcript, import_claude_code
from collector.imports.documents import appledouble_xattrs, import_documents
from collector.imports.github import detect, import_github
from collector.imports.google_takeout import import_takeout, parse_activity_html, parse_html_date

FAKE_TOKEN = "ghp_" + "c" * 36
S1 = "11111111-1111-4111-8111-111111111111"
S2 = "22222222-2222-4222-8222-222222222222"


def _raw_text(base):
    out = ""
    for dp, _, fns in os.walk(os.path.join(base, "raw")):
        for fn in fns:
            with open(os.path.join(dp, fn), encoding="utf-8") as f:
                out += f.read()
    return out


def _json(path):
    with open(path) as f:
        return json.load(f)


def _first(path):
    with open(path) as f:
        return json.loads(f.readline())


def _lines(*recs):
    return ("\n".join(json.dumps(r) for r in recs) + "\n").encode()


def _session(sid, prompt, extra_assistant=0):
    recs = [{"type": "user", "sessionId": sid, "timestamp": "2024-02-01T10:00:00Z", "cwd": "/work/proj",
             "message": {"role": "user", "content": prompt}},
            {"type": "assistant", "sessionId": sid, "timestamp": "2024-02-01T10:00:05Z",
             "message": {"id": "m1", "model": "claude-test", "content": [{"type": "tool_use", "name": "Bash"}],
                         "usage": {"input_tokens": 3, "output_tokens": 4}}},
            {"type": "user", "sessionId": sid, "timestamp": "2024-02-01T10:00:06Z",
             "message": {"role": "user", "content": [{"type": "tool_result", "content": "TOOL_OUTPUT_TEXT"}]}}]
    for i in range(extra_assistant):
        recs.append({"type": "assistant", "sessionId": sid, "timestamp": "2024-02-02T10:00:00Z",
                     "message": {"id": f"x{i}", "model": "claude-test", "content": []}})
    return _lines(*recs)


def _tar(path, files: dict):
    with tarfile.open(path, "w:gz") as t:
        for name, data in files.items():
            ti = tarfile.TarInfo(name)
            ti.size = len(data)
            ti.mtime = 1700000000
            t.addfile(ti, io.BytesIO(data))


class ClaudeArchiveTests(unittest.TestCase):
    def test_classify(self):
        self.assertEqual(classify_transcript(f"./-p/{S1}.jsonl"), ("main_session", "-p", S1))
        self.assertEqual(classify_transcript(f"-p/{S1}/subagents/agent-ab.jsonl"), ("subagent", "-p", S1))
        self.assertEqual(classify_transcript(f"-p/{S1}/subagents/workflows/wf_1/agent-ab.jsonl"), ("subagent", "-p", S1))
        self.assertIsNone(classify_transcript(f"-p/{S1}/subagents/workflows/wf_1/journal.jsonl"))
        self.assertIsNone(classify_transcript("history.jsonl"))
        self.assertIsNone(classify_transcript(f"-p/{S1}/tool-results/x.txt"))

    def test_import_archive_and_folder(self):
        tmp = tempfile.mkdtemp()
        tp = os.path.join(tmp, "old-claude.tar.gz")
        _tar(tp, {f"./-old-proj/{S1}.jsonl": _session(S1, "please fix the parser " + FAKE_TOKEN),
                  f"./-old-proj/{S1}/subagents/workflows/wf_1/agent-aa.jsonl": _session(S1, "sub prompt"),
                  f"./-old-proj/{S1}/subagents/workflows/wf_1/journal.jsonl": b"{}\n",
                  f"./-old-proj/{S2}.jsonl": _session(S2, "short")})
        folder = os.path.join(tmp, "copy", "-old-proj")
        os.makedirs(folder)
        with open(os.path.join(folder, f"{S2}.jsonl"), "wb") as f:   # same session, longer copy -> wins
            f.write(_session(S2, "short", extra_assistant=2))
        with open(tp, "rb") as f:
            before = f.read()
        root = os.path.join(tmp, "data")
        s = import_claude_code([tp, os.path.join(tmp, "copy")], root, "old-machine")
        with open(tp, "rb") as f:
            self.assertEqual(f.read(), before)
        self.assertEqual(s["sessions"]["main_sessions"], 2)
        self.assertEqual(s["sessions"]["subagent_transcripts"], 1)
        self.assertEqual(s["sessions"]["user_prompts"], 2)
        self.assertEqual(s["sessions"]["assistant_messages"], 1 + 1 + 3)
        self.assertEqual(s["redactions"], {"github_token": 1})
        base = s["data_dir"]
        self.assertTrue(base.endswith(os.path.join("imports", "claude-code", "old-machine")))
        self.assertTrue(os.path.exists(os.path.join(base, "restricted", "native", "old-claude.tar.gz")))
        self.assertFalse(os.path.exists(os.path.join(base, "restricted", "native", "copy")))  # folders not copied
        raw = _raw_text(base)
        self.assertNotIn(FAKE_TOKEN, raw)
        self.assertNotIn("TOOL_OUTPUT_TEXT", raw)
        self.assertIn("please fix the parser", raw)  # prompts kept (high-risk artefact)
        risk = {a["path"]: a["privacy_risk"] for a in _json(os.path.join(base, "manifest.json"))["artefacts"]}
        self.assertEqual(risk["raw/claude-code/user_prompts.jsonl"], "high")
        # re-run with nothing new (the archive is found again in restricted/native): nothing rewritten
        s2 = import_claude_code([os.path.join(tmp, "copy")], root, "old-machine")
        self.assertEqual(s2["sessions"], s["sessions"])
        st = {a["path"]: a["write_status"] for a in _json(os.path.join(base, "manifest.json"))["artefacts"]}
        self.assertEqual(st.pop("restricted/native/old-claude.tar.gz"), "retained_from_previous_run")
        self.assertEqual(set(st.values()), {"unchanged"})

    def test_bad_label_and_dry_run(self):
        tmp = tempfile.mkdtemp()
        with self.assertRaises(ValueError):
            import_claude_code([tmp], os.path.join(tmp, "d"), "../escape")
        s = import_claude_code([tmp], os.path.join(tmp, "d"), "empty", dry_run=True)
        self.assertFalse(os.path.exists(os.path.join(tmp, "d")))
        self.assertTrue(any("no Claude Code transcript" in w for w in s["warnings"]))


class GitHubTests(unittest.TestCase):
    def test_import(self):
        tmp = tempfile.mkdtemp()
        commits = [{"sha": "a" * 40, "url": "https://api.github.com/repos/org/tool/commits/" + "a" * 40,
                    "commit": {"message": "fix: parse flags " + FAKE_TOKEN + "\n\nlong body",
                               "author": {"name": "N", "email": "n@example.org", "date": "2024-01-02T03:04:05Z"},
                               "committer": {"date": "2024-01-02T03:04:05Z"}, "verification": {"verified": True}},
                    "author": {"login": "someone"}, "parents": [{}]}]
        prs = {"fetched_at": "2024-02-01T00:00:00Z", "source": "gh", "prs": [
            {"number": 7, "url": "https://github.com/org/tool/pull/7", "title": "Add flag", "state": "MERGED",
             "body": "PR_BODY_TEXT", "createdAt": "2024-01-03T00:00:00Z", "mergedAt": "2024-01-04T00:00:00Z",
             "author": {"login": "someone"}, "mergedBy": {"login": "maintainer"}, "headRefName": "flag",
             "files": [{"path": "a.rs", "additions": 10, "deletions": 2}], "commits": [{"authors": [{"login": "someone"}]}],
             "comments": [{"body": "COMMENT_TEXT"}], "reviews": [{"state": "APPROVED", "body": "LGTM_TEXT"}],
             "closingIssuesReferences": []}]}
        log = [{"@timestamp": 1704067200000, "_document_id": "d1", "action": "repo.create", "actor": "someone",
                "repo": "someone/new", "visibility": "private", "user_agent": "UA_TEXT", "hashed_token": "HASH_TEXT"},
               {"@timestamp": 1704070800000, "_document_id": "d2", "action": "user.login", "actor": "someone",
                "user_agent": "UA_TEXT"},
               {"@timestamp": 1704074400000, "_document_id": "d3", "action": "repo.access", "repo": "someone/new",
                "previous_visibility": "private", "visibility": "public"}]
        paths = {}
        for name, obj in (("c.json", commits), ("p.json", prs)):
            paths[name] = os.path.join(tmp, name)
            with open(paths[name], "w") as f:
                json.dump(obj, f)
        paths["log"] = os.path.join(tmp, "log.json.gz")
        with gzip.open(paths["log"], "wt") as f:
            f.write("\n".join(json.dumps(r) for r in log) + "\n")
        paths["x"] = os.path.join(tmp, "other.json")
        with open(paths["x"], "w") as f:
            json.dump({"hello": 1}, f)
        self.assertEqual(detect(commits), "commits")
        self.assertEqual(detect(prs), "pull_requests")
        self.assertEqual(detect(log), "security_log")
        s = import_github(list(paths.values()), os.path.join(tmp, "d"), "someone")
        self.assertEqual((s["commits"], s["pull_requests"], s["security_log_events"], s["repo_events"]), (1, 1, 3, 2))
        self.assertEqual(s["commits_by_repo"], {"org/tool": 1})
        self.assertTrue(any("other.json" in w for w in s["warnings"]))
        raw = _raw_text(s["data_dir"])
        for leaked in (FAKE_TOKEN, "PR_BODY_TEXT", "COMMENT_TEXT", "LGTM_TEXT", "UA_TEXT", "HASH_TEXT", "long body",
                       "n@example.org"):
            self.assertNotIn(leaked, raw)
        pr = _first(os.path.join(s["data_dir"], "raw", "github", "pull_requests.jsonl"))
        self.assertEqual((pr["additions"], pr["deletions"], pr["reviews"], pr["merged_by"]), (10, 2, 1, "maintainer"))
        self.assertFalse(os.path.exists(os.path.join(s["data_dir"], "restricted", "native", "other.json")))


def _appledouble(xattrs: dict) -> bytes:
    """Minimal AppleDouble file with an extended-attributes block (layout used by macOS tar --mac-metadata)."""
    head = b"\x00\x05\x16\x07" + b"\x00\x02\x00\x00" + b"Mac OS X        " + struct.pack(">H", 2)
    entries_at = len(head) + 2 * 12
    finfo_off = entries_at
    attr_hdr = finfo_off + 32 + 2
    names = list(xattrs)
    table = b""
    pos = attr_hdr + 36
    for n in names:
        pos += (11 + len(n) + 1 + 3) & ~3
    data_start = pos
    blobs, off = b"", data_start
    for n in names:
        e = struct.pack(">IIHB", off, len(xattrs[n]), 0, len(n) + 1) + n.encode() + b"\x00"
        table += e + b"\x00" * (((len(e) + 3) & ~3) - len(e))
        blobs += xattrs[n]
        off += len(xattrs[n])
    attrs = b"ATTR" + b"\x00" * 4 + struct.pack(">III", off, data_start, len(blobs)) + b"\x00" * 12 + struct.pack(
        ">HH", 0, len(names))
    body = b"\x00" * 32 + b"\x00\x00" + attrs + table + blobs
    entries = struct.pack(">III", 9, finfo_off, len(body)) + struct.pack(">III", 2, finfo_off + len(body), 0)
    return head + entries + body


class DocumentTests(unittest.TestCase):
    def test_tar_with_mac_metadata(self):
        tmp = tempfile.mkdtemp()
        q = b"0083;65a0f000;sharingd;"
        ad = _appledouble({"com.apple.quarantine": q, "com.apple.lastuseddate#PS": b"\x01" * 16})
        self.assertEqual(sorted(appledouble_xattrs(ad)), ["com.apple.lastuseddate#PS", "com.apple.quarantine"])
        tp = os.path.join(tmp, "ideas.tar")
        _tar(tp, {"ideas/plan.md": b"# Project plan\n\nSECRET_PLAN_BODY " + FAKE_TOKEN.encode() + b"\n",
                  "ideas/._plan.md": ad, "ideas/.DS_Store": b"\x00\x00"})
        s = import_documents([tp], os.path.join(tmp, "d"), "ideas")
        self.assertEqual((s["documents"], s["text_documents"], s["copied"]), (1, 1, 1))
        self.assertEqual(s["quarantine_agents"], {"sharingd": 1})
        row = _first(os.path.join(s["data_dir"], "raw", "documents", "inventory.jsonl"))
        self.assertEqual(row["title"], "Project plan")
        self.assertEqual(row["macos_metadata"]["quarantine"], {"time": "2024-01-12T07:53:36Z", "agent": "sharingd"})
        self.assertEqual(row["mtime_recorded"], "2023-11-14T22:13:20Z")
        self.assertNotIn("SECRET_PLAN_BODY", _raw_text(s["data_dir"]))
        with open(os.path.join(s["data_dir"], "restricted", "documents", "ideas.tar", "ideas", "plan.md"), "rb") as f:
            self.assertIn(b"SECRET_PLAN_BODY", f.read())  # byte-exact copy, restricted only


WATCH_HTML = (
    '<html><body><div class="outer-cell mdl-cell"><div class="mdl-grid"><div class="header-cell mdl-cell">'
    '<p class="mdl-typography--title">YouTube<br></p></div>'
    '<div class="content-cell mdl-cell mdl-cell--6-col mdl-typography--body-1">Vous avez regardé\xa0'
    '<a href="https://www.youtube.com/watch?v=K1">Writing a kernel in Rust</a><br>'
    '<a href="https://www.youtube.com/channel/C1">Kernel Channel</a><br>7 nov. 2024, 16:40:44 CET<br></div>'
    '<div class="content-cell mdl-cell mdl-cell--6-col mdl-typography--body-1 mdl-typography--text-right"></div>'
    '<div class="content-cell mdl-cell mdl-cell--12-col mdl-typography--caption"><b>Produits\xa0:</b><br>&emsp;YouTube<br>'
    '</div></div></div>'
    '<div class="outer-cell mdl-cell"><div class="mdl-grid"><div class="header-cell mdl-cell">'
    '<p class="mdl-typography--title">YouTube<br></p></div>'
    '<div class="content-cell mdl-cell mdl-cell--6-col mdl-typography--body-1">Vous avez regardé\xa0'
    '<a href="https://www.youtube.com/watch?v=AD">Promo</a><br>8 nov. 2024, 10:00:00 CET<br></div>'
    '<div class="content-cell mdl-cell mdl-cell--12-col mdl-typography--caption"><b>Produits\xa0:</b><br>&emsp;YouTube<br>'
    '<b>Informations détaillées\xa0:</b><br>&emsp;Des annonces Google<br></div></div></div>'
    '<div class="outer-cell mdl-cell"><div class="mdl-grid"><div class="header-cell mdl-cell">'
    '<p class="mdl-typography--title">YouTube<br></p></div>'
    '<div class="content-cell mdl-cell mdl-cell--6-col mdl-typography--body-1">Vous avez consulté\xa0'
    '<a href="https://www.youtube.com/post/P1">a community post</a><br>9 nov. 2024, 10:00:00 CET<br></div>'
    '</div></div></body></html>')
SEARCH_HTML = (
    '<div class="outer-cell mdl-cell"><div class="mdl-grid">'
    '<div class="content-cell mdl-cell mdl-cell--6-col mdl-typography--body-1">Vous avez recherché\xa0'
    '<a href="https://www.youtube.com/results?search_query=ebpf+tracing">ebpf tracing</a><br>'
    '3 nov. 2024, 15:37:59 CET<br></div></div></div>')
GEMINI_HTML = (
    '<div class="outer-cell mdl-cell"><div class="mdl-grid"><div class="header-cell mdl-cell">'
    '<p class="mdl-typography--title">Applications Gemini<br></p></div>'
    '<div class="content-cell mdl-cell mdl-cell--6-col mdl-typography--body-1">Prompt\xa0: explain my error ' + FAKE_TOKEN +
    '<br>second line<br>16 juil. 2024, 18:58:00 CET<br><p>ANSWER_TEXT</p></div>'
    '<div class="content-cell mdl-cell mdl-cell--12-col mdl-typography--caption"><b>Produits\xa0:</b><br>'
    '&emsp;Applications Gemini<br></div></div></div>')


class TakeoutHtmlTests(unittest.TestCase):
    def test_dates(self):
        self.assertEqual(parse_html_date("7 nov. 2024, 16:40:44 CET")[0].isoformat(), "2024-11-07T15:40:44+00:00")
        self.assertEqual(parse_html_date("Nov 7, 2024, 4:40:44 PM PST")[0].isoformat(), "2024-11-08T00:40:44+00:00")
        self.assertEqual(parse_html_date("7 août 2024, 06:00:00 CEST")[0].isoformat(), "2024-08-07T04:00:00+00:00")
        self.assertEqual(parse_html_date("7 nov. 2024, 16:40:44 XYZ"), (None, "XYZ"))
        self.assertEqual(parse_html_date("not a date"), (None, None))

    def test_parse_watch(self):
        recs = parse_activity_html(WATCH_HTML.encode(), "youtube_watch")
        self.assertEqual([(r["action"], r["is_ad"]) for r in recs], [("watched", False), ("watched", True), ("viewed", False)])
        self.assertEqual((recs[0]["title"], recs[0]["channel"], recs[0]["video_id"]), ("Writing a kernel in Rust",
                                                                                      "Kernel Channel", "K1"))
        self.assertEqual(recs[0]["products"], ["YouTube"])

    def test_import_html_takeout(self):
        tmp = tempfile.mkdtemp()
        zp = os.path.join(tmp, "takeout-html.zip")
        with zipfile.ZipFile(zp, "w") as z:
            z.writestr("Takeout/YouTube et YouTube Music/historique/watch-history.html", WATCH_HTML)
            z.writestr("Takeout/YouTube et YouTube Music/historique/Historique des recherches.html", SEARCH_HTML)
            z.writestr("Takeout/Mon activité/Applications Gemini/MonActivité.html", GEMINI_HTML)  # NFD names
            z.writestr("Takeout/Mon activité/Applications Gemini/Some_Document.html", "<html>attachment</html>")
        s = import_takeout([zp], os.path.join(tmp, "d"), "someone@example.org")
        yt = s["youtube"]
        self.assertEqual((yt["watch_user"], yt["watch_ads_excluded"], yt["posts_viewed"], yt["watch_technical"]), (1, 1, 1, 1))
        self.assertEqual((yt["search_user"], yt["search_technical"]), (1, 1))
        self.assertEqual(s["my_activity"]["Applications Gemini"]["user"], 1)
        self.assertTrue(any("labelled CET" in w for w in s["warnings"]))   # July date printed as CET
        self.assertFalse(any("HTML" in w and "re-export" in w for w in s["warnings"]))
        raw = _raw_text(s["data_dir"])
        self.assertNotIn(FAKE_TOKEN, raw)
        self.assertNotIn("ANSWER_TEXT", raw)
        self.assertIn("explain my error", raw)
        g = _first(os.path.join(s["data_dir"], "raw", "my_activity", "applications-gemini.prompts.jsonl"))
        self.assertEqual((g["time"], g["has_safe_html_answer"]), ("2024-07-16T17:58:00Z", True))
        self.assertIn("second line", g["title"])


class DataRootNameTests(unittest.TestCase):
    def test_default_data_root(self):
        home = tempfile.mkdtemp()
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ABOUT_ME_DATA_ROOT", None)
            os.environ.pop("LE_DATA_ROOT", None)
            self.assertEqual(config.default_data_root(home), os.path.join(home, "about-me-data"))
            os.mkdir(os.path.join(home, "learning-engine-data"))
            self.assertEqual(config.default_data_root(home), os.path.join(home, "learning-engine-data"))  # legacy kept
            os.mkdir(os.path.join(home, "about-me-data"))
            self.assertEqual(config.default_data_root(home), os.path.join(home, "about-me-data"))
            os.environ["LE_DATA_ROOT"] = "/legacy/env"
            self.assertEqual(config.default_data_root(home), "/legacy/env")
            os.environ["ABOUT_ME_DATA_ROOT"] = "/new/env"
            self.assertEqual(config.default_data_root(home), "/new/env")


if __name__ == "__main__":
    unittest.main()
