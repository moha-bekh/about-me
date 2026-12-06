"""Learning Engine — phase-00 multi-machine data collector.

Code only: no personal data lives in this package. Collected data goes to
$LE_DATA_ROOT (default ~/learning-engine-data/<machine-id>/).
"""
__version__ = "0.2.0"
# Version of the on-disk data layout and JSON documents (machine.json, manifest.json, inventory/*).
# Bump MAJOR on incompatible changes. See docs/SCHEMA.md.
SCHEMA_VERSION = "1.0.0"
