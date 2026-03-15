"""Shared utility functions for the orchestrator pipeline."""

import json
import os


def atomic_write_json(path, data):
    """Write JSON data atomically by writing to a temp file then renaming.

    Args:
        path: Destination file path.
        data: JSON-serializable data to write.
    """
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp_path = f"{path}.tmp"
    with open(tmp_path, "w") as f:
        json.dump(data, f, indent=2)
        f.write("\n")
    os.rename(tmp_path, path)
