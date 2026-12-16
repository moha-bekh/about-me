"""Knowledge map: which technical notions were learned (watched, searched, read, asked) and which were practised
(committed, given to coding agents), month by month; and time invested (school presence, estimated video time).

Texts are only matched locally against a fixed list of notions; outputs are counts, months and project names.
"""
from __future__ import annotations

import collections
import math
import datetime as dt
import glob
import json
import os
import re

# id, label, group, pattern on text (titles, queries, prompts, commit subjects), file-extension hints for commits
NOTIONS = [
    ("rust", "Rust", "Langages", r"\brust(?:lang|acean)?\b|\bcargo\b|\btokio\b|borrow checker", (".rs",)),
    ("c", "C", "Langages", r"\blangage c\b|\bc programming\b|\bin c\b|\bpointeurs?\b|\bpointers?\b|\bmalloc\b", (".c", ".h")),
    ("cpp", "C++", "Langages", r"c\+\+|\bcpp\b", (".cpp", ".cc", ".hpp")),
    ("go", "Go", "Langages", r"\bgolang\b|\bgo (?:language|routine)|\bgoroutines?\b", (".go",)),
    ("python", "Python", "Langages", r"\bpython\b|\bpip\b|\bpytest\b|\bdjango\b|\bflask\b", (".py",)),
    ("typescript", "TypeScript / JS", "Langages", r"\btypescript\b|\bjavascript\b|\bnode\.?js\b|\bbun\b|\bdeno\b", (".ts", ".tsx", ".js", ".mjs")),
    ("zig", "Zig", "Langages", r"\bzig\b", (".zig",)),
    ("asm", "Assembleur", "Langages", r"\bassembl(?:y|eur)\b|\basm\b|\bnasm\b|\bx86 asm", (".s", ".asm")),
    ("kernel", "Noyau Linux", "Systèmes", r"\bkernel\b|\bnoyau\b|\bkmod\b|\bkernel modules?\b|\blkml\b", ()),
    ("syscalls", "Appels système", "Systèmes", r"\bsyscalls?\b|\bappels? système\b|\bptrace\b|\bstrace\b|\bseccomp\b", ()),
    ("ebpf", "eBPF", "Systèmes", r"\be?bpf\b|\bbpftrace\b|\blibbpf\b|\bkprobes?\b|\buprobes?\b|\btracepoints?\b|\bfentry\b|\busdt\b|\bxdp\b", (".bpf.c",)),
    ("tracing", "Traçage et observabilité", "Performance", r"\btrac(?:ing|eur|er|es?)\b|\bftrace\b|\bobservabilit|\bopentelemetry\b|\botel\b|\bflame ?graphs?\b", ()),
    ("perf", "Performance et benchmark", "Performance", r"\bbenchmarks?\b|\bbench\b|\blatenc|\bthroughput\b|\bperf\b|\bprofil(?:ing|er|age)\b|\bvalgrind\b|\bcachegrind\b|\bcallgrind\b|\boptimi[sz]", ()),
    ("memory", "Mémoire", "Systèmes", r"\bmemory\b|\bmémoire\b|\ballocat(?:or|eur|ion)\b|\bmmap\b|\bpage ?cache\b|\bheap\b|\bpaging\b|\bvirtual memory\b|\bnuma\b", ()),
    ("sched", "Ordonnancement", "Systèmes", r"\bschedul(?:er|ing)\b|\bsched_ext\b|\bscx\b|\bordonnanc|\beevdf\b|\bcfs\b|\bcontext switch", ()),
    ("concurrency", "Concurrence", "Systèmes", r"\bconcurren|\bthreads?\b|\bmutex|\block-?free\b|\batomics?\b|\basync\b|\bfutex\b|\bparallel", ()),
    ("network", "Réseau", "Systèmes", r"\bnetwork|\bréseau|\btcp\b|\budp\b|\bsockets?\b|\bquic\b|\bdns\b|\bwireguard\b|\btailscale\b", ()),
    ("storage", "Fichiers et stockage", "Systèmes", r"\bfile ?systems?\b|\bsystème de fichiers\b|\bext4\b|\bbtrfs\b|\bvfs\b|\binodes?\b|\bio_uring\b|\bnvme\b|\bfsync\b", ()),
    ("virt", "Virtualisation", "Infrastructure", r"\bkvm\b|\bqemu\b|\bvirtuali[sz]|\bhypervis|\bfirecracker\b|\borbstack\b|\bvirtual machines?\b", ()),
    ("containers", "Conteneurs", "Infrastructure", r"\bdocker\b|\bcontainers?\b|\bconteneurs?\b|\bpodman\b|\bkubernetes\b|\bk8s\b|\bcgroups?\b|\bnamespaces?\b", ("dockerfile",)),
    ("osdev", "OS from scratch", "Systèmes", r"\bosdev\b|\bbootloader\b|\buefi\b|\binterrupts?\b|\b(?:idt|gdt)\b|\bwrite an os\b|\bown os\b|\bfrom scratch os\b", ()),
    ("gpu", "GPU", "Matériel", r"\bgpus?\b|\bcuda\b|\bvulkan\b|\bshaders?\b|\bnvidia\b|\brocm\b|\bgraphics cards?\b|\bcartes? graphiques?\b", (".cu",)),
    ("cpu", "CPU et micro-architecture", "Matériel", r"\bcpus?\b|\bcache miss|\bsimd\b|\bavx\b|\brisc-?v\b|\barm64\b|\bbranch predict|\bmicro-?architect|\bprocesseurs?\b", ()),
    ("embedded", "Embarqué", "Matériel", r"\bembedded\b|\bembarqué|\bstm32\b|\barduino\b|\bmicrocontr|\bfirmware\b|\bfpga\b|\besp32\b", ()),
    ("compilers", "Compilateurs", "Langages", r"\bcompil(?:er|ateur)s?\b|\bllvm\b|\blexer\b|\bparsers?\b|\bcodegen\b|\bmlir\b|\bxla\b|\bhlo\b|\binterpr[eé]t", ()),
    ("db", "Bases de données", "Données", r"\bdatabases?\b|\bbases? de données\b|\bsql\b|\bpostgres|\bsqlite\b|\bredis\b|\bmongodb\b|\bquery engine\b|\bjoins?\b", (".sql",)),
    ("distributed", "Systèmes distribués", "Données", r"\bdistributed\b|\bdistribu[ée]s?\b|\bconsensus\b|\braft\b|\bkafka\b|\bmicroservices?\b|\bgrpc\b", ()),
    ("frontend", "Interfaces web", "Web", r"\breact\b|\bsvelte\b|\bcss\b|\bhtml\b|\bfrontend\b|\bfront-end\b|\btailwind\b|\bnext\.?js\b|\bvue\b|\bgsap\b", (".css", ".html", ".svelte", ".vue")),
    ("backend", "API et backend", "Web", r"\bapi\b|\brest\b|\bgraphql\b|\bbackend\b|\baxum\b|\bexpress\b|\bwebhooks?\b|\bhttp server", ()),
    ("security", "Sécurité", "Sécurité", r"\bsecurity\b|\bsécurité\b|\bexploits?\b|\bvulnerab|\bctf\b|\bcrypto(?:graph)|\btls\b|\bsandbox|\bpentest|\bcve\b", ()),
    ("infra", "Infra et CI/CD", "Infrastructure", r"\bgithub actions\b|\bci\b|\bterraform\b|\bansible\b|\bnixos?\b|\bdeploy|\bdéploi|\bvps\b|\bsystemd\b|\bcaddy\b|\bnginx\b", (".tf", ".nix")),
    ("distros", "Distributions et paquets", "Infrastructure", r"\barch ?linux\b|\bpacman\b|\baur\b|\bdebian\b|\bubuntu\b|\bfedora\b|\bdistros?\b|\bdistributions? linux\b|\bflatpak\b|\brpm\b|\bapt\b", ()),
    ("git", "Git", "Outils", r"\bgit\b|\brebase\b|\bmerge conflicts?\b|\bbisect\b|\bworktrees?\b", ()),
    ("shell", "Shell et terminal", "Outils", r"\bbash\b|\bzsh\b|\bshell\b|\btmux\b|\bneovim\b|\bvim\b|\bterminal\b|\bdotfiles\b", (".sh", ".zsh", ".bash")),
    ("llm", "LLM et agents IA", "IA", r"\bllms?\b|\bgpt\b|\bclaude\b|\banthropic\b|\bopenai\b|\btransformers?\b|\binference\b|\binférence\b|\bai agents?\b|\bagents? ia\b|\bprompts?\b|\brag\b|\bmcp\b|\bfine-?tun|\bqwen\b|\bllama\b|\bmistral\b", ()),
    ("ml", "Machine learning", "IA", r"\bmachine learning\b|\bdeep learning\b|\bneural net|\bréseaux? de neurones\b|\bpytorch\b|\btensors?\b|\bjax\b", ()),
    ("algo", "Algorithmes", "Fondamentaux", r"\balgorithm|\balgorithme|\bdata structures?\b|\bstructures? de données\b|\bleetcode\b|\bcomplexit|\bdynamic programming\b|\bhash ?maps?\b|\bbinary tree", ()),
    ("math", "Mathématiques", "Fondamentaux", r"\bmath(?:s|ématiques|ematics)?\b|\blinear algebra\b|\balgèbre\b|\bprobabilit|\bstatisti", ()),
    ("design", "Design d'interface", "Web", r"\bui ?/ ?ux\b|\bux\b|\bui design\b|\bweb design\b|\btypograph|\bfigma\b|\bdesign system", ()),
    ("product", "Produit et business", "Produit", r"\bstartups?\b|\bsaas\b|\bpricing\b|\bmarketing\b|\bbusiness\b|\bentrepreneur|\bfreelanc|\bclients?\b", ()),
]
_RX = [(nid, re.compile(rx, re.I)) for nid, _, _, rx, _ in NOTIONS]
_EXT = [(nid, exts) for nid, _, _, _, exts in NOTIONS if exts]

