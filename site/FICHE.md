# Fiche d'essai — about-me · page profil · Pro Max + Frontend Design + GSAP

- **Identifiant, date et pattern** : `about-me/site` · 11 décembre 2026 · page profil (portfolio de données), pattern
  Pro Max « Scroll-Triggered Storytelling » (chapitres, indicateur de progression, lecture complète sans effet).
- **Statut** : réalisé (premier essai, brouillon local, non publié).
- **Référence du code** : `site/index.html`, `site/style.css`, `site/app.js`, `site/vendor/` (GSAP 3.15.0 + ScrollTrigger,
  copiés de `ui-ux-bench/vendor/gsap`). Données : `python3 -m collector profile` → `<data-root>/profile/profile.json` et
  la page prête à ouvrir dans `<data-root>/profile/site/index.html`. Captures 1440×900, 390×844 et mouvement réduit
  prises dans un dossier temporaire de session (non versionnées).

## Agent, skills et consigne

- Agent : Claude Code, modèle Claude Opus 5.5.
- Skills chargés : `ui-ux-pro-max` puis `frontend-design` ; GSAP depuis le vendor du banc.
- Consigne (résumé) : « utilise Pro Max + Frontend Design (+ GSAP) et la fiche du banc ui-ux-bench pour générer un
  exemple de front qui expose la data et met en valeur mon profil ; but final : page about-me sur devutils ou portfolio ;
  fais déjà un test ».

## Requêtes Pro Max et décisions

- `--design-system "developer portfolio personal data storytelling systems engineer" --variance 7 --motion 6 --density 5`
  → pattern Scroll-Triggered Storytelling (**retenu**), style Brutalism et palette monochrome + bleu (**non retenus** :
  identiques à l'essai Lune du banc et sans lien avec le sujet), typographie Caveat / Quicksand manuscrite
  (**non retenue** : registre « invitation / lifestyle », contraire à un profil d'ingénieur système).
- Relance ciblée (une seule, conformément au skill) : `--domain typography "technical engineering precise data"`
  → Fira Code / Fira Sans, Exo / Roboto Mono, JetBrains Mono / IBM Plex : écartées (mono pour les libellés = défaut
  générique signalé par Frontend Design).
- `--domain chart "time series activity heatmap"` → **retenu** : légende chiffrée, valeurs au focus, tableau de repli,
  pas de couleur seule.
- `--domain gsap "scroll reveal timeline draw"` → **retenu** en partie : révélation au scroll limitée à un seul bloc,
  `matchMedia` pour le mouvement réduit.

## Plan Frontend Design (après relecture)

- Plan initial rejeté : chiffres géants + fond sombre + accent vert (défaut n° 2 du skill, « stat cards »).
- Concept retenu : la page se lit comme un **visualiseur de trace** (vernaculaire du sujet : perf, Perfetto, eBPF).
  Le hero est la trace elle-même : trois pistes (code, agents IA, apprentissage) mois par mois, curseur souris/clavier,
  barre de progression de lecture en guise de tête de lecture.
- Couleurs : papier `#E9EDEF`, encre `#14202B`, pistes cobalt `#1F4FD1` / violet `#8E3AA7` / sarcelle `#0F7B6C`,
  jaune signal `#F2C230` réservé au curseur et au focus.
- Typographie : une seule famille, Schibsted Grotesk (Google Fonts, repli système), chiffres tabulaires seulement
  sur les nombres.
- Mouvement : une séquence au chargement (nom, phrase, tracé des barres), une révélation des barres de projets au
  scroll, une ouverture de détail au clic. Tout est coupé sous `prefers-reduced-motion`.

## Vérifications

- Chromium (Playwright, build local) à 1440×900, 390×844 et en mouvement réduit : aucune erreur console, aucun débordement
  horizontal, curseur de trace au clavier (← →), ouverture d'un projet (`aria-expanded`), bouton « Afficher les autres ».
- Corrections faites après relecture des captures : ponctuation élargie par `tabular-nums`, trace vide sur 2024 (début
  au premier mois actif), heatmap saturée (échelle racine carrée), paires terme/valeur désalignées, définitions en
  français, graphiques illisibles sur mobile (défilement dans leur boîte).
- Non fait : audit Axe, lecteur d'écran réel, mesure de performance.

## Limites

- Données d'une seule machine + imports présents ici (pas le Mac, pas les sauvegardes, pas 42) : la trace commence
  réellement en juillet 2026 pour le code.
- Noms de projets non filtrés hors `high_sensitivity_paths` : à valider (`profile.hidden_projects`,
  `profile.rename_projects` dans config.json) avant toute publication.
- Phrase d'accroche générée : à remplacer par `profile.headline`.

## Itération 2 — heures investies et carte des connaissances (11 décembre 2026)

- Demande : montrer les heures investies (école + vidéos) et un graphe des notions apprises / pratiquées.
- Données : présence 42 importée depuis l'export xlsx du tableau de bord (lecture du xlsx ajoutée à
  `import-42-attendance`, 0 écart avec les totaux journaliers) ; temps de vidéo **estimé** (Takeout ne donne pas
  les durées) : écart avec la vue suivante plafonné à 45 min, affiché avec sa fourchette.
- Carte : ~40 notions (`collector/knowledge.py`), une ligne par domaine, position horizontale = équilibre
  appris / pratiqué, taille = volume ; liens de co-occurrence affichés seulement pour la notion choisie ;
  panneau de détail (sources, premier mois appris / pratiqué, délai, projets) ; tableau de repli complet.
- Itérations après captures : nuage force-directed illisible → lignes par domaine ; libellés alternés
  au-dessus / en dessous ; liens masqués hors sélection ; graduations des heures arrondies ; débordement mobile
  corrigé (`min-width: 0` sur la grille).
- Limites : correspondance par mots-clés (faux positifs / négatifs possibles) ; les questions à Gemini pèsent
  lourd dans « appris » ; le temps de code n'est pas mesuré.

## Itération 3 — page recentrée, FR/EN, clair/sombre (11 décembre 2026)

- Retirés à la demande : frise d'activité mensuelle, rythme horaire, nombre de commits, lignes de code, répartition des
  langages par lignes, part des commits co-signés. Projets classés par jours actifs.
- Carte des connaissances : unité = jour distinct (un jour de 80 commits compte une fois) ; langages sortis du graphe
  (outils, listés dessous) ; liens pondérés par association (jours ensemble / √(jours a × jours b)) pour qu'aucune
  notion ne devienne le moyeu par simple fréquence. Rendu « Obsidian » : simulation de forces, survol qui éclaire les
  voisins, glisser-déposer, panoramique, zoom, vue agrandie en dialogue modal.
- Langue : FR / EN (bouton, mémorisé, sinon langue du navigateur) ; thème clair / sombre (bouton, mémorisé, sinon
  préférence système, appliqué avant le premier rendu).
- `profile.hide_terms` (config) : masque projets et PR dont le nom contient un terme.
