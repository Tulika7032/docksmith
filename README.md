# Docksmith

A lightweight Docker-inspired container runtime and image builder implemented entirely in Python. Docksmith builds and runs Linux containers from scratch using content-addressed image layers, deterministic build caching, and Linux namespaces without relying on Docker, containerd, runc, or any external container runtime.

---

## Features

- Build container images from a custom **Docksmithfile**
- Content-addressed immutable image layers
- Deterministic layer caching with cache hit/miss detection
- Local image store and image management
- Linux namespace and `chroot` based container isolation
- Offline image builds after one-time base image import
- Docker-inspired CLI (`build`, `run`, `images`, `rmi`, `import-base`)

---

## Supported Instructions

Docksmith currently supports the following build instructions:

- `FROM`
- `WORKDIR`
- `ENV`
- `COPY`
- `RUN`
- `CMD`

---

## Architecture

```
                  Docksmith CLI
                         │
                         ▼
                    CLI Parser
                         │
          ┌──────────────┴──────────────┐
          ▼                             ▼
     Build Engine                  Container Runner
          │                             │
          ▼                             ▼
    Docksmithfile Parser         Image Manifest
          │                             │
          ▼                             ▼
     Layer Cache                  Layer Assembly
          │                             │
          └──────────────┬──────────────┘
                         ▼
                 Linux Namespace Runtime
```

---

## Installation

### Requirements

- Linux / WSL2
- Python 3.10+

Clone the repository:

```bash
git clone https://github.com/<username>/docksmith.git
cd docksmith
```

Install:

```bash
pip install -e .
```

or

```bash
python -m pip install -e .
```

---

## Import Base Image

The project requires a Linux root filesystem.

Run once:

```bash
python scripts/fetch_alpine_base.py
```

This downloads the Alpine Mini RootFS and registers it as a local base image.

Subsequent builds run completely offline.

---

## Build an Image

```bash
python -m dsmith build -t sample:latest sample-app
```

Example output:

```
Step 1/8 : FROM alpine:3.19
Step 6/8 : COPY src /app [CACHE MISS]
Step 7/8 : RUN ... [CACHE MISS]
Successfully built sample:latest
```

Rebuilding the same image demonstrates deterministic layer caching:

```
Step 6/8 : COPY src /app [CACHE HIT]
Step 7/8 : RUN ... [CACHE HIT]
```

---

## Run a Container

```bash
python -m dsmith run sample:latest
```

Output:

```
=== DocksmithSample v1.0.0 ===

Hello, World!
Working directory: /app
Filesystem root: isolated from host
```

---

## CLI Commands

| Command | Description |
|----------|-------------|
| `build` | Build an image from a Docksmithfile |
| `run` | Run a container |
| `images` | List stored images |
| `rmi` | Remove an image |
| `import-base` | Import a Linux root filesystem |

---

## How Docksmith Works

### Image Build Pipeline

```
Docksmithfile
      │
      ▼
Parse Instructions
      │
      ▼
Load Base Image
      │
      ▼
Execute Instructions
      │
      ▼
Generate Layers
      │
      ▼
Store Manifest
      │
      ▼
Image Ready
```

---

### Layer Cache

Each `COPY` and `RUN` instruction generates a deterministic cache key based on:

- Previous layer digest
- Instruction text
- Source file hashes
- Working directory
- Environment variables

When the same instruction is encountered again, Docksmith reuses the existing layer instead of rebuilding it.

---

### Container Runtime

When running a container, Docksmith:

1. Reads the image manifest
2. Reconstructs the filesystem from image layers
3. Creates Linux namespaces
4. Performs `chroot()` isolation
5. Mounts `/proc`
6. Executes the container's entry command

---

## Technologies

- Python
- Linux Namespaces
- `chroot`
- `ctypes`
- SHA-256
- Tar archives
- argparse

