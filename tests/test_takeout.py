"""Google Takeout importer — fictitious archive only."""
import io
import json
import os
import tempfile
import unittest
import zipfile

from collector.imports.google_takeout import account_id, classify_member, import_takeout, is_technical


def _zip(path):
    watch = [
        {"header": "YouTube", "title": "Vous avez regardé Writing a tiny kernel in Rust",
         "titleUrl": "https://www.youtube.com/watch?v=AAA", "subtitles": [{"name": "Some Channel"}],
         "time": "2024-03-01T10:00:00.000Z", "products": ["YouTube"]},
        {"header": "YouTube", "title": "Vous avez regardé Recette de crêpes",
         "titleUrl": "https://www.youtube.com/watch?v=BBB", "subtitles": [{"name": "Cuisine"}],
         "time": "2024-03-02T10:00:00Z", "products": ["YouTube"]},
        {"header": "YouTube", "title": "Vous avez regardé Promo", "titleUrl": "https://www.youtube.com/watch?v=CCC",
         "time": "2024-03-02T11:00:00Z", "details": [{"name": "From Google Ads"}], "products": ["YouTube"]},
    ]
    search = [{"header": "YouTube", "title": "Vous avez recherché docker compose tutorial",
               "titleUrl": "https://www.youtube.com/results?search_query=docker+compose+tutorial",
               "time": "2024-03-03T09:00:00Z"},
              {"header": "YouTube", "title": "Vous avez recherché meteo", "time": "2024-03-03T09:05:00Z"}]
    gemini = [{"header": "Applications Gemini", "title": "Requête envoyée : explain my token ghp_" + "a" * 36,
               "time": "2024-04-01T08:00:00Z", "products": ["Applications Gemini"]}]
    subs = "ID des chaînes,URL des chaînes,Titres des chaînes\nX1,http://www.youtube.com/channel/X1,Low Level\nX2,http://www.youtube.com/channel/X2,Jardinage\n"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("Takeout/YouTube et YouTube Music/historique/watch-history.json", json.dumps(watch))
        z.writestr("Takeout/YouTube et YouTube Music/historique/Historique des recherches.json", json.dumps(search))
        z.writestr("Takeout/YouTube et YouTube Music/abonnements/abonnements.csv", subs)
        z.writestr("Takeout/YouTube et YouTube Music/messages/conversation_x.csv", "private,stuff\n")
        z.writestr("Takeout/Mon activité/Applications Gemini/MonActivité.json", json.dumps(gemini))
        z.writestr("Takeout/Mon activité/Recherche/MonActivité.html", "<html></html>")
        z.writestr("Takeout/Mon activité/Applications Gemini/attachment.html", "<html>doc</html>")


class TakeoutTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.zip = os.path.join(self.tmp, "takeout-test.zip")
        _zip(self.zip)
        self.root = os.path.join(self.tmp, "data")

    def test_classify_and_keywords(self):
        self.assertEqual(classify_member("Takeout/YouTube et YouTube Music/messages/a.csv"), "personal_not_parsed")
        self.assertTrue(is_technical("Writing a tiny kernel in Rust"))
        self.assertFalse(is_technical("Recette de crêpes"))
        self.assertFalse(is_technical("http://www.youtube.com/channel/X"))  # URLs never match
        self.assertNotEqual(account_id("a@example.org"), account_id("b@example.org"))

    def test_dry_run_writes_nothing(self):
        s = import_takeout([self.zip], self.root, "someone@example.org", dry_run=True)
        self.assertFalse(os.path.exists(self.root))
        self.assertEqual(s["youtube"]["watch_ads_excluded"], 1)

    def test_import(self):
        with open(self.zip, "rb") as f:
            before = f.read()
        s = import_takeout([self.zip], self.root, "someone@example.org")
        with open(self.zip, "rb") as f:
            self.assertEqual(f.read(), before)  # source untouched
        yt = s["youtube"]
        self.assertEqual((yt["watch_user"], yt["watch_technical"]), (2, 1))
        self.assertEqual((yt["search_user"], yt["search_technical"]), (2, 1))
        self.assertEqual((yt["subscriptions"], yt["subscriptions_technical"]), (2, 1))
        self.assertIn("Applications Gemini", s["my_activity"])
        self.assertTrue(any(w.startswith("Recherche: ") and "HTML" in w for w in s["warnings"]))
        self.assertFalse(any("Gemini" in w and "HTML" in w for w in s["warnings"]))  # JSON present: html = attachment
        base = s["data_dir"]
        self.assertEqual(os.stat(base).st_mode & 0o077, 0)
        self.assertTrue(os.path.exists(os.path.join(base, "restricted", "native", "takeout-test.zip")))
        raw = ""
        for dp, _, fns in os.walk(os.path.join(base, "raw")):
            for fn in fns:
                raw += open(os.path.join(dp, fn)).read()
        self.assertNotIn("crêpes", raw)        # non-technical titles stay out of raw/
        self.assertNotIn("ghp_" + "a" * 36, raw)  # secrets redacted
        self.assertNotIn("private,stuff", raw)
        self.assertNotIn("someone@example.org", raw)
        # idempotent
        s2 = import_takeout([self.zip], self.root, "someone@example.org")
        m = json.load(open(os.path.join(base, "manifest.json")))
        self.assertTrue(all(a["write_status"] == "unchanged" for a in m["artefacts"]))

    def test_second_archive_keeps_whole_account_view(self):
        import_takeout([self.zip], self.root, "someone@example.org")
        z2 = os.path.join(self.tmp, "takeout-second.zip")
        with zipfile.ZipFile(z2, "w") as z:
            z.writestr("Takeout/Mon activité/Recherche/MonActivité.json",
                       json.dumps([{"header": "Recherche", "title": "Vous avez recherché rust borrow checker",
                                    "time": "2024-05-01T08:00:00Z"}]))
        s = import_takeout([z2], self.root, "someone@example.org")
        self.assertEqual(s["archives"], 2)
        self.assertEqual(s["youtube"]["watch_user"], 2)          # earlier archive still counted
        self.assertIn("Recherche", s["my_activity"])
        self.assertTrue(os.path.exists(os.path.join(s["data_dir"], "raw", "my_activity", "recherche.technical.jsonl")))


if __name__ == "__main__":
    unittest.main()