LEARN_SOURCES = ("videos", "searches", "docs", "questions")
PRACTICE_SOURCES = ("commits", "agent_prompts")


def match(text: str) -> set:
    if not text:
        return set()
    t = re.sub(r"https?://\S+", " ", text[:4000])
    return {nid for nid, rx in _RX if rx.search(t)}


def match_paths(paths) -> set:
    out = set()
    for p in paths:
        pl = p.lower()
        base = os.path.basename(pl)
        for nid, exts in _EXT:
            if any(pl.endswith(e) or base == e for e in exts):
                out.add(nid)
    return out


def _jsonl(path):
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    try:
                        yield json.loads(line)
                    except json.JSONDecodeError:
                        continue


def _t(v):
    from .common import norm_ts
    return norm_ts(v)


LABEL_EN = {"cpp": "C++", "typescript": "TypeScript / JS", "asm": "Assembly", "kernel": "Linux kernel", "syscalls": "System calls",
            "tracing": "Tracing and observability", "perf": "Performance and benchmarking", "memory": "Memory", "sched": "Scheduling",
            "concurrency": "Concurrency", "network": "Networking", "storage": "Files and storage", "virt": "Virtualization",
            "containers": "Containers", "osdev": "OS from scratch", "cpu": "CPU and micro-architecture", "embedded": "Embedded",
            "compilers": "Compilers", "db": "Databases", "distributed": "Distributed systems", "frontend": "Web interfaces",
            "backend": "APIs and backend", "security": "Security", "infra": "Infra and CI/CD", "distros": "Distributions and packages",
            "shell": "Shell and terminal", "llm": "LLMs and AI agents", "ml": "Machine learning", "algo": "Algorithms",
            "math": "Mathematics", "design": "Interface design", "product": "Product and business"}
