"""Google Takeout importer.

Handled now:
  * YouTube: watch / search history (JSON or HTML), subscriptions, playlists (CSV)
  * "My Activity", any product (Gemini Apps, Search, Chrome, YouTube…), JSON or HTML (French / English exports).
    When a product is exported in both formats, JSON wins.
Everything else in the archive is inventoried (path, size) and preserved inside the byte-exact zip copy.

Privacy:
  * the zip is copied byte-for-byte to restricted/native/ (never extracted to disk, originals untouched);
  * restricted/parsed/: normalised full records (all items, for later phases);
  * raw/: only items classified as technical (keyword / channel heuristics), daily counts for the rest;
  * messages, uploaded videos, channel settings: never parsed (inventoried only);
  * ads ("From Google Ads") are excluded from activity: not user-initiated.
Nothing is printed except counts.
"""
from __future__ import annotations

import collections
import csv
import datetime as dt
import hashlib
import html as htmllib
import io
import json
import os
import re
import unicodedata
import urllib.parse
import zipfile

from .. import SCHEMA_VERSION, __version__
from ..common import (Activity, iso, jsonl_bytes, norm_ts, now, place_bytes, place_copy, redact_obj, redact_text,
                      sha256_file, write_json)

TECH_KEYWORDS = re.compile(r"""(?ix)
  \b(programm(?:ing|ation)|coding|codeur|developer|développeur|devops|software|logiciel|informatique|computer\s+science|
  rust(?:lang|acean)?|golang|python|javascript|typescript|node\.?js|react|svelte|vue\.?js|next\.?js|html|css|
  java\b|kotlin|swift|zig|haskell|ocaml|elixir|c\+\+|cpp|c\s+language|langage\s+c|assembl(?:y|eur)|asm\b|
  linux|unix|kernel|noyau|ebpf|bpf|syscall|operating\s+system|système\s+d'exploitation|os\s+dev|osdev|bootloader|
  compil(?:er|ateur|ation)|llvm|gcc|clang|debug(?:ger|ging)?|gdb|valgrind|profil(?:ing|er)|benchmark|performance|
  memory\s+(?:safety|allocator|management)|garbage\s+collect|concurren(?:cy|ce)|thread(?:s|ing)?|async|
  algorithm[es]?|algorithme|data\s+structures?|leetcode|system\s+design|distributed\s+systems?|
  database|sql|postgres(?:ql)?|sqlite|redis|kafka|docker|kubernetes|k8s|container|terraform|ansible|nix(?:os)?|
  network(?:ing)?|réseau|tcp|udp|http[s23]?|dns|tls|ssh|wireguard|firewall|
  git\b|github|gitlab|vim|neovim|emacs|vscode|terminal|shell|bash|zsh|tmux|
  cpu|gpu|cuda|simd|cache\s+miss|risc-?v|arm64|x86|fpga|verilog|vhdl|embedded|embarqué|microcontr[oô]l|stm32|arduino|
  raspberry|electronics|électronique|hardware|
  machine\s+learning|deep\s+learning|neural\s+net|llm|transformer|gpt|chatgpt|claude|anthropic|openai|gemini|
  ai\s+agent|agents?\s+ia|intelligence\s+artificielle|prompt\s+engineering|mcp\b|rag\b|
  cyber\s*s[eé]curit[eé]|security|sécurité|hacking|exploit|reverse\s+engineering|malware|ctf\b|pentest|
  école\s+42|42\s+(?:school|paris|network)|piscine\s+42|cs50|mit\s+6\.|tutorial|tutoriel|cours\s+de|lecture|conf(?:erence)?\s+talk|
  cppcon|rustconf|fosdem|strange\s*loop|defcon|ccc|kubecon|gophercon|pycon|jsconf)\b""")

