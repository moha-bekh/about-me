"""42 attendance importer — fictitious data only."""
import json
import os
import tempfile
import unittest

from collector.imports.school42 import import_42_attendance, iso_duration_s


class School42Tests(unittest.TestCase):
    def test_duration(self):
        self.assertEqual(iso_duration_s("PT1H2M3S"), 3723)
        self.assertEqual(iso_duration_s("P1DT1H"), 90000)
        self.assertIsNone(iso_duration_s("P6M1DT3H"))  # months are ambiguous: never guessed
        self.assertEqual(iso_duration_s("PT0S"), 0)

    def test_import(self):
        tmp = tempfile.mkdtemp()
        p = os.path.join(tmp, "me.json")
        data = {"daily": [{"date": "2024-01-10", "day": "Wednesday", "total_attendance": "PT5H", "total_on_site_attendance": "PT5H",
                           "total_off_site_attendance": "PT0S"},
                          {"date": "2024-01-11", "day": "Thursday", "total_attendance": "PT1H", "total_on_site_attendance": "PT1H",
                           "total_off_site_attendance": "PT0S"}],
                "monthly": [{"month": "2024-01", "total_attendance": "PT7H"}],
                "entries": [{"source": "badge", "begin_at": "2024-01-10T09:00:00+01:00", "end_at": "2024-01-10T13:00:00+01:00"},
                            {"source": "badge", "begin_at": "2024-01-10T23:00:00+01:00", "end_at": "2024-01-11T01:00:00+01:00"},
                            {"source": "badge", "begin_at": "2024-01-10T09:00:00+01:00", "end_at": "2024-01-10T13:00:00+01:00"},
                            {"source": "badge2", "begin_at": "2024-01-10T12:00:00+01:00", "end_at": "2024-01-10T13:00:00+01:00"}]}
        with open(p, "w") as f:
            json.dump(data, f)
        s = import_42_attendance([p], os.path.join(tmp, "d"), "login-test")
        self.assertEqual(s["sessions"], 3)                     # exact duplicate removed
        self.assertEqual(s["overlapping_sessions_merged"], 1)  # badge2 overlaps: not double counted
        self.assertEqual(s["sessions_crossing_midnight"], 1)
        self.assertEqual(s["days_with_presence"], 2)
        self.assertEqual(s["hours_total_from_sessions"], 6.0)
        self.assertEqual(s["days_mismatching_api"], 0)         # 4h+1h on the 10th, 1h on the 11th
        raw = open(os.path.join(s["data_dir"], "raw", "42", "daily.jsonl")).read()
        self.assertNotIn("login-test", raw)
        s2 = import_42_attendance([p], os.path.join(tmp, "d"), "login-test")
        self.assertEqual(s2["sessions"], 3)


if __name__ == "__main__":
    unittest.main()
