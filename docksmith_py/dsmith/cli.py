from __future__ import annotations

import argparse
import sys
from pathlib import Path

from dsmith import baseimport, manifest as manifest_mod, paths, runner
from dsmith.dockfile import DockfileError
from dsmith.engine import BuildEngine, BuildError
from dsmith.isolate import IsolationError


def _cmd_build(args: argparse.Namespace) -> int:
    paths.ensure_state_dirs()
    if ":" in args.tag:
        name, tag = args.tag.split(":", 1)
    else:
        name, tag = args.tag, "latest"

    try:
        BuildEngine().build(Path(args.context).resolve(), name, tag, no_cache=args.no_cache)
        return 0
    except (BuildError, DockfileError, IsolationError) as exc:
        print(f"docksmith build: {exc}", file=sys.stderr)
        return 1


def _cmd_images(_args: argparse.Namespace) -> int:
    paths.ensure_state_dirs()
    images = manifest_mod.list_all()
    print(f"{'NAME':<20}{'TAG':<15}{'ID':<15}{'CREATED'}")
    for m in images:
        short_id = m.digest.split(":", 1)[-1][:12] if m.digest else ""
        print(f"{m.name:<20}{m.tag:<15}{short_id:<15}{m.created}")
    return 0


def _cmd_rmi(args: argparse.Namespace) -> int:
    paths.ensure_state_dirs()
    if ":" in args.tag:
        name, tag = args.tag.split(":", 1)
    else:
        name, tag = args.tag, "latest"
    try:
        manifest_mod.delete(name, tag)
        print(f"Removed {name}:{tag}")
        return 0
    except FileNotFoundError as exc:
        print(f"docksmith rmi: {exc}", file=sys.stderr)
        return 1


def _cmd_run(args: argparse.Namespace) -> int:
    paths.ensure_state_dirs()
    if ":" in args.tag:
        name, tag = args.tag.split(":", 1)
    else:
        name, tag = args.tag, "latest"

    env_overrides = {}
    for item in args.env or []:
        if "=" not in item:
            print(f"docksmith run: invalid -e value '{item}', expected KEY=VALUE", file=sys.stderr)
            return 1
        k, v = item.split("=", 1)
        env_overrides[k] = v

    cmd_override = args.cmd if args.cmd else None

    try:
        exit_code = runner.run_container(name, tag, command_override=cmd_override, env_overrides=env_overrides)
        return exit_code
    except (runner.RunError, IsolationError) as exc:
        print(f"docksmith run: {exc}", file=sys.stderr)
        return 1


def _cmd_import_base(args: argparse.Namespace) -> int:
    paths.ensure_state_dirs()
    if ":" in args.tag:
        name, tag = args.tag.split(":", 1)
    else:
        name, tag = args.tag, "latest"
    env = list(args.env) if args.env else []
    cmd = args.cmd if args.cmd else []
    try:
        m = baseimport.import_rootfs(
            Path(args.rootfs_tar).resolve(), name, tag, env=env, cmd=cmd, workdir=args.workdir
        )
        print(f"Imported {name}:{tag} -> {m.digest[:19]}")
        return 0
    except FileNotFoundError as exc:
        print(f"docksmith import-base: {exc}", file=sys.stderr)
        return 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="docksmith", description="A from-scratch Docker-like build/runtime tool")
    sub = parser.add_subparsers(dest="command", required=True)

    p_build = sub.add_parser("build", help="build an image from a Docksmithfile")
    p_build.add_argument("-t", dest="tag", required=True, metavar="name:tag")
    p_build.add_argument("context", help="build context directory")
    p_build.add_argument("--no-cache", action="store_true")
    p_build.set_defaults(func=_cmd_build)

    p_images = sub.add_parser("images", help="list images in the local store")
    p_images.set_defaults(func=_cmd_images)

    p_rmi = sub.add_parser("rmi", help="remove an image and its layers")
    p_rmi.add_argument("tag", metavar="name:tag")
    p_rmi.set_defaults(func=_cmd_rmi)

    p_run = sub.add_parser("run", help="run a container from an image")
    p_run.add_argument("tag", metavar="name:tag")
    p_run.add_argument("cmd", nargs=argparse.REMAINDER, help="override command")
    p_run.add_argument("-e", dest="env", action="append", metavar="KEY=VALUE")
    p_run.set_defaults(func=_cmd_run)

    p_import = sub.add_parser(
        "import-base", help="register a local rootfs tarball as a base image (offline)"
    )
    p_import.add_argument("rootfs_tar", help="path to a rootfs .tar file already on disk")
    p_import.add_argument("-t", dest="tag", required=True, metavar="name:tag")
    p_import.add_argument("--cmd", nargs="*", default=[], help="default CMD argv for this base image")
    p_import.add_argument("--env", nargs="*", default=[], help="KEY=VALUE entries for this base image")
    p_import.add_argument("--workdir", default="/", help="default WorkingDir for this base image")
    p_import.set_defaults(func=_cmd_import_base)

    return parser


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
