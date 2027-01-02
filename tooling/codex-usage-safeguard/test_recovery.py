"""Regression scenarios for the missed-pause incident; all accounts/IPC are fixtures."""
import copy
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import patch

from activation import configuration_binding, delivery_status, set_mode, decision_lock
from controller import dispatch, run
from native_bridge import NativeBridge, NativeBridgeError
from safeguard import advance
from storage import save
from transport import Transport
from test_controller import ReceiptTransport
from test_guard import ACCOUNT, sample
from test_transport import CONFIG, FixtureBridge, TransportFixture


BRIDGE_SERVER = '''
import json, sys
held = []
for line in sys.stdin:
    request = json.loads(line)
    if 'id' not in request: continue
    result = {}
    if request['method'] == 'tools/call':
        target = request['params']['arguments']['threadId']
        reply = {'threadId': target, 'thread': {'id': target, 'title': 'Codex Foreman'}}
        result = {'content': [{'type': 'text', 'text': json.dumps(reply)}]}
    response = json.dumps({'jsonrpc': '2.0', 'id': request['id'], 'result': result})
    if HOLD_FIRST_SEND and request.get('params', {}).get('name') == 'send_message_to_thread' and target == 'fixture-foreman':
        # Arrives just before the next reply, and names no real target.
        HOLD_FIRST_SEND = False; held.append(response.replace(target, 'late-reply')); continue
    for late in held: print(late, flush=True)
    held.clear(); print(response, flush=True)
'''


