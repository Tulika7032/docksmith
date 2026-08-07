from __future__ import annotations

import os
import posixpath
import shutil
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from dsmith import cache, isolate, manifest as manifest_mod, paths, tarpack
from dsmith.dockfile import Instruction, parse_file
from dsmith.hashing import sha256_file


class BuildError(RuntimeError):
    pass


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _env_list_to_dict(env_list: List[str]) -> Dict[str, str]:
    result: Dict[str, str] = {}
    for item in env_list:
        if "=" in item:
            k, v = item.split("=", 1)
            result[k] = v
    return result


def _glob_root(pattern: str) -> str:
    parts = pattern.split("/")
    root_parts: List[str] = []
    for part in parts:
        if "*" in part:
            break
        root_parts.append(part)
    return "/".join(root_parts)


def _resolve_copy_sources(context_dir: Path, src: str) -> Tuple[bool, List[Tuple[Path, str]]]:
    """Returns (is_single_plain_file, [(absolute_path, relative_path), ...])."""
    if "*" not in src:
        p = (context_dir / src).resolve()
        if not p.exists():
            raise BuildError(f"COPY source not found: {src}")
        if p.is_file():
            return True, [(p, p.name)]
        files = []
        for f in sorted(p.rglob("*")):
            if f.is_file():
                files.append((f, f.relative_to(p).as_posix()))
        return False, files

    root = _glob_root(src)
    root_path = (context_dir / root).resolve() if root else context_dir
    matches = sorted(context_dir.glob(src))
    if not matches:
        raise BuildError(f"COPY source pattern matched nothing: {src}")
    files: List[Tuple[Path, str]] = []
    for m in matches:
        if m.is_file():
            rel = m.relative_to(root_path).as_posix() if root else m.relative_to(context_dir).as_posix()
            files.append((m, rel))
        elif m.is_dir():
            for f in sorted(m.rglob("*")):
                if f.is_file():
                    rel = f.relative_to(root_path).as_posix() if root else f.relative_to(context_dir).as_posix()
                    files.append((f, rel))
    return False, files


