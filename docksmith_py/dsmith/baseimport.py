"""
Registers a pre-downloaded rootfs tarball as a base image in the local
store. This module never touches the network itself -- fetching the tarball
is a separate, explicit one-time setup step (see scripts/fetch_alpine_base.py),
matching the spec's "no network access during build or run" hard requirement.

The imported rootfs tar is treated as a single base layer, re-packed
deterministically (sorted entries, zeroed timestamps) so it participates
correctly in the cache-key/digest scheme used for build-time layers.
"""
from __future__ import annotations

import shutil
import tarfile
import tempfile
from pathlib import Path
from typing import List, Optional

from dsmith import manifest as manifest_mod, paths, tarpack
from dsmith.engine import now_iso
from dsmith.hashing import sha256_file


def import_rootfs(
    rootfs_tar: Path,
    name: str,
    tag: str,
    env: Optional[List[str]] = None,
    cmd: Optional[List[str]] = None,
    workdir: str = "/",
) -> manifest_mod.Manifest:
    if not rootfs_tar.exists():
        raise FileNotFoundError(f"rootfs tarball not found: {rootfs_tar}")

    extract_dir = Path(tempfile.mkdtemp(prefix="docksmith-import-"))
    try:
        with tarfile.open(rootfs_tar, "r") as tf:
            tf.extractall(extract_dir)

        all_paths = []
        empty_dirs = []
        for f in extract_dir.rglob("*"):
            if f.is_file() or f.is_symlink():
                all_paths.append(f.relative_to(extract_dir).as_posix())
            elif f.is_dir() and not any(f.iterdir()):
                empty_dirs.append(f.relative_to(extract_dir).as_posix())

        tmp_tar = extract_dir.parent / f"{extract_dir.name}-base-layer.tar"
        tarpack.pack_layer(extract_dir, all_paths, tmp_tar, extra_empty_dirs=empty_dirs)
        digest = sha256_file(tmp_tar)

        final_path = paths.layer_path(digest)
        if not final_path.exists():
            final_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(tmp_tar), str(final_path))
        else:
            tmp_tar.unlink(missing_ok=True)
        size = final_path.stat().st_size

        config = manifest_mod.ImageConfig(
            Env=env or [], Cmd=cmd or [], WorkingDir=workdir or "/"
        )
        layer = manifest_mod.LayerRef(digest=digest, size=size, createdBy=f"base image {name}:{tag}")
        m = manifest_mod.Manifest(
            name=name, tag=tag, created=now_iso(), config=config, layers=[layer]
        )
        m.finalize_digest()
        m.save()
        return m
    finally:
        shutil.rmtree(extract_dir, ignore_errors=True)
