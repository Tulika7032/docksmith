# Docksmith (Python implementation)

A from-scratch, Docker-like build and runtime system: content-addressed
layers, a deterministic build cache, and a real container runtime built
directly on Linux namespace/chroot syscalls (no Docker, runc, or containerd
anywhere in the dependency chain).

This is an independent implementation of the Docksmith spec — different
language, different module layout, and a different isolation strategy than
a Go/cobra reference implementation. It talks to the kernel directly via
`ctypes` rather than shelling out to `unshare`/`chroot` binaries.

## Requirements

- **Linux**, with unprivileged user namespaces enabled (default on modern
  kernels, including WSL2/Ubuntu). On macOS/Windows, run this inside a
  Linux VM — WSL2 works.
- Python 3.10+, standard library only (no third-party dependencies).

## Install

```bash
pip install -e .
```

This registers a `docksmith` command (see `pyproject.toml`'s
`[project.scripts]`). You can also run it without installing via
`python3 -m dsmith <command>`.

## One-time setup (the only step that touches the network)

```bash
python3 scripts/fetch_alpine_base.py
```

This downloads the Alpine mini-rootfs once and registers it as
`alpine:3.19` in `~/.docksmith/`. Every `docksmith build` and
`docksmith run` after this works fully offline — the build engine and
runtime never make a network call.

## Try the sample app

```bash
cd sample-app
docksmith build -t myapp:latest .      # cold build: all steps [CACHE MISS]
docksmith build -t myapp:latest .      # warm build: all steps [CACHE HIT]
docksmith images
docksmith run myapp:latest
docksmith run -e GREETING=Howdy myapp:latest
docksmith rmi myapp:latest
```

## Architecture

```
dsmith/
  paths.py       state directory layout (~/.docksmith/{images,layers,cache})
  hashing.py     sha256 helpers
  dockfile.py    Docksmithfile lexer/parser -> Instruction objects
  tarpack.py     deterministic tar packing/extraction + directory snapshot/diff
  manifest.py    image manifest model, canonical-JSON digest, load/save/list/delete
  cache.py       cache key computation + on-disk cache index
  isolate.py     Linux namespace/chroot isolation (the one primitive used by
                 both `RUN` during build and `docksmith run`)
  engine.py      build orchestration: walks instructions, drives the cache,
                 produces layers, writes the manifest
  runner.py      `docksmith run`: assembles an image's layers and execs it
  baseimport.py  registers a local rootfs tarball as a base image (offline)
  cli.py         argparse-based command dispatch
```

No daemon, no client/server split — `docksmith` is a single CLI process per
the spec, matching `~/.docksmith/` as the only persistent state.

### Isolation strategy (`isolate.py`)

Both `RUN` (during build) and `docksmith run` call the same function,
`run_isolated(rootfs, cmd, env, workdir)`. It:

1. `fork()`s a child.
2. The child calls `unshare(CLONE_NEWUSER | CLONE_NEWNS | CLONE_NEWPID | CLONE_NEWUTS)`
   directly via `ctypes` (no `unshare(1)` binary involved).
3. Writes `/proc/self/uid_map` and `/proc/self/gid_map` so the calling user
   appears as root *inside* the new user namespace — this is the standard
   unprivileged-container trick, and it's what grants permission to
   `chroot`/mount inside the new mount namespace without needing real root
   on the host.
4. Forks again — `CLONE_NEWPID` only affects a process's *future*
   children, so the grandchild is the one that lands as PID 1 of the new
   PID namespace.
5. The grandchild makes the mount tree private (`MS_REC | MS_PRIVATE`),
   `chroot()`s into the assembled image root, mounts a fresh `/proc`, and
   `execvpe()`s the target command.
6. Exit codes are propagated back up through both forks to the caller.

A file written by a process running under this isolation never touches the
host filesystem — verified in this repo's own test run by writing to
`/tmp/<marker>` from inside a container and confirming it's absent on the
host afterward.

### Build cache (`cache.py` + `engine.py`)

Before every `COPY`/`RUN`, a key is computed from: the previous
layer-producing step's output digest (or the base image's manifest digest
for the first one), the instruction's exact text, the current `WORKDIR`,
the current accumulated `ENV` state (sorted, so ordering doesn't affect the
key), and — for `COPY` — the sha256 of each source file in sorted path
order. A hit reuses the stored layer (and re-extracts it into the build
root so later steps see the same filesystem a real re-execution would have
produced); a miss executes the step, packs the resulting delta into a new
layer, and cascades all subsequent steps to misses.

### Reproducibility (`tarpack.py`)

Layer tars are built with sorted entry order and zeroed
mtime/uid/gid/uname/gname, so identical inputs always produce byte-identical
tars — and therefore identical digests, which is what makes the cache
reliable across separate `docksmith build` invocations. Confirmed in
testing: a cold build and a subsequent warm (all-cache-hit) build of the
same context produce the exact same manifest digest.

### What's simplified vs. a production tool

- `chroot()` + a private mount namespace is used for filesystem isolation,
  rather than `pivot_root` with the old root unmounted. This satisfies the
  spec's isolation demo (a file written in the container is provably absent
  on the host) but is not resistant to a privileged-inside-namespace escape
  in the way `pivot_root` is — acceptable given networking, resource
  limits, and multi-tenant hardening are explicitly out of scope.
- `COPY`'s glob support handles `*` and `**` via `Path.glob`/`rglob`
  against the build context; it does not implement full `.dockerignore`-style
  exclude patterns.
- Base image import expects a plain rootfs tarball (e.g. Alpine's
  official mini-rootfs) rather than parsing OCI/Docker registry manifests —
  simpler, and it keeps the one network-touching script small enough to
  audit at a glance.

## CLI reference

| Command | Behavior |
|---|---|
| `docksmith build -t name:tag <context>` | Build from `<context>/Docksmithfile` |
| `docksmith build ... --no-cache` | Skip cache lookups/writes for this build |
| `docksmith images` | List images: Name, Tag, ID (12-char digest prefix), Created |
| `docksmith rmi name:tag` | Delete an image's manifest and layer files |
| `docksmith run name:tag [cmd...]` | Run a container in the foreground |
| `docksmith run -e KEY=VALUE ...` | Override/add an env var (repeatable) |
| `docksmith import-base <rootfs.tar> -t name:tag` | Register a local rootfs as a base image |

## Verifying the isolation guarantee yourself

```bash
docksmith run myapp:latest /bin/sh -c 'echo leaked > /tmp/marker.txt'
ls /tmp/marker.txt   # -> No such file or directory, on the host
```