TECH_CHANNELS = {c.lower() for c in (
    "Fireship", "ThePrimeagen", "ThePrimeTime", "Low Level", "LowLevelLearning", "Computerphile", "Ben Eater",
    "jdh", "Tsoding Daily", "Tsoding", "Sebastian Lague", "Jon Gjengset", "No Boilerplate", "Let's Get Rusty",
    "NeetCode", "Abdul Bari", "MIT OpenCourseWare", "CS50", "freeCodeCamp.org", "Traversy Media", "Web Dev Simplified",
    "Theo - t3․gg", "Theo - t3.gg", "Hussein Nasser", "ByteByteGo", "Core Dumped", "Jacob Sorber", "CodeAesthetic",
    "Molly Rocket", "Casey Muratori", "Andreas Kling", "Context Free", "LiveOverflow", "John Hammond", "NetworkChuck",
    "David Bombal", "Grafikart.fr", "Underscore_", "Micode", "Benjamin Code", "Cocadmin", "Fabien Olicard Tech",
    "Two Minute Papers", "Andrej Karpathy", "Yannic Kilcher", "3Blue1Brown", "Stanford Online", "CppCon",
    "Rust", "GOTO Conferences", "InfoQ", "Strange Loop Conference", "FOSDEM", "media.ccc.de", "DEFCONConference",
    "Kevin Powell", "Coding Train", "The Coding Train", "Chris Titus Tech", "DistroTube", "Mental Outlaw",
    "Brodie Robertson", "Linus Tech Tips", "Level1Techs", "Gamers Nexus", "Asianometry", "TechTechPotato",
    "Anthropic", "OpenAI", "Google DeepMind", "Google for Developers", "AI Explained", "Matt Pocock",
)}


def is_technical(*texts: str, extra_channels=()) -> bool:
    for t in texts:
        if not t:
            continue
        t = re.sub(r"https?://\S+", " ", t)
        if t.strip().lower() in TECH_CHANNELS or t.strip().lower() in extra_channels:
            return True
        if TECH_KEYWORDS.search(t):
            return True
    return False


def _channel_title(row: dict) -> str:
    """Channel title column of the subscriptions CSV (localised header); never the URL/ID columns."""
    for k, v in row.items():
        kl = (k or "").lower()
        if ("titre" in kl or "title" in kl or "name" in kl or "nom" in kl) and "url" not in kl:
            return v or ""
    return ""


def account_id(email: str) -> str:
    return "acct-" + hashlib.sha256(("learning-engine/account/v1:" + email.strip().lower()).encode()).hexdigest()[:12]


_WATCH_PREFIX = re.compile(r"^(Vous avez regardé|Watched|A regardé|Has visto|Hai guardato|Angesehen:)\s*", re.I)
_SEARCH_PREFIX = re.compile(r"^(Vous avez recherché|Searched for|Recherché|Has buscado|Hai cercato|Gesucht:)\s*", re.I)
_PROMPT_PREFIX = re.compile(r"^(Requête envoyée\s*:|Prompt\s*:|Prompted|Vous avez demandé\s*:?)\s*", re.I)


def _is_ad(item: dict) -> bool:
    for d in item.get("details") or []:
        if isinstance(d, dict) and "ads" in (d.get("name") or "").lower():
            return True
    return False


def _video_id(url: str | None) -> str | None:
    if not url:
        return None
    try:
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
        return (q.get("v") or [None])[0]
    except Exception:
        return None


def _search_query(item: dict) -> str | None:
    url = item.get("titleUrl")
    if url:
        try:
            q = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
            for k in ("search_query", "q"):
                if q.get(k):
                    return q[k][0]
        except Exception:
            pass
    return _SEARCH_PREFIX.sub("", item.get("title") or "") or None


def parse_activity_json(data: bytes, kind: str) -> list[dict]:
    """Normalise a My-Activity-style JSON list (YouTube watch/search history share this format)."""
    try:
        items = json.loads(data)
    except Exception:
        return []
    out = []
    for it in items if isinstance(items, list) else []:
        if not isinstance(it, dict):
            continue
        sub = it.get("subtitles") or []
        channel = sub[0].get("name") if sub and isinstance(sub[0], dict) else None
        title = it.get("title") or ""
        rec = {"time": iso(norm_ts(it.get("time"))), "header": it.get("header"),
               "products": it.get("products"), "is_ad": _is_ad(it), "kind": kind}
        if kind == "youtube_watch":
            rec.update({"title": _WATCH_PREFIX.sub("", title), "video_id": _video_id(it.get("titleUrl")), "channel": channel,
                        "removed_video": not it.get("titleUrl")})
        elif kind == "youtube_search":
            rec.update({"query": _search_query(it)})
        else:  # generic my-activity product (Gemini Apps, Search, Chrome…)
            rec.update({"title": _PROMPT_PREFIX.sub("", title) if "gemini" in (it.get("header") or "").lower() else title,
                        "url": it.get("titleUrl"), "subtitle": channel,
                        "has_safe_html_answer": bool(it.get("safeHtmlItem"))})
        out.append(rec)
    return out


