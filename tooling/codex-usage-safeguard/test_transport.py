"""Connection lifecycle tests use private fixture sockets and fake destinations."""
import copy
import json
import os
from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor

from transport import Transport, publish_candidate
from native_bridge import NativeBridgeError


CONFIG = {'nativeContext': {'threadId': 'fixture-owner', 'turnId': 'fixture-turn', 'host': 'fixture'},
          'foremanThreadId': 'fixture-foreman', 'parentThreadId': 'fixture-parent',
          'nodeBinary': 'node', 'nativeBridgeScript': '/fixture/server.mjs'}


class FixtureBridge:
    exited = False

    def __init__(self, route, registry, calls):
        self.route = route; self.registry = registry; self.calls = calls; self.closed = False

    def call(self, tool, arguments):
        self.calls.append((self.route, tool, arguments['threadId']))
        mode = self.registry[self.route]
        if isinstance(mode, dict): mode = mode.get(arguments['threadId'], 'valid')
        if isinstance(mode, Exception):
            raise mode
        if mode == 'deny':
            raise RuntimeError('fixture_authorization_rejected')
        target = arguments['threadId']
        return {'thread': {'id': 'wrong' if mode == 'wrong' else target,
                           'title': 'Codex Foreman' if target == 'fixture-foreman' else 'Parent'}}

    def send(self, target, prompt):
        self.calls.append((self.route, 'send', target))

    def close(self):
        self.closed = True


class TransportFixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.registry = {}; self.calls = []; self.alerts = []; self.sockets = []
        self.now = 1000

    def tearDown(self):
        for sock in self.sockets: sock.close()
        self.temp.cleanup()

    def route(self, name, mode='valid'):
        path = str(self.root / name)
        sock = socket.socket(socket.AF_UNIX); sock.bind(path)
        self.sockets.append(sock); self.registry[path] = mode
        return path

    def manager(self, config=None, notifier=None):
        return Transport(self.root, config or CONFIG,
            factory=lambda cfg, route: FixtureBridge(route['pipe'], self.registry, self.calls),
            notifier=notifier or self.alerts.append, clock=lambda: self.now)

    def publish(self, route, config=None):
        return publish_candidate(self.root, config or CONFIG, {'CODEX_APP_TOOLS_PIPE_PATH': route}, now=self.now)


