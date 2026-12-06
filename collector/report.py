#!/usr/bin/env python3
"""Generate reports/*.md from inventory/*.json. Only computed metrics are shown.
Can be run standalone: python3 scripts/report.py [collection_dir]"""
from __future__ import annotations

import collections
import json
import os
import sys


def _load(p, default=None):
    try:
        with open(p) as f:
            return json.load(f)
    except Exception:
        return default


def _jsonl(p):
    try:
        with open(p) as f:
            return [json.loads(l) for l in f if l.strip()]
    except Exception:
        return []


def h(n):
    n = float(n or 0)
    for u in ("B", "KiB", "MiB", "GiB"):
        if n < 1024:
            return f"{n:.0f} {u}" if u == "B" else f"{n:.1f} {u}"
        n /= 1024
    return f"{n:.1f} TiB"


def d10(s):
    return (s or "—")[:10]


def table(headers, rows):
    out = ["| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    for r in rows:
        out.append("| " + " | ".join(str(x).replace("|", "\\|").replace("\n", " ") if x is not None else "—" for x in r) + " |")
    return "\n".join(out)


def generate_reports(out: str, run_meta=None):
    inv = os.path.join(out, "inventory")
    machine = _load(os.path.join(out, "machine.json"), {})
    srcs = (_load(os.path.join(inv, "sources.json"), {}) or {}).get("sources", [])
    repo_doc = _load(os.path.join(inv, "repositories.json"), {}) or {}
    repos, idents = repo_doc.get("repositories", []), repo_doc.get("identities", [])
    cov = _load(os.path.join(inv, "coverage.json"), {}) or {}
    errors = _jsonl(os.path.join(inv, "errors.jsonl"))
    integ = _load(os.path.join(inv, "source_integrity.json"), {}) or {}
    manifest = _load(os.path.join(out, "manifest.json"), {}) or {}
    run_meta = run_meta or {k: manifest.get(k) for k in ("mode", "started_at", "finished_at", "duration_s", "collector_version")}
    by_key = {s["key"]: s for s in srcs}
    rep = os.path.join(out, "reports")
    os.makedirs(rep, mode=0o700, exist_ok=True)

    def raw_restricted_bytes():
        tot = {"raw": 0, "restricted": 0}
        for top in tot:
            for dp, _, fns in os.walk(os.path.join(out, top)):
                for fn in fns:
                    tot[top] += os.path.getsize(os.path.join(dp, fn))
        return tot
    vol = raw_restricted_bytes()

    cl = by_key.get("claude-code/projects", {}).get("metrics", {}).get("sessions", {})
    cx = by_key.get("codex/sessions", {}).get("metrics", {}).get("sessions", {})
    zt = by_key.get("zed/agent-threads", {}).get("metrics", {}).get("threads")
    gm = by_key.get("git/repositories", {}).get("metrics", {})
    shell_srcs = [s for s in srcs if s["category"] == "shells" and s.get("metrics", {}).get("commands") is not None]
    n_cmds = sum(s["metrics"]["commands"] for s in shell_srcs)
    docm = by_key.get("documentation/inventory", {}).get("metrics", {})
    tech_kinds = {k: v for k, v in (docm.get("by_kind") or {}).items() if k not in ("boilerplate", "agent_skill")}
    ff = [s for s in srcs if s["key"].startswith("browser/firefox/") and s.get("metrics")]
    status_count = collections.Counter(s["status"] for s in srcs)
    first_by_cat = {}
    for s in srcs:
        if s.get("first_activity"):
            c = s["category"]
            first_by_cat[c] = min(first_by_cat.get(c, s["first_activity"]), s["first_activity"])
    first_by_cat_txt = ", ".join(f"{k} {d10(v)}" for k, v in sorted(first_by_cat.items(), key=lambda x: x[1])) or "aucune"
    home_birth = machine.get("home_birthtime")

    # ---------------------------------------------------------------- SUMMARY
    S = [f"# Learning Engine — Phase 00 — Synthèse\n",
         f"Machine `{machine.get('label')}` (`{machine.get('machine_id')}`), {machine.get('macos', {}).get('productName') or (machine.get('distro') or {}).get('PRETTY_NAME') or machine.get('os')} "
         f"{machine.get('macos', {}).get('productVersion', '')} {machine.get('architecture')}, fuseau {machine.get('timezone')}.  ",
         f"Exécution : mode **{run_meta.get('mode')}**, {run_meta.get('started_at')} → {run_meta.get('finished_at')} ({run_meta.get('duration_s')} s), collecteur v{run_meta.get('collector_version')}.\n",
         "## Chiffres clés (calculés)\n",
         table(["Indicateur", "Valeur", "Définition"], [
             ["Sessions Claude Code (transcripts principaux)", cl.get("main_sessions"), "1 fichier projects/<dir>/<uuid>.jsonl"],
             ["Conversations Claude Code (≥ 1 prompt humain)", cl.get("conversations_with_user_prompt"), ""],
             ["Transcripts de sous-agents Claude", cl.get("subagent_transcripts"), "<session>/subagents/*.jsonl"],
             ["Prompts humains Claude Code (sessions principales)", cl.get("user_prompts"), "hors tool_result, méta, slash-commands"],
             ["Sessions Codex CLI", cx.get("sessions"), "1 fichier rollout-*.jsonl"],
             ["Conversations Codex (≥ 1 message utilisateur)", cx.get("conversations_with_user_message"), ""],
             ["Messages utilisateur Codex", cx.get("user_messages"), "hors blocs de contexte injectés"],
             ["Threads agent Zed", zt, "table threads de threads.db"],
             ["Repositories Git trouvés", gm.get("repositories_found"), "dont vendored : " + str((gm.get("repositories_by_category") or {}).get("third_party_vendored", 0))],
             ["Commits attribués à l'utilisateur (par repo)", gm.get("commits_attributed_to_user"), "confirmés + probables, non dédupliqués entre clones"],
             ["Commits attribués — hash uniques", gm.get("unique_commit_hashes_attributed_to_user"), "dédupliqués entre clones"],
             ["Commits attribués — identité confirmée", gm.get("commits_attributed_to_user_confirmed"), "email = git config global"],
             ["Commandes shell historisées", n_cmds, "toutes sources shell, sans horodatage"],
             ["Documents inventoriés", docm.get("documents"), "md/txt/pdf/… hors dépendances"],
             ["Documents techniques (hors boilerplate/skills)", sum(tech_kinds.values()), ""],
             ["Visites web techniques (Firefox)", sum(s["metrics"].get("technical_visits_exported", 0) for s in ff), "liste blanche de domaines"],
             ["Volume collecté raw/ (candidats à l'export)", h(vol["raw"]), ""],
             ["Volume collecté restricted/ (privé)", h(vol["restricted"]), ""],
             ["Sources : statuts", ", ".join(f"{k}={v}" for k, v in sorted(status_count.items())), ""],
             ["Erreurs / avertissements journalisés", len(errors), "inventory/errors.jsonl"],
         ]), "",
         "## Couverture temporelle — constat principal\n",
         f"Période cible : {cov.get('period_start')} → {cov.get('period_end')} ({cov.get('months_in_period')} mois). "
         f"Mois sans aucune activité horodatée dans les données locales : **{len(cov.get('months_without_any_activity', []))}** "
         f"({', '.join(cov.get('months_without_any_activity', [])[:3])} … {', '.join(cov.get('months_without_any_activity', [])[-2:])}).\n",
         f"Première activité horodatée par famille de sources : {first_by_cat_txt}. "
         "Les sources dont l'historique commence tard reflètent l'âge de l'installation locale ou les politiques de rétention "
         "des applications, pas nécessairement l'absence d'activité. Voir DATA_QUALITY.md et NEXT_STEPS.md.\n",
         "## Rapports\n", "- COLLECTION_REPORT.md — détail par source\n- DATA_QUALITY.md — qualité, lacunes, limites\n"
         "- PRIVACY_REPORT.md — risques et traitements\n- NEXT_STEPS.md — compléments recommandés\n"]
    with open(os.path.join(rep, "SUMMARY.md"), "w") as f:
        f.write("\n".join(S))

    # ------------------------------------------------------ COLLECTION REPORT
    C = ["# Rapport de collecte — Phase 00\n", "## 1. Environnement détecté\n",
         table(["Élément", "Valeur"], [
             ["OS", f"{machine.get('macos', {}).get('productName') or (machine.get('distro') or {}).get('PRETTY_NAME') or machine.get('os')} {machine.get('macos', {}).get('productVersion', '')}, kernel {machine.get('kernel_release')}"],
             ["Matériel", f"{machine.get('hardware_model') or machine.get('virtualization_hint') or ''} — {machine.get('cpu')} — {machine.get('cpu_count')} cœurs"],
             ["Architecture", machine.get("architecture")], ["Hostname", machine.get("hostname")],
             ["Utilisateur / home", f"{machine.get('user')} — {machine.get('home')}"],
             ["Fuseau horaire", f"{machine.get('timezone')} (UTC{machine.get('utc_offset_now')})"],
             ["Disque (racine des données)", f"libre {h(machine.get('disk_data_root', {}).get('free_bytes'))} / {h(machine.get('disk_data_root', {}).get('total_bytes'))}"],
             ["Shell de login", machine.get("shells", {}).get("login_shell")],
             ["Historiques shell présents", ", ".join(machine.get("shells", {}).get("history_files_present", []))],
             ["Agents IA installés", ", ".join(f"{k} ({(v.get('version') or '').strip()})" for k, v in machine.get("ai_agents_installed", {}).items())],
             ["Éditeurs / IDE (outils CLI détectés)", ", ".join(k for k in machine.get("dev_tools", {}) if k in ("nvim", "vim", "zed", "code", "cursor", "emacs"))],
             ["Applications installées (GUI)", ", ".join(a.rsplit(".", 1)[0] for a in machine.get("applications", []))[:400]],
             ["Identifiant machine", machine.get("machine_id")],
         ]), "",
         "Outils de développement détectés : " + ", ".join(f"`{k}` {(v.get('version') or '')[:40]}" for k, v in machine.get("dev_tools", {}).items()) + "\n",
         "## 2. Sources découvertes et traitement\n"]
    for cat in ("ai-agents", "git", "shells", "editors", "documentation", "browsers", "development-tools", "excluded"):
        rows = []
        for s in [x for x in srcs if x["category"] == cat]:
            rows.append([s["key"], s["status"], s.get("file_count") or "", h(s.get("size_bytes")) if s.get("size_bytes") else "",
                         s.get("record_count") or "", f"{d10(s.get('first_activity'))} → {d10(s.get('last_activity'))}" if s.get("first_activity") else "—",
                         s.get("privacy_risk"), (s.get("notes") or "")[:160]])
        if rows:
            C += [f"### {cat}\n", table(["Source", "Statut", "Fichiers", "Taille", "Enreg.", "Activité (données)", "Risque", "Notes"], rows), ""]
    C += ["## 3. Agents IA — détail\n"]
    cm = by_key.get("claude-code/projects", {}).get("metrics", {})
    if cm:
        C += [f"**Claude Code** — projets : {', '.join(cm.get('projects', []))}.  ",
              f"Modèles (messages assistant distincts) : {', '.join(f'{k}: {v}' for k, v in cm.get('models', {}).items())}.  ",
              f"Appels d'outils : {cl.get('tool_calls')} — top : {', '.join(f'{k} ({v})' for k, v in list(cm.get('tools_top30', {}).items())[:12])}.  ",
              f"Tokens (somme des usages déclarés) : {', '.join(f'{k}={v:,}' for k, v in cm.get('token_usage_sum', {}).items())}.\n"]
    xm = by_key.get("codex/sessions", {}).get("metrics", {})
    if xm:
        C += [f"**Codex CLI** — sessions : {cx.get('sessions')} (dont archivées : {cx.get('sessions_archived')}), tours : {cx.get('turns')}, "
              f"appels d'outils : {cx.get('tool_calls')}.  ",
              f"Modèles par tour : {', '.join(f'{k}: {v}' for k, v in xm.get('models_by_turn', {}).items())}.\n"]
    hcl = by_key.get("claude-code/history", {})
    hcx = by_key.get("codex/history.jsonl", {})
    C += [f"Historiques de prompts : Claude `history.jsonl` = {hcl.get('record_count')} entrées ({d10(hcl.get('first_activity'))} → {d10(hcl.get('last_activity'))}); "
          f"Codex `history.jsonl` = {hcx.get('record_count')} entrées ({d10(hcx.get('first_activity'))} → {d10(hcx.get('last_activity'))}).\n"]
    other = [s for s in srcs if s["key"].startswith("agent-detect/")]
    C += ["Autres agents recherchés : " + "; ".join(f"{s['application']} → {s['status']}" for s in other) + "\n"]

    C += ["## 4. Repositories Git\n", f"Règle d'attribution : {gm.get('identity_rule')}.  ", f"{gm.get('note_duplicates')}.\n"]
    rr = sorted([r for r in repos if r.get("category") != "third_party_vendored"], key=lambda r: r.get("user_last_commit") or "", reverse=True)
    C += [table(["Repo", "Type", "Remote", "Commits", "Dont user", "Autres", "1er commit user", "Dernier commit user", "Jours actifs", "+/− lignes user", "Langages (fichiers suivis)"],
                [[r["rel"], r["kind"], (list(r.get("remotes", {}).values()) or ["(aucun)"])[0], r.get("commits_extracted"), r.get("commits_by_user"),
                  r.get("commits_by_others"), d10(r.get("user_first_commit")), d10(r.get("user_last_commit")), r.get("user_active_days"),
                  f"+{r.get('user_lines_added', 0)}/−{r.get('user_lines_deleted', 0)}",
                  ", ".join(list((r.get("languages_by_tracked_files") or {}).keys())[:4])] for r in rr]), ""]
    vend = [r for r in repos if r.get("category") == "third_party_vendored"]
    C += [f"Repositories tiers/vendored (plugins nvim/tmux, checkouts cargo, sous-modules externes…) : {len(vend)}, "
          f"dont avec commits de l'utilisateur : {sum(1 for r in vend if r.get('commits_by_user'))}.\n",
          "Identités d'auteur rencontrées (hors 'other') :\n",
          table(["Nom", "Email", "Commits", "Correspondance"], [[i["author_name"], i["author_email"], i["commits_all_repos"], i["match"]]
                                                                for i in idents if i["match"] != "other"]), "",
          f"Lignes modifiées par l'utilisateur par langage (numstat, heuristique d'extension) : "
          + ", ".join(f"{k}: {v:,}" for k, v in list((gm.get("user_changed_lines_by_language") or {}).items())[:15]) + "\n"]

    C += ["## 5. Historiques shell\n"]
    for s in shell_srcs:
        m = s["metrics"]
        C += [f"**{s['key']}** — {m['commands']} commandes, horodatées : {m['with_timestamp']}. {s.get('notes') or ''}  ",
              "Catégories (heuristiques) : " + ", ".join(f"{k} {v}" for k, v in m["categories"].items()) + ".  ",
              "Programmes les plus fréquents : " + ", ".join(f"{k} {v}" for k, v in list(m["top_programs"].items())[:20]) + ".\n"]
    C += ["## 6. Navigateurs\n"]
    for s in ff:
        m = s["metrics"]
        ta = m.get("technical_activity", {})
        C += [f"**{s['key']}** — visites totales (tous sites, non exportées) : {m['total_visits_all_sites']} ; "
              f"visites techniques exportées : {m['technical_visits_exported']} ({d10(ta.get('first_activity'))} → {d10(ta.get('last_activity'))}).  ",
              "Par classe : " + ", ".join(f"{k} {v}" for k, v in m["visits_by_class"].items()) + ".  ",
              "Domaines principaux : " + ", ".join(f"{k} {v}" for k, v in list(m["top_technical_domains"].items())[:20]) + ".  ",
              "Visites de chats IA (comptage agrégé) : " + (", ".join(f"{k} {v}" for k, v in m.get("ai_chat_visits_by_domain", {}).items()) or "aucune") + ".\n"]
    for s in srcs:
        if s["category"] == "browsers" and s["status"] == "inaccessible":
            C += [f"- {s['application']} : **inaccessible** — {s['notes']}"]
    C += ["", "## 7. Documentation\n", table(["Type", "Nombre"], sorted((docm.get("by_kind") or {}).items(), key=lambda x: -x[1])), "",
          f"Copiés (texte ≤ 2 MiB, hors chemins sensibles) vers restricted/documentation : {docm.get('copied_to_restricted')}.\n"]
    arch = by_key.get("archives/listing", {}).get("metrics", {}).get("archives", [])
    if arch:
        C += ["Archives repérées (listées, non extraites) :\n",
              table(["Archive", "Taille", "Membres", "mtime membres min → max"],
                    [[a["path"], h(a["size"]), a.get("members"), f"{d10(a.get('member_mtime_min'))} → {d10(a.get('member_mtime_max'))}"] for a in arch]), ""]
    C += ["## 8. Sources ignorées / exclues et justification\n",
          table(["Source", "Statut", "Justification"], [[s["key"], s["status"], s.get("notes")] for s in srcs
                                                         if s["status"] in ("excluded", "inaccessible", "metadata_only", "found_not_collected")]), "",
          "## 9. Volume\n",
          f"raw/ : {h(vol['raw'])} — restricted/ : {h(vol['restricted'])} — artefacts au manifeste : {manifest.get('artefacts_count', 'voir manifest.json')}.\n",
          "## 10. Intégrité\n",
          f"Fichiers sources vérifiés après collecte : {integ.get('checked')} ; inchangés : {integ.get('unchanged')} ; "
          f"modifiés : {len(integ.get('changed', []))} ; disparus : {len(integ.get('missing', []))}.\n"]
    if integ.get("changed"):
        C += ["Fichiers modifiés pendant l'exécution (écrits par leur application propriétaire, actives pendant la collecte) :\n",
              table(["Chemin", "Taille avant", "Taille après", "mtime après"],
                    [[c["path"].replace(machine.get("home", ""), "~"), c["size_before"], c["size_after"], c["mtime_after"]] for c in integ["changed"]]), ""]
    C += ["Les checksums de toute la collection sont dans `checksums.sha256` (vérification : `python3 -m collector verify`, ou `shasum -a 256 -c checksums.sha256` / `sha256sum -c checksums.sha256` depuis le répertoire de données).\n"]
    with open(os.path.join(rep, "COLLECTION_REPORT.md"), "w") as f:
        f.write("\n".join(C))

    # ------------------------------------------------------------- DATA QUALITY
    Q = ["# Qualité des données — Phase 00\n", "## 1. Couverture temporelle par source\n",
         table(["Source", "Première activité", "Dernière activité", "Enreg. horodatés", "Sans horodatage", "Mois couverts / " + str(cov.get("months_in_period")), "Avant 2023-11"],
               [[k, d10(v["first_activity"]), d10(v["last_activity"]), v["timestamped_records"], v["records_without_timestamp"],
                 v["months_covered_in_period"], v["records_before_period"]] for k, v in sorted(cov.get("sources", {}).items())
                if v["timestamped_records"] or v["records_without_timestamp"]]), "",
         f"Mois de la période sans aucune donnée horodatée : {', '.join(cov.get('months_without_any_activity', [])) or 'aucun'}.\n",
         "Activité mensuelle (enregistrements horodatés, toutes sources ; Git = commits de tous auteurs) :\n"]
    mm = cov.get("months_matrix", {})
    keys = sorted({k for v in mm.values() for k in v})
    short = {k: k.split("/")[-1][:18] for k in keys}
    Q += [table(["Mois"] + [short[k] for k in keys], [[m] + [mm[m].get(k, "") for k in keys] for m in mm if mm[m]]), ""]
    Q += ["## 2. Lacunes, troncatures, sources désactivées\n"]
    for s in srcs:
        if s.get("completeness") and s["status"] in ("collected", "inventoried") and s.get("completeness") not in ("snapshot", "listing"):
            Q.append(f"- **{s['key']}** — complétude : {s['completeness']}. {s.get('notes') or ''}")
    blocked_web = sorted({s["application"] for s in srcs if s["category"] == "browsers" and s["status"] == "inaccessible"})
    Q += [*([f"- Navigateurs **{'** et **'.join(blocked_web)}** : historiques non lus (protection de l'OS, ex. TCC macOS) "
             "→ trou de couverture web."] if blocked_web else []),
          *[f"- **{s['key']}** : {s['metrics']['commands']} commandes, {s['metrics']['with_timestamp']} horodatées. {s.get('notes') or ''}" for s in shell_srcs],
          "- **Claude Code** supprime par défaut les transcripts de plus de 30 jours (`cleanupPeriodDays`) : l'absence de sessions anciennes n'implique pas une absence d'usage.",
          f"- **Première activité par famille** : {first_by_cat_txt}. Toute période antérieure non couverte doit provenir d'autres "
          "machines, de remotes Git ou d'exports de comptes.", ""]
    Q += ["## 3. Horodatages\n",
          table(["Source", "Sans horodatage", "Incohérents (futur / < 2000)"],
                [[s["key"], s.get("records_without_timestamp"), s.get("incoherent_timestamps")] for s in srcs
                 if (s.get("records_without_timestamp") or s.get("incoherent_timestamps"))]), "",
          "- Les dates de documents sont des dates **système de fichiers** (mtime/birthtime) : elles reflètent souvent la date de clone / copie sur cette machine, pas la date de rédaction.",
          "- Git : `author_date` peut être réécrite (rebase, amend, import) ; `committer_date` est conservée à côté.", "",
          "## 4. Doublons (conservés dans les données brutes)\n",
          "- Commits présents dans plusieurs clones ou sous-modules : comptés par repo, et dédupliqués par hash dans la synthèse.",
          "- Codex : `thread_history_1.sqlite` est une projection des fichiers rollout (doublon assumé, conservé seulement dans restricted/).",
          "- Claude : les messages assistant en streaming apparaissent sur plusieurs lignes JSONL (même `message.id`) ; les métriques dédupliquent par id.",
          "- Les documents copiés dans plusieurs dossiers (copies, sauvegardes, clones) apparaissent plusieurs fois dans l'inventaire ; même sha256 = même contenu.", "",
          "## 5. Fichiers corrompus / formats inconnus / erreurs\n"]
    perr = [f for f in _jsonl(os.path.join(inv, "files.jsonl")) if f.get("parse_errors") or f.get("sqlite_integrity") not in (None, "ok")]
    Q += [f"- Lignes JSONL non parsables : {sum(f.get('parse_errors') or 0 for f in perr)} dans {len(perr)} fichier(s)." if perr else "- Aucune ligne JSONL non parsable ; toutes les bases SQLite copiées passent `PRAGMA integrity_check`.",
          "- Formats natifs conservés mais non décodés en phase 00 : zoxide `db.zo` (bincode), Neovim ShaDa (msgpack), blobs compressés des threads Zed, `tui-thread-reference-capabilities` de Codex (exclu, format inconnu).",
          f"- Erreurs / avertissements journalisés : {len(errors)} (inventory/errors.jsonl) — par étape : "
          + ", ".join(f"{k} {v}" for k, v in collections.Counter(e['stage'] for e in errors).most_common()) + ".", "",
          "## 6. Attribution et données générées automatiquement\n",
          f"- Commits : attribués par identité (email/nom) ; `probable` = à valider. Un commit ne prouve ni un travail manuel ni une maîtrise : il peut être généré ou co-écrit par un agent IA ({gm.get('user_commits_with_ai_coauthor_trailer', 0)} commits utilisateur portent un trailer Co-Authored-By/Generated-By d'un outil IA ; l'absence de trailer ne prouve rien).",
          "- Transcripts IA : contiennent des contenus générés par les modèles, des sorties d'outils et des blocs injectés automatiquement (CLAUDE.md, AGENTS.md, contexte d'environnement) ; seuls les prompts humains sont comptés comme tels.",
          "- Historique shell : les commandes collées ne sont pas distinguables des commandes tapées ; les agents IA exécutent généralement leurs commandes dans des shells non interactifs qui n'écrivent pas l'historique (non vérifié agent par agent).",
          "- Repositories tiers (plugins, dépendances) : marqués `third_party_vendored`, exclus des totaux utilisateur.", "",
          "## 7. Limites méthodologiques\n",
          "- Une **session** n'est pas une durée de travail ; le nombre de **commandes** n'est pas un temps ni une compétence ; une **réponse IA** n'est pas une connaissance acquise ; un **commit** n'est pas une contribution entièrement humaine ; une **visite de documentation** n'est pas une maîtrise.",
          "- Aucune durée d'activité n'a été extrapolée. Les catégories de commandes et de domaines sont des heuristiques par expressions régulières / listes blanches.",
          "- Les comptes de tokens proviennent des champs `usage` déclarés dans les logs, non vérifiés.",
          "- Les métriques couvrent uniquement ce qui subsiste localement au moment de la collecte.", ""]
    with open(os.path.join(rep, "DATA_QUALITY.md"), "w") as f:
        f.write("\n".join(Q))

    # ---------------------------------------------------------------- PRIVACY
    red = collections.Counter()
    for s in srcs:
        for k, v in (s.get("redactions") or {}).items():
            red[k] += v
    hs_count = sum(1 for f in _jsonl(os.path.join(inv, "files.jsonl")) if f.get("sensitivity") == "high")
    red_src = [(s["key"], sum((s.get("redactions") or {}).values())) for s in srcs if s.get("redactions")]
    P = ["# Rapport de confidentialité — Phase 00\n", "## 1. Principes appliqués\n",
         "- Aucune donnée transmise à un service externe ; aucun appel réseau effectué par les scripts ; pas de sudo ; aucune installation.",
         "- Collection créée avec umask 077 (répertoires 700, fichiers 600). `.gitignore` bloque tout versionnement des données.",
         "- `raw/` = données exportables (expurgées) ; `restricted/` = copies natives nécessitant une revue manuelle, **à ne jamais inclure dans une archive exportable par défaut**.",
         "- Fichiers jamais lus : clés SSH/GPG, tokens (`~/.codex/auth.json`, `~/.config/gh`, `~/.docker/config.json`, `~/.kube`), cookies, mots de passe/identifiants navigateur, environnements de session, sauvegardes de `~/.claude.json`.", "",
         "## 2. Expurgation des secrets\n",
         f"Remplacements effectués dans les copies `raw/` : **{sum(red.values())}** — par type : {', '.join(f'{k} {v}' for k, v in red.most_common()) or 'aucun'}.\n",
         table(["Source", "Remplacements"], red_src) if red_src else "", "",
         "Motifs : blocs de clé privée, clés Anthropic/OpenAI/GitHub/GitLab/AWS/Google/Slack/Stripe/npm/Tailscale, JWT, en-têtes Bearer, identifiants dans les URL, "
         "affectations `password=/token=/secret=/api_key=` avec valeur ≥ 12 caractères (lettres + chiffres). "
         "Chaque fichier expurgé a sa copie native intacte dans `restricted/native/`.",
         "Limite : détection par motifs — un secret au format inhabituel peut subsister ; inversement, certaines valeurs non secrètes ont pu être masquées. Une revue manuelle est recommandée avant tout partage.", "",
         "## 3. Risques par source\n",
         table(["Source", "Risque", "Traitement"], [[s["key"], s["privacy_risk"], s["collection_method"][:140]] for s in srcs
                                                    if s["privacy_risk"] in ("high", "critical") and s["status"] in ("collected", "inventoried", "metadata_only")]), "",
         "## 4. Points d'attention\n",
         "- **Transcripts IA** : contiennent des chemins, extraits de code, contenus de fichiers lus par les agents et éventuellement des données de tiers ; les noms de projets peuvent révéler des clients ou des personnes.",
         f"- **Chemins à haute sensibilité** (config `high_sensitivity_paths` + mots-clés contrat/mail/facture…) : documents uniquement inventoriés, sans copie ni titre — {hs_count} fichier(s).",
         f"- **Chemins exclus** (config `excluded_paths`) : non parcourus — {', '.join(s['origin_path'].replace(machine.get('home', ''), '~') for s in srcs if s['key'].startswith('excluded/config/')) or 'aucun'}.",
         "- **Historique Firefox complet** : uniquement dans `restricted/` ; `raw/` ne contient que les visites de domaines techniques, URL nettoyées des paramètres sensibles.",
         "- **Historiques shell** : copies natives dans `restricted/`, versions expurgées dans `raw/`.",
         "- **Identités** : `inventory/repositories.json` contient noms et emails des auteurs Git (y compris de tiers) — à filtrer avant publication.",
         "- **Documentation** : copies uniquement dans `restricted/documentation/`.", ""]
    with open(os.path.join(rep, "PRIVACY_REPORT.md"), "w") as f:
        f.write("\n".join(P))

    arch_list = by_key.get("archives/listing", {}).get("metrics", {}).get("archives", [])
    # -------------------------------------------------------------- NEXT STEPS
    N = ["# Prochaines étapes — compléter les données\n",
         f"## Combler les périodes non couvertes ({len(cov.get('months_without_any_activity', []))} mois sans aucune donnée horodatée)\n",
         "1. **Autres machines** (PC, VPS, machines de 42, VM) : `git clone` du collecteur puis `python3 -m collector doctor`, `discover`, `collect` ; chaque machine a son `machine_id`, les données se fusionnent ensuite.",
         "2. **Remotes Git** : des projets peuvent n'exister que sur leur remote ; un clone complet de vos dépôts (à faire vous-même) enrichirait l'historique Git.",
         f"3. **Archives locales** listées dans COLLECTION_REPORT §7 ({len(arch_list)} archive(s)) : à examiner manuellement ; elles peuvent contenir des historiques d'une autre machine.",
         "4. **Exports de comptes** (hors périmètre de cette phase) : données claude.ai / ChatGPT, Google Takeout, intra 42 (projets, logtime).", "",
         "## Sources bloquées\n",
         *([f"- **{s['application']}** : inaccessible — {s.get('notes')}" for s in srcs if s['status'] == 'inaccessible'] or ["- Aucune source bloquée."]),
         *(["", "Sur macOS, les sources protégées par TCC peuvent être incluses en accordant temporairement « Accès complet au disque » au terminal, puis en relançant `collect`. Décision qui vous appartient."]
           if any(s["status"] == "inaccessible" for s in srcs) else []), "",
         "## Améliorer la qualité future des traces\n",
         "- zsh : activer `setopt EXTENDED_HISTORY` et augmenter `SAVEHIST`/`HISTSIZE` (ex. 100000) pour obtenir des commandes horodatées et non tronquées.",
         "- Claude Code : définir `cleanupPeriodDays` élevé dans `~/.claude/settings.json` pour conserver les transcripts.",
         "- Relancer la collecte régulièrement (`python3 -m collector collect`) : les versions précédentes des artefacts modifiés sont conservées dans `_previous/`.", "",
         "## Validation manuelle requise\n",
         "- Valider les identités Git `probable` (inventory/repositories.json → identities).",
         "- Revoir `restricted/` avant tout export ; vérifier les expurgations dans `raw/` (PRIVACY_REPORT §2).",
         "- Qualifier les dépôts et dossiers de tiers (clients, sauvegardes d'autres personnes) : les ajouter à `excluded_paths` ou les approuver.", "",
         "## Hors périmètre (phases suivantes)\n",
         "Moteur d'analyse, dashboard, classification sémantique, graphe de connaissances, scores, estimation d'heures, fusion Takeout : non commencés.\n"]
    with open(os.path.join(rep, "NEXT_STEPS.md"), "w") as f:
        f.write("\n".join(N))


if __name__ == "__main__":
    generate_reports(os.path.realpath(sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.expanduser("~"), "learning-engine-collection")))