# ------------------------------------------------------------------ HTML exports (outer-cell / content-cell layout)
_CELL = re.compile(r'<div class="outer-cell[^"]*">(.*?)(?=<div class="outer-cell|\Z)', re.S)
_HEADER = re.compile(r'<p class="mdl-typography--title">(.*?)</p>', re.S)
_BODY = re.compile(r'<div class="content-cell[^"]*mdl-typography--body-1">(.*?)</div>', re.S)
_CAPTION = re.compile(r'mdl-typography--caption">(.*?)</div>', re.S)
_LINK = re.compile(r'<a href="([^"]*)"[^>]*>(.*?)</a>', re.S)
_TAG = re.compile(r"<[^>]+>")
_MONTHS = {m: i + 1 for i, ms in enumerate((("janv", "jan", "january", "janvier"), ("févr", "fevr", "feb", "february", "février"),
                                             ("mars", "mar", "march"), ("avr", "apr", "april", "avril"), ("mai", "may"),
                                             ("juin", "jun", "june"), ("juil", "jul", "july", "juillet"),
                                             ("août", "aout", "aug", "august"), ("sept", "sep", "september", "septembre"),
                                             ("oct", "october", "octobre"), ("nov", "november", "novembre"),
                                             ("déc", "dec", "december", "décembre"))) for m in ms}
_TZ = {"UTC": 0, "GMT": 0, "WET": 0, "WEST": 1, "BST": 1, "CET": 1, "CEST": 2, "EET": 2, "EEST": 3, "MSK": 3,
       "EST": -5, "EDT": -4, "CST": -6, "CDT": -5, "MST": -7, "MDT": -6, "PST": -8, "PDT": -7, "JST": 9, "IST": 5.5}
_DATE_FR = re.compile(r"^(\d{1,2}) ([^\W\d_]+)\.? (\d{4}), (\d{1,2}):(\d{2}):(\d{2}) ([A-Z]{2,5}|UTC[+-]\d{1,2})$")
_DATE_EN = re.compile(r"^([A-Za-z]{3,9})\.? (\d{1,2}), (\d{4}), (\d{1,2}):(\d{2}):(\d{2}) ?(AM|PM)? ([A-Z]{2,5}|UTC[+-]\d{1,2})$")
_ACTIONS = (("watched", re.compile(r"^(Vous avez regardé|Watched|A regardé)\b", re.I)),
            ("searched", re.compile(r"^(Vous avez recherché|Searched for|Searched)\b", re.I)),
            ("viewed", re.compile(r"^(Vous avez consulté|Viewed|Visited|Vous avez visité)\b", re.I)),
            ("prompted", re.compile(r"^(Prompt\s*:|Prompted|Requête envoyée|Vous avez demandé)", re.I)))


def _text(fragment: str) -> str:
    return htmllib.unescape(_TAG.sub("", fragment)).replace("\xa0", " ").replace(" ", " ").strip()


def parse_html_date(s: str) -> tuple[dt.datetime | None, str | None]:
    """'7 nov. 2026, 16:40:44 CET' / 'Nov 7, 2026, 4:40:44 PM CET' -> (aware UTC datetime, zone label)."""
    s = re.sub(r"\s+", " ", s.replace("\xa0", " ").replace(" ", " ")).strip()
    m = _DATE_FR.match(s)
    if m:
        d, mon, y, hh, mm, ss, tz = m.groups()
        ampm = None
    else:
        m = _DATE_EN.match(s)
        if not m:
            return None, None
        mon, d, y, hh, mm, ss, ampm, tz = m.groups()
    month = _MONTHS.get(mon.lower().rstrip("."))
    if tz.startswith("UTC") and len(tz) > 3:
        off = float(tz[3:])
    else:
        off = _TZ.get(tz)
    if not month or off is None:
        return None, tz
    h = int(hh) % 12 + (12 if ampm == "PM" else 0) if ampm else int(hh)
    try:
        local = dt.datetime(int(y), month, int(d), h, int(mm), int(ss), tzinfo=dt.timezone(dt.timedelta(hours=off)))
    except ValueError:
        return None, tz
    return local.astimezone(dt.timezone.utc), tz


