"""Durable private JSON writes and strict private reads shared by safeguard state."""
import json
import math
import os
from pathlib import Path
import stat
import tempfile

MAX_PRIVATE_BYTES = 1024 * 1024
MAX_JSON_DEPTH = 64
MAX_JSON_INT_DIGITS = 64


class JsonDepthError(ValueError):
    """Raised when JSON nesting exceeds MAX_JSON_DEPTH."""


def private_directory(path, *, create=True):
    path = Path(path)
    if create:
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError('private_owned_directory_required')
    return path


def reject_json_constant(constant):
    raise ValueError('invalid_json_constant')


def parse_finite_float(text):
    value = float(text)
    if not math.isfinite(value):
        raise ValueError('invalid_json_number')
    return value


def parse_bounded_int(text):
    digits = text[1:] if text.startswith('-') else text
    if len(digits) > MAX_JSON_INT_DIGITS:
        raise ValueError('invalid_json_number')
    return int(text)


def unique_object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError('duplicate_json_key')
        value[key] = item
    return value


def check_json_depth(text, max_depth=MAX_JSON_DEPTH):
    depth = 0
    in_string = False
    escape = False
    for char in text:
        if in_string:
            if escape:
                escape = False
            elif char == '\\':
                escape = True
            elif char == '"':
                in_string = False
        elif char == '"':
            in_string = True
        elif char in '[{':
            depth += 1
            if depth > max_depth:
                raise JsonDepthError('json_nesting_too_deep')
        elif char in ']}':
            if depth > 0:
                depth -= 1


def parse_strict_json(raw):
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode('utf-8')
    check_json_depth(raw)
    try:
        return json.loads(raw, object_pairs_hook=unique_object,
                          parse_constant=reject_json_constant,
                          parse_float=parse_finite_float,
                          parse_int=parse_bounded_int)
    except RecursionError:
        raise JsonDepthError('json_nesting_too_deep') from None


def read_private_bytes(path, *, max_bytes=MAX_PRIVATE_BYTES):
    if type(max_bytes) is not int or max_bytes < 0:
        raise ValueError('invalid_private_size_limit')
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError('private_owned_file_required')
        if info.st_size > max_bytes:
            raise ValueError('private_file_too_large')
        chunks = []
        remaining = max_bytes + 1
        while remaining > 0:
            chunk = os.read(fd, min(remaining, 65536))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
    finally:
        os.close(fd)
    raw = b''.join(chunks)
    if len(raw) > max_bytes:
        raise ValueError('private_file_too_large')
    return raw


def read_private_strict(path, default=None, *, max_bytes=MAX_PRIVATE_BYTES):
    try:
        raw = read_private_bytes(path, max_bytes=max_bytes)
    except FileNotFoundError:
        return default
    return parse_strict_json(raw)


def read_private(path, default=None):
    try:
        raw = read_private_bytes(path)
    except FileNotFoundError:
        return default
    text = raw.decode('utf-8')
    check_json_depth(text)
    try:
        return json.loads(text)
    except RecursionError:
        raise JsonDepthError('json_nesting_too_deep') from None


def save_bytes(path, data):
    path = Path(path)
    fd, temporary = tempfile.mkstemp(prefix='.' + path.name + '-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        Path(temporary).unlink(missing_ok=True)


def save(path, value):
    save_bytes(path, (json.dumps(value, indent=2) + '\n').encode('utf-8'))