class TransportTests(TransportFixture):
    def test_concurrent_companions_coalesce_and_missing_pipe_keeps_candidate(self):
        pipe = self.route('app.sock')
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(lambda _: self.publish(pipe), range(32)))
        self.assertEqual(publish_candidate(self.root, CONFIG, {}, now=self.now)['status'], 'no_inherited_route')
        candidates = json.loads((self.root / 'transport' / 'candidates.json').read_text())
        self.assertEqual(len(candidates), 1)
        self.assertEqual((self.root / 'transport' / 'candidates.json').stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.calls, [])

    def test_adopts_only_after_both_exact_destinations_then_renews_after_failure(self):
        first = self.route('one.sock'); second = self.route('two.sock')
        self.publish(first); transport = self.manager()
        old = transport.connection().for_recipient('foreman')
        self.assertEqual([c[2] for c in self.calls], ['fixture-foreman', 'fixture-parent'])
        self.now += 1; self.publish(second)
        self.assertIs(transport.connection().for_recipient('foreman'), old)  # A healthy accepted route remains stable.
        self.registry[first] = 'deny'; self.now += 61
        new = transport.connection().for_recipient('foreman')
        self.assertEqual(new.route, second); self.assertTrue(old.closed)
        self.assertEqual(self.alerts, [])
        transport.close()
        self.assertEqual(self.manager().connection().for_recipient('foreman').route, second)

    def test_next_poll_replaces_only_a_recently_verified_connection_that_ended(self):
        self.publish(self.route('app.sock')); transport = self.manager(); transport.connection()
        foreman, parent = (transport.for_recipient(role) for role in ('foreman', 'parent'))
        foreman.exited = True; self.now += 5
        transport.connection()
        self.assertTrue(foreman.closed)
        self.assertIsNotNone(transport.for_recipient('foreman'))
        self.assertIsNot(transport.for_recipient('foreman'), foreman)
        self.assertIs(transport.for_recipient('parent'), parent)

    def test_close_clears_every_destination_when_one_bridge_fails_to_close(self):
        self.publish(self.route('app.sock')); transport = self.manager(); transport.connection()
        foreman, parent = (transport.for_recipient(role) for role in ('foreman', 'parent'))
        def fail(): raise OSError('fixture_close_failed')
        foreman.close = fail
        transport.close()
        self.assertTrue(parent.closed)
        self.assertIsNone(transport.for_recipient('foreman'))
        self.assertIsNone(transport.for_recipient('parent'))

    def test_rejected_registration_latches_one_actionable_alert_until_recovery(self):
        pipe = self.route('rejected.sock', 'deny'); self.publish(pipe)
        transport = self.manager()
        for _ in range(4):
            with self.assertRaises(RuntimeError): transport.connection()
            self.now += 301
        self.assertEqual(len(self.alerts), 1)
        self.assertIn('registration', self.alerts[0])
        with self.assertRaises(RuntimeError): self.manager().connection()
        self.assertEqual(len(self.alerts), 1)
        self.registry[pipe] = 'valid'; self.now += 301
        transport.connection()
        health = json.loads((self.root / 'transport' / 'health.json').read_text())
        self.assertTrue(health['healthy']); self.assertIsNone(health['incident'])
        self.registry[pipe] = 'deny'; self.now += 301
        with self.assertRaises(RuntimeError): transport.connection()
        self.assertEqual(len(self.alerts), 2)

    def test_stale_socket_and_app_rejection_remain_distinguishable_during_cooldown(self):
        first = self.route('old.sock'); self.publish(first)
        transport = self.manager(); transport.connection(); transport.close()
        os.unlink(first)
        self.now += 301
        second = self.route('new.sock', NativeBridgeError('native_app_request_failed',
            stage='read_thread', rpc_code=-32000))
        self.publish(second)
        with self.assertRaises(RuntimeError): transport.connection()
        health = json.loads((self.root / 'transport' / 'health.json').read_text())
        self.assertEqual([x['kind'] for x in health['recipients']['foreman']['lastFailures']],
                         ['native_socket_missing', 'native_app_request_failed'])
        self.assertEqual(health['recipients']['foreman']['lastFailures'][1]['recipient'], 'foreman')
        failed_at = health['recipients']['foreman']['lastFailureAt']
        self.now += 6  # Health retry expires before the per-route retry cooldown.
        with self.assertRaises(RuntimeError): transport.connection()
        retained = json.loads((self.root / 'transport' / 'health.json').read_text())
        self.assertEqual(retained['recipients']['foreman']['lastFailures'], health['recipients']['foreman']['lastFailures'])
        self.assertEqual(retained['recipients']['foreman']['lastFailureAt'], failed_at)
        self.assertEqual(len(self.alerts), 1)
        self.assertFalse(any(c[1] == 'send' for c in self.calls))
        self.registry[second] = 'valid'; self.now += 301
        transport.connection()
        recovered = json.loads((self.root / 'transport' / 'health.json').read_text())
        self.assertTrue(recovered['healthy'])
        self.assertNotIn('lastFailures', recovered)
        transport.close()

    def test_unknown_failure_details_cannot_leak_into_health(self):
        pipe = self.route('private.sock', RuntimeError('secret-token fixture@example.test'))
        self.publish(pipe)
        with self.assertRaises(RuntimeError): self.manager().connection()
        raw = (self.root / 'transport' / 'health.json').read_text()
        self.assertNotIn('secret-token', raw)
        self.assertNotIn('fixture@example.test', raw)
        self.assertEqual(json.loads(raw)['recipients']['foreman']['lastFailures'][0]['kind'], 'native_route_check_failed')

    def test_changed_context_and_wrong_foreman_cannot_be_adopted(self):
        pipe = self.route('app.sock')
        changed = copy.deepcopy(CONFIG); changed['nativeContext']['turnId'] = 'unregistered'
        self.publish(pipe, changed)
        with self.assertRaises(RuntimeError): self.manager().connection()
        self.assertEqual(self.calls, [])
        self.publish(pipe); self.registry[pipe] = 'wrong'; self.now += 301
        with self.assertRaises(RuntimeError): self.manager().connection()
        self.assertFalse((self.root / 'transport' / 'foreman' / 'accepted.json').exists())

    def test_failed_notification_is_recorded_without_repetition_after_restart(self):
        def broken(message): raise RuntimeError('desktop_unavailable')
        with self.assertRaises(RuntimeError): self.manager(notifier=broken).connection()
        health = json.loads((self.root / 'transport' / 'health.json').read_text())
        self.assertEqual(health['notice']['status'], 'failed')
        with self.assertRaises(RuntimeError): self.manager().connection()
        self.assertEqual(self.alerts, [])

    def test_policy_and_delivery_files_survive_transport_upgrade_and_rollback(self):
        preserved = {'episode': {'id': 'open', 'active': True, 'resetIdempotencyKey': 'same',
            'events': [{'deliveries': {'foreman': {'status': 'outcome_unknown'}}}]},
            'identityGeneration': 'generation', 'approval': 'actual-human-reference'}
        state = self.root / 'main.json'; state.write_text(json.dumps(preserved))
        before = state.read_bytes(); self.publish(self.route('app.sock'))
        transport = self.manager(); transport.connection(); transport.close()
        self.manager().connection()
        self.assertEqual(state.read_bytes(), before)
        self.assertFalse(any(c[1] == 'send' for c in self.calls))

    def test_inherited_route_must_be_owned_socket_and_private_registry(self):
        regular = self.root / 'ordinary'; regular.write_text('not a socket')
        with self.assertRaises(ValueError): self.publish(str(regular))
        pipe = self.route('app.sock'); self.publish(pipe)
        os.chmod(self.root / 'transport' / 'candidates.json', 0o644)
        with self.assertRaises(RuntimeError): self.manager().connection()
        self.assertEqual(len(self.alerts), 1)
        before = (self.root / 'transport' / 'candidates.json').read_bytes()
        with self.assertRaisesRegex(ValueError, 'private_owned_file_required'):
            self.publish(pipe)
        self.assertEqual((self.root / 'transport' / 'candidates.json').read_bytes(), before)
        with self.assertRaises(RuntimeError): self.manager().connection()
        self.assertEqual(len(self.alerts), 1)

    def test_publication_recovers_only_malformed_private_route_metadata(self):
        from storage import MAX_JSON_DEPTH, MAX_PRIVATE_BYTES, read_private, save
        pipe = self.route('app.sock'); other_pipe = self.route('other.sock')
        self.publish(pipe)
        path = self.root / 'transport' / 'candidates.json'
        ledger = self.root / 'main.json'; ledger.write_text('preserved-episode-and-receipts')
        for malformed in ([], 42, {'bad': {}}, {'bad': {'publishedAt': 'wrong'}}):
            with self.subTest(malformed=malformed):
                save(path, malformed)
                published = self.publish(pipe)
                rebuilt = read_private(path)
                self.assertIsInstance(rebuilt, dict)
                self.assertEqual(set(rebuilt), {published['generation']})
                self.assertEqual(rebuilt[published['generation']]['pipe'], pipe)
        for text in (
            'invalid JSON',
            '[' * (MAX_JSON_DEPTH + 1),
            '[' * (MAX_JSON_DEPTH + 1) + '0' + ']' * (MAX_JSON_DEPTH + 1),
        ):
            with self.subTest(text_len=len(text)):
                path.write_text(text)
                path.chmod(0o600)
                published = self.publish(pipe)
                rebuilt = read_private(path)
                self.assertIsInstance(rebuilt, dict)
                self.assertEqual(set(rebuilt), {published['generation']})
                self.assertEqual(rebuilt[published['generation']]['pipe'], pipe)
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(ledger.read_text(), 'preserved-episode-and-receipts')
        self.assertEqual(self.calls, [])

        # Ownership, permission, symlink, and size failures must still refuse
        # and never be repaired by publish_candidate, even when file contents
        # would otherwise trigger depth/JSON recovery.
        deep_bytes = ('[' * (MAX_JSON_DEPTH + 1)).encode('utf-8')
        real_fstat = os.fstat

        def foreign_owner_fstat(fd):
            info = real_fstat(fd)
            return os.stat_result((info.st_mode, info.st_ino, info.st_dev, info.st_nlink,
                                   info.st_uid + 1, info.st_gid, info.st_size,
                                   info.st_atime, info.st_mtime, info.st_ctime))

        path.write_bytes(deep_bytes)
        path.chmod(0o600)
        with patch('storage.os.fstat', side_effect=foreign_owner_fstat):
            with self.assertRaisesRegex(ValueError, 'private_owned_file_required'):
                self.publish(other_pipe)
        self.assertEqual(path.read_bytes(), deep_bytes)

        path.chmod(0o644)
        with self.assertRaisesRegex(ValueError, 'private_owned_file_required'):
            self.publish(other_pipe)
        self.assertEqual(path.stat().st_mode & 0o777, 0o644)
        self.assertEqual(path.read_bytes(), deep_bytes)
        path.chmod(0o600)

        oversized = b'{"pad":"' + b'x' * MAX_PRIVATE_BYTES + b'"}'
        path.write_bytes(oversized)
        path.chmod(0o600)
        with self.assertRaisesRegex(ValueError, 'private_file_too_large'):
            self.publish(other_pipe)
        self.assertEqual(path.read_bytes(), oversized)

        target = self.root / 'transport' / 'external.json'
        target.write_text('{}')
        target.chmod(0o600)
        path.unlink()
        path.symlink_to(target)
        with self.assertRaises(OSError):
            self.publish(other_pipe)
        self.assertTrue(path.is_symlink())
        self.assertEqual(target.read_text(), '{}')

    def test_corrupt_candidate_registry_cannot_displace_accepted_route(self):
        pipe = self.route('app.sock'); self.publish(pipe)
        manager = self.manager(); manager.connection(); manager.close()
        (self.root / 'transport' / 'candidates.json').write_text('invalid JSON')
        self.assertEqual(self.manager().connection().for_recipient('foreman').route, pipe)
        self.assertEqual(self.alerts, [])

    def test_unreadable_health_and_malformed_registry_record_one_recovery_incident(self):
        root = self.root / 'transport'; root.mkdir(mode=0o700)
        (root / 'health.json').write_text('bad JSON')
        (root / 'candidates.json').write_text('{"bad": {"publishedAt": "invalid"}}')
        with self.assertRaises(RuntimeError): self.manager().connection()
        self.assertEqual(len(self.alerts), 1)
        with self.assertRaises(RuntimeError): self.manager().connection()
        self.assertEqual(len(self.alerts), 1)


if __name__ == '__main__': unittest.main()
