"""about-me — local, multi-machine collector of one person's learning and activity traces (formerly "Learning Engine").

Code only: no personal data lives in this package. Collected data goes to
$ABOUT_ME_DATA_ROOT (default ~/about-me-data/<machine-id>/, or the legacy ~/learning-engine-data/ when it exists).
Identifiers stored in data files ("learning-engine/…" schema ids, account-id salt) keep their original spelling:
changing them would change every machine / account id.
"""
__version__ = "0.2.0"
# Version of the on-disk data layout and JSON documents (machine.json, manifest.json, inventory/*).
# Bump MAJOR on incompatible changes. See docs/SCHEMA.md.
SCHEMA_VERSION = "1.0.0"
