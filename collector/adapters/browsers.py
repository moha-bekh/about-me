"""Browser history: Firefox (places.sqlite), Chromium family, Safari.
Native DB snapshot -> restricted/ only. Exportable raw/ gets ONLY technical visits with cleaned URLs."""
from __future__ import annotations

import collections
import glob
import os
import re
import shutil
import urllib.parse

from ..common import Activity, iso, jsonl_bytes, norm_ts, redact_text
from ..core import Ctx, Source
from ..platform_env import chromium_roots, firefox_profile_roots, safari_dir

TECH_DOMAINS = {
    # code hosting / Q&A
    "github.com": "code_hosting", "gist.github.com": "code_hosting", "raw.githubusercontent.com": "code_hosting",
    "gitlab.com": "code_hosting", "codeberg.org": "code_hosting", "bitbucket.org": "code_hosting",
    "sourcegraph.com": "code_hosting", "grep.app": "code_hosting",
    "stackoverflow.com": "qa", "stackexchange.com": "qa", "superuser.com": "qa", "serverfault.com": "qa", "askubuntu.com": "qa",
    # rust
    "doc.rust-lang.org": "rust_docs", "docs.rs": "rust_docs", "crates.io": "rust_docs", "rust-lang.org": "rust_docs",
    "lib.rs": "rust_docs", "rust-lang.github.io": "rust_docs", "rust-unofficial.github.io": "rust_docs", "this-week-in-rust.org": "rust_docs",
    # linux / kernel / systems
    "kernel.org": "linux_kernel", "docs.kernel.org": "linux_kernel", "lwn.net": "linux_kernel", "elixir.bootlin.com": "linux_kernel",
    "lkml.org": "linux_kernel", "man7.org": "linux_docs", "linux.die.net": "linux_docs", "manpages.debian.org": "linux_docs",
    "wiki.archlinux.org": "linux_docs", "archlinux.org": "linux_docs", "wiki.osdev.org": "osdev", "osdev.org": "osdev",
    "ebpf.io": "ebpf", "docs.ebpf.io": "ebpf", "brendangregg.com": "performance", "www.brendangregg.com": "performance",
    "gnu.org": "toolchains", "gcc.gnu.org": "toolchains", "sourceware.org": "toolchains", "llvm.org": "toolchains",
    "clang.llvm.org": "toolchains", "cmake.org": "toolchains", "mesonbuild.com": "toolchains", "godbolt.org": "toolchains",
    "cppreference.com": "language_docs", "en.cppreference.com": "language_docs", "cplusplus.com": "language_docs",
    "intel.com": "hardware_docs", "developer.arm.com": "hardware_docs", "st.com": "embedded", "www.st.com": "embedded",
    "embedded.fm": "embedded", "docs.rust-embedded.org": "embedded", "probe.rs": "embedded", "platformio.org": "embedded",
    "felixcloutier.com": "hardware_docs", "uops.info": "hardware_docs", "agner.org": "hardware_docs",
    # languages / ecosystems
    "docs.python.org": "language_docs", "python.org": "language_docs", "pypi.org": "language_docs",
    "developer.mozilla.org": "web_docs", "nodejs.org": "language_docs", "npmjs.com": "language_docs", "www.npmjs.com": "language_docs",
    "typescriptlang.org": "language_docs", "www.typescriptlang.org": "language_docs", "go.dev": "language_docs", "pkg.go.dev": "language_docs",
    "ziglang.org": "language_docs", "react.dev": "web_docs", "nextjs.org": "web_docs", "vitejs.dev": "web_docs",
    "tailwindcss.com": "web_docs", "svelte.dev": "web_docs", "vuejs.org": "web_docs", "web.dev": "web_docs", "caniuse.com": "web_docs",
    "lua.org": "language_docs", "neovim.io": "editor_docs", "zed.dev": "editor_docs", "vimhelp.org": "editor_docs",
    "swift.org": "language_docs", "developer.apple.com": "platform_docs",
    # infra
    "docs.docker.com": "infra_docs", "hub.docker.com": "infra_docs", "docker.com": "infra_docs", "kubernetes.io": "infra_docs",
    "nixos.org": "infra_docs", "search.nixos.org": "infra_docs", "nix.dev": "infra_docs", "brew.sh": "infra_docs",
    "formulae.brew.sh": "infra_docs", "tailscale.com": "infra_docs", "docs.github.com": "infra_docs",
    "orbstack.dev": "infra_docs", "lima-vm.io": "infra_docs", "qemu.org": "infra_docs", "www.qemu.org": "infra_docs",
    "postgresql.org": "database_docs", "sqlite.org": "database_docs", "redis.io": "database_docs", "prisma.io": "database_docs",
    # standards / research
    "rfc-editor.org": "standards", "www.rfc-editor.org": "standards", "datatracker.ietf.org": "standards", "ietf.org": "standards",
    "w3.org": "standards", "unicode.org": "standards", "arxiv.org": "research", "dl.acm.org": "research", "acm.org": "research",
    "ieeexplore.ieee.org": "research", "usenix.org": "research", "www.usenix.org": "research", "scholar.google.com": "research",
    "semanticscholar.org": "research", "www.semanticscholar.org": "research", "researchgate.net": "research",
    "paperswithcode.com": "research", "openreview.net": "research", "huggingface.co": "ml",
    # blogs / news / learning
    "news.ycombinator.com": "tech_news", "lobste.rs": "tech_news", "dev.to": "tech_blog", "hackernoon.com": "tech_blog",
    "fasterthanli.me": "tech_blog", "without.boats": "tech_blog", "smallcultfollowing.com": "tech_blog",
    "danluu.com": "tech_blog", "jvns.ca": "tech_blog", "eli.thegreenplace.net": "tech_blog", "preshing.com": "tech_blog",
    "intra.42.fr": "learning_platform", "projects.intra.42.fr": "learning_platform", "profile.intra.42.fr": "learning_platform",
    "elearning.intra.42.fr": "learning_platform", "42.fr": "learning_platform", "cdn.intra.42.fr": "learning_platform",
    "coursera.org": "learning_platform", "udemy.com": "learning_platform", "edx.org": "learning_platform",
    "exercism.org": "learning_platform", "leetcode.com": "learning_platform", "codewars.com": "learning_platform",
    # AI docs (doc pages, not chats)
    "docs.anthropic.com": "ai_docs", "docs.claude.com": "ai_docs", "code.claude.com": "ai_docs", "platform.openai.com": "ai_docs",
    "developers.openai.com": "ai_docs", "ai.google.dev": "ai_docs", "modelcontextprotocol.io": "ai_docs",
}
AI_CHAT_DOMAINS = {"claude.ai", "chatgpt.com", "chat.openai.com", "gemini.google.com", "perplexity.ai", "www.perplexity.ai",
                   "chat.mistral.ai", "copilot.microsoft.com", "aistudio.google.com"}
