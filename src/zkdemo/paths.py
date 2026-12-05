"""Validation for names used as ZooKeeper path components."""

import re

# ZooKeeper validates paths as UTF-16. Supplementary characters therefore
# contain surrogate code units in the forbidden range.
_INVALID_COMPONENT_CHAR = re.compile(
    r"[/\x00-\x1f\x7f-\x9f\ud800-\uf8ff\ufff0-\U0010ffff]"
)


def path_component(value: str) -> str:
    if value in ("", ".", "..") or _INVALID_COMPONENT_CHAR.search(value):
        raise ValueError("must be a valid single ZooKeeper path component")
    return value
