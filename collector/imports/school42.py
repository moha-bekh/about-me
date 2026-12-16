"""42 campus attendance importer (dash.42paris.fr attendance API response, saved by the user as JSON).

Input: the JSON returned by /api/v1/attendance/attendance/me?start=…&end=…&includeEntries=true
       ({daily: [...], monthly: [...], entries: [{source, begin_at, end_at}], total_*}), optionally the
       dashboard's .xlsx export (sheets Monthly / Daily / Entries, durations like "6h 49m 53s"): parsed into the same
       structure; both can be given, sessions are deduplicated.
What it measures: badge-based presence on campus (source e.g. "sipass" = building access control) — NOT
logtime on a cluster computer, NOT work or study time.

Outputs:
  raw/42/sessions.jsonl        one row per badge session: begin, end, duration_s, source (medium risk: location/time)
  raw/42/daily.jsonl           per local day: hours recomputed from sessions + API totals + check
  raw/42/monthly.jsonl         per month: recomputed + API totals
  restricted/native/           byte-exact copies of the input files
"""
from __future__ import annotations

import collections
import datetime as dt
import json
import os
import re
import zipfile

from .. import SCHEMA_VERSION, __version__
from ..common import iso, jsonl_bytes, now
from .store import AccountStore

_DUR = re.compile(r"^P(?:(\d+)Y)?(?:(\d+)M)?(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?)?$")


def iso_duration_s(s: str | None) -> float | None:
    """ISO-8601 duration -> seconds. Years/months are ambiguous: returned as None when present (never guessed)."""
    if not s:
        return None
    m = _DUR.match(s)
    if not m:
        return None
    y, mo, w, d, h, mi, sec = m.groups()
    if y or mo:
        return None
    return (int(w or 0) * 7 + int(d or 0)) * 86400 + int(h or 0) * 3600 + int(mi or 0) * 60 + float(sec or 0)


def _split_by_local_day(b: dt.datetime, e: dt.datetime):
    """Yield (local date, seconds) for a session, cut at local midnight (timezone of begin_at's offset)."""
    tz = b.tzinfo
    e = e.astimezone(tz)
    cur = b
    while cur < e:
        nxt = dt.datetime.combine(cur.date() + dt.timedelta(days=1), dt.time(), tz)
        end = min(nxt, e)
        yield cur.date().isoformat(), (end - cur).total_seconds()
        cur = end


_HMS = re.compile(r"^\s*(?:(\d+)h)?\s*(?:(\d+)m)?\s*(?:(\d+(?:\.\d+)?)s)?\s*$")


def hms_to_iso(s: str) -> str | None:
    """Dashboard duration '6h 49m 53s' -> ISO 'PT6H49M53S' (the API's format)."""
    m = _HMS.match(s or "")
    if not m or not any(m.groups()):
        return None
    h, mi, sec = m.groups()
    return f"PT{int(h or 0)}H{int(mi or 0)}M{sec or 0}S"


def parse_xlsx(data: bytes) -> dict:
    """Dashboard export (sheets Monthly / Daily / Entries) -> the API response structure. Standard library only."""
    import io
    z = zipfile.ZipFile(io.BytesIO(data))
    names = z.namelist()
    shared = []
    if "xl/sharedStrings.xml" in names:
        for si in re.findall(r"<si>(.*?)</si>", z.read("xl/sharedStrings.xml").decode("utf-8"), re.S):
            shared.append("".join(re.findall(r"<t[^>]*>(.*?)</t>", si, re.S)))
    rels = dict(re.findall(r'Id="([^"]+)"[^>]*Target="([^"]+)"', z.read("xl/_rels/workbook.xml.rels").decode("utf-8")))
    import html as htmllib
    sheets = {}
    for name, rid in re.findall(r'<sheet [^>]*name="([^"]+)"[^>]*r:id="([^"]+)"', z.read("xl/workbook.xml").decode("utf-8")):
        target = rels.get(rid, "")
        path = "xl/" + target.lstrip("/").replace("xl/", "", 1) if not target.startswith("xl/") else target
        rows = []
        for row in re.findall(r"<row[^>]*>(.*?)</row>", z.read(path).decode("utf-8"), re.S):
            cells = {}
            for col, attrs, body in re.findall(r'<c r="([A-Z]+)\d+"([^>]*?)(?:/>|>(.*?)</c>)', row, re.S):
                v = re.search(r"<v>(.*?)</v>", body or "", re.S)
                t = re.search(r"<t[^>]*>(.*?)</t>", body or "", re.S)
                if 't="s"' in attrs and v:
                    val = shared[int(v.group(1))]
                elif 't="inlineStr"' in attrs and t:
                    val = t.group(1)
                else:
                    val = v.group(1) if v else ""
                cells[col] = htmllib.unescape(val)
            rows.append([cells[k] for k in sorted(cells, key=lambda c: (len(c), c))])
        sheets[name.lower()] = rows

    def table(name):
        rows = sheets.get(name) or []
        if not rows:
            return []
        head = [h.strip().lower().replace("-", "_").replace(" ", "_") for h in rows[0]]
        return [dict(zip(head, r)) for r in rows[1:] if any(r)]
    out = {"daily": [], "monthly": [], "entries": []}
    for r in table("daily"):
        out["daily"].append({"date": r.get("date"), "day": r.get("day"),
                             "total_attendance": hms_to_iso(r.get("total_attendance")),
                             "total_on_site_attendance": hms_to_iso(r.get("total_on_site_attendance")),
                             "total_off_site_attendance": hms_to_iso(r.get("total_off_site_attendance"))})
    for r in table("monthly"):
        out["monthly"].append({"month": r.get("month"), "total_attendance": hms_to_iso(r.get("total_attendance"))})
    for r in table("entries"):
        out["entries"].append({"source": r.get("source"), "begin_at": r.get("begin_at"), "end_at": r.get("end_at") or None})
    if not out["entries"] and not out["daily"]:
        raise ValueError("xlsx without Daily / Entries sheets (not a 42 dashboard export)")
    return out


