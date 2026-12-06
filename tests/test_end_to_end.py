"""End-to-end: full collect on a FICTITIOUS home (Linux layout), then verify / idempotence / export / audit."""
import json
import os
import shutil
import sys
import tarfile
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from collector import common, platform_env  # noqa: E402
from collector.adapters import devtools  # noqa: E402
from collector.export import build_export  # noqa: E402
from collector.runner import run_collect  # noqa: E402
from collector.verify import verify_dir  # noqa: E402
from tests.helpers import FAKE_EMAIL, FAKE_GH_TOKEN, make_home, make_repo, w  # noqa: E402


def tree_hashes(root):
    out = {}
    for dp, dns, fns in os.walk(root):
        for fn in fns:
            p = os.path.join(dp, fn)
            if not os.path.islink(p):
                st = os.stat(p)
                out[p] = (common.sha256_file(p), st.st_mtime_ns, st.st_size)
    return out


class EndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.home = make_home()
        cls.repo = make_repo(cls.home)
        cls.data_root = tempfile.mkdtemp(prefix="le-data-")
        w(os.path.join(cls.data_root, "config.json"), json.dumps({
            "excluded_paths": ["thirdparty"], "high_sensitivity_paths": ["private"]}))
        cls.pacman = w(os.path.join(cls.home, "fake-pacman.log"), "[2024-01-02T10:11:12+0100] [ALPM] installed gdb (14.1-1)\n")
        cls._saved = {k: os.environ.get(k) for k in ("LE_MACHINE_ID", "HOME", "GIT_CONFIG_GLOBAL", "GIT_CONFIG_NOSYSTEM")}
        os.environ["LE_MACHINE_ID"] = "m-test0000000000000000"
        for k, v in (("HOME", cls.home), ("GIT_CONFIG_GLOBAL", os.path.join(cls.home, ".gitconfig")), ("GIT_CONFIG_NOSYSTEM", "1")):
            common.SAFE_ENV[k] = v
        cls._orig_inv, cls._orig_logs = devtools.collect_inventory, devtools.system_package_logs
        devtools.collect_inventory = lambda ctx: None          # host tool inventory is not fixture data
        devtools.system_package_logs = lambda env: [("pacman", cls.pacman)]
        cls.before = tree_hashes(cls.home)
        cls.env = platform_env.detect(home=cls.home, system="Linux")
        cls.s1 = run_collect(cls.env, cls.data_root, dry_run=False, quiet=True)
        cls.out = cls.s1["data_dir"]

    def test_20_import_backup(self):
        from collector.runner import run_backup
        bk = tempfile.mkdtemp(prefix="le-backup-")
        try:
            shutil.copy(os.path.join(self.home, ".gitconfig"), os.path.join(bk, ".gitconfig"))
            make_repo(bk, "old/proj")
            w(os.path.join(bk, "notes", "roadmap.md"), "# Roadmap\n- learn rust\n")
            w(os.path.join(bk, "secret-stuff", "plan.md"), "# Private\n")
            before = tree_hashes(bk)
            s = run_backup(self.env, self.data_root, bk, "test-bk", high=["secret-stuff"], quiet=True)
            self.assertEqual(tree_hashes(bk), before)  # backup untouched
            out = s["data_dir"]
            self.assertTrue(out.endswith(os.path.join("imports", "backups", "test-bk")))
            self.assertEqual(s["errors"], 0)
            srcs = {d["key"]: d for d in json.load(open(os.path.join(out, "inventory", "sources.json")))["sources"]}
            g = srcs["git/repositories"]
            self.assertEqual(g["record_count"], 3)
            self.assertEqual(g["metrics"]["commits_attributed_to_user"], 2)  # Bob's commit is not the user's
            self.assertTrue(os.path.exists(os.path.join(out, "restricted", "documentation", "notes", "roadmap.md")))
            self.assertFalse(os.path.exists(os.path.join(out, "restricted", "documentation", "secret-stuff", "plan.md")))
            self.assertFalse(any(fn.endswith((".rs", ".c")) for _, _, fns in os.walk(out) for fn in fns))  # no source code
            from collector.verify import verify_dir
            self.assertTrue(verify_dir(out)["ok"])
            s2 = run_backup(self.env, self.data_root, bk, "test-bk", high=["secret-stuff"], quiet=True)
            self.assertEqual(s2["errors"], 0)
            with self.assertRaises(ValueError):
                run_backup(self.env, self.data_root, bk, "../escape", quiet=True)
        finally:
            shutil.rmtree(bk, ignore_errors=True)

    @classmethod
    def tearDownClass(cls):
        devtools.collect_inventory, devtools.system_package_logs = cls._orig_inv, cls._orig_logs
        for k, v in cls._saved.items():
            if v is None:
                os.environ.pop(k, None)
        common.SAFE_ENV.pop("GIT_CONFIG_GLOBAL", None)
        common.SAFE_ENV.pop("GIT_CONFIG_NOSYSTEM", None)
        common.SAFE_ENV["HOME"] = os.path.expanduser("~")
        shutil.rmtree(cls.home, ignore_errors=True)
        shutil.rmtree(cls.data_root, ignore_errors=True)

    def load(self, rel):
        with open(os.path.join(self.out, rel)) as f:
            return json.load(f)

    def test_01_sources_untouched(self):
        self.assertEqual(tree_hashes(self.home), self.before)

    def test_02_layout_and_permissions(self):
        self.assertTrue(self.out.startswith(self.data_root))
        for rel in ("machine.json", "manifest.json", "checksums.sha256", "inventory/sources.json", "inventory/coverage.json",
                    "inventory/repositories.json", "inventory/files.jsonl", "inventory/errors.jsonl",
                    "reports/SUMMARY.md", "reports/COLLECTION_REPORT.md", "reports/DATA_QUALITY.md",
                    "reports/PRIVACY_REPORT.md", "reports/NEXT_STEPS.md", ".gitignore"):
            self.assertTrue(os.path.exists(os.path.join(self.out, rel)), rel)
        self.assertTrue(verify_dir(self.out)["ok"], verify_dir(self.out))
        self.assertEqual(self.load("machine.json")["schema_version"].split(".")[0], "1")

    def test_03_ai_metrics(self):
        src = {s["key"]: s for s in self.load("inventory/sources.json")["sources"]}
        cl = src["claude-code/projects"]["metrics"]["sessions"]
        self.assertEqual(cl["main_sessions"], 1)
        self.assertEqual(cl["subagent_transcripts"], 1)
        self.assertEqual(cl["user_prompts"], 1)          # tool_result, meta and slash command excluded
        self.assertEqual(cl["assistant_messages"], 1)     # streamed chunks deduplicated
        self.assertEqual(src["claude-code/projects"]["metrics"]["token_usage_sum"]["output_tokens"], 7)
        cx = src["codex/sessions"]["metrics"]["sessions"]
        self.assertEqual((cx["sessions"], cx["user_messages"], cx["tool_calls"]), (1, 1, 1))
        self.assertEqual(src["codex/auth.json"]["status"], "excluded")

    def test_04_redaction(self):
        raw = os.path.join(self.out, "raw", "ai-agents", "claude-code", "projects", "-home-alice-proj", "s1.jsonl")
        with open(raw) as f:
            self.assertNotIn(FAKE_GH_TOKEN, f.read())
        native = os.path.join(self.out, "restricted", "native", "ai-agents", "claude-code", "projects", "-home-alice-proj", "s1.jsonl")
        with open(native) as f:
            self.assertIn(FAKE_GH_TOKEN, f.read())
        with open(os.path.join(self.out, "raw", "shells", "zsh_zsh_history.redacted.txt")) as f:
            self.assertNotIn("A" * 30, f.read())

    def test_05_git(self):
        r = self.load("inventory/repositories.json")
        repo = [x for x in r["repositories"] if x["rel"] == "dev/proj"][0]
        self.assertEqual((repo["commits_extracted"], repo["commits_by_user"], repo["commits_by_others"]), (3, 2, 1))
        self.assertEqual(repo["user_commits_with_ai_coauthor_trailer"], 1)
        self.assertIn("Rust", repo["languages_by_tracked_files"])
        ident = {i["author_email"]: i["match"] for i in r["identities"]}
        self.assertTrue(ident[FAKE_EMAIL].startswith("confirmed"))
        self.assertFalse(os.path.exists(os.path.join(self.out, "raw", "git", "dev__proj", "main.rs")))  # no source code

    def test_06_browsers(self):
        with open(os.path.join(self.out, "raw", "browsers", "firefox_abcd.default-release.technical_visits.jsonl")) as f:
            rows = [json.loads(l) for l in f]
        urls = " ".join(r["url"] for r in rows)
        self.assertIn("doc.rust-lang.org", urls)
        self.assertNotIn("shopping-example", urls)       # non-technical visits not exported
        self.assertNotIn("SECRETCODE", urls)
        self.assertNotIn("claude.ai", urls)              # AI chats aggregated only
        src = {s["key"]: s for s in self.load("inventory/sources.json")["sources"]}
        self.assertEqual(src["browser/firefox/abcd.default-release"]["metrics"]["visits_marked_synced_from_other_devices"], 1)
        self.assertEqual(src["browser/chromium/Default"]["metrics"]["technical_visits_exported"], 1)
        self.assertTrue(os.path.exists(os.path.join(self.out, "restricted", "native", "browsers", "firefox",
                                                    "abcd.default-release", "places.sqlite")))

    def test_07_docs_and_exclusions(self):
        with open(os.path.join(self.out, "inventory", "files.jsonl")) as f:
            files = [json.loads(l) for l in f]
        paths = {f["path"]: f for f in files}
        self.assertFalse(any("/thirdparty/" in p for p in paths))                    # excluded_paths: never walked
        self.assertFalse(any("/.ssh/" in p for p in paths))
        self.assertFalse(any("shell-snapshots" in p for p in paths))
        contract = [f for p, f in paths.items() if p.endswith("contrat-travail.md")][0]
        self.assertEqual(contract["status"], "metadata_only_high_sensitivity")
        self.assertIsNone(contract.get("title"))
        self.assertTrue(os.path.exists(os.path.join(self.out, "restricted", "documentation", "notes", "rust.md")))
        self.assertFalse(os.path.exists(os.path.join(self.out, "raw", "documentation", "notes", "rust.md")))

    def test_08_pacman(self):
        with open(os.path.join(self.out, "raw", "development-tools", "pacman_history.jsonl")) as f:
            self.assertEqual(json.loads(f.readline())["package"], "gdb")

    def test_09_idempotent_and_incremental(self):
        s2 = run_collect(self.env, self.data_root, dry_run=False, quiet=True)
        man = self.load("manifest.json")
        statuses = {a["write_status"] for a in man["artefacts"]}
        self.assertTrue(statuses <= {"unchanged", "retained_from_previous_run"}, statuses)
        self.assertEqual(s2["artefacts_written_this_run"], 0)   # nothing rewritten on an identical re-run
        self.assertEqual(s2["artefacts_total"], len(man["artefacts"]))
        hist = os.path.join(self.home, ".claude", "history.jsonl")
        with open(hist, "a") as f:
            f.write(json.dumps({"display": "second", "timestamp": 1704880900000}) + "\n")
        run_collect(self.env, self.data_root, dry_run=False, quiet=True)
        man = {a["path"]: a for a in self.load("manifest.json")["artefacts"]}
        self.assertEqual(man["raw/ai-agents/claude-code/history.jsonl"]["write_status"], "appended")
        self.assertTrue(verify_dir(self.out)["ok"])
        self.assertEqual(s2["machine_id"], self.s1["machine_id"])
        type(self).before = tree_hashes(self.home)

    def test_10_export_policy(self):
        r = build_export(self.out, {"export_approved_sources": []})
        with tarfile.open(r["archive"]) as t:
            names = t.getnames()
            em = json.load(t.extractfile([n for n in names if n.endswith("export_manifest.json")][0]))
            machine = json.load(t.extractfile([n for n in names if n.endswith("/machine.json")][0]))
            contents = {m.name: t.extractfile(m).read() for m in t.getmembers() if m.isfile()}
        self.assertFalse(any("/restricted/" in n for n in names))
        self.assertFalse(any("ai-agents/claude-code/projects" in n for n in names))   # high risk: needs review
        self.assertTrue(any("technical_visits" in n for n in names))
        self.assertTrue(machine["home"].startswith("h:"))
        self.assertEqual([n for n, b in contents.items() if self.home.encode() in b], [])
        self.assertEqual([n for n, b in contents.items() if FAKE_GH_TOKEN.encode() in b], [])
        self.assertTrue(any(e["reason"].startswith("privacy risk") for e in em["excluded"]))
        r2 = build_export(self.out, {"export_approved_sources": ["claude-code/projects"]})
        with tarfile.open(r2["archive"]) as t:
            self.assertTrue(any("ai-agents/claude-code/projects" in n for n in t.getnames()))

    def test_11_verify_detects_tampering(self):
        p = os.path.join(self.out, "raw", "shells", "zsh_zsh_history.redacted.txt")
        with open(p, "a") as f:
            f.write("tamper\n")
        try:
            r = verify_dir(self.out)
            self.assertFalse(r["ok"])
            self.assertIn("raw/shells/zsh_zsh_history.redacted.txt", r["checksums"]["mismatch"])
        finally:
            with open(p, "rb") as f:
                data = f.read()
            with open(p, "wb") as f:
                f.write(data[:-len(b"tamper\n")])

    def test_11b_partial_run_keeps_inventory(self):
        n_before = len(self.load("inventory/sources.json")["sources"])
        cov_before = set(self.load("inventory/coverage.json")["sources"])
        run_collect(self.env, self.data_root, dry_run=False, only={"shells"}, quiet=True)
        doc = self.load("inventory/sources.json")
        self.assertTrue(doc["partial_run"])
        self.assertEqual(len(doc["sources"]), n_before)
        self.assertEqual(set(self.load("inventory/coverage.json")["sources"]), cov_before)
        self.assertTrue(self.load("inventory/repositories.json")["repositories"])
        self.assertTrue(verify_dir(self.out)["ok"])

    def test_11c_reports_mention_tcc_only_when_a_source_is_blocked(self):
        # Linux fixture: nothing is OS-protected, so no macOS TCC claim in the reports
        for rep in ("DATA_QUALITY.md", "NEXT_STEPS.md"):
            with open(os.path.join(self.out, "reports", rep)) as f:
                self.assertNotIn("TCC", f.read(), rep)

    def test_12_dry_run_copies_nothing(self):
        s = run_collect(self.env, self.data_root, dry_run=True, quiet=True)
        self.assertEqual(s["artefacts_written_this_run"], 0)
        self.assertFalse(os.path.exists(os.path.join(s["data_dir"], "raw")))
        self.assertFalse(os.path.exists(os.path.join(s["data_dir"], "restricted")))