LANGUAGE_IDS = {"rust", "c", "cpp", "go", "python", "typescript", "zig"}   # tools; kept out of the links of the map
GROUP_EN = {"Données": "Data", "Fondamentaux": "Foundations", "IA": "AI", "Infrastructure": "Infrastructure", "Langages": "Languages",
            "Matériel": "Hardware", "Outils": "Tools", "Performance": "Performance", "Produit": "Product", "Systèmes": "Systems",
            "Sécurité": "Security", "Web": "Web"}


class Map:
    """Everything is counted in distinct DAYS, not items: a burst of 80 commits (or 80 agent prompts) on one day
    weighs as much as one day of reading. Volume of output says little about knowledge; returning to a notion does."""

    def __init__(self):
        self.days = collections.defaultdict(lambda: collections.defaultdict(set))     # notion -> source -> {day}
        self.kdays = collections.defaultdict(lambda: collections.defaultdict(set))    # notion -> learn|practice -> {day}
        self.proj = collections.defaultdict(lambda: collections.defaultdict(set))     # notion -> project -> {day}
        self.edge_days = collections.defaultdict(set)                                  # (a, b) -> {day}

    def add(self, notions, source, when, project=None):
        if not notions or not when:
            return
        kind = "learn" if source in LEARN_SOURCES else "practice"
        day = when.strftime("%Y-%m-%d")
        for n in notions:
            self.days[n][source].add(day)
            self.kdays[n][kind].add(day)
            if project:
                self.proj[n][project].add(day)
        ns = sorted(notions)
        for i in range(len(ns)):
            for j in range(i + 1, len(ns)):
                self.edge_days[(ns[i], ns[j])].add(day)


