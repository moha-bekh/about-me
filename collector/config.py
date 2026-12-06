"""Local, NON-versioned user configuration.

Lives in <data_root>/config.json (never in the code repository). Holds everything personal:
extra identities for commit attribution, paths to exclude or treat as highly sensitive, export approvals.
See config.example.json at the repository root.
"""
from __future__ import annotations

import json
import os

DEFAULTS = {
    "schema": "learning-engine/config/1",
    # Extra author identities (beyond `git config --global user.email/user.name`), treated as CONFIRMED.
    "identity_emails": [],
    "identity_names": [],
    # Regexes on "name email" flagged as PROBABLE (to be validated by the user).
    "identity_probable_patterns": [],
    # Paths relative to $HOME that must never be traversed (e.g. third-party backups).
    "excluded_paths": [],
    # Paths relative to $HOME whose documents are inventoried as metadata only (legal, HR, mail, ...).
    "high_sensitivity_paths": [],
    # Source keys (see inventory/sources.json "key") the user reviewed and approves for export even if high risk.
    "export_approved_sources": [],
    # Additional domains counted as technical in browser history, e.g. {"some-tool.io": "performance"}.
    "extra_technical_domains": {},
    # Max size of a text document copied into restricted/documentation/.
    "doc_copy_max_bytes": 2 * 1024 * 1024,
}


def default_data_root(home: str) -> str:
    return os.environ.get("LE_DATA_ROOT") or os.path.join(home, "learning-engine-data")


def load(data_root: str) -> dict:
    cfg = dict(DEFAULTS)
    p = os.path.join(data_root, "config.json")
    if os.path.exists(p):
        with open(p) as f:
            user = json.load(f)
        for k, v in user.items():
            if k in cfg:
                cfg[k] = v
    return cfg