class AbsentSources(unittest.TestCase):
    def test_empty_home(self):
        home = tempfile.mkdtemp(prefix="le-empty-")
        root = tempfile.mkdtemp(prefix="le-data-")
        os.environ["LE_MACHINE_ID"] = "m-empty000000000000000"
        orig = devtools.collect_inventory
        devtools.collect_inventory = lambda ctx: None
        try:
            for system in ("Linux", "Darwin"):
                s = run_collect(platform_env.detect(home=home, system=system), root, dry_run=False, quiet=True)
                with open(os.path.join(s["data_dir"], "inventory", "errors.jsonl")) as f:
                    adapter_crashes = [json.loads(l) for l in f if '"adapter"' in l]
                self.assertEqual(adapter_crashes, [])
                self.assertTrue(verify_dir(s["data_dir"])["ok"])
        finally:
            devtools.collect_inventory = orig
            shutil.rmtree(home, ignore_errors=True)
            shutil.rmtree(root, ignore_errors=True)


class FirefoxXdgProfile(unittest.TestCase):
    def test_xdg_only_profile_is_collected(self):
        from tests.helpers import make_places
        home = tempfile.mkdtemp(prefix="le-ffxdg-")
        root = tempfile.mkdtemp(prefix="le-data-")
        saved = os.environ.get("LE_MACHINE_ID")
        os.environ["LE_MACHINE_ID"] = "m-ffxdg0000000000000000"
        try:
            prof = os.path.join(home, ".config", "mozilla", "firefox", "wxyz.default-release")
            os.makedirs(prof)
            make_places(os.path.join(prof, "places.sqlite"))
            s = run_collect(platform_env.detect(home=home, system="Linux"), root, dry_run=False,
                            only={"firefox"}, quiet=True)
            with open(os.path.join(s["data_dir"], "inventory", "sources.json")) as f:
                src = {x["key"]: x for x in json.load(f)["sources"]}
            self.assertEqual(src["browser/firefox/wxyz.default-release"]["status"], "collected")
            self.assertNotIn("browser/firefox", src)  # not reported as not_found
            self.assertTrue(verify_dir(s["data_dir"])["ok"])
        finally:
            if saved is None:
                os.environ.pop("LE_MACHINE_ID", None)
            else:
                os.environ["LE_MACHINE_ID"] = saved
            shutil.rmtree(home, ignore_errors=True)
            shutil.rmtree(root, ignore_errors=True)


