"""
Everything related to the on-disk layout of ~/.docksmith/.

    ~/.docksmith/
        images/   one JSON manifest per image, named <name>__<tag>.json
        layers/   content-addressed tar files, named by digest (sha256:...)
        cache/    index.json mapping cache keys -> layer digests
"""
from __future__ import annotations

import os
from pathlib import Path


def state_dir() -> Path:
    override = os.environ.get("DOCKSMITH_HOME")
    if override:
        return Path(override)
    return Path.home() / ".docksmith"


def images_dir() -> Path:
    return state_dir() / "images"


def layers_dir() -> Path:
    return state_dir() / "layers"


def cache_dir() -> Path:
    return state_dir() / "cache"


def cache_index_file() -> Path:
    return cache_dir() / "index.json"


def ensure_state_dirs() -> None:
    for d in (images_dir(), layers_dir(), cache_dir()):
        d.mkdir(parents=True, exist_ok=True)


def manifest_filename(name: str, tag: str) -> str:
    # ':' and '/' are unsafe in filenames on some hosts; keep it simple & explicit.
    safe_name = name.replace("/", "_")
    return f"{safe_name}__{tag}.json"


def manifest_path(name: str, tag: str) -> Path:
    return images_dir() / manifest_filename(name, tag)


def layer_path(digest: str) -> Path:
    # digest looks like "sha256:<hex>" -- keep the colon out of the filename.
    return layers_dir() / digest.replace(":", "_")
