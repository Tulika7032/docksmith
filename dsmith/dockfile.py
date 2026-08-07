"""
Parser for Docksmithfile.

Only six instructions are recognised: FROM, COPY, RUN, WORKDIR, ENV, CMD.
Anything else fails immediately with the offending line number.
"""
from __future__ import annotations

import json
import shlex
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

KNOWN_INSTRUCTIONS = {"FROM", "COPY", "RUN", "WORKDIR", "ENV", "CMD"}
LAYER_PRODUCING = {"COPY", "RUN"}


class DockfileError(Exception):
    def __init__(self, message: str, line_no: Optional[int] = None):
        self.line_no = line_no
        if line_no is not None:
            message = f"Docksmithfile:{line_no}: {message}"
        super().__init__(message)


@dataclass
class Instruction:
    kind: str            # one of KNOWN_INSTRUCTIONS
    raw_text: str         # the instruction line exactly as written (trimmed)
    line_no: int
    args: str              # everything after the keyword, unparsed
    # parsed fields, populated lazily by callers that need them:
    from_image: Optional[str] = None
    from_tag: Optional[str] = None
    copy_src: Optional[str] = None
    copy_dest: Optional[str] = None
    run_cmd: Optional[str] = None
    workdir_path: Optional[str] = None
    env_key: Optional[str] = None
    env_value: Optional[str] = None
    cmd_argv: Optional[List[str]] = None

    @property
    def produces_layer(self) -> bool:
        return self.kind in LAYER_PRODUCING


def _split_first_token(line: str) -> tuple[str, str]:
    parts = line.split(None, 1)
    keyword = parts[0]
    rest = parts[1].strip() if len(parts) > 1 else ""
    return keyword, rest


def parse_file(path: Path) -> List[Instruction]:
    text = path.read_text(encoding="utf-8")
    return parse_text(text)


def parse_text(text: str) -> List[Instruction]:
    instructions: List[Instruction] = []

    for raw_line_no, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue

        keyword, rest = _split_first_token(line)
        keyword_upper = keyword.upper()

        if keyword_upper not in KNOWN_INSTRUCTIONS:
            raise DockfileError(
                f"unrecognised instruction '{keyword}'", raw_line_no
            )
        if keyword_upper != keyword:
            # Be strict: instructions must be upper-case, like the spec's examples.
            raise DockfileError(
                f"instruction must be upper-case, got '{keyword}'", raw_line_no
            )

        inst = Instruction(kind=keyword_upper, raw_text=line, line_no=raw_line_no, args=rest)

        if inst.kind == "FROM":
            if not rest:
                raise DockfileError("FROM requires an image reference", raw_line_no)
            if ":" in rest:
                name, tag = rest.split(":", 1)
            else:
                name, tag = rest, "latest"
            inst.from_image, inst.from_tag = name.strip(), tag.strip()

        elif inst.kind == "COPY":
            try:
                src, dest = rest.split(None, 1)
            except ValueError:
                raise DockfileError("COPY requires <src> <dest>", raw_line_no) from None
            inst.copy_src, inst.copy_dest = src, dest

        elif inst.kind == "RUN":
            if not rest:
                raise DockfileError("RUN requires a command", raw_line_no)
            inst.run_cmd = rest

        elif inst.kind == "WORKDIR":
            if not rest:
                raise DockfileError("WORKDIR requires a path", raw_line_no)
            inst.workdir_path = rest

        elif inst.kind == "ENV":
            if "=" not in rest:
                raise DockfileError("ENV requires <key>=<value>", raw_line_no)
            key, value = rest.split("=", 1)
            key = key.strip()
            if not key:
                raise DockfileError("ENV key cannot be empty", raw_line_no)
            inst.env_key, inst.env_value = key, value

        elif inst.kind == "CMD":
            try:
                argv = json.loads(rest)
            except json.JSONDecodeError as exc:
                raise DockfileError(
                    f"CMD requires JSON array form, e.g. [\"exec\",\"arg\"]: {exc}",
                    raw_line_no,
                ) from None
            if not isinstance(argv, list) or not all(isinstance(a, str) for a in argv):
                raise DockfileError("CMD must be a JSON array of strings", raw_line_no)
            inst.cmd_argv = argv

        instructions.append(inst)

    if not instructions:
        raise DockfileError("Docksmithfile is empty")
    if instructions[0].kind != "FROM":
        raise DockfileError("first instruction must be FROM", instructions[0].line_no)

    return instructions
