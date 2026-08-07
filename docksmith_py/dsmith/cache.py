"""
Build cache.

Cache key inputs (spec section 5.1), combined and hashed:
  - digest of the previous layer-producing step's output layer, or the base
    image's manifest digest for the first layer-producing instruction
  - the instruction's raw text, exactly as written
  - the current WORKDIR value at the time the instruction is reached
    (empty string if never set)
  - the current accumulated ENV state, serialised as key=value pairs joined
    by newlines in lexicographically sorted key order (empty string if none)
  - COPY only: sha256 of each source file's bytes, concatenated in
    lexicographically sorted path order
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, List, Optional

from dsmith import paths
from dsmith.hashing import sha256_bytes


def _load_index() -> Dict[str, str]:
    p = paths.cache_index_file()
    if not p.exists():
        return {}
    with open(p, "r", encoding="utf-8") as f:
        return json.load(f)


def _save_index(index: Dict[str, str]) -> None:
    paths.cache_dir().mkdir(parents=True, exist_ok=True)
    with open(paths.cache_index_file(), "w", encoding="utf-8") as f:
        json.dump(index, f, indent=2, sort_keys=True)


def env_state_string(env: Dict[str, str]) -> str:
    if not env:
        return ""
    return "\n".join(f"{k}={env[k]}" for k in sorted(env.keys()))


def compute_key(
    prev_digest: str,
    instruction_text: str,
    workdir: str,
    env: Dict[str, str],
    copy_source_hashes: Optional[List[str]] = None,
) -> str:
    parts = [
        "prev=" + (prev_digest or ""),
        "instr=" + instruction_text,
        "workdir=" + (workdir or ""),
        "env=" + env_state_string(env),
    ]
    if copy_source_hashes is not None:
        parts.append("copy=" + ",".join(sorted(copy_source_hashes)))
    blob = "\x1f".join(parts).encode("utf-8")
    return sha256_bytes(blob)


def lookup(key: str) -> Optional[str]:
    """Return the cached layer digest for this key, or None. Caller must
    still verify the layer file exists on disk (a missing layer file counts
    as a miss, per spec section 5.3)."""
    index = _load_index()
    digest = index.get(key)
    if digest is None:
        return None
    if not paths.layer_path(digest).exists():
        return None
    return digest


def store(key: str, layer_digest: str) -> None:
    index = _load_index()
    index[key] = layer_digest
    _save_index(index)
