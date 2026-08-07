from __future__ import annotations

import json
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import List, Optional

from dsmith import paths
from dsmith.hashing import sha256_bytes


@dataclass
class ImageConfig:
    Env: List[str] = field(default_factory=list)
    Cmd: List[str] = field(default_factory=list)
    WorkingDir: str = ""


@dataclass
class LayerRef:
    digest: str
    size: int
    createdBy: str


@dataclass
class Manifest:
    name: str
    tag: str
    created: str
    config: ImageConfig
    layers: List[LayerRef]
    digest: str = ""

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "tag": self.tag,
            "digest": self.digest,
            "created": self.created,
            "config": asdict(self.config),
            "layers": [asdict(l) for l in self.layers],
        }

    def canonical_bytes(self, digest_value: str = "") -> bytes:
        d = self.to_dict()
        d["digest"] = digest_value
        return json.dumps(d, sort_keys=True, separators=(",", ":")).encode("utf-8")

    def compute_digest(self) -> str:
        return sha256_bytes(self.canonical_bytes(""))

    def finalize_digest(self) -> None:
        self.digest = self.compute_digest()

    def save(self) -> Path:
        if not self.digest:
            self.finalize_digest()
        p = paths.manifest_path(self.name, self.tag)
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            json.dump(self.to_dict(), f, indent=2, sort_keys=True)
            f.write("\n")
        return p

    @staticmethod
    def from_dict(d: dict) -> "Manifest":
        cfg = d.get("config", {}) or {}
        config = ImageConfig(
            Env=list(cfg.get("Env", []) or []),
            Cmd=list(cfg.get("Cmd", []) or []),
            WorkingDir=cfg.get("WorkingDir", "") or "",
        )
        layers = [
            LayerRef(digest=l["digest"], size=l["size"], createdBy=l.get("createdBy", ""))
            for l in d.get("layers", [])
        ]
        return Manifest(
            name=d["name"],
            tag=d["tag"],
            created=d.get("created", ""),
            config=config,
            layers=layers,
            digest=d.get("digest", ""),
        )


def load(name: str, tag: str) -> Optional[Manifest]:
    p = paths.manifest_path(name, tag)
    if not p.exists():
        return None
    with open(p, "r", encoding="utf-8") as f:
        return Manifest.from_dict(json.load(f))


def list_all() -> List[Manifest]:
    result = []
    d = paths.images_dir()
    if not d.exists():
        return result
    for f in sorted(d.glob("*.json")):
        with open(f, "r", encoding="utf-8") as fh:
            result.append(Manifest.from_dict(json.load(fh)))
    return result


def delete(name: str, tag: str) -> Manifest:
    m = load(name, tag)
    if m is None:
        raise FileNotFoundError(f"image not found: {name}:{tag}")
    for layer in m.layers:
        lp = paths.layer_path(layer.digest)
        if lp.exists():
            lp.unlink()
    paths.manifest_path(name, tag).unlink()
    return m
