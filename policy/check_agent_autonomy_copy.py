#!/usr/bin/env python3
"""Check a repository's copy of the agent-autonomy policy against the canonical text.

The policy block runs from its begin marker, which carries the version, through
its end marker. A copy matches when every byte of its block, from the begin
marker through the end marker's line ending, equals the canonical text's, and
its exceptions section follows the end marker.

Exit status: 0 when the copy matches, 1 when it differs, and 2 when a file
cannot be read or lacks a well-formed block or exceptions section.
"""

from __future__ import annotations

import argparse
import difflib
import re
import sys
from dataclasses import dataclass
from pathlib import Path

BEGIN_TAG = "agent-autonomy-policy:begin"
END_TAG = "agent-autonomy-policy:end"
BEGIN_MARKER = re.compile(
    r"<!-- agent-autonomy-policy:begin version=(?P<version>[1-9][0-9]*) -->"
)
END_MARKER = "<!-- agent-autonomy-policy:end -->"
EXCEPTIONS_HEADING = "## Agent-autonomy exceptions"

MATCHES, DIFFERS, UNCHECKABLE = 0, 1, 2


class FormatError(ValueError):
    """A file has no well-formed policy block or exceptions section."""


@dataclass(frozen=True)
class PolicyBlock:
    version: int
    lines: list[str]
    begin_line: int
    end_index: int


def _bare(line: str) -> str:
    return line.rstrip("\r\n")


def find_block(lines: list[str], name: str) -> PolicyBlock:
    """Return the one policy block in ``lines``, which keep their line endings."""
    begins = [i for i, line in enumerate(lines) if BEGIN_TAG in line]
    ends = [i for i, line in enumerate(lines) if END_TAG in line]
    if len(begins) != 1 or len(ends) != 1:
        raise FormatError(
            f"{name}: expected one begin and one end marker, "
            f"found {len(begins)} and {len(ends)}"
        )
    begin, end = begins[0], ends[0]
    marker = BEGIN_MARKER.fullmatch(_bare(lines[begin]))
    if marker is None:
        raise FormatError(f"{name}:{begin + 1}: malformed begin marker")
    if _bare(lines[end]) != END_MARKER:
        raise FormatError(f"{name}:{end + 1}: malformed end marker")
    if end < begin:
        raise FormatError(f"{name}:{end + 1}: end marker comes before begin marker")
    return PolicyBlock(
        version=int(marker["version"]),
        lines=lines[begin : end + 1],
        begin_line=begin + 1,
        end_index=end,
    )


def require_exceptions_section(lines: list[str], block: PolicyBlock, name: str) -> None:
    """Require the exceptions heading as the first nonblank line after the block."""
    for index in range(block.end_index + 1, len(lines)):
        line = _bare(lines[index])
        if not line.strip():
            continue
        if line == EXCEPTIONS_HEADING:
            return
        raise FormatError(
            f"{name}:{index + 1}: expected {EXCEPTIONS_HEADING!r} after the policy block"
        )
    raise FormatError(f"{name}: no {EXCEPTIONS_HEADING!r} section after the policy block")


def _read_lines(path: Path) -> list[str]:
    try:
        return path.read_bytes().decode("utf-8").splitlines(keepends=True)
    except (OSError, UnicodeDecodeError) as error:
        raise FormatError(f"{path}: cannot read: {error}") from error


def check(canonical_path: Path, copy_path: Path, out=None) -> int:
    out = sys.stdout if out is None else out
    canonical_lines = _read_lines(canonical_path)
    copy_lines = _read_lines(copy_path)
    canonical = find_block(canonical_lines, str(canonical_path))
    copy = find_block(copy_lines, str(copy_path))
    require_exceptions_section(copy_lines, copy, str(copy_path))

    if canonical.lines == copy.lines:
        print(
            f"{copy_path}: matches agent-autonomy policy version {copy.version}",
            file=out,
        )
        return MATCHES

    if canonical.version != copy.version:
        print(
            f"{copy_path}: copy is version {copy.version}; "
            f"canonical is version {canonical.version}",
            file=out,
        )
    print(
        f"{copy_path}: policy block differs from {canonical_path} "
        f"(blocks begin at lines {copy.begin_line} and {canonical.begin_line})",
        file=out,
    )
    out.writelines(
        difflib.unified_diff(
            canonical.lines,
            copy.lines,
            fromfile=f"{canonical_path} version {canonical.version}",
            tofile=f"{copy_path} version {copy.version}",
        )
    )
    return DIFFERS


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("canonical", type=Path, help="canonical policy file")
    parser.add_argument("copy", type=Path, help="repository file holding the copy")
    args = parser.parse_args(argv)
    try:
        return check(args.canonical, args.copy)
    except FormatError as error:
        print(error, file=sys.stderr)
        return UNCHECKABLE


if __name__ == "__main__":
    sys.exit(main())
