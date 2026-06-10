"""
kaizen_patches.py — autonomous parameter patches applied by kaizen_engine.

Each patch records: hypothesis_id, applied_at, and new value (as an inline
comment on the assignment line). The live bot imports this at startup:

    from kaizen_patches import *

Coordinator can revert any patch by deleting the relevant line below.
Patches are written by kaizen_engine.AutoImplementer; do not hand-edit the
managed section other than to delete a line to revert.

Format: KAIZEN_PATCHES["<CONFIG_KEY>"] = <new_value>
"""

KAIZEN_PATCHES: dict = {}  # populated by AutoImplementer

# === AUTO-GENERATED PATCHES (managed by kaizen_engine.AutoImplementer) ===
