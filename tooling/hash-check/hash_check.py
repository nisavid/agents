#!/usr/bin/env python3
"""Check files against SHA-256 hashes: one pair, or a list from sha256sum. See README.md."""

import contextlib
import errno
import hashlib
import os
import re
import stat
import sys

FINE, USAGE, CANT_TELL, PROBLEM, SHORT = 0, 2, 3, 4, 5
MIN_DIGITS = 12
MAX_LIST = 16 * 2**20  # bytes
HELP = """usage: hash_check.py pair FILE HASH
       hash_check.py list LIST
HASH is 64 hex digits, or shortened: 'START…', 'START...', 'START…END'"""

GIVEN = re.compile(r"([0-9a-f]{64})|([0-9a-f]+)(?:…|\.\.\.)([0-9a-f]*)", re.I)
ENTRY = re.compile(r"(?P<escaped>\\?)(?:(?P<hash>[0-9a-f]{64}) [ *](?P<name>[^\0\r]+)"
                   r"|SHA256 \((?P<tag_name>[^\0\r]+)\) = (?P<tag_hash>[0-9a-f]{64}))")
ESCAPES = {"\\n": "\n", "\\r": "\r", "\\\\": "\\"}


class WrongUse(Exception):
    pass


def show(text):
    """Quote text so that it cannot change the terminal or pass for an answer."""
    made = "".join(c if c.isprintable() and c != "\\" else ascii(c)[1:-1] for c in text)
    return '"' + made.replace('"', '\\"') + '"'


def open_regular(path):
    """Open a regular file only; opening a device or a pipe can block or act."""
    if not stat.S_ISREG(os.stat(path).st_mode):
        raise OSError(errno.EINVAL, "not a regular file")
    return open(os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOCTTY | os.O_CLOEXEC), "rb")


def examine(path):
    """Return ("ok", digest) or (state, reason)."""
    try:
        with open_regular(path) as handle:
            states = [os.fstat(handle.fileno())]
            digest = hashlib.file_digest(handle, "sha256").hexdigest()
            states.append(os.fstat(handle.fileno()))
    except OSError as error:
        if error.errno in (errno.ENOENT, errno.ENOTDIR, errno.ENAMETOOLONG):
            return "missing", "no such file"
        return "unreadable", error.strerror or "read error"
    if len({(s.st_size, s.st_mtime_ns, s.st_ctime_ns) for s in states}) > 1:
        return "unreadable", "it was being written while it was read"
    return "ok", digest


def check(path, start, end=""):
    """Return (exit code, answer) for a file and a hash, which is full when start has 64 digits."""
    state, value = examine(path)
    name, digits = show(path), len(start + end)
    if state != "ok":
        return PROBLEM, f"{state}: {name} ({value})"
    if digits < MIN_DIGITS:
        return CANT_TELL, f"can't tell: {name}: {digits} digits are too few (at least {MIN_DIGITS} are needed)"
    if not (value.startswith(start) and value.endswith(end)):
        return PROBLEM, f"changed: {name} now has the hash {value}"
    if digits < 64:
        return SHORT, f"matches, shortened ({digits} digits): {name}"
    return FINE, f"same: {name}"


def run_pair(path, given):
    match = GIVEN.fullmatch(given)
    full, start, end = match.groups("") if match else ("", "", "")
    if not full and not 0 < len(start + end) < 64:
        raise WrongUse(f"not a full or shortened SHA-256 hash: {show(given)}")
    code, said = check(path, (full or start).lower(), end.lower())
    print(said)
    return code


def parse_entry(line):
    """Return (name, hash) for a line in the format of sha256sum, or None."""
    if not (match := ENTRY.fullmatch(line)):
        return None
    name = match["name"] or match["tag_name"]
    if match["escaped"]:  # an unknown escape becomes a zero byte, which no name can hold
        name = re.sub(r"\\.?", lambda m: ESCAPES.get(m[0], "\0"), name)
    return None if "\0" in name else (name, match["hash"] or match["tag_hash"])


def run_list(path):
    try:
        with open_regular(path) as handle:
            data = handle.read(MAX_LIST + 1)
    except OSError as error:
        raise WrongUse(f"cannot read the list {show(path)}: {error.strerror}") from error
    if len(data) > MAX_LIST:
        print(f"can't tell: the list is larger than {MAX_LIST} bytes")
        return CANT_TELL
    lines = [(number, line, parse_entry(line))
             for number, line in enumerate(os.fsdecode(data).split("\n"), 1) if line.strip(" \t\r")]
    if not lines:
        print("nothing to check: the list is empty")
        return PROBLEM
    if unfit := [(number, line) for number, line, entry in lines if not entry]:
        for number, line in unfit:
            print(f"can't tell: line {number} does not fit the sha256sum format: {show(line)}")
        return CANT_TELL
    codes = set()
    for number, _, (name, digest) in lines:
        code, said = CANT_TELL, 'can\'t tell: "-" is standard input, not a file'
        if name != "-":
            code, said = check(name, digest)
        codes.add(code)
        print(f"line {number}: {said}")
    return next(code for code in (PROBLEM, CANT_TELL, FINE) if code in codes)


def main(args):
    sys.stdout.reconfigure(errors="backslashreplace")
    match args:
        case ["pair", path, given]:
            code = run_pair(path, given)
        case ["list", path]:
            code = run_list(path)
        case _:
            raise WrongUse("expected one of these two calls")
    sys.stdout.flush()
    return code


if __name__ == "__main__":
    status, problem = CANT_TELL, ""
    try:
        status = main(sys.argv[1:])
    except WrongUse as error:
        status, problem = USAGE, f"wrong use: {error}\n{HELP}"
    except Exception as error:  # never exit 1, and never let a failure look fine
        os.dup2(os.open(os.devnull, os.O_WRONLY), 1)
        problem = f"can't tell: the script failed: {show(repr(error))}"
    if problem:
        with contextlib.suppress(OSError):
            print(problem, file=sys.stderr)
    sys.exit(status)