LOCAL_HOSTS = {"localhost", "127.0.0.1", "0.0.0.0", "[::1]"}
SENSITIVE_PARAM = re.compile(r"(?i)(token|key|code|state|session|sid|auth|pass|sig|secret|jwt|ticket|nonce|email|mail|otp|credential|access|refresh|login|user|phone|redirect)")


EXTRA_DOMAINS: dict = {}   # filled per run from config "extra_technical_domains"


def domain_class(host: str) -> str | None:
    host = (host or "").lower()
    if EXTRA_DOMAINS:
        h = host
        while h:
            if h in EXTRA_DOMAINS:
                return EXTRA_DOMAINS[h]
            h = h.split(".", 1)[1] if "." in h else ""
    if host in LOCAL_HOSTS or host.endswith(".local") or host.endswith(".localhost"):
        return "local_dev"
    h = host
    while h:
        if h in TECH_DOMAINS:
            return TECH_DOMAINS[h]
        if h.startswith("www.") and h[4:] in TECH_DOMAINS:
            return TECH_DOMAINS[h[4:]]
        h = h.split(".", 1)[1] if "." in h else ""
    if host.startswith(("docs.", "doc.", "developer.", "developers.", "devdocs.", "wiki.", "man.")):
        return "other_docs_subdomain"
    if host.endswith(".readthedocs.io") or host.endswith(".github.io") or host.endswith(".gitbook.io"):
        return "other_docs_subdomain"
    return None


