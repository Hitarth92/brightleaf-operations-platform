"""Process-wide objects created at startup."""
from __future__ import annotations
from .watcher import Watcher

watcher: Watcher | None = None
