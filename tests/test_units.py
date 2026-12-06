"""Unit tests on pure functions (no filesystem outside temp dirs)."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from collector import common, platform_env  # noqa: E402
from collector.adapters import browsers, devtools, git_repos, shells  # noqa: E402
from tests.helpers import FAKE_AWS, FAKE_GH_TOKEN  # noqa: E402


class TestTimestamps(unittest.TestCase):
    def test_epochs(self):
        for v in (1704880800, 1704880800000, 1704880800000000, 1704880800000000000):
            self.assertEqual(common.norm_ts(v).year, 2024)

    def test_iso_variants(self):
        self.assertEqual(common.norm_ts("2024-02-01T09:00:00.1234567Z").microsecond, 123456)
        self.assertEqual(common.norm_ts("2024-02-01T09:00:00Z").hour, 9)
        self.assertEqual(common.norm_ts("2024-02-01 09:00:00+01:00").utcoffset().total_seconds(), 3600)
        self.assertIsNone(common.norm_ts("not a date"))
        self.assertIsNone(common.norm_ts(12))
        self.assertIsNone(common.norm_ts(True))

    def test_activity(self):
        a = common.Activity()
        a.add(common.norm_ts("2023-10-05T00:00:00Z"))
        a.add(common.norm_ts("2024-01-05T00:00:00Z"))
        a.add(None)
        a.add(common.norm_ts("2099-01-01T00:00:00Z"))
        d = a.to_dict()
        self.assertEqual((d["timestamped_records"], d["records_without_timestamp"], d["incoherent_timestamps"]), (2, 1, 1))
        self.assertEqual(d["records_before_period_start"], 1)


class TestRedaction(unittest.TestCase):
    def test_tokens(self):
        c = {}
        out = common.redact_text(f"x {FAKE_GH_TOKEN} y {FAKE_AWS} {'https://u' + ':p4ss@host/x'} Bearer {'b' * 25}", c)
        self.assertNotIn(FAKE_GH_TOKEN, out)
        self.assertNotIn(FAKE_AWS, out)
        self.assertNotIn("p4ss", out)
        self.assertGreaterEqual(sum(c.values()), 4)

    def test_assignment_and_private_key(self):
        pk = "-----BEGIN RSA " + "PRIVATE KEY-----\nabc\n-----END RSA " + "PRIVATE KEY-----"
        out = common.redact_text(f"API_KEY=abc123def456ghi\n{pk}")
        self.assertNotIn("abc123def456ghi", out)
        self.assertNotIn("\nabc\n", out)

    def test_no_false_positive_on_plain_code(self):
        s = "let token = get_token();\npassword: string"
        self.assertEqual(common.redact_text(s), s)

    def test_redact_obj(self):
        c = {}
        o = common.redact_obj({"a": [f"t={FAKE_GH_TOKEN}"], "n": 3}, c)
        self.assertNotIn(FAKE_GH_TOKEN, o["a"][0])
        self.assertEqual(o["n"], 3)


class TestPlacement(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()

    def tearDown(self):
        self._td.cleanup()

    def test_idempotent_append_update(self):
        d = self._td.name
        dest = os.path.join(d, "x", "f.jsonl")
        self.assertEqual(common.place_bytes(b"a\n", dest)[0], "new")
        self.assertEqual(common.place_bytes(b"a\n", dest)[0], "unchanged")
        self.assertEqual(common.place_bytes(b"a\nb\n", dest)[0], "appended")
        self.assertFalse(os.path.exists(os.path.join(d, "x", "_previous")))
        self.assertEqual(common.place_bytes(b"z\n", dest)[0], "updated")
        prev = os.listdir(os.path.join(d, "x", "_previous"))
        self.assertEqual(len(prev), 1)
        for i in range(6):
            common.place_bytes(f"v{i}\n".encode(), dest)
        self.assertEqual(len(os.listdir(os.path.join(d, "x", "_previous"))), common.PREVIOUS_KEEP)
        self.assertEqual(oct(os.stat(dest).st_mode & 0o777), "0o600")

    def test_place_copy_is_read_only_on_source(self):
        d = self._td.name
        src = os.path.join(d, "src.txt")
        with open(src, "w") as f:
            f.write("hello")
        st = os.stat(src)
        sha = common.sha256_file(src)
        common.place_copy(src, os.path.join(d, "out", "c.txt"), sha)
        self.assertEqual(os.stat(src).st_mtime_ns, st.st_mtime_ns)
        self.assertEqual(common.sha256_file(src), sha)


class TestShells(unittest.TestCase):
    def test_zsh_extended_and_multiline(self):
        data = b": 1704880800:0;git status\n: 1704880900:2;for i in 1 2\\\ndo echo $i\\\ndone\nplain cmd\n"
        e = shells.parse_zsh(data)
        self.assertEqual(len(e), 3)
        self.assertEqual(e[0][0], 1704880800)
        self.assertIn("done", e[1][2])
        self.assertIsNone(e[2][0])

    def test_unmetafy(self):
        # 0x83 escapes a byte b as (0x83, b ^ 0x20)
        self.assertEqual(shells.zsh_unmetafy(bytes([0x61, 0x83, 0xA3])), bytes([0x61, 0x83]))

    def test_bash_fish(self):
        self.assertEqual(shells.parse_bash(b"#1704880800\nmake\nls\n")[0], (1704880800, None, "make"))
        f = shells.parse_fish(b"- cmd: cargo test\n  when: 1704880800\n- cmd: ls\n  when: 1704880801\n")
        self.assertEqual(f[0][0], 1704880800)
        self.assertEqual(f[1][2], "ls")

    def test_categories(self):
        self.assertIn("rust", shells.categorize("cargo build --release"))
        self.assertIn("git", shells.categorize("git push origin main"))
        self.assertIn("deployment", shells.categorize("git push origin main"))
        self.assertEqual(shells.program_of("sudo FOO=1 /usr/bin/make re"), "make")


class TestBrowsersAndUrls(unittest.TestCase):
    def test_domain_class(self):
        self.assertEqual(browsers.domain_class("doc.rust-lang.org"), "rust_docs")
        self.assertEqual(browsers.domain_class("foo.stackexchange.com"), "qa")
        self.assertEqual(browsers.domain_class("localhost"), "local_dev")
        self.assertEqual(browsers.domain_class("docs.unknownlib.io"), "other_docs_subdomain")
        self.assertIsNone(browsers.domain_class("www.shopping-example.com"))
        browsers.EXTRA_DOMAINS.update({"niche.example": "performance"})
        try:
            self.assertEqual(browsers.domain_class("docs.niche.example"), "performance")
        finally:
            browsers.EXTRA_DOMAINS.clear()

    def test_clean_url(self):
        u = browsers.clean_url("https://user" + ":pw@github.com/x?code=abc&state=q&tab=readme#access_token=zzz")
        self.assertNotIn("pw", u)
        self.assertNotIn("code=", u)
        self.assertNotIn("access_token", u)
        self.assertIn("tab=readme", u)

    def test_git_command_error_names_subcommand_and_repo(self):
        d = tempfile.mkdtemp(prefix="le-notrepo-")
        common.ERRORS.items.clear()
        try:
            self.assertIsNone(git_repos.git(d, "symbolic-ref", "-q", "--short", "HEAD"))
            e = common.ERRORS.items[-1]
            self.assertIn("git symbolic-ref", e["error"])   # subcommand visible, -c pairs dropped
            self.assertNotIn("core.fsmonitor", e["error"])
            self.assertEqual(e["path"], d)                   # repository recorded in the path field
        finally:
            common.ERRORS.items.clear()
            os.rmdir(d)

    def test_run_quiet_rc_returns_stdout_without_warning(self):
        common.ERRORS.items.clear()
        out = common.run([sys.executable, "-c", "print('none'); raise SystemExit(1)"], quiet_rc=(1,))
        self.assertEqual(out.strip(), "none")
        self.assertEqual(common.ERRORS.items, [])
        self.assertIsNone(common.run([sys.executable, "-c", "raise SystemExit(2)"], quiet_rc=(1,)))
        self.assertEqual(len(common.ERRORS.items), 1)     # other codes are still reported
        common.ERRORS.items.clear()

    def test_git_sanitize(self):
        self.assertEqual(git_repos.sanitize_url("https://tok" + ":x-oauth@github.com/a/b.git"), "https://github.com/a/b.git")
        self.assertEqual(git_repos.lang_of("src/x.bpf.c"), "eBPF C")
        self.assertEqual(git_repos.lang_of("Makefile"), "Makefile")


class TestDevtoolsParsers(unittest.TestCase):
    def test_pacman(self):
        rows = devtools.parse_pacman_log("[2024-01-02T10:11:12+0100] [ALPM] installed rustup (1.26.0-3)\n"
                                         "[2024-01-02T10:11:13+0100] [PACMAN] Running 'pacman -S rustup'\n")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["package"], "rustup")
        self.assertTrue(rows[0]["ts"].startswith("2024-01-02T09:11:12"))

    def test_apt(self):
        rows = devtools.parse_apt_history("Start-Date: 2024-01-02  10:00:00\nCommandline: apt install gdb\n"
                                          "Install: gdb:amd64 (12.1), libfoo:amd64 (1.0)\nEnd-Date: 2024-01-02  10:00:05\n")
        self.assertEqual(rows[0]["commandline"], "apt install gdb")


class TestPlatform(unittest.TestCase):
    def test_linux_paths(self):
        env = platform_env.detect(home="/tmp/fakehome", system="Linux")
        self.assertTrue(env.is_linux)
        self.assertEqual(platform_env.zed_dir(env), os.path.realpath("/tmp/fakehome") + "/.local/share/zed")
        self.assertIn(os.path.realpath("/tmp/fakehome") + "/.mozilla/firefox", platform_env.firefox_profile_roots(env))
        self.assertTrue(platform_env.chromium_roots(env)["Google Chrome"].endswith(".config/google-chrome"))
        self.assertIsNone(platform_env.safari_dir(env))

    def test_firefox_xdg_profile_root_and_discover_labels(self):
        # Firefox >= 147 puts new Linux profiles under ~/.config/mozilla/firefox (XDG)
        from collector.cli import discover_locations
        env = platform_env.detect(home="/tmp/fakehome", system="Linux")
        home = os.path.realpath("/tmp/fakehome")
        self.assertIn(home + "/.config/mozilla/firefox", platform_env.firefox_profile_roots(env))
        browsers_loc = discover_locations(env)["browsers"]
        ff = {k: v for k, v in browsers_loc.items() if k.startswith("Firefox")}
        self.assertEqual(sorted(ff.values()), sorted(platform_env.firefox_profile_roots(env)))  # no label collision
        self.assertIn("Firefox (~/.config/mozilla/firefox)", ff)
        self.assertFalse(any("fakehome" in k for k in ff))  # labels never carry the user/home name

    def test_macos_paths(self):
        env = platform_env.detect(home="/tmp/fakehome", system="Darwin")
        self.assertTrue(platform_env.zed_dir(env).endswith("Library/Application Support/Zed"))
        self.assertTrue(platform_env.zoxide_db(env).endswith("Library/Application Support/zoxide/db.zo"))
        self.assertIn("Library", platform_env.walk_prune_top(env))

    def test_machine_id_derivation_is_stable(self):
        from collector.machine import derive_id
        self.assertEqual(derive_id("abc"), derive_id("abc"))
        self.assertNotEqual(derive_id("abc"), derive_id("abd"))
        self.assertRegex(derive_id("abc"), r"^m-[0-9a-f]{20}$")


if __name__ == "__main__":
    unittest.main()
