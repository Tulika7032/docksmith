#!/usr/bin/env python3
"""
One-time setup: download the Alpine Linux mini root filesystem and register
it as the `alpine:3.19` base image in the local Docksmith store.

Run this ONCE, with internet access:

    python3 scripts/fetch_alpine_base.py

After this completes, `docksmith build` and `docksmith run` work fully
offline -- this script is the only part of the whole project that ever
makes a network request.
"""
from __future__ import annotations

import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dsmith import baseimport  # noqa: E402

ALPINE_VERSION = "3.19.1"
ALPINE_ARCH = "x86_64"
URL = (
    f"https://dl-cdn.alpinelinux.org/alpine/v3.19/releases/{ALPINE_ARCH}/"
    f"alpine-minirootfs-{ALPINE_VERSION}-{ALPINE_ARCH}.tar.gz"
)


def main() -> int:
    dest_dir = Path(__file__).resolve().parent.parent / "_downloads"
    dest_dir.mkdir(exist_ok=True)
    gz_path = dest_dir / "alpine-minirootfs.tar.gz"
    tar_path = dest_dir / "alpine-minirootfs.tar"

    print(f"Downloading {URL} ...")
    urllib.request.urlretrieve(URL, gz_path)

    print("Decompressing ...")
    import gzip
    import shutil

    with gzip.open(gz_path, "rb") as f_in, open(tar_path, "wb") as f_out:
        shutil.copyfileobj(f_in, f_out)

    print("Importing into the Docksmith local store as alpine:3.19 ...")
    m = baseimport.import_rootfs(
        tar_path,
        name="alpine",
        tag="3.19",
        env=["PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"],
        cmd=["/bin/sh"],
        workdir="/",
    )
    print(f"Done. alpine:3.19 -> {m.digest[:19]}")
    print("All subsequent `docksmith build` / `docksmith run` calls work fully offline.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
