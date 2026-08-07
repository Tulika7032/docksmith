"""
Process isolation, implemented directly against Linux syscalls via ctypes --
no Docker/runc/containerd, no shelling out to the `unshare` or `chroot`
binaries.

This module exposes exactly one entry point, run_isolated(), and it is used
for both:
  - RUN instructions during `docksmith build`
  - `docksmith run`
which satisfies the "one primitive, used in two places" hard requirement.

Technique (unprivileged containers, the same trick rootless container
runtimes use):
  1. fork()
  2. child: unshare(CLONE_NEWUSER|CLONE_NEWNS|CLONE_NEWPID|CLONE_NEWUTS)
  3. child: write uid_map/gid_map so it appears as root *inside* the new
     user namespace (this is what grants permission to chroot/mount inside
     the new mount namespace without needing real root on the host)
  4. child: fork() again -- CLONE_NEWPID only affects a process's *children*,
     so the grandchild is the one that lands as PID 1 of the new namespace
  5. grandchild: make the mount tree private, chroot into the assembled
     image root, mount a fresh /proc, exec the target command
  6. child waits on grandchild and exits with its status; the top-level
     caller waits on child and returns that status
"""
from __future__ import annotations

import ctypes
import ctypes.util
import os
import signal
from pathlib import Path
from typing import Dict, List, Optional

_libc = ctypes.CDLL(ctypes.util.find_library("c"), use_errno=True)

CLONE_NEWNS = 0x00020000
CLONE_NEWUTS = 0x04000000
CLONE_NEWPID = 0x20000000
CLONE_NEWUSER = 0x10000000

MS_REC = 0x4000
MS_PRIVATE = 1 << 18
MS_NOSUID = 2
MS_NODEV = 4
MS_NOEXEC = 8

MNT_DETACH = 2


class IsolationError(RuntimeError):
    pass


def _errno_check(ret: int, call: str) -> None:
    if ret != 0:
        err = ctypes.get_errno()
        raise IsolationError(f"{call} failed: {os.strerror(err)} (errno {err})")


def _unshare(flags: int) -> None:
    ret = _libc.unshare(ctypes.c_int(flags))
    _errno_check(ret, "unshare")


def _mount(source: Optional[str], target: str, fstype: Optional[str], flags: int) -> None:
    src = source.encode() if source else None
    fst = fstype.encode() if fstype else None
    ret = _libc.mount(src, target.encode(), fst, ctypes.c_ulong(flags), None)
    _errno_check(ret, f"mount({target})")


def _write_map(path: str, line: str) -> None:
    with open(path, "w") as f:
        f.write(line)


def _become_root_in_new_userns(real_uid: int, real_gid: int) -> None:
    try:
        _write_map("/proc/self/setgroups", "deny")
    except OSError:
        pass  # older kernels may not have this file; harmless if absent
    _write_map("/proc/self/uid_map", f"0 {real_uid} 1\n")
    _write_map("/proc/self/gid_map", f"0 {real_gid} 1\n")


def _child_setup_and_exec(
    rootfs: Path,
    cmd: List[str],
    env: Dict[str, str],
    workdir: str,
) -> None:
    """Runs inside the grandchild, which is PID 1 of the new namespaces."""
    # Prevent our mount changes from propagating back to the host mount table.
    _mount(None, "/", None, MS_REC | MS_PRIVATE)

    os.chroot(str(rootfs))
    os.chdir(workdir if workdir else "/")

    try:
        os.mkdir("/proc")
    except FileExistsError:
        pass
    try:
        _mount("proc", "/proc", "proc", MS_NOSUID | MS_NODEV | MS_NOEXEC)
    except IsolationError:
        pass  # not fatal if /proc can't be mounted in this environment

    full_env = dict(env)
    full_env.setdefault("PATH", "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin")

    try:
        os.execvpe(cmd[0], cmd, full_env)
    except FileNotFoundError:
        os.write(2, f"docksmith: exec: {cmd[0]}: not found in image\n".encode())
        os._exit(127)
    except PermissionError:
        os.write(2, f"docksmith: exec: {cmd[0]}: permission denied\n".encode())
        os._exit(126)


def run_isolated(
    rootfs: Path,
    cmd: List[str],
    env: Optional[Dict[str, str]] = None,
    workdir: str = "/",
) -> int:
    """Run `cmd` with `rootfs` as its filesystem root, isolated from the
    host via fresh user/mount/pid/uts namespaces. Returns the process exit
    code (or 128+signal if it was killed by a signal)."""
    env = env or {}
    real_uid, real_gid = os.getuid(), os.getgid()

    # A pipe purely so the top-level caller can see setup errors that
    # happened in the child before exec, instead of an opaque bad exit code.
    err_r, err_w = os.pipe()

    pid = os.fork()
    if pid == 0:
        os.close(err_r)
        try:
            _unshare(CLONE_NEWUSER | CLONE_NEWNS | CLONE_NEWPID | CLONE_NEWUTS)
            _become_root_in_new_userns(real_uid, real_gid)

            inner_pid = os.fork()
            if inner_pid == 0:
                os.close(err_w)
                _child_setup_and_exec(rootfs, cmd, env, workdir)
                os._exit(127)  # unreachable unless exec failed silently
            else:
                _, status = os.waitpid(inner_pid, 0)
                os.close(err_w)
                if os.WIFEXITED(status):
                    os._exit(os.WEXITSTATUS(status))
                elif os.WIFSIGNALED(status):
                    os._exit(128 + os.WTERMSIG(status))
                os._exit(1)
        except Exception as exc:  # noqa: BLE001
            try:
                os.write(err_w, str(exc).encode())
            finally:
                os.close(err_w)
            os._exit(125)

    os.close(err_w)
    _, status = os.waitpid(pid, 0)
    error_msg = os.read(err_r, 65536)
    os.close(err_r)

    if error_msg:
        raise IsolationError(error_msg.decode(errors="replace"))

    if os.WIFEXITED(status):
        return os.WEXITSTATUS(status)
    if os.WIFSIGNALED(status):
        return 128 + os.WTERMSIG(status)
    return 1
