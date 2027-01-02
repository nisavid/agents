"""Strict private-state reader contract tests; all files live in disposable temp dirs."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import signal
import sys
import tempfile
import unittest
from unittest.mock import patch

import caller_capture
from storage import (JsonDepthError, MAX_JSON_DEPTH, MAX_JSON_INT_DIGITS,
                     MAX_PRIVATE_BYTES, parse_strict_json, read_private,
                     read_private_bytes, read_private_strict, save,
                     unique_object)


@contextmanager
def hard_timeout(seconds):
    def handle(signum, frame):
        raise AssertionError('private_state_read_timed_out')

    previous = signal.signal(signal.SIGALRM, handle)
    signal.alarm(seconds)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


class StrictReaderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def write_private(self, name, data):
        path = self.root / name
        path.write_bytes(data if isinstance(data, bytes) else data.encode('utf-8'))
        path.chmod(0o600)
        return path

    def test_valid_files_and_missing_defaults(self):
        missing = self.root / 'missing.json'
        self.assertIsNone(read_private_strict(missing))
        self.assertEqual(read_private_strict(missing, {}), {})
        with self.assertRaises(FileNotFoundError):
            read_private_bytes(missing)

        path = self.root / 'valid.json'
        payload = {'mode': 'active', 'nested': {'items': [1, 2.5, True, None, 'ok']}}
        save(path, payload)
        self.assertEqual(read_private_strict(path), payload)

        exact_cap = self.write_private('exact.json', b'{"a":"' + b'x' * (64 - 8) + b'"}')
        self.assertEqual(len(exact_cap.read_bytes()), 64)
        self.assertEqual(read_private_strict(exact_cap, max_bytes=64), {'a': 'x' * 56})

        multi_chunk = self.write_private('multi-chunk.json', b'{"a":"' + b'x' * 150000 + b'"}')
        self.assertEqual(read_private_strict(multi_chunk), {'a': 'x' * 150000})

    def test_oversized_file_is_rejected(self):
        oversized = self.write_private('too-big.json', b'{"pad":"' + b'x' * MAX_PRIVATE_BYTES + b'"}')
        self.assertGreater(oversized.stat().st_size, MAX_PRIVATE_BYTES)
        with self.assertRaisesRegex(ValueError, 'private_file_too_large'):
            read_private_strict(oversized)

        small_over = self.write_private('over-small-cap.json', b'{"a":"' + b'x' * 60 + b'"}')
        self.assertGreater(small_over.stat().st_size, 64)
        with self.assertRaisesRegex(ValueError, 'private_file_too_large'):
            read_private_strict(small_over, max_bytes=64)

        real_fstat = os.fstat

        def zero_size_fstat(fd):
            info = real_fstat(fd)
            return os.stat_result((info.st_mode, info.st_ino, info.st_dev, info.st_nlink,
                                   info.st_uid, info.st_gid, 0,
                                   info.st_atime, info.st_mtime, info.st_ctime))

        with patch('storage.os.fstat', side_effect=zero_size_fstat):
            with self.assertRaisesRegex(ValueError, 'private_file_too_large'):
                read_private_strict(small_over, max_bytes=64)

    def test_nonfinite_json_constants_and_overflow_floats_are_rejected(self):
        for literal in ('NaN', 'Infinity', '-Infinity'):
            for body in (f'{{"value": {literal}}}', f'{{"nested": [1, {literal}]}}'):
                with self.subTest(body=body):
                    path = self.write_private('const.json', body)
                    with self.assertRaisesRegex(ValueError, 'invalid_json_constant'):
                        read_private_strict(path)
        for literal in ('1e999', '-1e999'):
            for body in (f'{{"value": {literal}}}', f'{{"nested": [1, {literal}]}}'):
                with self.subTest(body=body):
                    path = self.write_private('overflow.json', body)
                    with self.assertRaisesRegex(ValueError, 'invalid_json_number'):
                        read_private_strict(path)

    def test_huge_integer_literals_are_rejected_independent_of_interpreter_limit(self):
        at_cap = '9' * MAX_JSON_INT_DIGITS
        self.assertEqual(parse_strict_json(f'{{"pos": {at_cap}, "neg": -{at_cap}}}'),
                         {'pos': int(at_cap), 'neg': -int(at_cap)})
        previous = sys.get_int_max_str_digits()
        try:
            sys.set_int_max_str_digits(0)
            for literal in ('9' * (MAX_JSON_INT_DIGITS + 1),
                            '-' + '9' * (MAX_JSON_INT_DIGITS + 1),
                            '9' * 5000):
                with self.subTest(digits=len(literal.lstrip('-'))):
                    path = self.write_private('huge-int.json', f'{{"value": {literal}}}')
                    with self.assertRaisesRegex(ValueError, 'invalid_json_number'):
                        read_private_strict(path)
        finally:
            sys.set_int_max_str_digits(previous)

    def test_duplicate_json_keys_are_rejected_and_parser_is_shared_with_capture(self):
        self.assertIs(caller_capture.unique_object, unique_object)
        for body in ('{"mode": "maintenance", "mode": "active"}',
                     '{"outer": [{"k": 1, "k": 2}]}'):
            with self.subTest(body=body):
                path = self.write_private('dup.json', body)
                with self.assertRaisesRegex(ValueError, 'duplicate_json_key'):
                    read_private_strict(path)

    def test_json_nesting_depth_cap_is_deterministic_and_respects_strings(self):
        at_cap_array = b'[' * MAX_JSON_DEPTH + b'0' + b']' * MAX_JSON_DEPTH
        self.assertIsInstance(parse_strict_json(at_cap_array), list)
        at_cap_object = b'{"a":' * MAX_JSON_DEPTH + b'0' + b'}' * MAX_JSON_DEPTH
        self.assertIsInstance(parse_strict_json(at_cap_object), dict)

        string_with_brackets = (
            '{"quoted": "' + '[' * 200 + '{' * 200 + '", '
            '"escaped_quote": "before \\" ' + '[' * 200 + ' after", '
            '"escaped_backslash": "\\\\", '
            '"triple_backslash_quote": "\\\\\\"' + '{' * 200 + '", '
            '"nested": [{"ok": true}]}'
        )
        path = self.write_private('quoted.json', string_with_brackets)
        parsed = read_private_strict(path)
        self.assertEqual(parsed['escaped_backslash'], '\\')
        self.assertEqual(parsed['nested'], [{'ok': True}])
        self.assertEqual(read_private(path), parsed)

        for depth in (MAX_JSON_DEPTH + 1, 100, 1000, 20000, 60000):
            for kind, payload in (
                ('array', b'[' * depth + b'0' + b']' * depth),
                ('object', b'{"a":' * depth + b'0' + b'}' * depth),
            ):
                with self.subTest(kind=kind, depth=depth):
                    self.assertLess(len(payload), MAX_PRIVATE_BYTES)
                    nested_path = self.write_private('nested.json', payload)
                    with self.assertRaisesRegex(JsonDepthError, 'json_nesting_too_deep'):
                        parse_strict_json(payload)
                    with self.assertRaisesRegex(JsonDepthError, 'json_nesting_too_deep'):
                        read_private_strict(nested_path)
                    with self.assertRaisesRegex(JsonDepthError, 'json_nesting_too_deep'):
                        read_private(nested_path)
        self.assertTrue(issubclass(JsonDepthError, ValueError))
        self.assertFalse(issubclass(JsonDepthError, json.JSONDecodeError))

    def test_fifo_symlink_directory_unsafe_mode_and_wrong_owner_are_rejected(self):
        fifo = self.root / 'fifo.json'
        os.mkfifo(fifo, 0o600)
        with hard_timeout(5):
            with self.assertRaisesRegex(ValueError, 'private_owned_file_required'):
                read_private_strict(fifo)

        target = self.write_private('target.json', '{"ok": true}')
        link = self.root / 'link.json'
        link.symlink_to(target)
        with self.assertRaises(OSError):
            read_private_strict(link, {})

        dangling = self.root / 'dangling.json'
        dangling.symlink_to(self.root / 'missing-target.json')
        with self.assertRaises(OSError):
            read_private_strict(dangling, {})

        directory = self.root / 'dir.json'
        directory.mkdir(mode=0o700)
        with self.assertRaisesRegex(ValueError, 'private_owned_file_required'):
            read_private_strict(directory)

        for mode in (0o644, 0o640, 0o604):
            with self.subTest(mode=oct(mode)):
                target.chmod(mode)
                with self.assertRaisesRegex(ValueError, 'private_owned_file_required'):
                    read_private_strict(target)
        target.chmod(0o600)

        real_fstat = os.fstat

        def foreign_owner_fstat(fd):
            info = real_fstat(fd)
            return os.stat_result((info.st_mode, info.st_ino, info.st_dev, info.st_nlink,
                                   info.st_uid + 1, info.st_gid, info.st_size,
                                   info.st_atime, info.st_mtime, info.st_ctime))

        with patch('storage.os.fstat', side_effect=foreign_owner_fstat):
            with self.assertRaisesRegex(ValueError, 'private_owned_file_required'):
                read_private_strict(target)


if __name__ == '__main__':
    unittest.main()
