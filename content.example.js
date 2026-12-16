/* about-me: hand-written content of your page (FR / EN). TEMPLATE, every value below is fictitious.

   How to use it
   1. Copy this file outside the repository:
        mkdir -p ~/.config/about-me && cp content.example.js ~/.config/about-me/content.js
      (or point $ABOUT_ME_CONTENT, or `profile --content <file>`, at another path)
   2. Replace the examples with your own text, delete what you do not need.
   3. Run `python3 -m collector profile`: the file is copied next to the generated page.
      Without it, the page uses the fictitious site/content.js.

   What it is for
   The collector measures (hours, commits, sessions, knowledge map). This file describes what numbers
   cannot: your tools, your projects, the books you read. Nothing here is measured.
   Every key is optional; an empty list hides its section. */
window.CONTENT = {

  /* Any project, documentation domain or channel whose name CONTAINS one of these words (case ignored)
     is never shown on the page. Use it for a former employer, a client, anything private. */
  hide: ["former-employer", "client-x"],

  /* Optional: an organisation or a collection of your own tools, shown in its own section.
     The section (and its menu link) disappears when `tools` is empty or missing. */
  devutils: {
    name: "My Tools",                       // section title and menu label
    site: "https://example.org/",           // optional, shown as a link after the summary
    fr: "Les outils que je construis pour mon usage quotidien.",
    en: "The tools I build for my daily work.",
    tools: [
      {
        name: "probe-kit",
        cmd: "pk",                          // optional: the command it installs
        project: "probe-kit",               // optional: name of the git repository, to show its working days
        url: "https://example.org/tools/pk/",
        repo: "https://example.org/org/probe-kit",
        fr: ["Sondes système", "Lit procfs et sysfs et écrit un rapport JSON."],   // [subtitle, description]
        en: ["System probes", "Reads procfs and sysfs and writes a JSON report."],
        tags: ["Rust", "procfs"]
      }
    ]
  },

  /* Projects. group "42" goes to the 42 curriculum list, anything else to your own projects.
     `project` = the git repository name (folder name) so the page can show the days you worked on it. */
  projects: [
    { group: "own", name: "tiny-sched", project: "tiny-sched", url: "https://example.org/tiny-sched",
      fr: "Un ordonnanceur jouet pour comprendre le préemptif.", en: "A toy scheduler to understand preemption.",
      tags: ["C"] },
    { group: "42", name: "minishell", project: "minishell",
      fr: "Un shell Unix en C : pipes, redirections, signaux.", en: "A Unix shell in C: pipes, redirections, signals.",
      tags: ["C"] }
  ],

  /* Books: [title, author] */
  books: [
    ["Operating Systems: Three Easy Pieces", "Remzi and Andrea Arpaci-Dusseau"]
  ]
};
