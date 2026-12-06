# Privacy and safety rules (enforced by the code)

1. **Code / data separation.** No data ever lives in the repository. `doctor` fails if the data root is inside it;
   `audit-repo` scans files and Git history for personal markers and secrets before any push.
2. **Read-only on sources.** Binary read only; SQLite via private copies; Git read-only commands; no sudo; no network;
   no installation; subprocesses run with a sandboxed HOME.
3. **Never read:** SSH/GPG keys, password stores, cloud/registry/Kubernetes/GitHub CLI credentials, agent auth files,
   browser cookies/logins/form history/sessions, keychains, shell environment snapshots (see `runner.EXCLUDED_ALWAYS`)
   plus `excluded_paths` from the local config.
4. **Two scopes.** `raw/` = redacted, exportable candidates. `restricted/` = native copies (full browser history, shell
   histories, originals of redacted files, document copies) — never exported.
5. **Secret redaction** (pattern based: private keys, provider API keys, GitHub/GitLab/npm/Slack/Stripe/Tailscale tokens,
   JWT, Bearer headers, URL credentials, `password=/token=/api_key=` assignments). Pattern based ⇒ review before sharing.
6. **Browser history:** only allow-listed technical domains are exported (sensitive query parameters removed);
   AI chat sites only as daily counts; everything else stays in `restricted/`.
7. **Documents:** inventory + sha256; text copies only in `restricted/documentation/`; paths in `high_sensitivity_paths`
   or names suggesting contracts/mail/invoices/IDs are metadata-only, without title.
8. **Export** excludes high-risk and unverified data by default (see COMMANDS.md).
9. **Terminal output** shows counts, paths and statuses only — histories can be processed without exposing their content
   to an AI agent driving the terminal.
