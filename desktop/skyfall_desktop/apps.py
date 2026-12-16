"""Finding the app someone means by a name."""

from __future__ import annotations

import re
from collections.abc import Hashable, Mapping


def _words(name: str) -> list[str]:
    return re.findall(r"\w+", name.casefold())


def match_app[K: Hashable](wanted: str, apps: Mapping[K, str]) -> K | None:
    """The key of the app in `apps` (key -> name) that `wanted` refers to, or None.

    An exact name wins. Otherwise every word that was said must be a whole word of the app's
    name, in order ("Edge" finds "Microsoft Edge", "Code" does not find "Barcode"), and the
    shortest such name is taken ("Word" is "Word", not "Word Viewer").
    """
    said = _words(wanted)
    if not said:
        return None
    best = None
    for key, name in apps.items():
        words = _words(name)
        if words == said:
            return key
        if any(words[i : i + len(said)] == said for i in range(len(words) - len(said) + 1)):
            if best is None or len(name) < len(apps[best]):
                best = key
    return best