class BuildEngine:
    def build(self, context_dir: Path, name: str, tag: str, no_cache: bool = False) -> manifest_mod.Manifest:
        dockfile_path = context_dir / "Docksmithfile"
        if not dockfile_path.exists():
            raise BuildError(f"no Docksmithfile found in {context_dir}")

        instructions = parse_file(dockfile_path)
        from_inst = instructions[0]
        base = manifest_mod.load(from_inst.from_image, from_inst.from_tag)
        if base is None:
            raise BuildError(
                f"base image not found in local store: {from_inst.from_image}:{from_inst.from_tag}"
            )

        previous_manifest = manifest_mod.load(name, tag)

        build_root = Path(tempfile.mkdtemp(prefix="docksmith-build-"))
        total_start = time.time()
        try:
            for layer in base.layers:
                tarpack.extract_layer(paths.layer_path(layer.digest), build_root)

            env: Dict[str, str] = _env_list_to_dict(base.config.Env)
            workdir: str = base.config.WorkingDir or ""
            cmd: List[str] = list(base.config.Cmd)

            layers_out: List[manifest_mod.LayerRef] = list(base.layers)
            prev_digest = base.digest
            all_cache_hit = True
            cascade_miss = False

            total = len(instructions)
            for i, instr in enumerate(instructions, start=1):
                if instr.kind == "FROM":
                    print(f"Step {i}/{total} : FROM {from_inst.from_image}:{from_inst.from_tag}")
                    continue

                if instr.kind == "WORKDIR":
                    new_workdir = posixpath.normpath(
                        posixpath.join(workdir or "/", instr.workdir_path)
                    )
                    workdir = new_workdir
                    full = build_root / workdir.lstrip("/")
                    if not full.exists():
                        full.mkdir(parents=True, exist_ok=True)
                    print(f"Step {i}/{total} : WORKDIR {instr.workdir_path}")
                    continue

                if instr.kind == "ENV":
                    env[instr.env_key] = instr.env_value
                    print(f"Step {i}/{total} : ENV {instr.env_key}={instr.env_value}")
                    continue

                if instr.kind == "CMD":
                    cmd = instr.cmd_argv
                    print(f"Step {i}/{total} : CMD {instr.cmd_argv}")
                    continue

                # --- layer-producing instructions (COPY, RUN) ---
                step_start = time.time()

                if instr.kind == "COPY":
                    is_single, files = _resolve_copy_sources(context_dir, instr.copy_src)
                    dest = instr.copy_dest
                    dest_joined = dest if dest.startswith("/") else posixpath.join(workdir or "/", dest)
                    dest_joined = posixpath.normpath(dest_joined)

                    mapping: List[Tuple[Path, str]] = []
                    if is_single and not dest.endswith("/"):
                        mapping.append((files[0][0], dest_joined.lstrip("/")))
                    else:
                        base_rel = dest_joined.lstrip("/")
                        for abs_path, relpath in files:
                            target_rel = f"{base_rel}/{relpath}" if base_rel else relpath
                            mapping.append((abs_path, target_rel))

                    mapping.sort(key=lambda t: t[1])
                    copy_hashes = [sha256_file(abs_path) for abs_path, _ in mapping]

                    key = cache.compute_key(
                        prev_digest, instr.raw_text, workdir, env, copy_source_hashes=copy_hashes
                    )

                    hit_digest = None if (no_cache or cascade_miss) else cache.lookup(key)

                    if hit_digest:
                        tarpack.extract_layer(paths.layer_path(hit_digest), build_root)
                        size = paths.layer_path(hit_digest).stat().st_size
                        layers_out.append(
                            manifest_mod.LayerRef(digest=hit_digest, size=size, createdBy=instr.raw_text)
                        )
                        prev_digest = hit_digest
                        status = "CACHE HIT"
                    else:
                        for abs_path, rel in mapping:
                            dest_full = build_root / rel
                            dest_full.parent.mkdir(parents=True, exist_ok=True)
                            shutil.copyfile(abs_path, dest_full)
                            shutil.copymode(abs_path, dest_full)

                        tmp_tar = build_root.parent / f"{build_root.name}-layer.tar"
                        tarpack.pack_layer(build_root, [rel for _, rel in mapping], tmp_tar)
                        digest = "sha256:" + _digest_of_file(tmp_tar)
                        final_path = paths.layer_path(digest)
                        if not final_path.exists():
                            final_path.parent.mkdir(parents=True, exist_ok=True)
                            shutil.move(str(tmp_tar), str(final_path))
                        else:
                            tmp_tar.unlink(missing_ok=True)
                        size = final_path.stat().st_size

                        layers_out.append(
                            manifest_mod.LayerRef(digest=digest, size=size, createdBy=instr.raw_text)
                        )
                        if not no_cache:
                            cache.store(key, digest)
                        prev_digest = digest
                        all_cache_hit = False
                        cascade_miss = True
                        status = "CACHE MISS"

                elif instr.kind == "RUN":
                    key = cache.compute_key(prev_digest, instr.raw_text, workdir, env, copy_source_hashes=None)
                    hit_digest = None if (no_cache or cascade_miss) else cache.lookup(key)

                    if hit_digest:
                        tarpack.extract_layer(paths.layer_path(hit_digest), build_root)
                        size = paths.layer_path(hit_digest).stat().st_size
                        layers_out.append(
                            manifest_mod.LayerRef(digest=hit_digest, size=size, createdBy=instr.raw_text)
                        )
                        prev_digest = hit_digest
                        status = "CACHE HIT"
                    else:
                        before = tarpack.snapshot(build_root)
                        run_workdir = workdir if workdir.startswith("/") else "/" + workdir if workdir else "/"
                        exit_code = isolate.run_isolated(
                            build_root, ["/bin/sh", "-c", instr.run_cmd], env=env, workdir=run_workdir
                        )
                        if exit_code != 0:
                            raise BuildError(
                                f"RUN failed with exit code {exit_code}: {instr.run_cmd}"
                            )
                        after = tarpack.snapshot(build_root)
                        changed = tarpack.diff(before, after)

                        tmp_tar = build_root.parent / f"{build_root.name}-layer.tar"
                        tarpack.pack_layer(build_root, changed, tmp_tar)
                        digest = "sha256:" + _digest_of_file(tmp_tar)
                        final_path = paths.layer_path(digest)
                        if not final_path.exists():
                            final_path.parent.mkdir(parents=True, exist_ok=True)
                            shutil.move(str(tmp_tar), str(final_path))
                        else:
                            tmp_tar.unlink(missing_ok=True)
                        size = final_path.stat().st_size

                        layers_out.append(
                            manifest_mod.LayerRef(digest=digest, size=size, createdBy=instr.raw_text)
                        )
                        if not no_cache:
                            cache.store(key, digest)
                        prev_digest = digest
                        all_cache_hit = False
                        cascade_miss = True
                        status = "CACHE MISS"

                elapsed = time.time() - step_start
                print(f"Step {i}/{total} : {instr.raw_text} [{status}] {elapsed:.2f}s")

            if previous_manifest is not None and all_cache_hit and not no_cache:
                created = previous_manifest.created
            else:
                created = now_iso()

            config = manifest_mod.ImageConfig(
                Env=[f"{k}={v}" for k, v in env.items()],
                Cmd=cmd,
                WorkingDir=workdir,
            )
            final_manifest = manifest_mod.Manifest(
                name=name, tag=tag, created=created, config=config, layers=layers_out
            )
            final_manifest.finalize_digest()
            final_manifest.save()

            total_elapsed = time.time() - total_start
            print(
                f"Successfully built {final_manifest.digest[:19]} {name}:{tag} "
                f"({total_elapsed:.2f}s)"
            )
            return final_manifest
        finally:
            shutil.rmtree(build_root, ignore_errors=True)


def _digest_of_file(path: Path) -> str:
    from dsmith.hashing import sha256_file

    return sha256_file(path).split(":", 1)[1]
