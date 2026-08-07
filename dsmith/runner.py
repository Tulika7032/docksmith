from __future__ import annotations

import shutil
import tempfile
from pathlib import Path
from typing import Dict, List, Optional

from dsmith import isolate, manifest as manifest_mod, paths, tarpack


class RunError(RuntimeError):
    pass


def _env_list_to_dict(env_list: List[str]) -> Dict[str, str]:
    result: Dict[str, str] = {}
    for item in env_list:
        if "=" in item:
            k, v = item.split("=", 1)
            result[k] = v
    return result


def run_container(
    name: str,
    tag: str,
    command_override: Optional[List[str]] = None,
    env_overrides: Optional[Dict[str, str]] = None,
) -> int:
    image = manifest_mod.load(name, tag)
    if image is None:
        raise RunError(f"image not found: {name}:{tag}")

    cmd = command_override if command_override else list(image.config.Cmd)
    if not cmd:
        raise RunError(
            f"no CMD defined in image {name}:{tag} and no command given at `docksmith run`"
        )

    env = _env_list_to_dict(image.config.Env)
    if env_overrides:
        env.update(env_overrides)

    workdir = image.config.WorkingDir or "/"

    container_root = Path(tempfile.mkdtemp(prefix="docksmith-run-"))
    try:
        for layer in image.layers:
            layer_file = paths.layer_path(layer.digest)
            if not layer_file.exists():
                raise RunError(
                    f"layer {layer.digest} missing from store; image may be broken "
                    f"(e.g. a shared layer was removed by `rmi` on another image)"
                )
            tarpack.extract_layer(layer_file, container_root)

        exit_code = isolate.run_isolated(container_root, cmd, env=env, workdir=workdir)
        return exit_code
    finally:
        shutil.rmtree(container_root, ignore_errors=True)