def build_knowledge(data_root: str, machines: list, project_of_repo: dict, hidden_repo_ids: set) -> dict:
    km = Map()
    # ---- learned: YouTube (titles of user views, searches), Gemini questions, documentation visits
    for idir in sorted(glob.glob(os.path.join(data_root, "imports", "google-takeout", "*"))):
        for r in _jsonl(os.path.join(idir, "restricted", "parsed", "youtube", "watch_history.all.jsonl")):
            if not r.get("is_ad") and r.get("action", "watched") == "watched":
                km.add(match(r.get("title") or ""), "videos", _t(r.get("time")))
        for r in _jsonl(os.path.join(idir, "restricted", "parsed", "youtube", "search_history.all.jsonl")):
            if not r.get("is_ad") and r.get("query"):
                km.add(match(r["query"]), "searches", _t(r.get("time")))
        for g in glob.glob(os.path.join(idir, "raw", "my_activity", "*.prompts.jsonl")):
            for r in _jsonl(g):
                km.add(match(r.get("title") or ""), "questions", _t(r.get("time")))
    for src in ("chatgpt", "claude-ai"):  # questions asked to web assistants
        for idir in sorted(glob.glob(os.path.join(data_root, "imports", src, "*"))):
            for r in _jsonl(os.path.join(idir, "raw", src, "user_prompts.jsonl")):
                km.add(match(r.get("text") or ""), "questions", _t(r.get("time")))
    for mdir in machines:
        for f in glob.glob(os.path.join(mdir, "raw", "browsers", "*.technical_visits.jsonl")):
            for v in _jsonl(f):
                if v.get("class") not in ("local_dev", "code_hosting"):
                    km.add(match((v.get("title") or "") + " " + (v.get("domain") or "")), "docs", _t(v.get("visit_time")))
    # ---- practised: commits (subject + file types), prompts given to coding agents
    seen = set()
    for mdir in machines:
        for rj in glob.glob(os.path.join(mdir, "raw", "git", "*", "repo.json")):
            with open(rj, encoding="utf-8") as f:
                repo = json.load(f)
            if repo.get("vendored") or repo["id"] in hidden_repo_ids:
                continue
            proj = project_of_repo.get(repo["id"])
            for c in _jsonl(os.path.join(os.path.dirname(rj), "commits.jsonl")):
                if c.get("authored_by_user") != "confirmed" or c.get("hash") in seen:
                    continue
                seen.add(c["hash"])
                paths = [x.get("path") or "" for x in c.get("files") or [] if isinstance(x, dict)]
                ns = match(c.get("subject") or "") | match_paths(paths)
                km.add(ns, "commits", _t(c.get("author_date")), proj)
        for r in _jsonl(os.path.join(mdir, "raw", "ai-agents", "claude-code", "history.jsonl")):
            km.add(match(r.get("display") or ""), "agent_prompts", _t(r.get("timestamp")))
    for idir in sorted(glob.glob(os.path.join(data_root, "imports", "claude-code", "*"))):
        for r in _jsonl(os.path.join(idir, "raw", "claude-code", "user_prompts.jsonl")):
            km.add(match(r.get("text") or ""), "agent_prompts", _t(r.get("time")))

    meta = {nid: (label, group) for nid, label, group, _, _ in NOTIONS}
    tot_l = sum(len(km.kdays[n]["learn"]) for n in km.kdays) or 1
    tot_p = sum(len(km.kdays[n]["practice"]) for n in km.kdays) or 1
    nodes = []
    for nid, (label, group) in meta.items():
        ld, pd = km.kdays[nid]["learn"], km.kdays[nid]["practice"]
        if not ld and not pd:
            continue
        ls, ps = len(ld) / tot_l, len(pd) / tot_p
        fl, fp = (min(ld)[:7] if ld else None), (min(pd)[:7] if pd else None)
        delay = (int(fp[:4]) - int(fl[:4])) * 12 + int(fp[5:]) - int(fl[5:]) if fl and fp else None
        months = lambda ds: dict(sorted(collections.Counter(d[:7] for d in ds).items()))
        nodes.append({"id": nid, "label": label, "label_en": LABEL_EN.get(nid, label), "group": group,
                      "group_en": GROUP_EN.get(group, group), "is_language": nid in LANGUAGE_IDS,
                      "learn_days": len(ld), "practice_days": len(pd), "active_days": len(ld | pd),
                      "learn_share": round(ls, 4), "practice_share": round(ps, 4),
                      "balance": round(ps / (ls + ps), 3) if ls + ps else 0.5,
                      "sources": {s: len(km.days[nid][s]) for s in LEARN_SOURCES + PRACTICE_SOURCES if km.days[nid][s]},
                      "first_learned": fl, "first_practiced": fp, "months_learn_to_practice": delay,
                      "projects": [{"name": p, "days": len(d)} for p, d in
                                   sorted(km.proj[nid].items(), key=lambda kv: -len(kv[1]))[:5]],
                      "learn_months": months(ld), "practice_months": months(pd)})
    nodes.sort(key=lambda x: -(x["learn_share"] + x["practice_share"]))
    concept = {x["id"]: x["active_days"] for x in nodes if not x["is_language"]}
    edges = []
    for (a, b), ds in km.edge_days.items():
        if a in concept and b in concept and len(ds) >= 3:
            # association, not raw co-occurrence: a notion present everywhere does not become the hub of the map
            edges.append({"a": a, "b": b, "days": len(ds), "weight": round(len(ds) / math.sqrt(concept[a] * concept[b]), 4)})
    edges.sort(key=lambda e: -e["weight"])
    edges = edges[:80]
    return {"nodes": nodes, "edges": edges,
            "definitions": {
                "unit": "distinct days: a notion counts once per day and per source, however many items mention it",
                "learn": "titles of YouTube videos watched, YouTube searches, documentation pages visited (title + domain), "
                         "questions to web assistants — matched against a fixed list of notions",
                "practice": "commits (subject line + file types) and prompts given to coding agents (Claude Code)",
                "balance": "practice share / (learn share + practice share), each share relative to all learn or practice "
                           "days: 0 = only learned, 1 = only practised",
                "edges": "notions met on the same day in the same item, >= 3 days, weighted by days / sqrt(days_a * days_b); "
                         "languages are kept out of the links"}}


