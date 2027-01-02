"""Completion CLI and observer boundaries use only disposable private state."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from storage import save
from safeguard import advance
from test_guard import ACCOUNT, sample

PACKAGE = Path(__file__).resolve().parent


class CompletionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.config = json.loads((PACKAGE / 'config.example.json').read_text())
        self.config.update(stateDir=str(self.root), sharedLock=str(self.root / 'legacy.lock'))
        self.config_path = self.root / 'config.json'
        save(self.config_path, self.config)
        self.state, _ = advance({}, sample(100, resets=0), ACCOUNT, now=10)
        self.state.update(identityGeneration='generation-a')
        save(self.root / 'main.json', self.state)
        save(self.root / 'main-selection.json', {
            'generation': 'generation-a',
            'accountId': ACCOUNT['accountId'], 'email': ACCOUNT['email']})
        self.record = {
            'schemaVersion': 1, 'episodeId': self.state['episode']['id'],
            'eventId': self.state['episode']['events'][0]['id'],
            'accountId': ACCOUNT['accountId'], 'identityGeneration': 'generation-a',
            'foremanThreadId': self.config['foremanThreadId'], 'observedAt': 20,
            'inventory': {'complete': True, 'evidenceReferences': ['fixture-native-roster']},
            'roots': [{'threadId': 'fixture-root', 'status': 'stopped',
                       'workersComplete': True,
                       'workers': [{'id': 'fixture-child', 'status': 'stopped'}],
                       'continuationHeld': True, 'failureKind': None,
                       'evidenceReferences': ['fixture-root-child-final-and-held-wakes']}],
        }

    def produce(self, record=None, account='main'):
        path = self.root / 'input.json'
        save(path, self.record if record is None else record)
        return subprocess.run([
            sys.executable, '-B', str(PACKAGE / 'record_pause_completion.py'),
            '--config', str(self.config_path), '--state-dir', str(self.root),
            '--account', account, '--record', str(path)], text=True, capture_output=True)

    def retained_bytes(self):
        paths = [self.root / name for name in ('main.json', 'daybreak.json', 'main-selection.json')]
        paths += list(self.root.glob('reset-*.json'))
        paths += list(self.root.glob('pause-completion-*.json'))
        paths += list((self.root / 'pause-completions').glob('*.json'))
        return {str(path.relative_to(self.root)): path.read_bytes() for path in paths if path.exists()}

    def daybreak_record(self):
        import copy
        pinned = self.config['accounts'][1]
        value = sample(100, resets=1)
        value.update(email=pinned['email'], accountId=pinned['accountId'])
        state, _ = advance({}, value, pinned, now=10, policy=self.config['policy'])
        value['credits']['balance'] = '800'
        state, _ = advance(state, value, pinned, now=10, policy=self.config['policy'])
        save(self.root / 'daybreak.json', state)
        record = copy.deepcopy(self.record)
        record.update(episodeId=state['episode']['id'], eventId=state['episode']['events'][-1]['id'],
                      accountId=pinned['accountId'], identityGeneration=None)
        return record

    def test_cli_records_completion_without_rewriting_delivery_or_reset_state(self):
        before = (self.root / 'main.json').read_bytes()
        result = self.produce()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['status'], 'stopped')
        self.assertEqual((self.root / 'main.json').read_bytes(), before)
        self.assertEqual((self.root / 'pause-completion-main.json').stat().st_mode & 0o777, 0o600)
        self.assertEqual(len(list((self.root / 'pause-completions').glob('*.json'))), 1)

    def test_status_reads_new_record_and_rejects_changed_generation(self):
        from status import status
        self.assertEqual(self.produce().returncode, 0)
        self.assertEqual(status(self.config_path, self.root)['episodes']['main']['protectiveStop']['status'], 'stopped')
        selected = json.loads((self.root / 'main-selection.json').read_text())
        selected['generation'] = 'generation-b'
        save(self.root / 'main-selection.json', selected)
        self.assertEqual(status(self.config_path, self.root)['episodes']['main']['protectiveStop']['status'], 'unconfirmed')

    def test_observer_restart_reads_completion_without_sending_or_releasing(self):
        import os
        from unittest.mock import patch
        from controller import run
        pinned = self.config['accounts'][1]
        def read(account, **kwargs):
            value = sample(100, resets=0)
            if account['name'] == 'daybreak':
                value.update(email=pinned['email'], accountId=pinned['accountId'])
            return value
        self.assertEqual(self.produce().returncode, 0)
        original = self.state['episode']['id']
        with patch('controller.read_account', side_effect=read), \
             patch('controller.default_identity', return_value={k: ACCOUNT[k] for k in ('email', 'accountId')}), \
             patch.dict(os.environ, {}, clear=True), patch('controller.Transport') as transport:
            for _ in range(2):
                health = run(self.config, self.root, once=True, observe_only=True)
                self.assertEqual(health['accounts']['main']['protectiveStop']['status'], 'stopped')
            transport.assert_not_called()
        retained = json.loads((self.root / 'main.json').read_text())
        self.assertEqual(retained['episode']['id'], original)
        self.assertTrue(retained['episode']['active'])
        self.assertEqual(retained['episode']['events'], self.state['episode']['events'])

    def test_denied_unknown_and_partial_are_never_complete(self):
        import copy
        from status import status
        for offset, (case, expected) in enumerate([('tool_denial', 'blocked'), ('instruction_refusal', 'blocked'),
                                                  ('unknown', 'unknown'), ('partial', 'partial')]):
            with self.subTest(case=case):
                record = copy.deepcopy(self.record)
                record['observedAt'] += offset
                root = record['roots'][0]
                root.update(status='unknown', workersComplete=False, continuationHeld=False)
                if case in ('tool_denial', 'instruction_refusal'):
                    root.update(status='blocked', failureKind=case)
                elif case == 'partial':
                    record['inventory']['complete'] = False
                    root.update(self.record['roots'][0])
                self.assertEqual(self.produce(record).returncode, 0)
                self.assertEqual(status(self.config_path, self.root)['episodes']['main']['protectiveStop']['status'], expected)

    def test_cli_refuses_false_completion_and_bad_bindings(self):
        import copy
        for case in ('workers', 'continuation', 'inventory', 'generation', 'account', 'event', 'foreman', 'duplicate'):
            with self.subTest(case=case):
                record = copy.deepcopy(self.record)
                if case == 'workers': record['roots'][0]['workers'][0]['status'] = 'running'
                elif case == 'continuation': record['roots'][0]['continuationHeld'] = False
                elif case == 'inventory': record['inventory']['evidenceReferences'] = []
                elif case == 'generation': record['identityGeneration'] = 'other'
                elif case == 'account': record['accountId'] = 'other'
                elif case == 'event': record['eventId'] = 'other'
                elif case == 'foreman': record['foremanThreadId'] = 'other'
                else: record['roots'].append(copy.deepcopy(record['roots'][0]))
                self.assertNotEqual(self.produce(record).returncode, 0)
                self.assertFalse((self.root / 'pause-completion-main.json').exists())

    def test_missing_corrupt_invalidated_and_superseded_records_fail_closed(self):
        import copy
        from status import status
        def stop():
            return status(self.config_path, self.root)['episodes']['main']['protectiveStop']['status']
        self.assertEqual(stop(), 'unconfirmed')
        self.assertEqual(self.produce().returncode, 0)
        pointer = json.loads((self.root / 'pause-completion-main.json').read_text())
        archive = self.root / 'pause-completions' / (pointer['sha256'] + '.json')
        corrupt = copy.deepcopy(self.record)
        corrupt['roots'] = []
        save(archive, corrupt)
        self.assertEqual(stop(), 'unconfirmed')
        save(archive, self.record)
        for case in ('invalidated', 'closed', 'superseded'):
            state = copy.deepcopy(self.state)
            if case == 'invalidated': state['episode']['events'][0]['invalidated'] = {'reason': 'fixture-switch'}
            elif case == 'closed': state['episode']['active'] = False
            else: state['episode']['events'].append({**state['episode']['events'][0], 'id': 'new-event'})
            save(self.root / 'main.json', state)
            self.assertEqual(stop(), 'unconfirmed')
            self.assertNotEqual(self.produce().returncode, 0)

    def test_archive_retains_history_and_rejects_older_observations(self):
        import copy
        self.assertEqual(self.produce().returncode, 0)
        newer = copy.deepcopy(self.record)
        newer['observedAt'] += 1
        newer['roots'][0].update(status='unknown', workersComplete=False)
        self.assertEqual(self.produce(newer).returncode, 0)
        self.assertNotEqual(self.produce().returncode, 0)
        self.assertEqual(len(list((self.root / 'pause-completions').glob('*.json'))), 2)

    def test_equal_time_retry_is_idempotent_only_for_current_record(self):
        import copy
        from status import status
        first = self.produce()
        self.assertEqual(first.returncode, 0, first.stderr)
        retained = self.retained_bytes()
        retry = self.produce()
        self.assertEqual(retry.returncode, 0, retry.stderr)
        self.assertEqual(json.loads(retry.stdout), json.loads(first.stdout))
        self.assertEqual(self.retained_bytes(), retained)
        conflicting = copy.deepcopy(self.record)
        conflicting['roots'][0].update(status='unknown', workersComplete=False)
        result = self.produce(conflicting)
        self.assertEqual(result.returncode, 2)
        self.assertIn('conflicting_completion_observation_time', result.stderr)
        self.assertEqual(self.retained_bytes(), retained)
        self.assertEqual(status(self.config_path, self.root)['episodes']['main']['protectiveStop']['status'], 'stopped')

        conflicting['observedAt'] = 21
        result = self.produce(conflicting)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['status'], 'unknown')
        retained = self.retained_bytes()
        result = self.produce()
        self.assertEqual(result.returncode, 2)
        self.assertIn('older_completion_observation', result.stderr)
        self.assertEqual(self.retained_bytes(), retained)
        self.assertEqual(len(list((self.root / 'pause-completions').glob('*.json'))), 2)
        self.assertEqual(status(self.config_path, self.root)['episodes']['main']['protectiveStop']['status'], 'unknown')

    def test_equal_time_replay_cannot_restore_superseded_retained_record(self):
        import copy
        from pause_completion import digest
        from status import status
        self.assertEqual(self.produce().returncode, 0)
        uncertain = copy.deepcopy(self.record)
        uncertain['roots'][0].update(status='unknown', workersComplete=False)
        # Retain the equal-time history that the predecessor producer accepted.
        fingerprint = digest(uncertain)
        save(self.root / 'pause-completions' / (fingerprint + '.json'), uncertain)
        save(self.root / 'pause-completion-main.json', {'schemaVersion': 1, 'sha256': fingerprint})
        retained = self.retained_bytes()
        self.assertEqual(status(self.config_path, self.root)['episodes']['main']['protectiveStop']['status'], 'unknown')
        retry = self.produce(uncertain)
        self.assertEqual(retry.returncode, 0, retry.stderr)
        self.assertEqual(self.retained_bytes(), retained)
        result = self.produce()
        self.assertEqual(result.returncode, 2)
        self.assertIn('conflicting_completion_observation_time', result.stderr)
        self.assertEqual(self.retained_bytes(), retained)
        self.assertEqual(status(self.config_path, self.root)['episodes']['main']['protectiveStop']['status'], 'unknown')

    def test_cli_rejects_pre_episode_time_and_accepts_boundary_and_later(self):
        import copy
        from status import status
        for name, original in [('main', self.record), ('daybreak', self.daybreak_record())]:
            with self.subTest(account=name):
                state_path = self.root / (name + '.json')
                state = json.loads(state_path.read_text())
                event = next(event for event in state['episode']['events'] if event['id'] == original['eventId'])
                event['deliveries'] = {'foreman': {'status': 'submitted', 'target': self.config['foremanThreadId']}}
                save(state_path, state)
                if name == 'daybreak':
                    save(self.root / ('reset-' + state['episode']['id'] + '.json'), {
                        'request': {'episodeId': state['episode']['id'], 'accountId': original['accountId'],
                                    'email': state['episode']['email'], 'idempotencyKey': state['episode']['resetIdempotencyKey'],
                                    'creditId': 'fixture-credit', 'confirmationReference': 'fixture-human-reply',
                                    'preparedAt': '2026-10-01T00:00:00Z'},
                        'status': 'no_credit', 'response': {'code': 'no_credit'}})
                policy = state_path.read_bytes()
                record = copy.deepcopy(original)
                record['observedAt'] = 9
                retained = self.retained_bytes()
                result = self.produce(record, account=name)
                self.assertEqual(result.returncode, 2)
                self.assertIn('completion_before_episode', result.stderr)
                self.assertEqual(self.retained_bytes(), retained)
                self.assertFalse((self.root / ('pause-completion-' + name + '.json')).exists())
                for observed in (10, 20):
                    record['observedAt'] = observed
                    result = self.produce(record, account=name)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    completion = status(self.config_path, self.root)['episodes'][name]['protectiveStop']
                    self.assertEqual(completion['status'], 'stopped')
                    self.assertEqual(completion['observedAt'], observed)
                    self.assertEqual(state_path.read_bytes(), policy)
                    retained = self.retained_bytes()
                    record['observedAt'] = 9
                    result = self.produce(record, account=name)
                    self.assertEqual(result.returncode, 2)
                    self.assertIn('completion_before_episode', result.stderr)
                    self.assertEqual(self.retained_bytes(), retained)

    def test_retained_pre_episode_time_is_unconfirmed_in_status_and_armed_health(self):
        import copy
        import os
        from unittest.mock import patch
        from activation import configuration_binding
        from controller import run
        from pause_completion import digest
        from status import status
        records = {'main': self.record, 'daybreak': self.daybreak_record()}
        self.config['enabled'] = True
        save(self.config_path, self.config)
        (self.root / 'legacy.lock').touch(mode=0o600)
        save(self.root / 'activation.json', {'mode': 'active', 'binding': configuration_binding(self.config),
                                            'reference': 'fixture-active-approval'})
        for name, original in records.items():
            state_path = self.root / (name + '.json')
            state = json.loads(state_path.read_text())
            for event in state['episode']['events']:
                recipients = [('parent', 'parentThreadId')]
                if event['kind'] == 'foreman_pause_required':
                    recipients.append(('foreman', 'foremanThreadId'))
                event['deliveries'] = {recipient: {'status': 'submitted', 'target': self.config[key]}
                                       for recipient, key in recipients}
            save(state_path, state)
            self.assertEqual(self.produce(original, account=name).returncode, 0)
            record = copy.deepcopy(original)
            record['observedAt'] = 9
            fingerprint = digest(record)
            save(self.root / 'pause-completions' / (fingerprint + '.json'), record)
            save(self.root / ('pause-completion-' + name + '.json'), {'schemaVersion': 1, 'sha256': fingerprint})
            completion = status(self.config_path, self.root)['episodes'][name]['protectiveStop']
            self.assertEqual(completion, {'status': 'unconfirmed', 'reason': 'completion_before_episode'})
        retained = self.retained_bytes()
        episodes = {name: json.loads((self.root / (name + '.json')).read_text())['episode'] for name in records}
        pinned = self.config['accounts'][1]
        def read(account, **kwargs):
            value = sample(100, resets=0)
            if account['name'] == 'daybreak':
                value.update(email=pinned['email'], accountId=pinned['accountId'])
            return value
        with patch('controller.read_account', side_effect=read), \
             patch('controller.default_identity', return_value={k: ACCOUNT[k] for k in ('email', 'accountId')}), \
             patch.dict(os.environ, {}, clear=True), patch('controller.Transport') as transport:
            bridge = transport.return_value.connection.return_value
            bridge.for_recipient.return_value = bridge
            for _ in range(2):
                health = run(self.config, self.root, once=True)
                for name in records:
                    self.assertEqual(health['accounts'][name]['status'], 'healthy')
                    self.assertEqual(health['accounts'][name]['protectiveStop'],
                                     {'status': 'unconfirmed', 'reason': 'completion_before_episode'})
                self.assertEqual(json.loads((self.root / 'health.json').read_text()), health)
            bridge.send.assert_not_called()
        for name in records:
            self.assertEqual(json.loads((self.root / (name + '.json')).read_text())['episode'], episodes[name])
        self.assertEqual(list(self.root.glob('reset-*.json')), [])
        after = self.retained_bytes()
        for path, contents in retained.items():
            if path.startswith('pause-completion'):
                self.assertEqual(after[path], contents)

    def test_daybreak_uses_pinned_identity_without_main_generation(self):
        import copy
        record = copy.deepcopy(self.record)
        pinned = self.config['accounts'][1]
        value = sample(100, resets=0)
        value.update(email=pinned['email'], accountId=pinned['accountId'])
        state, _ = advance({}, value, {**pinned, 'alsoCurrentMain': True}, now=10)
        save(self.root / 'daybreak.json', state)
        record.update(episodeId=state['episode']['id'], eventId=state['episode']['events'][0]['id'],
                      accountId=pinned['accountId'], identityGeneration=None)
        path = self.root / 'input.json'
        save(path, record)
        command = [sys.executable, '-B', str(PACKAGE / 'record_pause_completion.py'),
                   '--config', str(self.config_path), '--state-dir', str(self.root),
                   '--account', 'daybreak', '--record', str(path)]
        result = subprocess.run(command, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        from status import status
        self.assertEqual(status(self.config_path, self.root)['episodes']['daybreak']['protectiveStop']['status'], 'stopped')

    def test_private_inputs_and_pointer_paths_are_not_trusted(self):
        from status import status
        self.assertEqual(self.produce().returncode, 0)
        pointer_path = self.root / 'pause-completion-main.json'
        valid_pointer = json.loads(pointer_path.read_text())
        for pointer in ({'schemaVersion': 1, 'sha256': '../input'},
                        {'schemaVersion': True, 'sha256': valid_pointer['sha256']}):
            save(pointer_path, pointer)
            self.assertEqual(status(self.config_path, self.root)['episodes']['main']['protectiveStop']['status'], 'unconfirmed')
            self.assertNotEqual(self.produce().returncode, 0)
        save(pointer_path, valid_pointer)
        pointer_path.chmod(0o644)
        self.assertEqual(status(self.config_path, self.root)['episodes']['main']['protectiveStop']['status'], 'unconfirmed')
        self.assertNotEqual(self.produce().returncode, 0)
        pointer_path.chmod(0o600)
        archive = self.root / 'pause-completions' / (valid_pointer['sha256'] + '.json')
        contents = archive.read_bytes()
        archive.write_bytes(contents + b'\n')
        self.assertEqual(status(self.config_path, self.root)['episodes']['main']['protectiveStop']['status'], 'unconfirmed')
        archive.unlink()
        archive.symlink_to(self.root / 'input.json')
        self.assertEqual(status(self.config_path, self.root)['episodes']['main']['protectiveStop']['status'], 'unconfirmed')
        self.assertNotEqual(self.produce().returncode, 0)

    def test_hostile_completion_files_leave_status_unconfirmed_without_stopping_observation(self):
        import hashlib
        import signal
        from status import status
        self.assertEqual(self.produce().returncode, 0)
        pointer_path = self.root / 'pause-completion-main.json'
        valid_pointer = json.loads(pointer_path.read_text())
        archive_directory = self.root / 'pause-completions'
        nested = b'[' * 200000

        def protective_stop():
            signal.alarm(10)
            try:
                return status(self.config_path, self.root)['episodes']['main']['protectiveStop']
            finally:
                signal.alarm(0)

        pointer_path.write_bytes(nested)
        pointer_path.chmod(0o600)
        self.assertEqual(protective_stop()['status'], 'unconfirmed')
        pointer_path.unlink()
        os.mkfifo(pointer_path, 0o600)
        self.assertEqual(protective_stop()['status'], 'unconfirmed')
        pointer_path.unlink()
        digest = hashlib.sha256(nested).hexdigest()
        archived = archive_directory / (digest + '.json')
        archived.write_bytes(nested)
        archived.chmod(0o600)
        save(pointer_path, {'schemaVersion': 1, 'sha256': digest})
        self.assertEqual(protective_stop()['status'], 'unconfirmed')
        archived.unlink()
        os.mkfifo(archived, 0o600)
        self.assertEqual(protective_stop()['status'], 'unconfirmed')

    def test_degraded_account_state_leaves_completion_unconfirmed(self):
        from configuration import load_config
        from pause_completion import completion_status
        self.assertEqual(self.produce().returncode, 0)
        config = load_config(self.config_path, self.root)
        for contents in ('[]', '{"episode": "x"}', '{"episode": {"active": true, "events": [1]}}'):
            (self.root / 'main.json').write_text(contents)
            (self.root / 'main.json').chmod(0o600)
            self.assertEqual(completion_status(config, self.root, 'main'),
                             {'status': 'unconfirmed', 'reason': 'completion_record_unavailable'})

    def test_invalid_episode_open_time_never_admits_an_earlier_observation(self):
        from configuration import load_config
        from pause_completion import completion_status
        self.assertEqual(self.produce().returncode, 0)
        config = load_config(self.config_path, self.root)
        original = json.loads((self.root / 'main.json').read_text())
        for opened in (False, True, -1, float('nan'), float('inf'), 10 ** 400, None, 'a'):
            state = json.loads(json.dumps(original))
            state['episode']['openedAt'] = opened
            save(self.root / 'main.json', state)
            self.assertEqual(completion_status(config, self.root, 'main')['status'], 'unconfirmed', repr(opened))

    def test_recorder_rejects_unusable_episode_open_times_cleanly(self):
        self.assertEqual(self.produce().returncode, 0)
        original = json.loads((self.root / 'main.json').read_text())
        for opened in (10 ** 400, float('inf'), float('nan'), False):
            state = json.loads(json.dumps(original))
            state['episode']['openedAt'] = opened
            save(self.root / 'main.json', state)
            result = self.produce()
            self.assertEqual(result.returncode, 2, (opened, result.stderr))
            self.assertIn('invalid_episode_open_time', result.stderr)

    def test_recorder_rejects_fifo_inputs_without_blocking(self):
        self.assertEqual(self.produce().returncode, 0)
        pointer_path = self.root / 'pause-completion-main.json'
        valid_pointer = pointer_path.read_bytes()
        pointer_path.unlink()
        os.mkfifo(pointer_path, 0o600)
        result = subprocess.run([
            sys.executable, '-B', str(PACKAGE / 'record_pause_completion.py'),
            '--config', str(self.config_path), '--state-dir', str(self.root),
            '--account', 'main', '--record', str(self.root / 'input.json')],
            text=True, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 2, result.stderr)
        pointer_path.unlink()
        pointer_path.write_bytes(valid_pointer); pointer_path.chmod(0o600)
        record_path = self.root / 'input.json'
        record_path.unlink()
        os.mkfifo(record_path, 0o600)
        result = subprocess.run([
            sys.executable, '-B', str(PACKAGE / 'record_pause_completion.py'),
            '--config', str(self.config_path), '--state-dir', str(self.root),
            '--account', 'main', '--record', str(record_path)],
            text=True, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 2, result.stderr)

    def test_status_does_not_attach_a_stop_to_a_different_episode(self):
        from unittest.mock import patch
        from status import status
        self.assertEqual(self.produce().returncode, 0)
        self.assertEqual(status(self.config_path, self.root)['episodes']['main']['protectiveStop']['status'], 'stopped')
        real = __import__('pause_completion').completion_status
        def other_episode(config, directory, name):
            return {**real(config, directory, name), 'episodeId': 'a-different-episode'}
        with patch('status.completion_status', side_effect=other_episode):
            stop = status(self.config_path, self.root)['episodes']['main']['protectiveStop']
        self.assertEqual(stop, {'status': 'unconfirmed', 'reason': 'completion_episode_changed'})

    def test_armed_restart_does_not_replay_submitted_pause_or_consume_reset(self):
        import os
        from unittest.mock import patch
        from activation import configuration_binding
        from controller import run
        self.config['enabled'] = True
        (self.root / 'legacy.lock').touch(mode=0o600)
        save(self.root / 'activation.json', {'mode': 'active', 'binding': configuration_binding(self.config),
                                            'reference': 'fixture-active-approval'})
        event = self.state['episode']['events'][0]
        event['deliveries'] = {recipient: {'status': 'submitted', 'target': self.config[key]}
                               for recipient, key in [('foreman', 'foremanThreadId'), ('parent', 'parentThreadId')]}
        save(self.root / 'main.json', self.state)
        self.assertEqual(self.produce().returncode, 0)
        pinned = self.config['accounts'][1]
        def read(account, **kwargs):
            value = sample(100 if account['name'] == 'main' else 0, resets=0)
            if account['name'] == 'daybreak': value.update(email=pinned['email'], accountId=pinned['accountId'])
            return value
        with patch('controller.read_account', side_effect=read), \
             patch('controller.default_identity', return_value={k: ACCOUNT[k] for k in ('email', 'accountId')}), \
             patch.dict(os.environ, {}, clear=True), patch('controller.Transport') as transport:
            bridge = transport.return_value.connection.return_value
            bridge.for_recipient.return_value = bridge
            for _ in range(2):
                health = run(self.config, self.root, once=True)
                self.assertEqual(health['accounts']['main']['protectiveStop']['status'], 'stopped')
            bridge.send.assert_not_called()
        self.assertEqual(json.loads((self.root / 'main.json').read_text())['episode']['events'], self.state['episode']['events'])
        self.assertFalse((self.root / 'reset-main.json').exists())


    def test_oversized_timestamp_is_refused_without_breaking_observer(self):
        import copy
        import hashlib
        import os
        from unittest.mock import patch
        from controller import run
        from status import status
        record = copy.deepcopy(self.record)
        record['observedAt'] = 10 ** 1000
        self.assertNotEqual(self.produce(record).returncode, 0)
        self.assertEqual(self.produce().returncode, 0)
        fingerprint = hashlib.sha256((json.dumps(record, indent=2) + '\n').encode()).hexdigest()
        save(self.root / 'pause-completions' / (fingerprint + '.json'), record)
        save(self.root / 'pause-completion-main.json', {'schemaVersion': 1, 'sha256': fingerprint})
        self.assertEqual(status(self.config_path, self.root)['episodes']['main']['protectiveStop']['status'], 'unconfirmed')
        pinned = self.config['accounts'][1]
        def read(account, **kwargs):
            value = sample(100, resets=0)
            if account['name'] == 'daybreak': value.update(email=pinned['email'], accountId=pinned['accountId'])
            return value
        with patch('controller.read_account', side_effect=read), \
             patch('controller.default_identity', return_value={k: ACCOUNT[k] for k in ('email', 'accountId')}), \
             patch.dict(os.environ, {}, clear=True):
            health = run(self.config, self.root, once=True, observe_only=True)
        self.assertEqual(health['accounts']['main']['status'], 'healthy')
        self.assertEqual(health['accounts']['main']['protectiveStop']['status'], 'unconfirmed')

    def test_strict_reader_rejects_oversized_nan_duplicate_and_nested_completion_files(self):
        import copy
        import hashlib
        from status import status
        from storage import MAX_PRIVATE_BYTES
        self.assertEqual(self.produce().returncode, 0)
        pointer_path = self.root / 'pause-completion-main.json'
        valid_pointer = pointer_path.read_bytes()
        archive_directory = self.root / 'pause-completions'
        valid_archive = json.loads(valid_pointer)['sha256']
        record_json = json.dumps(self.record)
        oversized_record = copy.deepcopy(self.record)
        oversized_record['inventory']['evidenceReferences'] = ['x' * MAX_PRIVATE_BYTES]
        hostile_records = [
            ('oversized', json.dumps(oversized_record).encode('utf-8'), 'private_file_too_large'),
            ('nan', record_json.replace('"observedAt": 20', '"observedAt": NaN').encode('utf-8'), 'invalid_json_constant'),
            ('infinity', record_json.replace('"observedAt": 20', '"observedAt": Infinity').encode('utf-8'), 'invalid_json_constant'),
            ('float_overflow', record_json.replace('"observedAt": 20', '"observedAt": 1e999').encode('utf-8'), 'invalid_json_number'),
            ('duplicate_key', record_json.replace('"observedAt": 20', '"observedAt": 10, "observedAt": 20').encode('utf-8'), 'duplicate_json_key'),
            ('deeply_nested', (b'[' * 60000 + b'0' + b']' * 60000), 'json_nesting_too_deep'),
        ]
        hostile_pointers = [
            ('oversized', valid_pointer + b' ' * MAX_PRIVATE_BYTES, 'private_file_too_large'),
            ('nan', f'{{"schemaVersion":NaN,"sha256":"{valid_archive}"}}'.encode('utf-8'), 'invalid_json_constant'),
            ('infinity', f'{{"schemaVersion":Infinity,"sha256":"{valid_archive}"}}'.encode('utf-8'), 'invalid_json_constant'),
            ('float_overflow', f'{{"schemaVersion":1e999,"sha256":"{valid_archive}"}}'.encode('utf-8'), 'invalid_json_number'),
            ('duplicate_key', f'{{"schemaVersion":1,"sha256":"{"0" * 64}","sha256":"{valid_archive}"}}'.encode('utf-8'), 'duplicate_json_key'),
            ('deeply_nested', (b'[' * 60000 + b'0' + b']' * 60000), 'json_nesting_too_deep'),
        ]
        for case, payload, expected_reason in hostile_records:
            with self.subTest(target='record_cli', case=case):
                input_path = self.root / 'hostile-input.json'
                input_path.write_bytes(payload)
                input_path.chmod(0o600)
                result = subprocess.run([
                    sys.executable, '-B', str(PACKAGE / 'record_pause_completion.py'),
                    '--config', str(self.config_path), '--state-dir', str(self.root),
                    '--account', 'main', '--record', str(input_path)],
                    text=True, capture_output=True, timeout=10)
                self.assertEqual(result.returncode, 2, (case, result.stderr))
                self.assertIn(expected_reason, result.stderr)
            with self.subTest(target='archive', case=case):
                digest = hashlib.sha256(payload).hexdigest()
                archived = archive_directory / (digest + '.json')
                archived.write_bytes(payload)
                archived.chmod(0o600)
                save(pointer_path, {'schemaVersion': 1, 'sha256': digest})
                self.assertEqual(
                    status(self.config_path, self.root)['episodes']['main']['protectiveStop'],
                    {'status': 'unconfirmed', 'reason': expected_reason})
                archived.unlink()
        for case, payload, expected_reason in hostile_pointers:
            with self.subTest(target='pointer', case=case):
                pointer_path.write_bytes(payload)
                pointer_path.chmod(0o600)
                self.assertEqual(
                    status(self.config_path, self.root)['episodes']['main']['protectiveStop'],
                    {'status': 'unconfirmed', 'reason': expected_reason})
        pointer_path.write_bytes(valid_pointer)
        pointer_path.chmod(0o600)
        self.assertEqual(status(self.config_path, self.root)['episodes']['main']['protectiveStop']['status'], 'stopped')

    def test_recorder_rejects_compact_record_that_expands_past_archive_limit(self):
        import copy
        from status import status
        from storage import MAX_PRIVATE_BYTES
        self.assertEqual(self.produce().returncode, 0)
        retained = self.retained_bytes()

        expanding = copy.deepcopy(self.record)
        expanding['observedAt'] = 21
        # Compact UTF-8 is ~400 KiB (< 1 MiB); indented ASCII serialization expands past 1 MiB.
        expanding['inventory']['evidenceReferences'] = ['\u00e9' * 200000]
        compact_bytes = json.dumps(expanding, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        self.assertLess(len(compact_bytes), MAX_PRIVATE_BYTES)
        self.assertGreater(len((json.dumps(expanding, indent=2) + '\n').encode('utf-8')), MAX_PRIVATE_BYTES)

        input_path = self.root / 'expanding-input.json'
        input_path.write_bytes(compact_bytes)
        input_path.chmod(0o600)
        result = subprocess.run([
            sys.executable, '-B', str(PACKAGE / 'record_pause_completion.py'),
            '--config', str(self.config_path), '--state-dir', str(self.root),
            '--account', 'main', '--record', str(input_path)],
            text=True, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn('completion_record_too_large', result.stderr)
        self.assertEqual(self.retained_bytes(), retained)
        self.assertEqual(status(self.config_path, self.root)['episodes']['main']['protectiveStop']['status'], 'stopped')

        followup = copy.deepcopy(self.record)
        followup['observedAt'] = 22
        followup['roots'][0].update(status='unknown', workersComplete=False)
        ok = self.produce(followup)
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertEqual(status(self.config_path, self.root)['episodes']['main']['protectiveStop']['status'], 'unknown')

    def test_tampered_archive_rejects_digest_mismatch_before_json_parsing(self):
        from pause_completion import read_archive
        from status import status
        self.assertEqual(self.produce().returncode, 0)
        pointer = json.loads((self.root / 'pause-completion-main.json').read_text())
        archive_directory = self.root / 'pause-completions'
        archived = archive_directory / (pointer['sha256'] + '.json')
        archived.write_bytes(b'not-even-json')
        archived.chmod(0o600)
        with self.assertRaisesRegex(ValueError, 'completion_digest_mismatch'):
            read_archive(archive_directory, pointer['sha256'])
        self.assertEqual(
            status(self.config_path, self.root)['episodes']['main']['protectiveStop'],
            {'status': 'unconfirmed', 'reason': 'completion_digest_mismatch'})

    def test_status_binds_stop_evidence_to_pause_event_when_second_pause_opens_in_same_episode(self):
        import copy
        from unittest.mock import patch
        from status import status
        pinned = self.config['accounts'][1]
        zero_no_reset = sample(100, resets=0)
        zero_no_reset.update(email=pinned['email'], accountId=pinned['accountId'])
        state, _ = advance({}, zero_no_reset, {**pinned, 'alsoCurrentMain': True}, now=10, policy=self.config['policy'])
        save(self.root / 'daybreak.json', state)
        episode_id = state['episode']['id']
        first_pause = state['episode']['events'][0]
        first_record = copy.deepcopy(self.record)
        first_record.update(episodeId=episode_id, eventId=first_pause['id'],
                            accountId=pinned['accountId'], identityGeneration=None, observedAt=15)
        self.assertEqual(self.produce(first_record, account='daybreak').returncode, 0)
        first_stop = status(self.config_path, self.root)['episodes']['daybreak']['protectiveStop']
        self.assertEqual(first_stop['status'], 'stopped')
        self.assertEqual(first_stop['episodeId'], episode_id)
        self.assertEqual(first_stop['eventId'], first_pause['id'])

        # Daybreak is no longer main (invalidating the first pause), then a reset becomes
        # applicable and spending crosses threshold, opening a second pause in the same episode.
        zero_with_reset = sample(100, resets=1, balance='1000')
        zero_with_reset.update(email=pinned['email'], accountId=pinned['accountId'])
        state, _ = advance(state, zero_with_reset, {**pinned, 'alsoCurrentMain': False},
                           now=20, policy=self.config['policy'])
        spent = sample(100, resets=1, balance='800')
        spent.update(email=pinned['email'], accountId=pinned['accountId'])
        state, _ = advance(state, spent, {**pinned, 'alsoCurrentMain': False},
                           now=30, policy=self.config['policy'])
        save(self.root / 'daybreak.json', state)
        pauses = [e for e in state['episode']['events'] if e['kind'] == 'foreman_pause_required']
        self.assertEqual(state['episode']['id'], episode_id)
        self.assertEqual(len(pauses), 2)
        self.assertTrue(pauses[0].get('invalidated'))
        self.assertFalse(pauses[1].get('invalidated'))
        self.assertNotEqual(pauses[0]['id'], pauses[1]['id'])

        # Real on-disk read: earlier record for the invalidated pause is unconfirmed,
        # and stale health.json under observer cannot keep showing the earlier pause as stopped.
        save(self.root / 'health.json', {'observedAt': 'fixture', 'accounts': {
            'daybreak': {'status': 'healthy', 'protectiveStop': copy.deepcopy(first_stop)}}})
        snapshot = status(self.config_path, self.root)
        self.assertEqual(snapshot['episodes']['daybreak']['protectiveStop']['status'], 'unconfirmed')
        self.assertEqual(snapshot['observer']['accounts']['daybreak']['protectiveStop'],
                         {'status': 'unconfirmed', 'reason': 'completion_event_changed'})

        # Snapshot drift in status.py: even if completion_status returns the earlier pause's
        # confirmed record under the same episode id, status.py rejects it by pause event id.
        with patch('status.completion_status', return_value=copy.deepcopy(first_stop)):
            raced = status(self.config_path, self.root)['episodes']['daybreak']['protectiveStop']
        self.assertEqual(raced, {'status': 'unconfirmed', 'reason': 'completion_event_changed'})

        # An invalidated pause with no replacement pause also rejects the earlier record in status.py.
        no_second = copy.deepcopy(state)
        no_second['episode']['events'] = [pauses[0]]
        save(self.root / 'daybreak.json', no_second)
        with patch('status.completion_status', return_value=copy.deepcopy(first_stop)):
            invalidated_only = status(self.config_path, self.root)['episodes']['daybreak']['protectiveStop']
        self.assertEqual(invalidated_only, {'status': 'unconfirmed', 'reason': 'completion_event_changed'})

        # Recording stop evidence for the second pause event confirms it cleanly.
        save(self.root / 'daybreak.json', state)
        second_record = copy.deepcopy(first_record)
        second_record.update(eventId=pauses[1]['id'], observedAt=35)
        self.assertEqual(self.produce(second_record, account='daybreak').returncode, 0)
        second_stop = status(self.config_path, self.root)['episodes']['daybreak']['protectiveStop']
        self.assertEqual(second_stop['status'], 'stopped')
        self.assertEqual(second_stop['episodeId'], episode_id)
        self.assertEqual(second_stop['eventId'], pauses[1]['id'])
        save(self.root / 'health.json', {'observedAt': 'fixture', 'accounts': {
            'daybreak': {'status': 'healthy', 'protectiveStop': copy.deepcopy(second_stop)}}})
        self.assertEqual(
            status(self.config_path, self.root)['observer']['accounts']['daybreak']['protectiveStop'],
            second_stop)

    def test_status_reconciles_cached_observer_stop_against_live_validation_and_non_dict(self):
        import copy
        from status import status
        self.assertEqual(self.produce().returncode, 0)
        cached_stopped = status(self.config_path, self.root)['episodes']['main']['protectiveStop']
        self.assertEqual(cached_stopped['status'], 'stopped')

        # Non-dict cached observer protectiveStop fails closed instead of echoing raw values.
        save(self.root / 'health.json', {'observedAt': 'fixture', 'accounts': {
            'main': {'status': 'healthy', 'protectiveStop': 'stopped'}}})
        self.assertEqual(
            status(self.config_path, self.root)['observer']['accounts']['main']['protectiveStop'],
            {'status': 'unconfirmed', 'reason': 'invalid_completion_status'})

        # An existing unconfirmed observer entry is preserved verbatim.
        unconfirmed = {'status': 'unconfirmed', 'reason': 'no_completion_record'}
        save(self.root / 'health.json', {'observedAt': 'fixture', 'accounts': {
            'main': {'status': 'healthy', 'protectiveStop': copy.deepcopy(unconfirmed)}}})
        self.assertEqual(
            status(self.config_path, self.root)['observer']['accounts']['main']['protectiveStop'],
            unconfirmed)

        # Matching valid cached observer entry is preserved.
        save(self.root / 'health.json', {'observedAt': 'fixture', 'accounts': {
            'main': {'status': 'healthy', 'protectiveStop': copy.deepcopy(cached_stopped)}}})
        self.assertEqual(
            status(self.config_path, self.root)['observer']['accounts']['main']['protectiveStop'],
            cached_stopped)

        # Tampered archive invalidates cached observer 'stopped' for the same (episodeId, eventId).
        archive = self.root / 'pause-completions' / (cached_stopped['sha256'] + '.json')
        original_archive = archive.read_bytes()
        archive.write_bytes(b'{"tampered": true}')
        archive.chmod(0o600)
        snapshot = status(self.config_path, self.root)
        self.assertEqual(snapshot['episodes']['main']['protectiveStop'],
                         {'status': 'unconfirmed', 'reason': 'completion_digest_mismatch'})
        self.assertEqual(snapshot['observer']['accounts']['main']['protectiveStop'],
                         {'status': 'unconfirmed', 'reason': 'completion_digest_mismatch'})
        archive.write_bytes(original_archive)
        archive.chmod(0o600)

        # Rotating main-selection.json generation invalidates cached observer 'stopped'.
        selection_path = self.root / 'main-selection.json'
        original_selection = selection_path.read_bytes()
        rotated = json.loads(original_selection)
        rotated['generation'] = 'generation-b'
        save(selection_path, rotated)
        snapshot = status(self.config_path, self.root)
        self.assertEqual(snapshot['episodes']['main']['protectiveStop'],
                         {'status': 'unconfirmed', 'reason': 'completion_generation_mismatch'})
        self.assertEqual(snapshot['observer']['accounts']['main']['protectiveStop'],
                         {'status': 'unconfirmed', 'reason': 'completion_generation_mismatch'})
        selection_path.write_bytes(original_selection)
        selection_path.chmod(0o600)

        # A newer 'unknown' observation under the same (episodeId, eventId) supersedes cached 'stopped'.
        newer = copy.deepcopy(self.record)
        newer['observedAt'] = 25
        newer['roots'][0].update(status='unknown', workersComplete=False)
        self.assertEqual(self.produce(newer).returncode, 0)
        snapshot = status(self.config_path, self.root)
        self.assertEqual(snapshot['episodes']['main']['protectiveStop']['status'], 'unknown')
        self.assertEqual(snapshot['observer']['accounts']['main']['protectiveStop'],
                         {'status': 'unconfirmed', 'reason': 'completion_record_superseded'})

    def test_record_completion_rejects_record_failing_strict_roundtrip_without_writing(self):
        import copy
        from pause_completion import record_completion
        self.assertEqual(self.produce().returncode, 0)
        retained = self.retained_bytes()
        unreadable = copy.deepcopy(self.record)
        unreadable['observedAt'] = 10 ** 65
        with self.assertRaisesRegex(ValueError, 'completion_record_unreadable'):
            record_completion(unreadable, self.config, self.root, 'main')
        self.assertEqual(self.retained_bytes(), retained)

    def test_controller_written_health_matches_status_episode_protective_stop(self):
        from unittest.mock import patch
        from controller import run
        from status import status
        pinned = self.config['accounts'][1]
        def read(account, **kwargs):
            value = sample(100, resets=0)
            if account['name'] == 'daybreak':
                value.update(email=pinned['email'], accountId=pinned['accountId'])
            return value
        self.assertEqual(self.produce().returncode, 0)
        with patch('controller.read_account', side_effect=read), \
             patch('controller.default_identity', return_value={k: ACCOUNT[k] for k in ('email', 'accountId')}), \
             patch.dict(os.environ, {}, clear=True):
            run(self.config, self.root, once=True, observe_only=True)
        snapshot = status(self.config_path, self.root)
        episode_stop = snapshot['episodes']['main']['protectiveStop']
        self.assertEqual(episode_stop['status'], 'stopped')
        self.assertEqual(snapshot['observer']['accounts']['main']['protectiveStop'], episode_stop)