def clean_url(u: str) -> str:
    try:
        p = urllib.parse.urlsplit(u)
        q = [(k, v) for k, v in urllib.parse.parse_qsl(p.query, keep_blank_values=True) if not SENSITIVE_PARAM.search(k)]
        frag = "" if SENSITIVE_PARAM.search(p.fragment or "") or "=" in (p.fragment or "") else p.fragment
        netloc = p.hostname or ""
        if p.port:
            netloc += f":{p.port}"
        return redact_text(urllib.parse.urlunsplit((p.scheme, netloc, p.path, urllib.parse.urlencode(q), frag)))
    except Exception:
        return redact_text(u.split("?")[0])


def _load_extra(ctx):
    EXTRA_DOMAINS.clear()
    EXTRA_DOMAINS.update({k.lower(): v for k, v in (ctx.cfg.get("extra_technical_domains") or {}).items()})


def collect_firefox(ctx: Ctx):
    _load_extra(ctx)
    profiles = []
    for root in firefox_profile_roots(ctx.env):
        if os.path.isdir(root):
            profiles += [p for p in sorted(glob.glob(os.path.join(root, "*"))) if os.path.exists(os.path.join(p, "places.sqlite"))]
    if not profiles:
        Source(ctx, "browser/firefox", "browsers", "Firefox", "browser_history", "; ".join(firefox_profile_roots(ctx.env)),
               "-", "-", "-").set(status="not_found", notes="no Firefox-family profile with places.sqlite")
        return
    for prof in profiles:
        places = os.path.join(prof, "places.sqlite")
        pname = os.path.basename(prof)
        s = Source(ctx, f"browser/firefox/{pname}", "browsers", "Firefox", "browser_history", places, "sqlite",
                   "byte copy (db+wal) to temp -> consolidated snapshot in restricted/; technical visits only "
                   "(domain allow-list, cleaned URLs) exported to raw/", "high",
                   notes="Full history (incl. non-technical) is preserved ONLY in restricted/. Cookies, logins, form history, sessions NOT read.")
        con, td = ctx.sqlite_snapshot(s, places, f"browsers/firefox/{pname}/places.sqlite")
        if con is None:
            s.set(status="error")
            continue
        try:
            cols = {r[1] for r in con.execute("PRAGMA table_info(moz_historyvisits)")}
            srccol = "v.source" if "source" in cols else "NULL"
            q = f"""SELECT v.visit_date AS vd, v.visit_type AS vt, {srccol} AS src, p.url AS url, p.title AS title,
                   p.visit_count AS vc FROM moz_historyvisits v JOIN moz_places p ON p.id = v.place_id ORDER BY v.visit_date"""
            synced = 0
            rows, ai_daily = [], collections.Counter()
            allact, techact = Activity(), Activity()
            classes, domains = collections.Counter(), collections.Counter()
            total = 0
            for r in con.execute(q):
                total += 1
                d = norm_ts(r["vd"])
                if r["src"] == 4:
                    synced += 1
                allact.add(d)
                try:
                    host = (urllib.parse.urlsplit(r["url"]).hostname or "").lower()
                except Exception:
                    host = ""
                if host in AI_CHAT_DOMAINS:
                    ai_daily[(host, d.strftime("%Y-%m-%d") if d else None)] += 1
                    continue
                cls = domain_class(host)
                if r["url"].startswith(("file:", "about:", "moz-extension:")) or cls is None:
                    continue
                techact.add(d)
                classes[cls] += 1
                domains[host] += 1
                rows.append({"visit_time": iso(d), "url": clean_url(r["url"]), "title": redact_text(r["title"] or "") or None,
                             "domain": host, "class": cls, "visit_type": r["vt"], "visit_source": r["src"],
                             "place_visit_count": r["vc"]})
            s.activity.merge(allact)
            s.d["record_count"] = total
            s.metrics = {"total_visits_all_sites": total, "technical_visits_exported": len(rows),
                         "visits_marked_synced_from_other_devices": synced,
                         "synced_note": "moz_historyvisits.source = 4 (SOURCE_SYNCED): visit imported by Firefox Sync from another device",
                         "technical_activity": techact.to_dict(), "visits_by_class": dict(classes.most_common()),
                         "top_technical_domains": dict(domains.most_common(50)),
                         "ai_chat_visits_by_domain": _sum_by_domain(ai_daily),
                         "classification": "domain allow-list (scripts/lecollect/browsers.py TECH_DOMAINS) + docs./developer. subdomains + localhost"}
            ctx.write_derived(s, f"raw/browsers/firefox_{pname}.technical_visits.jsonl", jsonl_bytes(rows),
                              "filtered: technical domains only; URL query params with sensitive names and fragments with '=' removed; credentials redacted", "medium")
            ctx.write_derived(s, f"raw/browsers/firefox_{pname}.ai_chat_daily_counts.jsonl",
                              jsonl_bytes([{"domain": h, "day": dd, "visits": n} for (h, dd), n in sorted(ai_daily.items(), key=lambda x: (x[0][1] or "", x[0][0]))]),
                              "aggregate: AI chat page visits per domain per day (no URL/title)", "low")
            s.transform("technical allow-list filter + URL cleaning for raw/ export")
            s.set(status="collected" if ctx.collect else "inventoried",
                  completeness="limited by Firefox history expiration (places.history.expiration) and profile age")
        except Exception as e:
            s.error("query", e, places)
        finally:
            con.close()
            shutil.rmtree(td, ignore_errors=True)


