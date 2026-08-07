"""
Deterministic tar handling.

Two responsibilities:
  1. Snapshotting a directory tree (path -> content hash + mode) so the build
     engine can diff before/after a RUN step to find the delta.
  2. Packing a set of relative paths from a root directory into a
     byte-for-byte reproducible tar (sorted order, zeroed timestamps, zeroed
     uid/gid/uname/gname) and extracting such tars back onto disk.

Reproducibility matters because the layer digest is the sha256 of the tar's
raw bytes -- if two builds produce logically-identical files but different
tar bytes, the cache will never hit (see spec section 8, "Reproducible
builds").
"""
from __future__ import annotations

import io
import os
import tarfile
from pathlib import Path
from typing import Dict, Iterable, Set

from dsmith.hashing import sha256_file


def snapshot(root: Path) -> Dict[str, tuple]:
    """Return {relative_posix_path: (mode, size, sha256)} for every regular
    file and symlink under root. Directories are not tracked individually;
    they are implied by the files inside them and created on extraction."""
    result: Dict[str, tuple] = {}
    if not root.exists():
        return result
    for dirpath, _dirnames, filenames in os.walk(root):
        for fn in filenames:
            full = Path(dirpath) / fn
            rel = full.relative_to(root).as_posix()
            try:
                st = full.lstat()
            except FileNotFoundError:
                continue
            if os.path.islink(full):
                target = os.readlink(full)
                result[rel] = ("symlink", target, None)
            else:
                result[rel] = ("file", st.st_mode, sha256_file(full))
    return result


def diff(before: Dict[str, tuple], after: Dict[str, tuple]) -> Set[str]:
    """Relative paths that are new or changed in `after` compared to
    `before`. Deletions are intentionally ignored -- layers in this system
    are additive deltas, per spec section 4.2."""
    changed = set()
    for rel, meta in after.items():
        if before.get(rel) != meta:
            changed.add(rel)
    return changed


def pack_layer(
    root: Path,
    relative_paths: Iterable[str],
    dest_tar: Path,
    extra_empty_dirs: Iterable[str] = (),
) -> None:
    """Write a deterministic tar of the given relative paths (files under
    `root`) to dest_tar. Any parent directories implied by the paths are
    added too, in sorted order, so extraction recreates the tree.
    `extra_empty_dirs` lets callers explicitly include directories that have
    no files in them (e.g. /tmp in a base rootfs) -- otherwise they'd be
    silently dropped since layers are built from file lists."""
    paths = sorted(set(relative_paths))

    # Also add directory entries for any parent dirs, so empty dirs created
    # purely for structure are preserved on extraction.
    dir_entries = set()
    for p in list(paths) + [d + "/." for d in extra_empty_dirs]:
        parts = p.split("/")[:-1]
        acc = ""
        for part in parts:
            acc = f"{acc}/{part}" if acc else part
            dir_entries.add(acc)
    dir_entries.update(extra_empty_dirs)

    all_entries = sorted(dir_entries) + paths
    # dirs must sort before their own files at the same prefix; the above
    # ordering (all dirs first, then files, each individually sorted) is
    # deterministic and stable across runs, which is what matters here.

    dest_tar.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(dest_tar, "w", format=tarfile.PAX_FORMAT) as tf:
        seen = set()
        for rel in all_entries:
            if rel in seen:
                continue
            seen.add(rel)
            full = root / rel
            info = tarfile.TarInfo(name=rel)
            info.mtime = 0
            info.uid = 0
            info.gid = 0
            info.uname = ""
            info.gname = ""
            if rel in dir_entries and rel not in paths:
                info.type = tarfile.DIRTYPE
                info.mode = 0o755
                tf.addfile(info)
            elif os.path.islink(full):
                info.type = tarfile.SYMTYPE
                info.linkname = os.readlink(full)
                info.mode = 0o777
                tf.addfile(info)
            else:
                st = full.stat()
                info.type = tarfile.REGTYPE
                info.mode = st.st_mode & 0o7777
                info.size = st.st_size
                with open(full, "rb") as f:
                    tf.addfile(info, fileobj=f)


def extract_layer(tar_path: Path, dest_root: Path) -> None:
    dest_root.mkdir(parents=True, exist_ok=True)
    with tarfile.open(tar_path, "r") as tf:
        for member in tf.getmembers():
            target = dest_root / member.name
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
            elif member.issym():
                target.parent.mkdir(parents=True, exist_ok=True)
                if target.exists() or target.is_symlink():
                    target.unlink()
                os.symlink(member.linkname, target)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                fobj = tf.extractfile(member)
                if fobj is None:
                    continue
                with open(target, "wb") as out:
                    out.write(fobj.read())
                os.chmod(target, member.mode & 0o7777)


def tar_bytes_for_digest(tar_path: Path) -> bytes:
    return tar_path.read_bytes()
