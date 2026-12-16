"""Knowledge map, time estimates, 42 dashboard xlsx — fictitious data only."""
import io
import json
import os
import tempfile
import unittest
import zipfile

from collector.imports.school42 import hms_to_iso, import_42_attendance, parse_xlsx
from collector.knowledge import match, match_paths, school_time, video_time


def _w(path, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write("\n".join(json.dumps(r) for r in rows) + "\n")


def _xlsx(sheets: dict) -> bytes:
    """Minimal xlsx with inline strings: {sheet name: [[cell, ...], ...]}."""
    buf = io.BytesIO()
    cols = "ABCDEFGH"
    with zipfile.ZipFile(buf, "w") as z:
        wb = "".join(f'<sheet name="{n}" sheetId="{i + 1}" r:id="rId{i + 1}"/>' for i, n in enumerate(sheets))
        z.writestr("xl/workbook.xml", f'<workbook xmlns:r="r"><sheets>{wb}</sheets></workbook>')
        rels = "".join(f'<Relationship Id="rId{i + 1}" Target="worksheets/sheet{i + 1}.xml"/>' for i in range(len(sheets)))
        z.writestr("xl/_rels/workbook.xml.rels", f"<Relationships>{rels}</Relationships>")
        for i, rows in enumerate(sheets.values()):
            body = "".join("<row>" + "".join(f'<c r="{cols[j]}{r + 1}" t="inlineStr"><is><t>{v}</t></is></c>'
                                             for j, v in enumerate(row)) + "</row>" for r, row in enumerate(rows))
            z.writestr(f"xl/worksheets/sheet{i + 1}.xml", f"<worksheet><sheetData>{body}</sheetData></worksheet>")
    return buf.getvalue()


class KnowledgeTests(unittest.TestCase):
    def test_match(self):
        self.assertTrue({"ebpf", "tracing"} <= match("Tracing syscalls with eBPF and bpftrace"))
        self.assertIn("rust", match("Rust borrow checker explained"))
        self.assertNotIn("rust", match("I trust the process"))
        self.assertIn("memory", match("Comprendre la mémoire virtuelle"))
        self.assertEqual(match("https://example.org/rust-kernel"), set())   # URLs never match
        self.assertEqual(match_paths(["src/probe.bpf.c", "Dockerfile", "a.rs"]), {"ebpf", "containers", "rust", "c"})

    def test_video_time(self):
        root = tempfile.mkdtemp()
        rows = [{"time": "2026-01-01T10:00:00Z", "title": "Linux kernel scheduler deep dive", "channel": "x", "is_ad": False},
                {"time": "2026-01-01T10:20:00Z", "title": "Recette de crêpes", "channel": "y", "is_ad": False},
                {"time": "2026-01-01T12:00:00Z", "title": "Rust async tutorial", "channel": "z", "is_ad": False},
                {"time": "2026-01-01T12:05:00Z", "title": "Promo", "channel": "ad", "is_ad": True}]
        _w(os.path.join(root, "imports", "google-takeout", "a", "restricted", "parsed", "youtube", "watch_history.all.jsonl"), rows)
        v = video_time(root, cap_min=45)
        self.assertEqual(v["technical_views"], 2)
        self.assertEqual(v["median_gap_minutes"], 20.0)
        # low: 20 min only; mid: + median for the session end; high: + cap
        self.assertEqual((v["hours_low"], v["hours_mid"], v["hours_high"]), (round(20 / 60), round(40 / 60), round(65 / 60)))

    def test_42_xlsx(self):
        self.assertEqual(hms_to_iso("6h 49m 53s"), "PT6H49M53S")
        self.assertEqual(hms_to_iso("0s"), "PT0H0M0S")
        data = _xlsx({"Monthly": [["Month", "Total Attendance"], ["2026-01", "5h 0m 0s"]],
                      "Daily": [["Date", "Day", "Total Attendance", "Total On-Site Attendance", "Total Off-Site Attendance"],
                                ["2026-01-05", "Monday", "5h 0m 0s", "5h 0m 0s", "0s"]],
                      "Entries": [["Source", "Begin At", "End At"],
                                  ["sipass", "2026-01-05T09:00:00+01:00", "2026-01-05T12:00:00+01:00"],
                                  ["sipass", "2026-01-05T09:00:00+01:00", "2026-01-05T12:00:00+01:00"],
                                  ["sipass", "2026-01-05T13:00:00+01:00", "2026-01-05T15:00:00+01:00"]]})
        d = parse_xlsx(data)
        self.assertEqual((len(d["daily"]), len(d["entries"]), d["daily"][0]["total_attendance"]), (1, 3, "PT5H0M0S"))
        tmp = tempfile.mkdtemp()
        xp = os.path.join(tmp, "attendance.xlsx")
        with open(xp, "wb") as f:
            f.write(data)
        root = os.path.join(tmp, "d")
        s = import_42_attendance([xp], root, "login")
        self.assertEqual((s["sessions"], s["days_mismatching_api"]), (2, 0))   # duplicate session removed, 5 h = API
        st = school_time(root)
        self.assertEqual((st["hours"], st["days_present"], st["months"]), (5, 1, {"2026-01": 5.0}))
        self.assertNotIn("hours_added", st)
        # declared floor: Dec 2025 has no badge data, Jan 2026 has 5 h, Feb 2026 out of the range is untouched
        fl = school_time(root, {"from": "2025-12", "to": "2026-01", "hours_per_month": 140, "reason": "fictitious"})
        self.assertEqual(fl["months"], {"2025-12": 140.0, "2026-01": 140.0})
        self.assertEqual(fl["months_badge"], {"2026-01": 5.0})
        self.assertEqual(fl["months_added"], {"2025-12": 140.0, "2026-01": 135.0})
        self.assertEqual((fl["hours"], fl["hours_badge"], fl["hours_added"], fl["days_present"]), (280, 5, 275, 1))
        self.assertIn("at least 140 h", fl["method"])
        # a month already above the floor keeps its badge hours and adds nothing
        self.assertNotIn("hours_added", school_time(root, {"from": "2026-01", "to": "2026-01", "hours_per_month": 3}))
        self.assertIn("by badge", st["method"])
        self.assertEqual(st["sources"], ["sipass"])
        # a later export with workstation sessions: overlap with the badge is not double counted, method says so
        data2 = _xlsx({"Monthly": [["Month", "Total Attendance"], ["2026-01", "6h 0m 0s"]],
                       "Daily": [["Date", "Day", "Total Attendance", "Total On-Site Attendance", "Total Off-Site Attendance"],
                                 ["2026-01-05", "Monday", "6h 0m 0s", "6h 0m 0s", "0s"]],
                       "Entries": [["Source", "Begin At", "End At"],
                                   ["workstations", "2026-01-05T11:00:00+01:00", "2026-01-05T16:00:00+01:00"]]})
        xp2 = os.path.join(tmp, "attendance2.xlsx")
        with open(xp2, "wb") as f:
            f.write(data2)
        s2 = import_42_attendance([xp2], root, "login")
        self.assertIn("workstations", s2["measures"])
        st2 = school_time(root)
        self.assertEqual(st2["months"], {"2026-01": 7.0})       # 9-12 badge, 13-15 badge, 11-16 workstation -> 9-16
        self.assertIn("workstations", st2["method"])
        self.assertEqual(st2["sources"], ["sipass", "workstations"])


if __name__ == "__main__":
    unittest.main()
