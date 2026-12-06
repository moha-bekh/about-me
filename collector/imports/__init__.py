"""Importers for account exports (Google Takeout now; ChatGPT / Claude exports to come).

Account exports are not tied to a machine: they live in <data_root>/imports/<source>/<account-id>/
with the same layout rules as machine data (raw/ = exportable candidates, restricted/ = native and
sensitive material, inventory/, reports/, manifest.json, checksums.sha256).
"""