def parse_activity_html(data: bytes, kind: str) -> list[dict]:
    """Normalise a My-Activity-style HTML export to the same records as parse_activity_json (+ action, time_zone)."""
    try:
        doc = data.decode("utf-8")
    except UnicodeDecodeError:
        doc = data.decode("latin-1")
    out = []
    for cell in _CELL.findall(doc):
        hm, bm, cm = _HEADER.search(cell), _BODY.search(cell), _CAPTION.search(cell)
        if not bm:
            continue
        segs = bm.group(1).split("<br>")
        di, when, tz = None, None, None
        for i, sg in enumerate(segs):
            t, z = parse_html_date(_text(sg))
            if t or z:
                di, when, tz = i, t, z
                break
        pre = segs[:di] if di is not None else segs
        after = [x for x in (segs[di + 1:] if di is not None else []) if _text(x)]
        first = pre[0] if pre else ""
        lm = _LINK.search(first)
        lead = _text(first[:lm.start()] if lm else first)
        action = next((a for a, rx in _ACTIONS if rx.match(lead)), "other")
        title, url = (_text(lm.group(2)), htmllib.unescape(lm.group(1))) if lm else (_PROMPT_PREFIX.sub("", lead), None)
        channel, extra = None, []
        for sg in pre[1:]:
            l2 = _LINK.fullmatch(sg.strip())
            if l2 and channel is None and ("/channel/" in l2.group(1) or "/@" in l2.group(1) or "/user/" in l2.group(1)):
                channel = _text(l2.group(2))
            elif _text(sg):
                extra.append(_text(sg))
        if extra and action in ("prompted", "other"):
            title = "\n".join([title] + extra)
        caption = htmllib.unescape(cm.group(1)) if cm else ""
        pm = re.search(r"<b>(?:Produits|Products)\s*:</b><br>(.*?)(?:<b>|$)", caption, re.S)
        products = [_text(x) for x in pm.group(1).split("<br>") if _text(x)] if pm else []
        rec = {"time": iso(when), "time_zone": tz, "header": _text(hm.group(1)) if hm else None,
               "products": [p.replace(" ", "").strip() for p in products] or None,
               "is_ad": bool(re.search(r"Google Ads|annonces Google", caption, re.I)), "kind": kind, "action": action,
               "source_format": "html"}
        if kind == "youtube_watch":
            rec.update({"title": title, "video_id": _video_id(url), "channel": channel, "removed_video": not url,
                        "url": url if action != "watched" else None})
        elif kind == "youtube_search":
            q = None
            if url and action == "searched":
                try:
                    q = (urllib.parse.parse_qs(urllib.parse.urlsplit(url).query).get("search_query") or [None])[0]
                except Exception:
                    q = None
            rec.update({"query": (q or title) if action == "searched" else None,
                        "title": title if action != "searched" else None, "video_id": _video_id(url)})
        else:
            rec.update({"title": _PROMPT_PREFIX.sub("", title) if action == "prompted" else title, "url": url,
                        "subtitle": channel, "has_safe_html_answer": bool(after)})
        out.append(rec)
    return out


def parse_csv(data: bytes) -> list[dict]:
    try:
        text = data.decode("utf-8-sig")
        return [dict(r) for r in csv.DictReader(io.StringIO(text))]
    except Exception:
        return []


# ---------------------------------------------------------------- classification of members
def classify_member(name: str) -> str:
    n = unicodedata.normalize("NFC", name).lower()
    if n.endswith("/"):
        return "dir"
    if "youtube" in n and ("watch-history.json" in n or "historique des vidéos regardées" in n and n.endswith(".json")):
        return "youtube_watch"
    if "youtube" in n and n.endswith(".json") and ("search-history" in n or "historique des recherches" in n):
        return "youtube_search"
    if "youtube" in n and n.endswith(".html") and ("watch-history" in n or "vidéos regardées" in n):
        return "youtube_watch_html"
    if "youtube" in n and n.endswith(".html") and ("search-history" in n or "historique des recherches" in n):
        return "youtube_search_html"
    if "youtube" in n and ("abonnements" in n or "subscriptions" in n) and n.endswith(".csv"):
        return "youtube_subscriptions"
    if "youtube" in n and "/playlists/" in n and n.endswith(".csv"):
        return "youtube_playlist"
    if "youtube" in n and ("/messages/" in n or "/vidéos/" in n or "/videos/" in n or "/chaînes/" in n or "/channels/" in n
                           or "commentaires" in n or "comments" in n or "live chat" in n):
        return "personal_not_parsed"
    if ("mon activité" in n or "my activity" in n) and n.endswith(".json"):
        return "my_activity_json"
    if ("mon activité" in n or "my activity" in n) and n.rsplit("/", 1)[-1] in (
            "monactivité.html", "myactivity.html", "mon activité.html", "my activity.html"):
        return "my_activity_html"
    if n.endswith("archive_browser.html"):
        return "takeout_index"
    return "other"