def parse_attendance(data: bytes) -> dict:
    d = json.loads(data)
    if not isinstance(d, dict) or "entries" not in d or "daily" not in d:
        raise ValueError("not a 42 attendance API response (expected keys daily/entries)")
    return d


def measures_text(sources) -> str:
    """What the hours measure, from the session sources present: building badges only, or badges and the school
    workstations (the dashboard export lists "workstations" sessions next to "badges" / "badges-<building>")."""
    if any("workstation" in (s or "").lower() for s in sources):
        return ("presence on campus: badge entries (building access) and sessions on the school workstations, merged "
                "as a union of intervals (never double counted); presence, not work time")
    return "badge presence on campus (building access control); not cluster logtime, not work time"


def import_42_attendance(files: list[str], data_root: str, login: str, dry_run: bool = False) -> dict:
    st = AccountStore(data_root, "42-attendance", login, dry_run)
    sessions, api_daily, api_monthly, warnings, inputs = {}, {}, {}, [], []
    prev = sorted(os.path.join(st.native_dir, f) for f in os.listdir(st.native_dir)) if os.path.isdir(st.native_dir) else []
    seen = set()
    for p in list(files) + prev:
        from ..common import sha256_file
        h = sha256_file(p)
        if h in seen:
            continue
        seen.add(h)
        st.keep_native(p)
        name = os.path.basename(p)
        is_xlsx = p.lower().endswith(".xlsx")
        try:
            with open(p, "rb") as f:
                d = parse_xlsx(f.read()) if is_xlsx else parse_attendance(f.read())
        except Exception as e:
            warnings.append(f"{name}: {type(e).__name__}: {str(e)[:120]}")
            continue
        inputs.append({"file": name, "kind": "dashboard-xlsx" if is_xlsx else "api-json", "daily": len(d.get("daily") or []), "entries": len(d.get("entries") or []),
                       "monthly": len(d.get("monthly") or [])})
        for e in d.get("entries") or []:
            key = (e.get("source"), e.get("begin_at"), e.get("end_at"))
            sessions[key] = e
        for r in d.get("daily") or []:
            api_daily[r["date"]] = r
        for r in d.get("monthly") or []:
            api_monthly[r["month"]] = r

    rows, by_day, by_month, bad = [], collections.defaultdict(float), collections.defaultdict(float), 0
    sess_per_day = collections.Counter()
    intervals = []
    for (src, b, e), _ in sorted(sessions.items(), key=lambda kv: kv[0][1] or ""):
        try:
            bd, ed = dt.datetime.fromisoformat(b), dt.datetime.fromisoformat(e) if e else None
        except (TypeError, ValueError):
            bad += 1
            continue
        if ed is None or ed < bd:
            bad += 1
            rows.append({"source": src, "begin": b, "end": e, "duration_s": None, "note": "open or inverted session"})
            continue
        dur = (ed - bd).total_seconds()
        rows.append({"source": src, "begin": b, "end": e, "duration_s": round(dur), "local_date": bd.date().isoformat(),
                     "crosses_midnight": bd.date() != ed.astimezone(bd.tzinfo).date()})
        sess_per_day[bd.date().isoformat()] += 1
        intervals.append((bd, ed))
    # overlapping sessions (double badge, parallel readers) are merged: presence is a union of intervals, not a sum
    intervals.sort(key=lambda x: x[0])
    merged, overlaps, overlap_s = [], 0, 0.0
    for bd, ed in intervals:
        if merged and bd < merged[-1][1]:
            overlaps += 1
            overlap_s += (min(ed, merged[-1][1]) - bd).total_seconds()
            if ed > merged[-1][1]:
                merged[-1] = (merged[-1][0], ed)
        else:
            merged.append((bd, ed))
    for bd, ed in merged:
        for day, s in _split_by_local_day(bd, ed):
            by_day[day] += s
            by_month[day[:7]] += s
    today = dt.date.today().isoformat()
    daily, mism = [], []
    for day in sorted(set(by_day) | {k for k in api_daily if k <= today}):
        a = api_daily.get(day) or {}
        api_s = iso_duration_s(a.get("total_attendance"))
        mine = round(by_day.get(day, 0))
        ok = None if api_s is None else abs(api_s - mine) <= 60
        if ok is False:
            mism.append(day)
        daily.append({"date": day, "weekday": a.get("day") or dt.date.fromisoformat(day).strftime("%A"),
                      "hours_from_sessions": round(mine / 3600, 3), "sessions": sess_per_day.get(day, 0),
                      "api_total_s": api_s, "api_on_site_s": iso_duration_s(a.get("total_on_site_attendance")),
                      "api_off_site_s": iso_duration_s(a.get("total_off_site_attendance")), "matches_api": ok})
    monthly = []
    for mth in sorted(set(by_month) | {k for k in api_monthly if k <= today[:7]}):
        a = api_monthly.get(mth) or {}
        monthly.append({"month": mth, "hours_from_sessions": round(by_month.get(mth, 0) / 3600, 2),
                        "active_days": sum(1 for r in daily if r["date"].startswith(mth) and r["hours_from_sessions"] > 0),
                        "api_total": a.get("total_attendance"), "api_total_s": iso_duration_s(a.get("total_attendance"))})
    st.put("raw/42/sessions.jsonl", jsonl_bytes(rows), "badge sessions (deduplicated by source/begin/end)", "exportable", "medium")
    st.put("raw/42/daily.jsonl", jsonl_bytes(daily), "per local day: hours recomputed from sessions (cut at local midnight) + API totals",
           "exportable", "low")
    st.put("raw/42/monthly.jsonl", jsonl_bytes(monthly), "per month: recomputed hours + API totals", "exportable", "low")
    active = [r for r in daily if r["hours_from_sessions"] > 0]
    years = collections.defaultdict(float)
    for r in daily:
        years[r["date"][:4]] += r["hours_from_sessions"]
    durs = sorted(r["duration_s"] for r in rows if r.get("duration_s") is not None)
    summary = {
        "schema_version": SCHEMA_VERSION, "collector_version": __version__, "source": "42-attendance", "account_id": st.aid,
        "imported_at": iso(now()), "dry_run": dry_run, "inputs": inputs, "warnings": warnings,
        "measures": measures_text(r["source"] for r in rows),
        "sessions": len(rows), "sessions_invalid": bad, "sources": dict(collections.Counter(r["source"] for r in rows)),
        "first_session": rows[0]["begin"] if rows else None, "last_session": rows[-1]["begin"] if rows else None,
        "days_with_presence": len(active), "hours_total_from_sessions": round(sum(r["hours_from_sessions"] for r in daily), 1),
        "hours_per_year": {k: round(v, 1) for k, v in sorted(years.items())},
        "median_session_minutes": round(durs[len(durs) // 2] / 60, 1) if durs else None,
        "sessions_crossing_midnight": sum(1 for r in rows if r.get("crosses_midnight")),
        "overlapping_sessions_merged": overlaps, "overlap_hours_not_double_counted": round(overlap_s / 3600, 2),
        "days_compared_with_api": sum(1 for r in daily if r["matches_api"] is not None),
        "days_mismatching_api": len(mism), "mismatch_examples": mism[:10],
        "off_site_seconds_api": sum(r["api_off_site_s"] or 0 for r in daily)}
    md = "\n".join([
        f"# Import présence 42 — `{st.aid}`\n", f"Importé le {summary['imported_at']}.\n",
        f"- Mesure : {summary['measures']}.",
        f"- Sessions de badge : {summary['sessions']} (invalides : {bad}), du {summary['first_session']} au {summary['last_session']}.",
        f"- Jours avec présence : {summary['days_with_presence']} ; total recalculé : {summary['hours_total_from_sessions']} h.",
        "- Heures par année : " + ", ".join(f"{k} : {v} h" for k, v in summary["hours_per_year"].items()),
        f"- Durée médiane d'une session : {summary['median_session_minutes']} min ; sessions passant minuit : "
        f"{summary['sessions_crossing_midnight']} ; sessions qui se chevauchent (fusionnées) : {overlaps} "
        f"({summary['overlap_hours_not_double_counted']} h non comptées deux fois).",
        f"- Contrôle : {summary['days_compared_with_api']} jours comparés aux totaux de l'API, écarts > 60 s : "
        f"{summary['days_mismatching_api']}.", "", "## Avertissements\n"] + ([f"- {w}" for w in warnings] or ["- Aucun."]) + [
        "", "## Limites\n",
        "- Présence physique badgée ≠ temps de travail ou d'apprentissage ; un oubli de badge de sortie fausse la session.",
        "- Les durées ISO en mois/années (totaux globaux de l'API) ne sont pas converties : ambiguës.",
        "- L'export .xlsx du tableau de bord est lu comme la réponse de l'API (mêmes champs) ; copie conservée telle quelle."]) + "\n"
    st.finalize(summary, md)
    summary["data_dir"] = st.base
    return summary
