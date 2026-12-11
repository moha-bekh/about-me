/* Hand-written page content (FR / EN). FICTITIOUS EXAMPLE: the real file lives outside this repository
   ($ABOUT_ME_CONTENT, or ~/.config/about-me/content.js) and `python3 -m collector profile` copies it into the page.
   Not measured: it describes tools and projects. `project` links an entry to a measured project (working days).
   `hide`: any project, documentation domain or channel whose name contains one of these words is never shown. */
window.CONTENT = {
  hide: ["former-employer"],
  devutils: {
    site: "https://example.org/",
    org: "https://example.org/org",
    tools: [
      { name: "probe-kit", cmd: "pk", project: "probe-kit", url: "https://example.org/tools/pk/", repo: "https://example.org/org/probe-kit",
        fr: ["Sondes système", "Exemple fictif : un outil qui lit procfs et sysfs et écrit un rapport JSON."],
        en: ["System probes", "Fictitious example: a tool that reads procfs and sysfs and writes a JSON report."],
        tags: ["Rust", "procfs"] }
    ]
  },
  projects: [
    { group: "own", name: "tiny-sched", project: "tiny-sched",
      fr: "Exemple fictif : un ordonnanceur jouet.", en: "Fictitious example: a toy scheduler.", tags: ["C"] },
    { group: "42", name: "shell", url: "https://example.org/shell",
      fr: "Exemple fictif : un shell Unix en C.", en: "Fictitious example: a Unix shell in C.", tags: ["C"] }
  ],
  books: [["Operating Systems: Three Easy Pieces", "Remzi and Andrea Arpaci-Dusseau"]]
};