class GitExpectedReturnCodes(unittest.TestCase):
    """Detached HEAD, repository without commits and bare repository are normal states: no warnings."""
    def test_no_warnings_for_normal_repo_states(self):
        import subprocess
        home = make_home()
        root = tempfile.mkdtemp(prefix="le-data-")
        saved_id = os.environ.get("LE_MACHINE_ID")
        saved_env = {k: common.SAFE_ENV.get(k) for k in ("HOME", "GIT_CONFIG_GLOBAL", "GIT_CONFIG_NOSYSTEM")}
        os.environ["LE_MACHINE_ID"] = "m-gitrc0000000000000000"
        genv = dict(os.environ, HOME=home, GIT_CONFIG_GLOBAL=os.path.join(home, ".gitconfig"), GIT_CONFIG_NOSYSTEM="1")
        for k in ("HOME", "GIT_CONFIG_GLOBAL", "GIT_CONFIG_NOSYSTEM"):
            common.SAFE_ENV[k] = genv[k]
        try:
            repo = make_repo(home, "dev/detached")
            subprocess.run(["git", "-C", repo, "checkout", "-q", "--detach"], env=genv, check=True)
            os.makedirs(os.path.join(home, "dev", "empty"))
            subprocess.run(["git", "-C", os.path.join(home, "dev", "empty"), "init", "-q"], env=genv, check=True)
            subprocess.run(["git", "clone", "-q", "--bare", repo, os.path.join(home, "dev", "bare.git")], env=genv, check=True)
            s = run_collect(platform_env.detect(home=home, system="Linux"), root, dry_run=False, only={"git"}, quiet=True)
            with open(os.path.join(s["data_dir"], "inventory", "errors.jsonl")) as f:
                git_warnings = [json.loads(l) for l in f if json.loads(l)["source_id"] == "git"]
            self.assertEqual(git_warnings, [])
            with open(os.path.join(s["data_dir"], "inventory", "repositories.json")) as f:
                repos = {os.path.basename(r["path"]): r for r in json.load(f)["repositories"]}
            self.assertIsNone(repos["detached"]["head_branch"])
            self.assertIsNotNone(repos["detached"]["head_commit"])
            self.assertIsNone(repos["empty"]["head_commit"])
            self.assertEqual(repos["bare.git"]["kind"], "bare")
            self.assertIsNone(repos["bare.git"]["uncommitted_tracked_changes"])
        finally:
            for k, v in saved_env.items():
                if v is None:
                    common.SAFE_ENV.pop(k, None)
                else:
                    common.SAFE_ENV[k] = v
            if saved_id is None:
                os.environ.pop("LE_MACHINE_ID", None)
            else:
                os.environ["LE_MACHINE_ID"] = saved_id
            shutil.rmtree(home, ignore_errors=True)
            shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