def _product_of(name: str) -> str:
    parts = unicodedata.normalize("NFC", name).split("/")
    if len(parts) >= 3 and parts[1].lower() in ("mon activité", "my activity"):
        return parts[2]
    return parts[1] if len(parts) > 1 else "?"


def import_takeout(zips: list[str], data_root: str, account: str, dry_run: bool = False, cfg: dict | None = None) -> dict:
    cfg = cfg or {}
    extra_channels = {c.lower() for c in cfg.get("youtube_technical_channels", [])}
    aid = account_id(account)
    base = os.path.join(data_root, "imports", "google-takeout", aid)
    if not dry_run:
        for d in ("raw", "restricted/native", "restricted/parsed", "inventory", "reports"):
            os.makedirs(os.path.join(base, d), mode=0o700, exist_ok=True)
        for d in (os.path.join(data_root, "imports"), os.path.dirname(base), base):
            os.chmod(d, 0o700)
    manifest, inventories = [], []
    agg = {"youtube_watch": [], "youtube_search": [], "my_activity": collections.defaultdict(list),
           "subscriptions": [], "playlists": []}
    warnings = []
    html_agg = {"youtube_watch": [], "youtube_search": [], "my_activity": collections.defaultdict(list)}
    html_empty = set()

    def put(rel, data: bytes, transformation, scope, risk):
        if dry_run:
            return
        dest = os.path.join(base, rel)
        st, sha = place_bytes(data, dest)
        manifest.append({"path": rel, "sha256": sha, "size": len(data), "transformation": transformation,
                         "privacy_scope": scope, "privacy_risk": risk, "write_status": st, "collected_at": iso(now())})

    # every run re-parses the account's previously preserved archives too, so outputs and the report always
    # reflect the whole account (same archive given twice = processed once, by content hash)
    native_dir = os.path.join(base, "restricted", "native")
    all_zips, seen_sha = [], set()
    for zp in list(zips) + (sorted(os.path.join(native_dir, f) for f in os.listdir(native_dir) if f.endswith(".zip"))
                            if os.path.isdir(native_dir) else []):
        h = sha256_file(zp)
        if h not in seen_sha:
            seen_sha.add(h)
            all_zips.append(zp)
    for zp in all_zips:
        zsha = sha256_file(zp)
        inv = {"archive": os.path.basename(zp), "sha256": zsha, "size": os.path.getsize(zp), "members": [], "products": {}}
        if not dry_run and os.path.dirname(os.path.realpath(zp)) != os.path.realpath(native_dir):
            dest = os.path.join(base, "restricted", "native", os.path.basename(zp))
            st, sha = place_copy(zp, dest, zsha)
            manifest.append({"path": os.path.relpath(dest, base), "sha256": sha, "size": os.path.getsize(dest),
                             "source_path": zp, "source_sha256": zsha, "transformation": "none (byte-exact copy)",
                             "privacy_scope": "restricted", "privacy_risk": "high", "write_status": st, "collected_at": iso(now())})
        with zipfile.ZipFile(zp) as z:
            for info in z.infolist():
                kind = classify_member(info.filename)
                if kind == "dir":
                    continue
                prod = _product_of(info.filename)
                inv["products"][prod] = inv["products"].get(prod, 0) + 1
                m = {"member": info.filename, "size": info.file_size, "kind": kind}
                if kind in ("youtube_watch", "youtube_search"):
                    recs = parse_activity_json(z.read(info), kind)
                    agg[kind] += recs
                    m["records"] = len(recs)
                elif kind == "my_activity_json":
                    recs = parse_activity_json(z.read(info), "my_activity")
                    agg["my_activity"][prod] += recs
                    m["records"] = len(recs)
                elif kind == "youtube_subscriptions":
                    rows = parse_csv(z.read(info))
                    agg["subscriptions"] += rows
                    m["records"] = len(rows)
                elif kind == "youtube_playlist":
                    rows = parse_csv(z.read(info))
                    agg["playlists"].append({"file": info.filename.split("/")[-1], "rows": len(rows)})
                    m["records"] = len(rows)
                elif kind in ("youtube_watch_html", "youtube_search_html"):
                    recs = parse_activity_html(z.read(info), kind[:-5])
                    html_agg[kind[:-5]] += recs
                    m["records"] = len(recs)
                    if not recs:
                        html_empty.add(prod)
                elif kind == "my_activity_html":
                    recs = parse_activity_html(z.read(info), "my_activity")
                    html_agg["my_activity"][prod] += recs
                    m["records"] = len(recs)
                    if not recs:
                        html_empty.add(prod)
                elif kind == "personal_not_parsed":
                    m["note"] = "personal content (messages / uploads / channel settings): preserved in the zip copy, not parsed"
                elif info.filename.lower().endswith(".html") and info.file_size < 200:
                    m["note"] = "near-empty file (no data for this product)"
                inv["members"].append(m)
        inventories.append(inv)

    # HTML histories are used only where the same history has no JSON export (JSON carries more structure)
    html_used = []
    for k in ("youtube_watch", "youtube_search"):
        if html_agg[k] and not agg[k]:
            agg[k] = html_agg[k]
            html_used.append(k)
    for prod, recs in html_agg["my_activity"].items():
        if recs and prod not in agg["my_activity"]:
            agg["my_activity"][prod] = recs
            html_used.append(f"my_activity/{prod}")
    for prod in sorted(html_empty - set(agg["my_activity"]) - ({"YouTube et YouTube Music", "YouTube and YouTube Music"}
                                                                 if agg["youtube_watch"] or agg["youtube_search"] else set())):
        warnings.append(f"{prod}: HTML history with no recognised entry — re-export it in JSON format to parse it")
    undated = sum(1 for k in ("youtube_watch", "youtube_search") for r in agg[k] if r.get("source_format") == "html"
                  and not r.get("time")) + sum(1 for recs in agg["my_activity"].values() for r in recs
                                               if r.get("source_format") == "html" and not r.get("time"))
    summer_cet = sum(1 for recs in [agg["youtube_watch"], agg["youtube_search"]] + list(agg["my_activity"].values())
                     for r in recs if r.get("time_zone") == "CET" and (r.get("time") or "")[5:7] in ("05", "06", "07", "08", "09"))
    if summer_cet:
        warnings.append(f"{summer_cet} HTML dates between May and September are labelled CET (not CEST): Google prints one "
                        "zone label for the whole export; dates were converted with the printed label (UTC+1) — they may "
                        "be 1 h off in summer")
    if undated:
        warnings.append(f"{undated} HTML entries without a recognised date (unknown format or time zone): kept, not dated")
    seen_products = {p for inv in inventories for p in inv["products"]}
    data_products = {p for inv in inventories for m in inv["members"] if m.get("records")
                     for p in [_product_of(m["member"])]}
    for inv in inventories:
        for m in inv["members"]:
            prod = _product_of(m["member"])
            if m.get("note", "").startswith("near-empty") and prod not in data_products:
                warnings.append(f"{prod}: archive holds no usable data (near-empty file only)")
    if any(re.search(r"gemini", p, re.I) for p in seen_products) and not any(
            re.search(r"gemini", p, re.I) for p in agg["my_activity"]):
        warnings.append("Gemini prompts are not in the 'Gemini' product: re-export 'My Activity' (Mon activité) with "
                        "'Gemini Apps' selected, format JSON")

    # ------------------------------------------------------------------ YouTube
    summary = {"schema_version": SCHEMA_VERSION, "collector_version": __version__, "source": "google-takeout",
               "account_id": aid, "imported_at": iso(now()), "dry_run": dry_run, "archives": len(all_zips), "new_archives": len(zips),
               "html_histories_parsed": html_used, "warnings": sorted(set(warnings))}

    def act_of(recs):
        a = Activity()
        for r in recs:
            a.add(norm_ts(r.get("time")))
        return a.to_dict()

    w = [r for r in agg["youtube_watch"]]
    w_user = [r for r in w if not r["is_ad"] and r.get("action", "watched") == "watched"]
    w_viewed = [r for r in w if not r["is_ad"] and r.get("action") == "viewed"]
    w_tech = [r for r in w_user if is_technical(r.get("title"), r.get("channel"), extra_channels=extra_channels)]
    s = agg["youtube_search"]
    s_user = [r for r in s if not r["is_ad"] and r.get("query")]
    s_tech = [r for r in s_user if is_technical(r.get("query"))]
    subs_tech = [r for r in agg["subscriptions"] if is_technical(_channel_title(r), extra_channels=extra_channels)]
    yt = {"watch_records": len(w), "watch_ads_excluded": sum(1 for r in w if r["is_ad"]), "watch_user": len(w_user),
          "posts_viewed": len(w_viewed),
          "watch_technical": len(w_tech), "watch_removed_videos": sum(1 for r in w_user if r.get("removed_video")),
          "watch_activity": act_of(w_user), "watch_technical_activity": act_of(w_tech),
          "top_technical_channels": dict(collections.Counter(r["channel"] for r in w_tech if r.get("channel")).most_common(25)),
          "search_records": len(s), "search_user": len(s_user), "search_technical": len(s_tech), "search_activity": act_of(s_user),
          "subscriptions": len(agg["subscriptions"]), "subscriptions_technical": len(subs_tech), "playlists": agg["playlists"],
          "classification": "keyword regex on title/query/channel + list of known technical channels "
                            "(+ config youtube_technical_channels); heuristic, full data kept in restricted/parsed"}
    summary["youtube"] = yt

    def daily(recs, tech_ids):
        c = collections.Counter()
        for r in recs:
            d = (r.get("time") or "")[:10] or None
            c[(d, id(r) in tech_ids)] += 1
        out = collections.defaultdict(lambda: {"total": 0, "technical": 0})
        for (d, t), n in c.items():
            out[d]["total"] += n
            out[d]["technical"] += n if t else 0
        return [{"day": d, **v} for d, v in sorted(out.items(), key=lambda x: x[0] or "")]

    red = {}
    if w:
        put("restricted/parsed/youtube/watch_history.all.jsonl", jsonl_bytes(w), "normalised from watch-history.json (all items incl. ads)", "restricted", "high")
        put("raw/youtube/watch_history.technical.jsonl", jsonl_bytes(redact_obj(w_tech, red)), "technical items only (heuristic), ads excluded", "exportable", "medium")
        put("raw/youtube/watch_history.daily_counts.jsonl", jsonl_bytes(daily(w_user, {id(r) for r in w_tech})), "daily counts (all user views / technical)", "exportable", "low")
    if s:
        put("restricted/parsed/youtube/search_history.all.jsonl", jsonl_bytes(s), "normalised from search history json", "restricted", "high")
        put("raw/youtube/search_history.technical.jsonl", jsonl_bytes(redact_obj(s_tech, red)), "technical queries only (heuristic)", "exportable", "medium")
        put("raw/youtube/search_history.daily_counts.jsonl", jsonl_bytes(daily(s_user, {id(r) for r in s_tech})), "daily counts", "exportable", "low")
    if agg["subscriptions"]:
        put("restricted/parsed/youtube/subscriptions.all.jsonl", jsonl_bytes(agg["subscriptions"]), "from subscriptions csv", "restricted", "medium")
        put("raw/youtube/subscriptions.technical.jsonl", jsonl_bytes(subs_tech), "technical channels only (heuristic)", "exportable", "low")

    # ------------------------------------------------------------- My Activity
    ma = {}
    for prod, recs in agg["my_activity"].items():
        user = [r for r in recs if not r["is_ad"]]
        is_ai = bool(re.search(r"gemini|bard|assistant|mode ia|ai mode|search labs|notebooklm", prod, re.I))
        tech = user if is_ai else [r for r in user if is_technical(r.get("title"), r.get("subtitle"))]
        ma[prod] = {"records": len(recs), "user": len(user), "technical_or_ai": len(tech), "activity": act_of(user),
                    "ai_assistant_product": is_ai}
        slug = re.sub(r"[^a-z0-9]+", "-", unicodedata.normalize("NFKD", prod).encode("ascii", "ignore").decode().lower()).strip("-")
        put(f"restricted/parsed/my_activity/{slug}.all.jsonl", jsonl_bytes(recs), f"normalised My Activity ({prod})", "restricted", "high")
        put(f"raw/my_activity/{slug}.{'prompts' if is_ai else 'technical'}.jsonl", jsonl_bytes(redact_obj(tech, red)),
            "AI assistant prompts (secret-redacted)" if is_ai else "technical items only (heuristic)", "exportable",
            "high" if is_ai else "medium")
    summary["my_activity"] = ma
    summary["redactions"] = red
    summary["inventories"] = inventories
    if not dry_run:
        write_json(os.path.join(base, "account.json"), {"schema_version": SCHEMA_VERSION, "account_id": aid,
                                                        "account": account, "source": "google-takeout",
                                                        "note": "local only — the export command hashes the account address"})
        write_json(os.path.join(base, "inventory", f"import-{iso(now()).replace(':', '')}.json"), summary)
        prev = []
        mp = os.path.join(base, "manifest.json")
        if os.path.exists(mp):
            with open(mp) as f:
                prev = json.load(f).get("artefacts", [])
        cur = {m["path"]: m for m in manifest}
        arte = sorted(list(cur.values()) + [m for m in prev if m["path"] not in cur and os.path.exists(os.path.join(base, m["path"]))],
                      key=lambda m: m["path"])
        write_json(mp, {"schema_version": SCHEMA_VERSION, "collector_version": __version__, "kind": "account-import",
                        "source": "google-takeout", "account_id": aid, "updated_at": iso(now()), "artefacts": arte})
        _report(base, summary)
        for dp, dns, _ in os.walk(base):
            for d in dns:
                os.chmod(os.path.join(dp, d), 0o700)
        from ..runner import write_checksums
        write_checksums(base)
    summary["data_dir"] = base
    return summary