CHROME_EPOCH_OFFSET = 11644473600  # seconds between 1601-01-01 and 1970-01-01


def _sum_by_domain(daily):
    c = collections.Counter()
    for (h, _), n in daily.items():
        c[h] += n
    return dict(c)


def chrome_time(us):
    if not us:
        return None
    return norm_ts(us / 1e6 - CHROME_EPOCH_OFFSET)


def export_visits(ctx, s, rows_iter, name):
    """Common filter for any browser: returns metrics, writes technical visits + AI daily counts."""
    rows, ai_daily = [], collections.Counter()
    allact, techact = Activity(), Activity()
    classes, domains = collections.Counter(), collections.Counter()
    total = 0
    for d, url, title, vc, vt in rows_iter:
        total += 1
        allact.add(d)
        try:
            host = (urllib.parse.urlsplit(url).hostname or "").lower()
        except Exception:
            host = ""
        if host in AI_CHAT_DOMAINS:
            ai_daily[(host, d.strftime("%Y-%m-%d") if d else None)] += 1
            continue
        cls = domain_class(host)
        if cls is None or url.startswith(("file:", "about:", "chrome:", "chrome-extension:", "moz-extension:")):
            continue
        techact.add(d)
        classes[cls] += 1
        domains[host] += 1
        rows.append({"visit_time": iso(d), "url": clean_url(url), "title": redact_text(title or "") or None,
                     "domain": host, "class": cls, "visit_type": vt, "url_visit_count": vc})
    s.activity.merge(allact)
    s.d["record_count"] += total
    ctx.write_derived(s, f"raw/browsers/{name}.technical_visits.jsonl", jsonl_bytes(rows),
                      "filtered: technical domains only; sensitive URL params removed; credentials redacted", "medium")
    ctx.write_derived(s, f"raw/browsers/{name}.ai_chat_daily_counts.jsonl",
                      jsonl_bytes([{"domain": h, "day": dd, "visits": n} for (h, dd), n in sorted(ai_daily.items(), key=lambda x: (x[0][1] or "", x[0][0]))]),
                      "aggregate: AI chat page visits per domain per day (no URL/title)", "low")
    return {"total_visits_all_sites": total, "technical_visits_exported": len(rows), "technical_activity": techact.to_dict(),
            "visits_by_class": dict(classes.most_common()), "top_technical_domains": dict(domains.most_common(50)),
            "ai_chat_visits_by_domain": _sum_by_domain(ai_daily)}