# ------------------------------------------------------------------ time invested
def video_time(data_root: str, cap_min: float = 45.0) -> dict:
    """Estimated watch time of technical videos from the gap to the next view (no durations in Takeout).
    low  = only gaps shorter than the cap (a view followed by nothing within the cap counts 0)
    mid  = low + the median of those gaps for each view that ends a session
    high = every gap capped (a session end counts the full cap)."""
    from .imports.google_takeout import is_technical
    rows = []
    for idir in sorted(glob.glob(os.path.join(data_root, "imports", "google-takeout", "*"))):
        for r in _jsonl(os.path.join(idir, "restricted", "parsed", "youtube", "watch_history.all.jsonl")):
            if not r.get("is_ad") and r.get("action", "watched") == "watched" and r.get("time"):
                t = _t(r["time"])
                if t:
                    rows.append((t, is_technical(r.get("title"), r.get("channel"))))
    rows.sort()
    if len(rows) < 2:
        return {}
    gaps = []
    for i, (t, tech) in enumerate(rows):
        g = (rows[i + 1][0] - t).total_seconds() / 60 if i + 1 < len(rows) else None
        if tech:
            gaps.append((t, g))
    inside = sorted(g for _, g in gaps if g is not None and g < cap_min)
    med = inside[len(inside) // 2] if inside else 0
    per_month = collections.defaultdict(lambda: [0.0, 0.0, 0.0])
    for t, g in gaps:
        m = t.strftime("%Y-%m")
        if g is not None and g < cap_min:
            for k in range(3):
                per_month[m][k] += g
        else:
            per_month[m][1] += med
            per_month[m][2] += cap_min
    lo, mid, hi = (sum(v[k] for v in per_month.values()) / 60 for k in range(3))
    return {"technical_views": len(gaps), "hours_low": round(lo), "hours_mid": round(mid), "hours_high": round(hi),
            "cap_minutes": cap_min, "median_gap_minutes": round(med, 1),
            "months": {m: round(v[1] / 60, 1) for m, v in sorted(per_month.items())},
            "method": f"no video durations in Google Takeout: each technical view counts the time until the next view, "
                      f"if shorter than {int(cap_min)} min; a view ending a session counts the median gap "
                      f"({round(med, 1)} min) in the central estimate, 0 in the low one and {int(cap_min)} min in the high one"}


def _month_range(a: str, b: str) -> list:
    out, y, m = [], int(a[:4]), int(a[5:7])
    while f"{y:04d}-{m:02d}" <= b:
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def school_time(data_root: str, floor: dict | None = None) -> dict:
    """42 campus presence (badge, and workstation sessions when the export has them) from import-42-attendance.

    `floor` (config `school_hours_floor`): {"from": "YYYY-MM", "to": "YYYY-MM", "hours_per_month": h, "reason": "..."}
    for months the badge under-records (time was logged elsewhere): each month of the range counts at least h hours.
    The added hours are kept apart (`months_added`, `hours_added`) so a page can show them as declared, not measured."""
    months = collections.Counter()
    days = 0
    for idir in sorted(glob.glob(os.path.join(data_root, "imports", "42-attendance", "*"))):
        for r in _jsonl(os.path.join(idir, "raw", "42", "daily.jsonl")):
            h = r.get("hours_from_sessions") or 0
            if h:
                months[(r.get("date") or "")[:7]] += h
                days += 1
    months.pop("", None)
    if not months:
        return {}
    sources = set()
    for idir in sorted(glob.glob(os.path.join(data_root, "imports", "42-attendance", "*"))):
        sources.update(r.get("source") or "" for r in _jsonl(os.path.join(idir, "raw", "42", "sessions.jsonl")))
    workstations = any("workstation" in s.lower() for s in sources)
    badge = {m: round(v, 1) for m, v in sorted(months.items())}
    added = {}
    if floor and floor.get("from") and floor.get("to") and floor.get("hours_per_month"):
        for m in _month_range(floor["from"], floor["to"]):
            gap = round(float(floor["hours_per_month"]) - badge.get(m, 0), 1)
            if gap > 0:
                added[m] = gap
    total = {m: round(badge.get(m, 0) + added.get(m, 0), 1) for m in sorted(set(badge) | set(added))}
    out = {"hours": round(sum(months.values()) + sum(added.values())), "days_present": days, "months": total,
           "method": ("42 campus presence: badge (building access) and sessions on the school workstations, merged "
                      "without double counting, from import-42-attendance — presence, not study time") if workstations else
                     ("42 campus presence measured by badge (building access), from import-42-attendance — presence, "
                      "not study time"),
           "sources": sorted(s for s in sources if s)}
    if added:
        out.update({"hours_badge": round(sum(months.values())), "hours_added": round(sum(added.values())),
                    "months_badge": badge, "months_added": added,
                    "floor": {k: floor.get(k) for k in ("from", "to", "hours_per_month", "reason")}})
        out["method"] += (f"; from {floor['from']} to {floor['to']} each month counts at least {floor['hours_per_month']} h "
                          f"(declared floor: {floor.get('reason') or 'badge under-records this period'}), "
                          f"{out['hours_added']} h added")
    return out