def _report(base: str, s: dict):
    yt = s.get("youtube", {})
    L = [f"# Import Google Takeout — compte `{s['account_id']}`\n", f"Importé le {s['imported_at']} ({s['archives']} archive(s)).\n",
         "## YouTube\n",
         f"- Visionnages : {yt.get('watch_records', 0)} enregistrements, dont publicités exclues : {yt.get('watch_ads_excluded', 0)} ; "
         f"visionnages utilisateur : {yt.get('watch_user', 0)} ; classés techniques : {yt.get('watch_technical', 0)}.",
         f"- Période des visionnages : {(yt.get('watch_activity') or {}).get('first_activity')} → {(yt.get('watch_activity') or {}).get('last_activity')} "
         f"({(yt.get('watch_activity') or {}).get('distinct_active_days')} jours distincts).",
         f"- Recherches : {yt.get('search_user', 0)} (techniques : {yt.get('search_technical', 0)}), période "
         f"{(yt.get('search_activity') or {}).get('first_activity')} → {(yt.get('search_activity') or {}).get('last_activity')}.",
         f"- Abonnements : {yt.get('subscriptions', 0)} (techniques : {yt.get('subscriptions_technical', 0)}).",
         "- Chaînes techniques les plus regardées : " + (", ".join(f"{k} ({v})" for k, v in (yt.get("top_technical_channels") or {}).items()) or "—"),
         "", "## Mon activité\n"]
    for prod, m in (s.get("my_activity") or {}).items():
        a = m["activity"]
        L.append(f"- {prod} : {m['user']} entrées ({a.get('first_activity')} → {a.get('last_activity')}), retenues : {m['technical_or_ai']}.")
    if not s.get("my_activity"):
        L.append("- Aucune donnée « Mon activité » au format JSON dans ces archives.")
    yw = yt.get("watch_activity") or {}
    L += ["", "## Avertissements\n"] + ([f"- {w}" for w in s.get("warnings", [])] or ["- Aucun."]) + (
        [f"- L'historique des visionnages ne couvre que {yw.get('distinct_active_days')} jour(s) "
         f"({yw.get('first_activity')} → {yw.get('last_activity')}) : historique YouTube probablement désactivé, "
         "suspendu ou soumis à une suppression automatique avant cette date. Rien n'est extrapolé."]
        if yw.get("distinct_active_days") is not None and yw.get("distinct_active_days") < 30 and yt.get("watch_user") else []) + [
        "", "## Limites\n",
        "- Classification technique heuristique (mots-clés FR/EN, liste de chaînes) : faux positifs et faux négatifs possibles ; "
        "les données complètes restent dans restricted/parsed/.",
        "- Un visionnage n'est ni une durée ni une compréhension ; l'historique YouTube peut avoir été mis en pause ou purgé.",
        "- Messages, vidéos mises en ligne et paramètres de chaîne : conservés dans la copie du zip, non analysés."]
    with open(os.path.join(base, "reports", "IMPORT_REPORT.md"), "w") as f:
        f.write("\n".join(L) + "\n")
    os.chmod(os.path.join(base, "reports", "IMPORT_REPORT.md"), 0o600)