def collect_chromium(ctx: Ctx):
    _load_extra(ctx)
    for name, root in chromium_roots(ctx.env).items():
        key = "browser/" + name.lower().replace(" ", "-").replace("(", "").replace(")", "")
        if not os.path.exists(root):
            Source(ctx, key, "browsers", name, "browser_history", root, "sqlite", "-", "high").set(status="not_found")
            continue
        try:
            entries = os.listdir(root)
        except PermissionError as e:
            s = Source(ctx, key, "browsers", name, "browser_history", root, "sqlite", "not collected", "high")
            s.set(status="inaccessible", notes="blocked by OS privacy protection (macOS TCC). Not bypassed. Granting Full "
                                               "Disk Access to the terminal would allow it — user decision, see NEXT_STEPS.")
            s.error("access", f"{e} (TCC protected)", root, "warning")
            continue
        profiles = [os.path.join(root, e) for e in sorted(entries)
                    if (e == "Default" or e.startswith("Profile ")) and os.path.exists(os.path.join(root, e, "History"))]
        if not profiles:
            Source(ctx, key, "browsers", name, "browser_history", root, "sqlite", "-", "high").set(
                status="not_found", notes="no profile with a History database")
        for prof in profiles:
            pn = os.path.basename(prof).replace(" ", "_")
            hist = os.path.join(prof, "History")
            s = Source(ctx, f"{key}/{pn}", "browsers", name, "browser_history", hist, "sqlite",
                       "byte copy to temp -> consolidated snapshot in restricted/; technical visits only exported to raw/. "
                       "Cookies, Login Data, Web Data, sessions NOT read.", "high")
            con, td = ctx.sqlite_snapshot(s, hist, f"browsers/{key.split('/')[1]}/{pn}/History.sqlite")
            if con is None:
                s.set(status="error")
                continue
            try:
                q = """SELECT v.visit_time AS vt_, u.url AS url, u.title AS title, u.visit_count AS vc, v.transition AS tr
                       FROM visits v JOIN urls u ON u.id = v.url ORDER BY v.visit_time"""
                it = ((chrome_time(r["vt_"]), r["url"], r["title"], r["vc"], (r["tr"] or 0) & 0xFF) for r in con.execute(q))
                s.metrics = export_visits(ctx, s, it, f"{key.split('/')[1]}_{pn}")
                s.transform("technical allow-list filter + URL cleaning for raw/ export")
                s.set(status="collected" if ctx.collect else "inventoried", completeness="limited by Chromium history retention (~90 days)")
            except Exception as e:
                s.error("query", e, hist)
            finally:
                con.close()
                shutil.rmtree(td, ignore_errors=True)


def collect_safari(ctx: Ctx):
    p = safari_dir(ctx.env)
    if not p:
        return
    s = Source(ctx, "browser/safari", "browsers", "Safari", "browser_history", os.path.join(p, "History.db"), "sqlite",
               "not collected", "high")
    if not os.path.exists(p):
        s.set(status="not_found")
        return
    try:
        os.listdir(p)
        s.set(status="found_not_collected", notes="readable, but no Safari collector in this version (see NEXT_STEPS)")
    except PermissionError as e:
        s.set(status="inaccessible", notes="blocked by macOS privacy protection (TCC). Not bypassed. Granting Full Disk "
                                           "Access to the terminal would allow it — user decision, see NEXT_STEPS.")
        s.error("access", f"{e} (TCC protected)", p, "warning")
