"""Knowledge map: which technical notions were learned (watched, searched, read, asked) and which were practised
(committed, given to coding agents), month by month; and time invested (school presence, estimated video time).

Texts are only matched locally against a fixed list of notions; outputs are counts, months and project names.
"""
from __future__ import annotations

import collections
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


class Map:
    def __init__(self):
        self.count = collections.defaultdict(collections.Counter)      # notion -> source -> n
        self.months = collections.defaultdict(lambda: collections.defaultdict(collections.Counter))  # notion -> kind -> month
        self.first = collections.defaultdict(dict)                      # notion -> kind -> month
        self.projects = collections.defaultdict(collections.Counter)    # notion -> project -> commits
        self.edges = collections.Counter()

    def add(self, notions, source, when, project=None):
        if not notions:
            return
        kind = "learn" if source in LEARN_SOURCES else "practice"
        m = when.strftime("%Y-%m") if when else None
        for n in notions:
            self.count[n][source] += 1
            if m:
                self.months[n][kind][m] += 1
                if m < self.first[n].get(kind, "9999"):
                    self.first[n][kind] = m
            if project:
                self.projects[n][project] += 1
        ns = sorted(notions)
        for i in range(len(ns)):
            for j in range(i + 1, len(ns)):
                self.edges[(ns[i], ns[j])] += 1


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
    for idir in sorted(glob.glob(os.path.join(data_root, "imports", "chatgpt", "*"))):
        for r in _jsonl(os.path.join(idir, "raw", "chatgpt", "user_prompts.jsonl")):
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

    tot_l = sum(km.count[n][s] for n in km.count for s in LEARN_SOURCES) or 1
    tot_p = sum(km.count[n][s] for n in km.count for s in PRACTICE_SOURCES) or 1
    nodes = []
    meta = {nid: (label, group) for nid, label, group, _, _ in NOTIONS}
    for nid, (label, group) in meta.items():
        c = km.count.get(nid, collections.Counter())
        learn = sum(c[s] for s in LEARN_SOURCES)
        practice = sum(c[s] for s in PRACTICE_SOURCES)
        if learn + practice == 0:
            continue
        ls, ps = learn / tot_l, practice / tot_p
        fl, fp = km.first[nid].get("learn"), km.first[nid].get("practice")
        delay = None
        if fl and fp:
            delay = (int(fp[:4]) - int(fl[:4])) * 12 + int(fp[5:]) - int(fl[5:])
        nodes.append({"id": nid, "label": label, "group": group, "learn": learn, "practice": practice,
                      "learn_share": round(ls, 4), "practice_share": round(ps, 4),
                      "balance": round(ps / (ls + ps), 3) if ls + ps else 0.5,
                      "sources": {s: c[s] for s in LEARN_SOURCES + PRACTICE_SOURCES if c[s]},
                      "first_learned": fl, "first_practiced": fp, "months_learn_to_practice": delay,
                      "projects": [{"name": k, "commits": v} for k, v in km.projects[nid].most_common(5)],
                      "learn_months": dict(sorted(km.months[nid]["learn"].items())),
                      "practice_months": dict(sorted(km.months[nid]["practice"].items()))})
    nodes.sort(key=lambda x: -(x["learn_share"] + x["practice_share"]))
    keep = {x["id"] for x in nodes}
    edges = [{"a": a, "b": b, "weight": w} for (a, b), w in km.edges.most_common() if a in keep and b in keep and w >= 3][:90]
    return {"nodes": nodes, "edges": edges,
            "definitions": {
                "learn": "titles of YouTube videos watched, YouTube searches, documentation pages visited (title + domain), "
                         "questions to web assistants — matched against a fixed list of notions",
                "practice": "commits (subject line + file types) and prompts given to coding agents (Claude Code)",
                "balance": "practice share / (learn share + practice share), each share relative to all learn or practice "
                           "signals: 0 = only learned, 1 = only practised",
                "edges": "two notions appearing in the same video title, search, page, question, commit or prompt (>= 3 times)"}}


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


def school_time(data_root: str) -> dict:
    """42 campus presence (badge) from import-42-attendance."""
    months = collections.Counter()
    days = 0
    for idir in sorted(glob.glob(os.path.join(data_root, "imports", "42-attendance", "*"))):
        for r in _jsonl(os.path.join(idir, "raw", "42", "daily.jsonl")):
            h = r.get("hours_from_sessions") or 0
            if h:
                months[(r.get("date") or "")[:7]] += h
                days += 1
    if not months:
        return {}
    return {"hours": round(sum(months.values())), "days_present": days,
            "months": {m: round(v, 1) for m, v in sorted(months.items()) if m},
            "method": "42 campus presence measured by badge (building access), from import-42-attendance — presence, "
                      "not study time"}