class RecipientRecoveryTests(TransportFixture):
    def test_slow_failed_poll_keeps_route_budget_and_recovers_without_replay(self):
        config = MaintenanceTests().config(self.root)
        config.update(copy.deepcopy(CONFIG))
        config['policy'].update(pauseWhenUnmetered=True,
            fallbackDecision='pause_at_zero_when_unmetered', fallbackDecisionReference='fixture-approval')
        pinned = config['accounts'][1]
        zero = sample(100); zero.update({k: pinned[k] for k in ('email', 'accountId')})
        state, _ = advance({}, zero, pinned, now=10, policy=config['policy'])
        save(self.root / 'daybreak.json', state)
        save(self.root / 'activation.json', {'mode': 'active',
            'binding': configuration_binding(config), 'reference': 'fixture-approval'})
        routes = []
        for index in range(4):
            self.now += 1
            route = self.route(f'route-{index}.sock', {'fixture-parent': 'deny'})
            self.publish(route, config); routes.append(route)
        checked = threading.Event()
        def notice(message):
            self.alerts.append(message); checked.set()
        manager = self.manager(config, notifier=notice)
        polls = []
        def read(account, **kwargs):
            if account['name'] == 'main': return sample(0)
            if polls: return zero
            if not checked.wait(2): raise AssertionError('fixture route checks did not complete')
            self.now += 6  # The initial five-second transport retry delay has elapsed.
            raise RuntimeError('fixture_quota_read_failed')
        class PollsComplete(Exception):
            pass
        def next_poll(_):
            polls.append({'calls': list(self.calls),
                          'state': json.loads((self.root / 'daybreak.json').read_text())})
            if len(polls) == 3: raise PollsComplete
            self.registry[routes[1]] = 'valid'
            self.now += 1
        # Keep the production controller and transport; only account/IPC, time,
        # desktop notification, and ambient identity boundaries are fixtures.
        with patch('controller.read_account', side_effect=read), \
             patch('controller.default_identity', return_value={k: ACCOUNT[k] for k in ('email', 'accountId')}), \
             patch('controller.Transport', new=lambda *args: manager), \
             patch('controller.time.sleep', side_effect=next_poll), patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(PollsComplete): run(config, self.root)
        first = polls[0]
        self.assertEqual([call[0] for call in first['calls']
                          if call[1:] == ('read_thread', 'fixture-parent')], [routes[3], routes[2]])
        self.assertEqual([call[2] for call in first['calls'] if call[1] == 'send'], ['fixture-foreman'])
        confirmation, pause = first['state']['episode']['events']
        self.assertFalse(confirmation.get('deliveries'))
        self.assertEqual(pause['reason'], 'observation_failed_during_confirmed_exhaustion')
        self.assertEqual(set(pause['deliveries']), {'foreman'})
        self.assertEqual([call[0] for call in polls[1]['calls'][len(first['calls']):]
                          if call[1:] == ('read_thread', 'fixture-parent')], [routes[1]])
        self.assertEqual([call[2] for call in self.calls if call[1] == 'send'],
                         ['fixture-foreman', 'fixture-parent'])
        final_confirmation, final_pause = polls[-1]['state']['episode']['events']
        self.assertEqual(final_pause['deliveries']['foreman'], pause['deliveries']['foreman'])
        self.assertEqual(final_confirmation['deliveries']['parent']['coalescedInto'], final_pause['id'])
        self.assertEqual(polls[1]['state']['episode']['events'], polls[2]['state']['episode']['events'])

    def test_parent_outage_cannot_block_pause_and_recovery_does_not_repeat_foreman(self):
        pipe = self.route('app.sock', {'fixture-parent': NativeBridgeError('native_tool_rejected', stage='read_thread')})
        self.publish(pipe); manager = self.manager(); router = manager.connection()
        self.assertIsNotNone(router.for_recipient('foreman'))
        self.assertIsNone(router.for_recipient('parent'))
        state, _ = advance({}, sample(100, resets=0), ACCOUNT, now=10)
        path = self.root / 'main.json'
        with self.assertRaisesRegex(RuntimeError, 'parent_destination_unavailable'):
            dispatch(state, ACCOUNT, CONFIG, router, path, current_observation=sample(100))
        receipts = json.loads(path.read_text())['episode']['events'][0]['deliveries']
        self.assertEqual(set(receipts), {'foreman'})
        self.assertEqual(receipts['foreman']['status'], 'submitted')
        self.assertEqual([call[2] for call in self.calls if call[1] == 'send'], ['fixture-foreman'])
        self.assertFalse(manager.health['healthy'])
        self.assertTrue(manager.health['recipients']['foreman']['healthy'])
        self.registry[pipe] = 'valid'; self.now += 301
        router = manager.connection()
        dispatch(json.loads(path.read_text()), ACCOUNT, CONFIG, router, path, current_observation=sample(100))
        self.assertEqual([call[2] for call in self.calls if call[1] == 'send'], ['fixture-foreman', 'fixture-parent'])
        self.assertTrue(manager.health['healthy'])
        manager.close()

    def test_foreman_outage_allows_notification_without_a_pause_delivery_claim(self):
        pipe = self.route('app.sock', {'fixture-foreman': 'deny'}); self.publish(pipe)
        manager = self.manager(); router = manager.connection()
        state, _ = advance({}, sample(100, resets=0), ACCOUNT, now=10)
        path = self.root / 'main.json'
        with self.assertRaisesRegex(RuntimeError, 'foreman_destination_unavailable'):
            dispatch(state, ACCOUNT, CONFIG, router, path, current_observation=sample(100))
        receipts = json.loads(path.read_text())['episode']['events'][0]['deliveries']
        self.assertEqual(set(receipts), {'parent'})
        self.assertEqual([call[2] for call in self.calls if call[1] == 'send'], ['fixture-parent'])
        manager.close()

    def test_changed_parent_reuses_caller_route_but_reads_the_new_exact_target(self):
        pipe = self.route('app.sock'); self.publish(pipe)
        manager = self.manager(); manager.connection(); manager.close()
        changed = copy.deepcopy(CONFIG); changed['parentThreadId'] = 'new-parent'
        new = self.manager(changed); new.connection()
        self.assertIsNotNone(new.for_recipient('foreman'))
        self.assertIn((pipe, 'read_thread', 'new-parent'), self.calls)
        self.assertFalse(any(call[1] == 'send' for call in self.calls))
        new.close()

    def test_hourly_reminders_survive_restart_without_fast_restart_spam(self):
        self.publish(self.route('app.sock', 'deny'))
        for elapsed in (0, 30, 3599, 3600, 3610, 7200):
            self.now = 1000 + elapsed
            manager = self.manager()
            with self.assertRaises(RuntimeError): manager.connection()
            self.assertEqual(len(self.alerts), 1 + elapsed // 3600)
        health = json.loads((self.root / 'transport/health.json').read_text())
        self.assertEqual(health['notice']['attempts'], 3)
        self.assertEqual(health['notice']['status'], 'submitted')
        self.assertFalse(any(call[1] == 'send' for call in self.calls))

    def test_old_submitted_alert_and_uncertain_attempt_have_bounded_retry(self):
        manager = self.manager()
        save(self.root / 'transport/health.json', {'incident': 'old', 'startedAt': -4000,
                                                  'notice': {'status': 'submitted'}})
        with self.assertRaises(RuntimeError): manager.connection()
        self.assertEqual(len(self.alerts), 1)
        record = json.loads((self.root / 'transport/health.json').read_text())
        self.assertEqual(record['incident'], 'old')
        record['notice']['status'] = 'attempting'; save(self.root / 'transport/health.json', record)
        self.now += 100
        with self.assertRaises(RuntimeError): self.manager().connection()
        self.assertEqual(len(self.alerts), 1)
        self.now += 3500
        with self.assertRaises(RuntimeError): self.manager().connection()
        self.assertEqual(len(self.alerts), 2)

    def test_malformed_parent_health_cannot_discard_verified_foreman(self):
        pipe = self.route('app.sock', {'fixture-parent': 'deny'}); self.publish(pipe)
        manager = self.manager()
        save(self.root / 'transport/parent/health.json', {'retryAt': 'bad', 'candidateSet': []})
        router = manager.connection()
        self.assertIsNotNone(router.for_recipient('foreman'))
        self.assertIsNone(router.for_recipient('parent'))
        self.assertTrue(manager.health['recipients']['foreman']['healthy'])
        manager.close()

    def test_unexpected_parent_local_failure_isolated_from_foreman(self):
        pipe = self.route('app.sock'); self.publish(pipe); manager=self.manager()
        with patch.object(manager.destinations['parent'], 'connection', side_effect=TypeError('fixture')):
            router=manager.connection()
        self.assertIsNotNone(router.for_recipient('foreman'))
        self.assertFalse(manager.health['recipients']['parent']['healthy'])
        manager.close()


class UnsentFallbackPauseTests(TransportFixture):
    """Failed-read polls after a confirmed exhaustion, through the production loop and transport."""
    UP = 'valid'
    FOREMAN_DOWN = {'fixture-foreman': 'deny'}
    PARENT_DOWN = {'fixture-parent': 'deny'}
    BOTH_DOWN = 'deny'
    REASON = 'observation_failed_during_confirmed_exhaustion'

    def setUp(self):
        super().setUp()
        config = MaintenanceTests().config(self.root)
        config.update(copy.deepcopy(CONFIG))
        config['policy'].update(pauseWhenUnmetered=True,
            fallbackDecision='pause_at_zero_when_unmetered', fallbackDecisionReference='fixture-approval')
        save(self.root / 'activation.json', {'mode': 'active',
            'binding': configuration_binding(config), 'reference': 'fixture-approval'})
        self.config = config; self.pinned = config['accounts'][1]
        self.subject = self.pinned  # The account whose reads each poll scripts.
        self.other_reading = sample(0)  # The other account's reading; None if its read fails.
        self.default = ACCOUNT  # The current main account; None if its credentials are unreadable.
        self.poll_seconds = 301  # Every poll may recheck routes; retry cooldown is not under test.
        self.pipe = self.route('app.sock'); self.publish(self.pipe, config)
        # The parent's pause message covers the first open question. The second,
        # raised by a later reading, is the unrelated backlog.
        unknown = self.reading(100); unknown['rate_limit_reset_credits'] = {}
        state, _ = advance({}, unknown, self.pinned, now=10, policy=config['policy'])
        state, _ = advance(state, self.reading(100), self.pinned, now=20, policy=config['policy'])
        self.assertEqual([e['kind'] for e in state['episode']['events']],
                         ['reset_availability_unknown', 'reset_confirmation_required'])
        save(self.root / 'daybreak.json', state)

    def reading(self, used, **kwargs):
        return {**sample(used, **kwargs), **{k: self.subject[k] for k in ('email', 'accountId')}}

    def saved(self):
        return json.loads((self.root / (self.subject['name'] + '.json')).read_text())

    def save_as_older_release(self):
        """Keep only the fields that releases before the failed-read retry wrote."""
        state = self.saved()
        state = {k: state[k] for k in ('accountId', 'lastSample', 'lastReadAt', 'episode')}
        state['episode'] = {k: v for k, v in state['episode'].items() if k in (
            'id', 'active', 'accountId', 'email', 'openedAt', 'observedAt', 'resetCount', 'resetIdempotencyKey',
            'events', 'confirmationStartedAt', 'lastBalance', 'waitingCredits', 'waitingSpendUsd', 'budgetStatus')}
        save(self.root / 'daybreak.json', state)

    def polls(self, *steps, send=None):
        """Run one observer process, one poll per (route mode, reading or None if the read fails)."""
        manager = self.manager(self.config); results = []; pending = list(steps); current = []
        class PollsComplete(Exception):
            pass
        def begin():
            mode, reading = pending.pop(0)
            self.registry[self.pipe] = mode; current[:] = [reading, len(self.calls)]
            self.now += self.poll_seconds
        def read(account, **kwargs):
            scripted = account['name'] == self.subject['name']
            reading = current[0] if scripted else self.other_reading
            if reading is None: raise RuntimeError('fixture_quota_read_failed')
            return reading if scripted else {
                **reading, **{k: account[k] for k in ('email', 'accountId') if k in account}}
        def default_identity():
            if self.default is None: raise PermissionError('fixture_credentials_unreadable')
            return {k: self.default[k] for k in ('email', 'accountId')}
        def end_poll(_):
            health = json.loads((self.root / 'health.json').read_text())
            # Every silent poll below is a decision, not an unreachable Foreman.
            mode = self.registry[self.pipe]
            if health['delivery']['mode'] == 'active':
                self.assertEqual(health['transport'], 'verified' if mode == self.UP else
                                 'unavailable' if mode == self.BOTH_DOWN else 'partial')
            events = self.saved()['episode']['events']
            results.append({'sent': [call[2] for call in self.calls[current[1]:] if call[1] == 'send'],
                            'health': health['accounts'][self.subject['name']],
                            'events': events,
                            'pause': next((e for e in events if e['kind'] == 'foreman_pause_required'
                                           and not e.get('invalidated')), None)})
            if not pending: raise PollsComplete
            begin()
        # Only the loop's own sleep ends a poll; subprocess.wait also sleeps.
        clock = SimpleNamespace(time=time.time, monotonic=time.monotonic, sleep=end_poll)
        begin()
        with patch('controller.read_account', side_effect=read), \
             patch('controller.default_identity', side_effect=default_identity), \
             patch('controller.Transport', new=lambda *args: manager), \
             patch.object(FixtureBridge, 'send', send or FixtureBridge.send), \
             patch('controller.time', clock), patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(PollsComplete): run(self.config, self.root)
        return results

    def pin_daybreak_to(self, **identity):
        self.pinned.update(identity)
        save(self.root / 'activation.json', {'mode': 'active',
            'binding': configuration_binding(self.config), 'reference': 'fixture-approval'})

    def receipts(self, poll):
        return {event['id']: event['deliveries'] for event in poll['events'] if event.get('deliveries')}

    def assert_backlog_pending(self, poll):
        confirmation = poll['events'][1]
        self.assertEqual(confirmation['kind'], 'reset_confirmation_required')
        self.assertFalse(confirmation.get('deliveries'))

    def test_unsent_pause_reaches_recovered_foreman_once_while_read_keeps_failing(self):
        first, second, third = self.polls((self.FOREMAN_DOWN, None), (self.UP, None), (self.UP, None))
        self.assertEqual(first['sent'], ['fixture-parent'])
        self.assertEqual(first['pause']['reason'], self.REASON)
        self.assertEqual(set(first['pause']['deliveries']), {'parent'})
        for poll in (first, second, third):
            self.assertEqual(poll['health']['observationStatus'], 'unavailable')
            self.assert_backlog_pending(poll)
        self.assertEqual(second['sent'], ['fixture-foreman'])
        self.assertEqual(second['pause']['id'], first['pause']['id'])
        self.assertEqual(second['pause']['deliveries']['foreman']['status'], 'submitted')
        self.assertEqual(second['pause']['deliveries']['parent'], first['pause']['deliveries']['parent'])
        self.assertEqual(third['sent'], [])
        self.assertEqual(third['events'], second['events'])

    def test_pause_unsent_to_both_reaches_each_once_after_a_full_outage(self):
        first, second, third = self.polls((self.BOTH_DOWN, None), (self.UP, None), (self.UP, None))
        self.assertEqual(first['sent'], [])
        self.assertIsNotNone(first['pause'])
        self.assertEqual(self.receipts(first), {})
        for poll in (first, second, third):
            self.assertEqual(poll['health']['observationStatus'], 'unavailable')
            self.assert_backlog_pending(poll)
        self.assertCountEqual(second['sent'], ['fixture-foreman', 'fixture-parent'])
        self.assertEqual({key: d['status'] for key, d in second['pause']['deliveries'].items()},
                         {'foreman': 'submitted', 'parent': 'submitted'})
        self.assertEqual(third['sent'], [])

    def test_main_account_pause_reaches_recovered_foreman_once(self):
        self.subject = ACCOUNT
        polls = self.polls((self.BOTH_DOWN, self.reading(100)), (self.FOREMAN_DOWN, None),
                           (self.UP, None), (self.UP, None))
        self.assertEqual([poll['sent'] for poll in polls], [[], ['fixture-parent'], ['fixture-foreman'], []])

    def test_parent_notice_unsent_while_foreman_has_the_pause_is_retried_once(self):
        first, second, third = self.polls((self.PARENT_DOWN, None), (self.UP, None), (self.UP, None))
        self.assertEqual(first['sent'], ['fixture-foreman'])
        self.assertEqual(first['health'].get('fallbackDelivery'), 'submitted')
        self.assertEqual(second['sent'], ['fixture-parent'])
        self.assertEqual(second['pause']['deliveries']['foreman'], first['pause']['deliveries']['foreman'])
        self.assertEqual(third['sent'], [])
        self.assert_backlog_pending(third)

    def assert_unknown_outcome_is_never_retried(self, recipient):
        send = FixtureBridge.send
        def lost_reply(bridge, target, prompt):
            send(bridge, target, prompt)
            if target == 'fixture-' + recipient: raise TimeoutError('fixture_outcome_unavailable')
        first, *later = self.polls((self.UP, None), (self.UP, None), (self.UP, None), send=lost_reply)
        self.assertEqual(first['sent'], ['fixture-foreman', 'fixture-parent'])
        self.assertEqual(first['pause']['deliveries'][recipient]['status'], 'outcome_unknown')
        for poll in later:
            self.assertEqual(poll['sent'], [])
            self.assertEqual(poll['events'], first['events'])
            self.assert_backlog_pending(poll)
        return first, *later

    def test_failed_read_poll_never_retries_unknown_foreman_outcome(self):
        for poll in self.assert_unknown_outcome_is_never_retried('foreman'):
            self.assertNotEqual(poll['health'].get('fallbackDelivery'), 'submitted')

    def test_failed_read_poll_never_retries_unknown_parent_outcome(self):
        self.assert_unknown_outcome_is_never_retried('parent')

    def test_failed_read_poll_never_retries_foreman_attempt_interrupted_by_a_crash(self):
        class ObserverKilled(BaseException):
            pass
        send = FixtureBridge.send
        def killed(bridge, target, prompt):
            send(bridge, target, prompt); raise ObserverKilled
        with self.assertRaises(ObserverKilled): self.polls((self.UP, None), send=killed)
        pause = self.saved()['episode']['events'][-1]
        self.assertEqual(pause['reason'], self.REASON)
        receipt = pause['deliveries']['foreman']
        self.assertEqual(receipt['status'], 'attempting')
        later = self.polls((self.UP, None), (self.UP, None))
        for poll in later:
            self.assertNotIn('fixture-foreman', poll['sent'])
            self.assertEqual(poll['pause']['deliveries']['foreman'], receipt)
            self.assertNotEqual(poll['health'].get('fallbackDelivery'), 'submitted')
            self.assert_backlog_pending(poll)

        # The parent was never attempted, so its notice is still due.
        self.assertEqual([poll['sent'] for poll in later], [['fixture-parent'], []])

    def leave_both_accounts_with_an_unsent_pause(self):
        self.other_reading = sample(100)
        self.polls((self.BOTH_DOWN, self.reading(100)))
        self.other_reading = None
        self.polls((self.BOTH_DOWN, None))

    def lose_the_first_foreman_reply(self):
        """A send for polls(): the message goes out, but its outcome is unknown and the connection lives."""
        send = FixtureBridge.send; lost = []
        def lossy(bridge, target, prompt):
            send(bridge, target, prompt)
            if target == 'fixture-foreman' and not lost:
                lost.append(target); raise TimeoutError('fixture_reply_lost')
        return lossy

    def polls_over_bridge_processes(self, reading, *, process_dies=False, dies_idle=False):
        """Three polls over real bridge processes; both accounts already have an unsent pause.

        The Foreman's process dies during main's send or idle just before it, or main's reply is lost.
        """
        self.leave_both_accounts_with_an_unsent_pause()
        self.other_reading = reading
        self.now += 301  # The outage's retry wait is over.
        self.poll_seconds = 5  # Within the minute in which a verified connection is reused unchecked.
        script = self.root / 'bridge_server.py'
        script.write_text(f'HOLD_FIRST_SEND = {not (process_dies or dies_idle)}\n' + BRIDGE_SERVER)
        calls = self.calls; bridges = []; failed = []
        def kill(bridge):
            bridge.proc.kill()
            os.waitid(os.P_PID, bridge.proc.pid, os.WEXITED | os.WNOWAIT)  # Dead, but not yet reaped.
        class ProcessBridge(NativeBridge):
            def send(self, target, prompt):
                fail = target == 'fixture-foreman' and not failed
                if fail: failed.append(self)
                if fail and process_dies: kill(self)
                if fail and not process_dies:
                    with patch('native_bridge.select', SimpleNamespace(select=lambda *args: ([], [], []))):
                        super().send(target, prompt)
                super().send(target, prompt)
                calls.append((None, 'send', target))
        def start(config, route):
            bridges.append(ProcessBridge({**config, 'nodeBinary': sys.executable,
                                          'nativeBridgeScript': str(script)}, route['pipe']))
            self.addCleanup(bridges[-1].proc.wait); self.addCleanup(bridges[-1].proc.kill)
            return bridges[-1]
        class ProcessTransport(Transport):
            def connection(self):
                super().connection()
                if dies_idle and not failed:
                    failed.append(self.destinations['foreman'].bridge); kill(failed[0])
                return self
        def manager(config):
            return ProcessTransport(self.root, config, factory=start, notifier=self.alerts.append,
                                    clock=lambda: self.now)
        step = (self.UP, reading and self.reading(100))
        with patch.object(self, 'manager', manager):
            polls = self.polls(step, step, step)
        self.assertEqual(len(failed), 1)
        for bridge in bridges:
            self.assertIsNotNone(bridge.proc.returncode)
            self.assertTrue(bridge.proc.stdin.closed and bridge.proc.stdout.closed)
        main = json.loads((self.root / 'main.json').read_text())['episode']['events'][-1]
        self.assertEqual(main['deliveries']['foreman']['status'], 'submitted' if dies_idle else 'outcome_unknown')
        return *polls, len(bridges)

    def test_dead_bridge_process_on_a_failed_read_holds_only_its_recipient_until_the_next_poll(self):
        first, second, third, processes = self.polls_over_bridge_processes(None, process_dies=True)
        self.assertEqual(first['sent'], ['fixture-parent', 'fixture-parent'])  # One notice for each account.
        self.assertEqual(set(first['pause']['deliveries']), {'parent'})
        self.assertEqual(first['health']['fallbackDelivery'], 'unconfirmed')
        self.assertEqual(second['sent'], ['fixture-foreman'])
        self.assertEqual(second['health']['fallbackDelivery'], 'submitted')
        self.assertEqual(third['sent'], [])
        self.assertEqual(processes, 3)  # Only the Foreman's connection was replaced.

    def test_bridge_process_that_died_idle_leaves_every_foreman_pause_unsent_until_the_next_poll(self):
        first, second, third, processes = self.polls_over_bridge_processes(None, dies_idle=True)
        self.assertEqual(first['sent'], ['fixture-parent', 'fixture-parent'])
        self.assertEqual(set(first['pause']['deliveries']), {'parent'})
        self.assertEqual(second['sent'], ['fixture-foreman', 'fixture-foreman'])  # One pause for each account.
        self.assertEqual(second['pause']['deliveries']['foreman']['status'], 'submitted')
        self.assertEqual(third['sent'], [])
        self.assertEqual(processes, 3)

    def test_dead_bridge_process_on_a_successful_read_leaves_the_other_pause_for_the_next_poll(self):
        first, second, third, _ = self.polls_over_bridge_processes(sample(100), process_dies=True)
        self.assertEqual(self.receipts(first), {})
        self.assertEqual(second['sent'].count('fixture-foreman'), 1)
        self.assertEqual(second['pause']['deliveries']['foreman']['status'], 'submitted')
        self.assertEqual(third['sent'], [])

    def test_lost_reply_on_a_failed_read_does_not_hold_the_other_pause(self):
        first, second, third, processes = self.polls_over_bridge_processes(None)
        self.assertEqual(first['sent'], ['fixture-parent', 'fixture-foreman', 'fixture-parent'])
        self.assertEqual({k: d['status'] for k, d in first['pause']['deliveries'].items()},
                         {'foreman': 'submitted', 'parent': 'submitted'})
        self.assertEqual((second['sent'], third['sent']), ([], []))
        self.assertEqual(processes, 2)

    def test_lost_reply_before_an_outage_does_not_hold_the_other_pause(self):
        self.leave_both_accounts_with_an_unsent_pause()
        first, *later = self.polls((self.UP, None), (self.BOTH_DOWN, None), (self.UP, None),
                                   send=self.lose_the_first_foreman_reply())
        self.assertEqual(first['sent'], ['fixture-foreman', 'fixture-parent'] * 2)
        self.assertEqual({k: d['status'] for k, d in first['pause']['deliveries'].items()},
                         {'foreman': 'submitted', 'parent': 'submitted'})
        self.assertEqual([poll['sent'] for poll in later], [[], []])

    def test_failed_read_ignores_a_ledger_from_the_previously_pinned_account(self):
        old = {k: self.pinned[k] for k in ('email', 'accountId')}
        new = {'email': 'new-daybreak@example.test', 'accountId': 'new-daybreak'}
        fresh = self.saved()
        for ledger, new in (('no pause raised', new), ('pause unsent', new),
                            ('pause unsent', {**old, 'email': new['email']})):
            with self.subTest(ledger=ledger, new=new):
                self.pin_daybreak_to(**old); save(self.root / 'daybreak.json', fresh)
                if ledger == 'pause unsent': self.polls((self.BOTH_DOWN, None))
                before = self.saved()
                self.pin_daybreak_to(**new)
                for poll in self.polls((self.UP, None), (self.UP, None)):
                    self.assertEqual(poll['sent'], [])
                    self.assertNotIn('fallbackDelivery', poll['health'])
                self.assertEqual(self.saved(), before)

    def test_main_pause_is_not_retried_after_main_read_restored_allowance_under_daybreaks_pin(self):
        self.subject = ACCOUNT
        *_, unsent = self.polls((self.BOTH_DOWN, self.reading(100)), (self.BOTH_DOWN, None))
        self.assertIsNotNone(unsent['pause'])
        (self.root / 'daybreak.json').unlink()
        self.pin_daybreak_to(**{k: ACCOUNT[k] for k in ('email', 'accountId')})
        covered, *failed = self.polls((self.UP, self.reading(50)), (self.UP, None), (self.UP, None))
        self.assertEqual(covered['health']['status'], 'covered_by_daybreak')
        for poll in (covered, *failed):
            self.assertEqual(poll['sent'], [])
            self.assertEqual(poll['events'], unsent['events'])
            self.assertNotIn('fallbackDelivery', poll['health'])

    def main_polls_after_daybreak_is_pinned_to_its_account(self, ledger, *after, daybreak=None, send=None):
        """Let main confirm an exhaustion, pin Daybreak to main with this ledger, then fail main's reads."""
        for name in ('main.json', 'main-selection.json'): (self.root / name).unlink(missing_ok=True)
        self.subject = ACCOUNT; self.other_reading = sample(0)
        self.pin_daybreak_to(email='old-daybreak@example.test', accountId='old-daybreak')
        pending, = self.polls((self.UP, sample(100)))
        self.assertEqual([e['kind'] for e in pending['events']], ['reset_confirmation_required'])
        self.pin_daybreak_to(**{k: ACCOUNT[k] for k in ('email', 'accountId')})
        path = self.root / 'daybreak.json'; path.unlink(missing_ok=True)
        if ledger is not None: save(path, ledger)
        self.other_reading = daybreak
        return self.polls(*((mode, None) for mode in after), send=send)

    def daybreak_ledger(self, *readings):
        """A ledger that Daybreak recorded for main's account while it was also main."""
        account = {**self.pinned, **{k: ACCOUNT[k] for k in ('email', 'accountId')}, 'alsoCurrentMain': True}
        state = {}
        for index, reading in enumerate(readings):
            state, _ = advance(state, reading, account, now=10 + index, policy=self.config['policy'])
        return state

    def daybreak_ledgers_without_a_pause_to_retry(self):
        """Ledgers beside a Daybreak pin on main's account that a failed Daybreak read sends nothing from."""
        ledgers = {'no ledger': None, "another account's ledger": self.saved(),
                   'only unreadable readings': self.daybreak_ledger(sample(None)),
                   'only a restored reading': self.daybreak_ledger(sample(50)),
                   'episode without a reset confirmation': self.daybreak_ledger(sample(100, resets=0))}
        self.assertNotIn('episode', ledgers['only unreadable readings'])
        self.assertEqual([e['kind'] for e in ledgers['episode without a reset confirmation']['episode']['events']],
                         ['foreman_pause_required'])
        return ledgers

    def test_failed_read_raises_mains_pause_when_daybreak_names_the_same_account(self):
        for name, ledger in self.daybreak_ledgers_without_a_pause_to_retry().items():
            with self.subTest(daybreak=name):
                first, second = self.main_polls_after_daybreak_is_pinned_to_its_account(ledger, self.UP, self.UP)
                self.assertEqual(first['sent'], ['fixture-foreman', 'fixture-parent'])
                self.assertEqual(first['pause']['reason'], self.REASON)
                self.assertEqual({k: d['status'] for k, d in first['pause']['deliveries'].items()},
                                 {'foreman': 'submitted', 'parent': 'submitted'})
                self.assertEqual(first['health']['fallbackDelivery'], 'submitted')
                self.assertEqual(second['sent'], [])

    def test_main_pause_is_sent_once_while_only_mains_reads_fail_for_the_shared_account(self):
        down, back, later = self.main_polls_after_daybreak_is_pinned_to_its_account(
            None, self.BOTH_DOWN, self.UP, self.UP, daybreak=sample(50))
        self.assertEqual(self.receipts(down).keys() & {down['pause']['id']}, set())
        self.assertEqual(back['sent'], ['fixture-foreman', 'fixture-parent'])
        self.assertEqual(back['pause']['deliveries']['foreman']['status'], 'submitted')
        self.assertEqual(later['sent'], [])

    def test_lost_main_reply_does_not_hold_daybreaks_no_reset_pause_for_the_shared_account(self):
        poll, = self.main_polls_after_daybreak_is_pinned_to_its_account(
            None, self.UP, daybreak=sample(100, resets=0), send=self.lose_the_first_foreman_reply())
        self.assertEqual(poll['pause']['deliveries']['foreman']['status'], 'outcome_unknown')
        pause, = json.loads((self.root / 'daybreak.json').read_text())['episode']['events']
        self.assertEqual(pause['reason'], 'no_applicable_reset')
        self.assertEqual({k: d['status'] for k, d in pause.get('deliveries', {}).items()},
                         {'foreman': 'submitted', 'parent': 'submitted'})
        self.other_reading = None
        self.assertEqual([p['sent'] for p in self.polls((self.UP, None), (self.UP, None))], [[], []])

    def test_mains_unsent_pause_is_retried_once_when_daybreak_names_the_same_account(self):
        one_pause = ['fixture-foreman', 'fixture-parent']
        cases = {name: (ledger, one_pause) for name, ledger in
                 self.daybreak_ledgers_without_a_pause_to_retry().items()}
        # Each name acts on its own ledger, so here each sends its own pause.
        cases['its own confirmed exhaustion'] = (self.daybreak_ledger(sample(100)), one_pause * 2)
        for name, (ledger, sent) in cases.items():
            with self.subTest(daybreak=name):
                down, back, later = self.main_polls_after_daybreak_is_pinned_to_its_account(
                    ledger, self.BOTH_DOWN, self.UP, self.UP)
                self.assertEqual(down['pause']['reason'], self.REASON)
                self.assertNotIn(down['pause']['id'], self.receipts(down))
                self.assertEqual(down['health']['fallbackDelivery'], 'unconfirmed')
                self.assertEqual(back['sent'], sent)
                self.assertEqual(back['pause']['id'], down['pause']['id'])
                self.assertEqual({k: d['status'] for k, d in back['pause']['deliveries'].items()},
                                 {'foreman': 'submitted', 'parent': 'submitted'})
                self.assertEqual(later['sent'], [])

    def test_allowance_restored_while_daybreak_covers_main_ends_mains_unsent_pause(self):
        self.subject = ACCOUNT
        own = {k: self.pinned[k] for k in ('email', 'accountId')}
        daybreak = self.root / 'daybreak.json'; before = daybreak.read_bytes()
        for while_covered, sent in (((50,), []), ((50, None), []), ((None,), ['fixture-foreman', 'fixture-parent'])):
            with self.subTest(while_covered=while_covered):
                for name in ('main.json', 'main-selection.json'): (self.root / name).unlink(missing_ok=True)
                *_, unsent = self.polls((self.BOTH_DOWN, self.reading(100)), (self.BOTH_DOWN, None))
                self.assertEqual(self.receipts(unsent), {})
                daybreak.unlink()
                self.pin_daybreak_to(**{k: ACCOUNT[k] for k in ('email', 'accountId')})
                for poll in self.polls(*((self.BOTH_DOWN, self.reading(used)) for used in while_covered)):
                    self.assertEqual(poll['health']['status'], 'covered_by_daybreak')
                daybreak.write_bytes(before); self.pin_daybreak_to(**own)
                poll, = self.polls((self.UP, None))
                self.assertEqual(poll['sent'], sent)

    def test_unsent_spending_pause_reaches_recovered_foreman_once_while_read_fails(self):
        polls = self.polls((self.BOTH_DOWN, self.reading(100, balance='790')), (self.FOREMAN_DOWN, None),
                           (self.UP, None), (self.UP, None))
        self.assertEqual({poll['pause']['reason'] for poll in polls}, {'waiting_spend_threshold'})
        self.assertEqual([poll['sent'] for poll in polls], [[], ['fixture-parent'], ['fixture-foreman'], []])
        self.assertEqual([poll['health'].get('fallbackDelivery') for poll in polls[1:3]],
                         ['unconfirmed', 'submitted'])
        for poll in polls: self.assert_backlog_pending(poll)

    def test_unsent_no_reset_pause_is_retried_when_a_confirmation_was_pending(self):
        self.default = self.pinned
        polls = self.polls((self.BOTH_DOWN, self.reading(100, resets=0)), (self.FOREMAN_DOWN, None),
                           (self.UP, None), (self.UP, None))
        self.assertEqual({poll['pause']['reason'] for poll in polls}, {'no_applicable_reset'})
        self.assertEqual([poll['sent'] for poll in polls], [[], ['fixture-parent'], ['fixture-foreman'], []])

    def test_retry_of_no_reset_pause_still_requires_daybreak_to_be_main(self):
        self.default = self.pinned
        first, = self.polls((self.BOTH_DOWN, self.reading(100, resets=0)))
        self.default = ACCOUNT
        poll, = self.polls((self.UP, None))
        self.assertEqual(poll['sent'], [])
        retained = next(e for e in poll['events'] if e['id'] == first['pause']['id'])
        self.assertEqual(retained.get('invalidated', {}).get('reason'), 'daybreak_no_longer_main')

    def test_unsent_pause_without_a_pending_confirmation_waits_for_a_reading(self):
        (self.root / 'daybreak.json').unlink(); self.default = self.pinned
        polls = self.polls((self.BOTH_DOWN, self.reading(100, resets=0)), (self.UP, None), (self.UP, None),
                           (self.UP, self.reading(100, resets=0)))
        self.assertEqual([e.get('reason') for e in polls[0]['events']], ['no_applicable_reset'])
        self.assertEqual([poll['sent'] for poll in polls],
                         [[], [], [], ['fixture-foreman', 'fixture-parent']])

    def test_failed_read_poll_never_sends_with_the_fallback_off(self):
        self.config['policy']['pauseWhenUnmetered'] = False
        save(self.root / 'activation.json', {'mode': 'active',
            'binding': configuration_binding(self.config), 'reference': 'fixture-approval'})
        polls = self.polls((self.BOTH_DOWN, self.reading(100, balance='790')), (self.UP, None), (self.UP, None))
        self.assertEqual(polls[0]['pause']['reason'], 'waiting_spend_threshold')
        for poll in polls: self.assertEqual(poll['sent'], [])

    def test_failed_read_poll_never_sends_with_an_unapproved_fallback(self):
        self.polls((self.BOTH_DOWN, self.reading(100, balance='790')))
        del self.config['policy']['fallbackDecisionReference']
        save(self.root / 'activation.json', {'mode': 'active',
            'binding': configuration_binding(self.config), 'reference': 'fixture-approval'})
        for poll in self.polls((self.UP, None), (self.UP, None)): self.assertEqual(poll['sent'], [])
        health = json.loads((self.root / 'health.json').read_text())
        self.assertEqual(health['delivery']['reason'], 'activation_policy_invalid')

    def test_failed_read_poll_does_not_send_an_unsent_pause_from_a_closed_episode(self):
        self.polls((self.FOREMAN_DOWN, None))
        state = self.saved(); state['episode']['active'] = False
        save(self.root / 'daybreak.json', state)
        for poll in self.polls((self.UP, None), (self.UP, None)):
            self.assertEqual(poll['sent'], [])
            self.assertEqual(poll['events'], state['episode']['events'])
            # Dispatch silently ignores a closed episode, so a wrong selection shows only here.
            self.assertNotIn('fallbackDelivery', poll['health'])

    def test_invalidated_unsent_pause_is_not_sent_and_does_not_block_its_successor(self):
        self.polls((self.FOREMAN_DOWN, None))
        state = self.saved(); old = state['episode']['events'][-1]
        old['invalidated'] = {'reason': 'fixture_condition_ended', 'at': 30}
        save(self.root / 'daybreak.json', state)
        # The failed read raises a new pause, which the Foreman misses at first.
        polls = self.polls((self.FOREMAN_DOWN, None), (self.UP, None), (self.UP, None))
        for poll in polls:
            self.assertEqual(poll['events'][2], old)
            self.assertNotEqual(poll['pause']['id'], old['id'])
        self.assertEqual([poll['sent'] for poll in polls], [['fixture-parent'], ['fixture-foreman'], []])

    def test_restored_allowance_ends_unsent_pause_even_if_the_read_fails_again(self):
        first, restored, failed_again = self.polls(
            (self.FOREMAN_DOWN, None), (self.UP, self.reading(50)), (self.UP, None))
        self.assertEqual(set(first['pause']['deliveries']), {'parent'})
        self.assertEqual(restored['health']['observationStatus'], 'healthy')
        self.assertIn('current_zero_required_before_delivery', restored['health']['reason'])
        self.assertEqual(restored['sent'], [])
        self.assertEqual(failed_again['health']['observationStatus'], 'unavailable')
        self.assertEqual(failed_again['sent'], [])
        # Receipts, not whole events: the restored reading may also invalidate the pause.
        self.assertEqual(self.receipts(failed_again), self.receipts(first))

    def test_unreadable_quota_after_restored_allowance_does_not_revive_unsent_pause(self):
        first, *later = self.polls((self.FOREMAN_DOWN, None), (self.UP, self.reading(50)),
                                   (self.UP, self.reading(None)), (self.UP, None))
        later += self.polls((self.UP, None))  # The restored reading still counts after a restart.
        self.assertEqual(set(first['pause']['deliveries']), {'parent'})
        self.assertEqual([poll['health']['observationStatus'] for poll in later],
                         ['healthy', 'healthy', 'unavailable', 'unavailable'])
        for poll in later:
            self.assertEqual(poll['sent'], [])
            self.assertEqual(self.receipts(poll), self.receipts(first))

    def test_unreadable_quota_after_exhaustion_does_not_end_unsent_pause(self):
        polls = self.polls((self.FOREMAN_DOWN, None), (self.UP, self.reading(None)))
        polls += self.polls((self.UP, None), (self.UP, None))
        self.assertEqual([poll['health']['observationStatus'] for poll in polls],
                         ['unavailable', 'healthy', 'unavailable', 'unavailable'])
        # Nothing is sent in the poll with the unreadable reading itself.
        self.assertEqual([poll['sent'] for poll in polls], [['fixture-parent'], [], ['fixture-foreman'], []])

    def test_older_ledger_with_exhausted_last_sample_retries_unsent_pause(self):
        self.polls((self.FOREMAN_DOWN, None)); self.save_as_older_release()
        self.assertEqual([poll['sent'] for poll in self.polls((self.UP, None), (self.UP, None))],
                         [['fixture-foreman'], []])

    def test_older_ledger_keeps_its_exhausted_sample_through_an_unreadable_reading(self):
        self.polls((self.FOREMAN_DOWN, None)); self.save_as_older_release()
        polls = self.polls((self.UP, self.reading(None)), (self.UP, None), (self.UP, None))
        self.assertEqual([poll['sent'] for poll in polls], [[], ['fixture-foreman'], []])

    def test_older_ledger_with_restored_last_sample_does_not_retry(self):
        self.polls((self.FOREMAN_DOWN, None), (self.UP, self.reading(50))); self.save_as_older_release()
        for poll in self.polls((self.UP, None), (self.UP, None)): self.assertEqual(poll['sent'], [])

    def test_older_ledger_with_unreadable_last_sample_does_not_retry(self):
        self.polls((self.FOREMAN_DOWN, None), (self.UP, self.reading(None))); self.save_as_older_release()
        for poll in self.polls((self.UP, None), (self.UP, None)): self.assertEqual(poll['sent'], [])

    def rolled_back_reading(self, used):
        """An older release replaces lastSample and lastReadAt but keeps fields it does not know."""
        state = self.saved()
        state.update(lastSample=self.reading(used), lastReadAt=state['lastReadAt'] + 10)
        save(self.root / 'daybreak.json', state)

    def test_allowance_restored_during_a_rollback_ends_unsent_pause(self):
        self.polls((self.FOREMAN_DOWN, None)); self.rolled_back_reading(50)
        poll, = self.polls((self.UP, None))
        self.assertEqual(poll['sent'], [])

    def test_unreadable_quota_after_restoration_during_a_rollback_does_not_retry(self):
        self.polls((self.FOREMAN_DOWN, None)); self.rolled_back_reading(50); self.rolled_back_reading(None)
        poll, = self.polls((self.UP, None))
        self.assertEqual(poll['sent'], [])

    def test_quota_used_up_again_during_a_rollback_retries_unsent_pause(self):
        self.polls((self.FOREMAN_DOWN, None), (self.FOREMAN_DOWN, self.reading(50))); self.rolled_back_reading(100)
        poll, = self.polls((self.UP, None))
        self.assertEqual(poll['sent'], ['fixture-foreman'])

    def test_quota_used_up_again_after_restoration_tells_recovered_foreman_once(self):
        polls = self.polls((self.FOREMAN_DOWN, None), (self.UP, self.reading(50)),
                           (self.FOREMAN_DOWN, self.reading(100)), (self.UP, None), (self.UP, None))
        self.assertEqual([poll['health']['observationStatus'] for poll in polls],
                         ['unavailable', 'healthy', 'healthy', 'unavailable', 'unavailable'])
        # The pause may be the original or a new one; the parent's messages are not under test.
        self.assertEqual([poll['sent'].count('fixture-foreman') for poll in polls], [0, 0, 0, 1, 0])

    def test_fallback_delivery_reports_submitted_pause_when_unrelated_backlog_is_skipped(self):
        poll, = self.polls((self.UP, None))
        self.assertEqual(poll['sent'], ['fixture-foreman', 'fixture-parent'])
        self.assertEqual({d['status'] for d in poll['pause']['deliveries'].values()}, {'submitted'})
        self.assert_backlog_pending(poll)
        self.assertEqual(poll['health'].get('fallbackDelivery'), 'submitted')

    def test_fallback_delivery_reports_the_foreman_receipt_during_a_full_outage(self):
        first, outage = self.polls((self.PARENT_DOWN, None), (self.BOTH_DOWN, None))
        self.assertEqual(first['sent'], ['fixture-foreman'])
        self.assertEqual(outage['sent'], [])
        self.assertEqual(outage['health'].get('fallbackDelivery'), 'submitted')

    def test_fallback_delivery_reports_the_foreman_receipt_when_credentials_are_unreadable(self):
        self.subject = ACCOUNT
        self.polls((self.BOTH_DOWN, self.reading(100)), (self.PARENT_DOWN, None))
        self.default = None
        poll, = self.polls((self.UP, None))
        self.assertEqual(poll['sent'], [])
        self.assertEqual(poll['health'].get('fallbackDelivery'), 'submitted')

    def test_fallback_delivery_is_silent_when_nothing_is_due_and_credentials_are_unreadable(self):
        self.subject = ACCOUNT
        *_, sent = self.polls((self.BOTH_DOWN, self.reading(100)), (self.UP, None))
        self.assertEqual({d['status'] for d in sent['pause']['deliveries'].values()}, {'submitted'})
        self.default = None
        poll, = self.polls((self.UP, None))
        self.assertEqual(poll['sent'], [])
        self.assertNotIn('fallbackDelivery', poll['health'])


class MaintenanceTests(unittest.TestCase):
    def config(self, root):
        config = json.loads(Path(__file__).with_name('config.example.json').read_text())
        config.update(stateDir=str(root), sharedLock=str(root / 'legacy.lock'), enabled=True)
        (root / 'legacy.lock').touch()
        return config

    def test_missing_activation_observes_zero_but_never_dispatches_after_boot(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); config = self.config(root)
            def read(account, **kwargs):
                value = sample(100, resets=0)
                if account['name'] == 'daybreak': value.update({k: account[k] for k in ('email', 'accountId')})
                return value
            with patch('controller.read_account', side_effect=read), \
                 patch('controller.default_identity', return_value={k: ACCOUNT[k] for k in ('email','accountId')}), \
                 patch('controller.Transport') as transport:
                for _ in range(2):
                    health = run(config, root, once=True)
                    self.assertEqual(health['delivery']['mode'], 'maintenance')
                    self.assertEqual(health['accounts']['main']['observationStatus'], 'healthy')
                transport.assert_not_called()
            self.assertFalse(json.loads((root / 'main.json').read_text())['episode']['events'][0].get('deliveries'))

    def test_maintenance_restart_keeps_failed_read_fallback_inhibited(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); config = self.config(root); pinned = config['accounts'][1]
            config['policy'].update(pauseWhenUnmetered=True,
                fallbackDecision='pause_at_zero_when_unmetered', fallbackDecisionReference='fixture-approval')
            zero = sample(100); zero.update({k: pinned[k] for k in ('email', 'accountId')})
            state, _ = advance({}, zero, pinned, now=10, policy=config['policy'])
            save(root / 'daybreak.json', state)
            before = (root / 'daybreak.json').read_bytes()
            def failed(account, **kwargs):
                if account['name'] == 'daybreak': raise RuntimeError('fixture_quota_read_failed')
                return sample(0)
            with patch('controller.read_account', side_effect=failed), \
                 patch('controller.default_identity', return_value={k: ACCOUNT[k] for k in ('email', 'accountId')}), \
                 patch('controller.Transport') as transport, patch.dict(os.environ, {}, clear=True):
                for _ in range(2):
                    health = run(config, root, once=True)
                    self.assertEqual(health['delivery']['mode'], 'maintenance')
                    self.assertEqual(health['accounts']['daybreak']['observationStatus'], 'unavailable')
                    self.assertEqual((root / 'daybreak.json').read_bytes(), before)
                transport.assert_not_called()

    def test_activation_and_persistent_hold_preserve_ledger_and_require_live_preflight(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); config = self.config(root)
            save(root / 'main.json', {'episode': {'id':'same', 'resetIdempotencyKey':'same-key',
                'events':[{'deliveries':{'foreman':{'status':'outcome_unknown'}}}]}})
            before = (root / 'main.json').read_bytes()
            calls=[]
            result=set_mode(config, root, 'active', 'verified-human-reference',
                            live_preflight=lambda *a, **kw:calls.append(kw))
            self.assertEqual(result['mode'], 'active'); self.assertEqual(calls,[{'check_live':True}])
            set_mode(config, root, 'maintenance', 'operator-maintenance')
            self.assertEqual(delivery_status(config, root)['mode'], 'maintenance')
            def failed(*a, **kw): raise RuntimeError('fixture-route-denial')
            with self.assertRaises(RuntimeError): set_mode(config, root, 'active', 'new-reference', live_preflight=failed)
            self.assertEqual(delivery_status(config, root)['mode'], 'maintenance')
            self.assertEqual((root / 'main.json').read_bytes(), before)

    def test_changed_configuration_and_malformed_record_cannot_implicitly_activate(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); config = self.config(root)
            set_mode(config, root, 'active', 'verified-reference', live_preflight=lambda *a,**k:None)
            config['parentThreadId']='changed-parent'
            self.assertEqual(delivery_status(config, root)['reason'], 'activation_configuration_changed')
            for malformed in ([], {'mode':'active'}, {'mode':'active','binding':configuration_binding(config)}):
                save(root/'activation.json', malformed)
                self.assertEqual(delivery_status(config, root)['mode'], 'maintenance')
            (root/'activation.json').write_text('not-json')
            self.assertEqual(delivery_status(config, root)['mode'], 'maintenance')

    def test_hold_between_recipients_blocks_new_intent_without_rewinding_first_receipt(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); path=root/'main.json'; bridge=ReceiptTransport(path)
            state,_=advance({}, sample(100,resets=0), ACCOUNT, now=10)
            answers=iter([True,False])
            with self.assertRaisesRegex(RuntimeError,'maintenance_delivery_inhibited'):
                dispatch(state,ACCOUNT,{'foremanThreadId':'foreman','parentThreadId':'parent'},bridge,path,current_observation=sample(100),
                         delivery_guard=lambda:next(answers))
            self.assertEqual([t for t,_ in bridge.received],['foreman'])
            self.assertEqual(set(state['episode']['events'][0]['deliveries']), {'foreman'})

    def test_older_activation_cannot_overwrite_newer_maintenance(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory); config=self.config(root)
            def preflight(*args, **kwargs):
                set_mode(config, root, 'maintenance', 'newer-hold')
            with self.assertRaisesRegex(RuntimeError, 'superseded'):
                set_mode(config, root, 'active', 'older-activation', live_preflight=preflight)
            self.assertEqual(delivery_status(config,root), {'mode':'maintenance','reason':'operator_maintenance','reference':'newer-hold'})

    def test_disk_configuration_edit_inhibits_still_running_old_config(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory); config=self.config(root); path=root/'config.json'
            save(path,config); config['_configPath']=str(path)
            set_mode(config,root,'active','operator',live_preflight=lambda *a,**k:None)
            changed=copy.deepcopy(config); changed['parentThreadId']='new-parent'; save(path,changed)
            self.assertEqual(delivery_status(config,root)['reason'],'activation_configuration_changed')

    def test_restored_quota_blocks_old_unsent_pause_without_changing_receipts(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'main.json'; bridge=ReceiptTransport(path)
            state,_=advance({},sample(100,resets=0),ACCOUNT,now=10)
            key=state['episode']['resetIdempotencyKey']
            state,_=advance(state,sample(50,resets=0),ACCOUNT,now=20)
            with self.assertRaisesRegex(RuntimeError,'current_zero_required_before_delivery'):
                dispatch(state,ACCOUNT,{'foremanThreadId':'foreman','parentThreadId':'parent'},bridge,path,current_observation=sample(50,resets=0))
            self.assertEqual(bridge.received,[])
            self.assertFalse(state['episode']['events'][0].get('deliveries'))
            self.assertEqual(state['episode']['resetIdempotencyKey'],key)
            self.assertTrue(state['episode']['active'])  # No invented release of any hold.

    def test_maintenance_and_send_are_serialized(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory); config=self.config(root); path=root/'main.json'
            set_mode(config,root,'active','operator',live_preflight=lambda *a,**k:None)
            started=threading.Event(); hold_started=threading.Event(); held=threading.Event()
            bridge=ReceiptTransport(path); send=bridge.send; observed=[]
            def blocking_send(target,prompt):
                started.set(); self.assertTrue(hold_started.wait(2))
                self.assertFalse(held.wait(0.05))
                observed.append(delivery_status(config,root)['mode'])
                send(target,prompt)
            bridge.send=blocking_send
            def hold():
                self.assertTrue(started.wait(2)); hold_started.set()
                set_mode(config,root,'maintenance','operator-hold'); held.set()
            state,_=advance({},sample(100),ACCOUNT,now=10)
            with ThreadPoolExecutor(max_workers=1) as pool:
                future=pool.submit(hold)
                dispatch(state,ACCOUNT,config,bridge,path,current_observation=sample(100),
                         delivery_guard=lambda:delivery_status(config,root)['mode']=='active',
                         delivery_lock=lambda:decision_lock(root))
                future.result(timeout=3)
            self.assertEqual(observed,['active']); self.assertTrue(held.is_set())
            self.assertEqual(delivery_status(config,root)['mode'],'maintenance')
            self.assertEqual(state['episode']['events'][0]['deliveries']['parent']['status'],'submitted')

    def test_deeply_nested_activation_record_gives_maintenance_and_continues_observer_poll(self):
        from status import status
        from storage import MAX_PRIVATE_BYTES
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); config = self.config(root)
            config_path = root / 'config.json'
            save(config_path, config)
            binding = configuration_binding(config)
            nested = (f'{{"mode":"active","binding":"{binding}","reference":"fixture-approval","extra":'
                      + '[' * 60000 + '0' + ']' * 60000 + '}').encode('utf-8')
            self.assertLess(len(nested), MAX_PRIVATE_BYTES)
            activation_path = root / 'activation.json'
            activation_path.write_bytes(nested)
            activation_path.chmod(0o600)
            self.assertEqual(delivery_status(config, root),
                             {'mode': 'maintenance', 'reason': 'activation_record_unreadable'})
            self.assertEqual(status(config_path, root)['delivery'],
                             {'mode': 'maintenance', 'reason': 'activation_record_unreadable'})
            def read(account, **kwargs):
                value = sample(100, resets=0)
                if account['name'] == 'daybreak': value.update({k: account[k] for k in ('email', 'accountId')})
                return value
            with patch('controller.read_account', side_effect=read), \
                 patch('controller.default_identity', return_value={k: ACCOUNT[k] for k in ('email', 'accountId')}), \
                 patch('controller.Transport') as transport, patch.dict(os.environ, {}, clear=True):
                health = run(config, root, once=True)
            self.assertEqual(health['delivery'], {'mode': 'maintenance', 'reason': 'activation_record_unreadable'})
            self.assertEqual(health['accounts']['main']['observationStatus'], 'healthy')
            self.assertEqual(health['accounts']['daybreak']['observationStatus'], 'healthy')
            transport.assert_not_called()
            self.assertFalse(json.loads((root / 'main.json').read_text())['episode']['events'][0].get('deliveries'))

    def test_fifo_activation_record_gives_maintenance_and_continues_observer_poll(self):
        import signal
        from status import status
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); config = self.config(root)
            config_path = root / 'config.json'
            save(config_path, config)
            os.mkfifo(root / 'activation.json', 0o600)
            def read(account, **kwargs):
                value = sample(100, resets=0)
                if account['name'] == 'daybreak': value.update({k: account[k] for k in ('email', 'accountId')})
                return value
            def handle_timeout(signum, frame):
                raise AssertionError('fifo_activation_poll_timed_out')
            previous = signal.signal(signal.SIGALRM, handle_timeout)
            signal.alarm(5)
            try:
                self.assertEqual(delivery_status(config, root),
                                 {'mode': 'maintenance', 'reason': 'activation_record_unreadable'})
                self.assertEqual(status(config_path, root)['delivery'],
                                 {'mode': 'maintenance', 'reason': 'activation_record_unreadable'})
                with patch('controller.read_account', side_effect=read), \
                     patch('controller.default_identity', return_value={k: ACCOUNT[k] for k in ('email', 'accountId')}), \
                     patch('controller.Transport') as transport, patch.dict(os.environ, {}, clear=True):
                    health = run(config, root, once=True)
            finally:
                signal.alarm(0)
                signal.signal(signal.SIGALRM, previous)
            self.assertEqual(health['delivery'], {'mode': 'maintenance', 'reason': 'activation_record_unreadable'})
            self.assertEqual(health['accounts']['main']['observationStatus'], 'healthy')
            self.assertEqual(health['accounts']['daybreak']['observationStatus'], 'healthy')
            transport.assert_not_called()
            self.assertFalse(json.loads((root / 'main.json').read_text())['episode']['events'][0].get('deliveries'))

    def test_hostile_activation_records_never_read_as_active(self):
        from storage import MAX_PRIVATE_BYTES
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); config = self.config(root)
            binding = configuration_binding(config)
            activation_path = root / 'activation.json'
            cases = [
                ('oversized', (f'{{"mode":"active","binding":"{binding}","reference":"ok","pad":"'
                               + 'x' * MAX_PRIVATE_BYTES + '"}').encode('utf-8')),
                ('nan', f'{{"mode":"active","binding":"{binding}","reference":"ok","at":NaN}}'.encode('utf-8')),
                ('infinity', f'{{"mode":"active","binding":"{binding}","reference":"ok","at":Infinity}}'.encode('utf-8')),
                ('float_overflow', f'{{"mode":"active","binding":"{binding}","reference":"ok","at":1e999}}'.encode('utf-8')),
                ('neg_float_overflow', f'{{"mode":"active","binding":"{binding}","reference":"ok","at":-1e999}}'.encode('utf-8')),
                ('duplicate_key', f'{{"mode":"maintenance","mode":"active","binding":"{binding}","reference":"ok"}}'.encode('utf-8')),
            ]
            for name, payload in cases:
                with self.subTest(case=name):
                    activation_path.unlink(missing_ok=True)
                    activation_path.write_bytes(payload)
                    activation_path.chmod(0o600)
                    self.assertEqual(delivery_status(config, root),
                                     {'mode': 'maintenance', 'reason': 'activation_record_unreadable'})

            target = root / 'valid-activation.json'
            save(target, {'mode': 'active', 'binding': binding, 'reference': 'ok'})
            activation_path.unlink(missing_ok=True)
            activation_path.symlink_to(target)
            self.assertEqual(delivery_status(config, root),
                             {'mode': 'maintenance', 'reason': 'activation_record_unreadable'})
            activation_path.unlink()
            activation_path.mkdir(mode=0o700)
            self.assertEqual(delivery_status(config, root),
                             {'mode': 'maintenance', 'reason': 'activation_record_unreadable'})
            activation_path.rmdir()
            save(activation_path, {'mode': 'active', 'binding': binding, 'reference': 'ok'})
            activation_path.chmod(0o644)
            self.assertEqual(delivery_status(config, root),
                             {'mode': 'maintenance', 'reason': 'activation_record_unreadable'})
            activation_path.chmod(0o600)
            self.assertEqual(delivery_status(config, root), {'mode': 'active', 'reference': 'ok'})

    def test_maintenance_activation_rejects_deep_and_nonstring_reference_and_continues_poll(self):
        from status import status
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); config = self.config(root)
            config_path = root / 'config.json'
            save(config_path, config)
            activation_path = root / 'activation.json'

            def read(account, **kwargs):
                value = sample(100, resets=0)
                if account['name'] == 'daybreak': value.update({k: account[k] for k in ('email', 'accountId')})
                return value

            deep_maintenance = (
                '{"mode":"maintenance","reference":' + '[' * 1000 + '0' + ']' * 1000 + '}'
            ).encode('utf-8')
            cases = [
                ('depth_1000_reference', deep_maintenance, 'activation_record_unreadable'),
                ('list_reference', b'{"mode":"maintenance","reference":["not-a-string"]}', 'activation_reference_missing'),
                ('dict_reference', b'{"mode":"maintenance","reference":{"nested":true}}', 'activation_reference_missing'),
                ('int_reference', b'{"mode":"maintenance","reference":42}', 'activation_reference_missing'),
                ('blank_reference', b'{"mode":"maintenance","reference":"   "}', 'activation_reference_missing'),
            ]
            for name, payload, expected_reason in cases:
                with self.subTest(case=name):
                    activation_path.write_bytes(payload)
                    activation_path.chmod(0o600)
                    expected = {'mode': 'maintenance', 'reason': expected_reason}
                    self.assertEqual(delivery_status(config, root), expected)
                    self.assertNotIn('reference', delivery_status(config, root))
                    self.assertEqual(status(config_path, root)['delivery'], expected)
                    with patch('controller.read_account', side_effect=read), \
                         patch('controller.default_identity', return_value={k: ACCOUNT[k] for k in ('email', 'accountId')}), \
                         patch('controller.Transport') as transport, patch.dict(os.environ, {}, clear=True):
                        health = run(config, root, once=True)
                    self.assertEqual(health['delivery'], expected)
                    self.assertEqual(health['accounts']['main']['observationStatus'], 'healthy')
                    self.assertEqual(json.loads((root / 'health.json').read_text())['delivery'], expected)
                    transport.assert_not_called()

            save(activation_path, {'mode': 'maintenance', 'reference': 'operator-hold'})
            self.assertEqual(delivery_status(config, root),
                             {'mode': 'maintenance', 'reason': 'operator_maintenance', 'reference': 'operator-hold'})


if __name__ == '__main__': unittest.main()
