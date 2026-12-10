"""Compile cache: in-memory dict + JSON file, keyed by sha256 of the whitespace-normalised rule text.

Entries are {when, then, stop, source}. Pre-seeded with the Night 0 reference compilations.
File path: COMPILE_CACHE_PATH (default compile_cache.json, git-ignored). File errors are never fatal.
"""
from __future__ import annotations

import copy
import hashlib
import json
import logging
import os
import threading

from app.compiler.fixtures import FIXTURES
from app.compiler.verifier import verify

log = logging.getLogger("nightwatch.compiler")


def text_key(text: str) -> str:
    return hashlib.sha256(" ".join(text.split()).encode("utf-8")).hexdigest()


class CompileCache:
    def __init__(self, path: str | None = None, seed: bool = True):
        self.path = path if path is not None else os.environ.get("COMPILE_CACHE_PATH", "compile_cache.json")
        self._mem: dict[str, dict] = {}
        self._lock = threading.Lock()
        if seed:
            for text, rule in FIXTURES.items():
                self._mem[text_key(text)] = {**copy.deepcopy(rule), "source": "seed"}
        self._load()

    def _load(self) -> None:
        if not self.path or not os.path.exists(self.path):
            return
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
            for k, entry in data.items():
                if isinstance(entry, dict) and {"when", "then", "stop"} <= set(entry) and k not in self._mem:
                    self._mem[k] = entry
        except Exception as e:  # corrupt file: start from the seed
            log.warning("compile cache not loaded: %s", type(e).__name__)

    def get(self, text: str) -> dict | None:
        entry = self._mem.get(text_key(text))
        return copy.deepcopy(entry) if entry is not None else None

    def put(self, text: str, rule: dict, source: str) -> None:
        if verify(text, rule.get("when")):
            return  # never cache an unverified condition
        entry = {"when": copy.deepcopy(rule["when"]), "then": dict(rule["then"]), "stop": rule["stop"],
                 "source": source}
        with self._lock:
            self._mem[text_key(text)] = entry
            self._save()

    def _save(self) -> None:
        if not self.path:
            return
        try:
            tmp = f"{self.path}.tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({k: v for k, v in self._mem.items() if v.get("source") != "seed"}, f,
                          ensure_ascii=False)
            os.replace(tmp, self.path)
        except Exception as e:
            log.warning("compile cache not saved: %s", type(e).__name__)

    def __len__(self) -> int:
        return len(self._mem)
