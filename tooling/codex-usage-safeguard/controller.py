#!/usr/bin/env python3
"""Single local service: fresh reads, durable intents, native Steer dispatch."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
import datetime as dt
import fcntl
import json
import os
import base64
from pathlib import Path
import subprocess
import time
import uuid

from safeguard import (advance, settle, observation_failed, pause_due_after_failed_read, decimal,
                       invalidate_daybreak_pauses, exhausted, readable_record)
from transport import Transport, publish_candidate
from activation import delivery_status, decision_lock
from storage import save
from pause_completion import completion_status
from configuration import load_config, runtime_arguments

ROOT = Path(__file__).resolve().parent
NODE = 'node'


def read_account(account, mode='usage', node=NODE):
    env = dict(os.environ)
    # This process never uses CLI fallback accounts or starts inference.
    env.pop('CODEX_HOME', None)
    selection = ['--default', mode] if account.get('dynamicDefault') else [
        account['authFile'], account['email'], account['accountId'], mode]
    result = subprocess.run([node, str(ROOT / 'read_quota.mjs'), *selection],
                            env=env, capture_output=True, text=True, timeout=65 if mode != 'usage' else 35)
    try:
        output = json.loads(result.stdout)
    except (ValueError, TypeError):
        raise RuntimeError('quota_reader_failed') from None
    if result.returncode:
        raise RuntimeError(output.get('error', 'quota_reader_failed'))
    return output


def default_identity():
    """Cheap local switch/race check; live attribution still requires server validation."""
    tokens = json.loads((Path.home() / '.codex' / 'auth.json').read_text())['tokens']
    claims = json.loads(base64.urlsafe_b64decode(tokens['access_token'].split('.')[1] + '==='))
    email = claims.get('email') or claims.get('https://api.openai.com/profile', {}).get('email')
    return {'email': email, 'accountId': tokens.get('account_id')}


def identity_of(account):
    return {'email': account['email'], 'accountId': account['accountId']}


def ledger_belongs_to(state, account):
    """A re-pinned account keeps its file name, so a saved ledger may be another account's."""
    episode = state.get('episode')
    return state.get('accountId') == account['accountId'] and (
        not episode or identity_of(episode) == identity_of(account))


def daybreak_retries_for(account, config, state_dir):
    """Daybreak retries for main's account only from a readable ledger of that account."""
    daybreak = next(a for a in config['accounts'] if a['name'] == 'daybreak')
    if identity_of(account) != identity_of(daybreak):
        return False
    try:
        return ledger_belongs_to(json.loads((state_dir / 'daybreak.json').read_text()), daybreak)
    except Exception:
        return False


def connection_lost(error):
    """After an uncertain send, no other message may use the same connection."""
    return isinstance(error, RuntimeError) and 'delivery_outcome_unknown' in str(error).split(';')


def select_main_identity(root, template, reading):
    """Commit a server-validated main-account transition before classifying quota."""
    path = root / 'main.json'
    selector = root / 'main-selection.json'
    old = json.loads(path.read_text()) if path.exists() else {}
    selected = json.loads(selector.read_text()) if selector.exists() else {}
    identity = {'accountId': reading['accountId'], 'email': reading['email']}
    changed = (selected.get('accountId'), selected.get('email')) != (identity['accountId'], identity['email'])
    if changed:
        if old:
            archive = root / 'account-history'; archive.mkdir(mode=0o700, exist_ok=True)
            generation = old.get('identityGeneration') or str(uuid.uuid4())
            old.update(supersededBy=identity, pendingApprovalsInvalidated=True)
            save(archive / f'{generation}.json', old)
        selected = {**identity, 'generation': str(uuid.uuid4()), 'observedAt': reading['observedAt']}
        # State first: a crash before selector persistence creates another clean
        # generation, never attributes an old episode to the newly selected account.
        old = {'accountId': identity['accountId'], 'identityGeneration': selected['generation']}
        save(path, old)
        save(selector, selected)
    elif old.get('accountId') != identity['accountId'] or old.get('identityGeneration') != selected['generation']:
        raise ValueError('main_selection_state_mismatch')
    return {**template, **identity, 'identityGeneration': selected['generation']}, old


def make_prompt(event, episode, account, state_path, recipient, approval_thread_id):
    common = (f"Quota safeguard event {event['id']} for {account['name']} account "
              f"{account['email']} ({account['accountId']}). Core Codex quota first reached "
              f"0% at {episode['observedAt']}. Deduplicate by episode {episode['id']}. "
              f"Read {state_path} and {ROOT / 'OPERATING.md'} before acting. ")
    if account.get('dynamicDefault'):
        common += ("This main-account event is valid only while main-selection.json retains "
                   f"identity generation {account['identityGeneration']}. Before asking, pausing or "
                   "redeeming, verify that generation, current default credentials and app identity "
                   "still match this account. If superseded, do not act on this old notification. ")
    if event['kind'] == 'foreman_pause_required':
        if event.get('reason') == 'no_applicable_reset' and account['name'] == 'daybreak':
            common += ("This no-reset pause is authorized ONLY because this account was also the "
                       "current default main account. Recheck default credentials immediately before "
                       "acting; if it is no longer main, do not issue this no-reset pause. ")
        if recipient == 'parent':
            return (common + f"Pause condition: {event['reason']}. The named Codex Foreman is the "
                    "sole pause coordinator. Inspect the recorded foreman delivery status before "
                    "reporting delivery; submitted does not mean acknowledged or stopped. Notify "
                    "the human operator (the person these agents act for, never an agent that directs your work) "
                    f"here in the configured approval/status chat {approval_thread_id}; "
                    "reconcile missing/uncertain delivery by reading the "
                    "Foreman thread, and do not create a second pause coordinator or replay this "
                    f"episode. Applicable reset count at detection: {episode['resetCount']!r}; "
                    f"saved reset idempotency key: {episode['resetIdempotencyKey']}. "
                    "If a reset is available, ask for explicit confirmation of that specific "
                    "reset for this account unless that question is already pending; never ask "
                    "twice for the same episode. No reset, account switch or automatic "
                    "resume is authorized by this event. The local observer continues without "
                    "model polling. Read OPERATING.md for the reset and release procedure.")
        return (common + f"Pause reason: {event['reason']}. "
                "The human operator (the person these agents act for, never an agent that directs your work) "
                "authorized this conditional protective "
                "pause. Verify the event reason against policy in config.json and a fresh matching-account "
                "read where available. An outage alone permits a pause only if the policy explicitly "
                "records the human operator's approval for that fallback; do not assume such approval. "
                "Then use native Steer to issue pause "
                "orders to all currently active Codex root threads, including Codex work using "
                "another account; preserve work, relay to their owned Codex children and track "
                "actual safe-stop acknowledgments and continuation wakes. Never count delivery as "
                "stopped. Retain verified human authorization with its source, target and scope; "
                "do not require repeated approval solely because it was relayed. Check the actual "
                "tool permission boundary before acting. If blocked, distinguish an instruction-based "
                "refusal from a tool/reviewer denial, record the exact action and evidence, and "
                f"report the unresolved stop through the configured approval/status chat {approval_thread_id}. "
                "Never bypass a denial. "
                "Reconcile recipient state through supported readback when a return message is "
                "unavailable. Require root, owned-worker and continuation evidence before marking "
                "the pause complete; preserve unknown coverage explicitly. Use OPERATING.md, "
                "Protective-stop completion, in the safeguard source to record that evidence. "
                "Keep Claude-only work running. Use your established limited Claude-Foreman "
                "relay only for Claude-managed Codex work. Do not replay historical episodes. "
                "No reset or purchase is authorized by this event. "
                f"Notify the human operator through the configured approval/status chat {approval_thread_id}. "
                "Do not resume paused work automatically. No hard dollar cap is guaranteed.")
    return (common + f"Reset applicability count at detection: {episode['resetCount']!r}. "
            f"Request explicit human confirmation here in the configured approval/status chat {approval_thread_id} "
            "for ONE reset for this exact account and episode, after refreshing applicable reset "
            "availability. This standing monitoring request is not redemption confirmation. Use "
            f"idempotency key {episode['resetIdempotencyKey']} for this logical attempt. "
            "For main, use the native consume_usage_reset tool only after confirming the app is "
            "still on this account. For Daybreak, the app's main-account reset tool targets the "
            "wrong account; use only the identity-checked profile procedure in OPERATING.md after "
            "specific confirmation. Never switch accounts, renew credentials, buy credits or "
            "resets, change permissions, or invent a dollar conversion. Ask once and return; the "
            "local watcher tracks the waiting condition without model polling. If availability "
            "is unknown, describe it as unknown and investigate once. Preserve independent holds.")


def dispatch(state, account, config, bridge, path, *, current_observation=None,
             fallback_event_ids=(), delivery_guard=None, delivery_lock=None):
    episode = state.get('episode')
    if not episode or not episode.get('active'):
        return
    if account.get('dynamicDefault'):
        selected = json.loads((path.parent / 'main-selection.json').read_text())
        if selected.get('generation') != account.get('identityGeneration') or default_identity() != {
                'email': account['email'], 'accountId': account['accountId']}:
            raise RuntimeError('main_identity_changed_before_dispatch')
    failures = []
    # A protective pause must not wait behind the approval notification.
    events = sorted(episode['events'], key=lambda e: e['kind'] != 'foreman_pause_required')
    for event in events:
        if event.get('invalidated'):
            if any(d['status'] != 'submitted' for d in event.get('deliveries', {}).values()):
                failures.append('delivery_outcome_requires_reconciliation')
            continue
        targets = [('parent', config['parentThreadId'])]
        if event['kind'] == 'foreman_pause_required':
            targets.insert(0, ('foreman', config['foremanThreadId']))
        for key, target in targets:
            if (account['name'] == 'daybreak' and event['kind'] == 'foreman_pause_required'
                    and event.get('reason') == 'no_applicable_reset'):
                current = default_identity() == {'email': account['email'], 'accountId': account['accountId']}
                if invalidate_daybreak_pauses(episode, dict(account, alsoCurrentMain=current), time.time()):
                    save(path, state)
                if event.get('invalidated'):
                    if any(d['status'] != 'submitted' for d in event.get('deliveries', {}).values()):
                        failures.append('delivery_outcome_requires_reconciliation')
                    break
            delivery = event.setdefault('deliveries', {}).get(key)
            if delivery:
                if delivery['status'] == 'submitted':
                    continue
                # Preserve the original evidence even if a later pause mentions
                # the same approval. Reconnection/coalescing cannot resolve it.
                failures.append('delivery_outcome_requires_reconciliation')
                continue
            if event['kind'] in ('reset_confirmation_required', 'reset_availability_unknown'):
                pause = next((e for e in reversed(episode['events'])
                              if e['kind'] == 'foreman_pause_required' and
                              e.get('deliveries', {}).get('parent', {}).get('includesEvent') == event['id']), None)
                delivered = (pause or {}).get('deliveries', {}).get('parent', {})
                if delivered:
                    event.setdefault('deliveries', {})['parent'] = {
                        **delivered, 'coalescedInto': pause['id']}
                    save(path, state)
                    if delivered['status'] != 'submitted':
                        failures.append('delivery_outcome_requires_reconciliation')
                    continue
            with delivery_lock() if delivery_lock is not None else nullcontext():
                fallback_pause = (event['id'] in fallback_event_ids and
                                  event['kind'] == 'foreman_pause_required')
                if not exhausted(current_observation or {}) and not fallback_pause:
                    failures.append('current_zero_required_before_delivery')
                    continue
                if delivery_guard is not None and not delivery_guard():
                    failures.append('maintenance_delivery_inhibited')
                    continue
                recipient_bridge = bridge.for_recipient(key) if hasattr(bridge, 'for_recipient') else bridge
                if recipient_bridge is None:
                    failures.append(key + '_destination_unavailable')
                    continue  # Known unsent: no uncertain receipt and no replay permission needed.
                event['deliveries'][key] = {'status': 'attempting', 'target': target, 'at': time.time()}
                if event['kind'] == 'foreman_pause_required' and key == 'parent':
                    confirmation = next((e for e in episode['events'] if e['kind'] in (
                        'reset_confirmation_required', 'reset_availability_unknown')), None)
                    if confirmation:
                        event['deliveries'][key]['includesEvent'] = confirmation['id']
                save(path, state)
                try:
                    recipient_bridge.send(target, make_prompt(event, episode, account, path, key,
                                                             config['parentThreadId']))
                except Exception:
                    event['deliveries'][key]['status'] = 'outcome_unknown'
                    save(path, state)
                    failures.append('delivery_outcome_unknown')
                    continue
                event['deliveries'][key]['status'] = 'submitted'
                save(path, state)
    if failures:
        raise RuntimeError(';'.join(sorted(set(failures))))


def validate_config(config, activate=False):
    if config['foremanThreadId'] == config['parentThreadId']:
        raise ValueError('distinct_notification_destinations_required')
    accounts = config['accounts']
    if len({a['name'] for a in accounts}) != len(accounts):
        raise ValueError('duplicate_account_configuration')
    if [a['name'] for a in accounts] != ['main', 'daybreak']:
        raise ValueError('unexpected_account_scope')
    for account in accounts:
        if account['name'] == 'main' and account.get('dynamicDefault') is not True:
            raise ValueError('main_must_follow_default_identity')
        if account['name'] == 'daybreak' and (account.get('dynamicDefault') or not all(account.get(k) for k in ('email', 'accountId', 'authFile'))):
            raise ValueError('daybreak_must_remain_pinned')
    if not 5 <= config['intervalSeconds'] <= 60:
        raise ValueError('invalid_interval')
    if activate:
        policy = config['policy']
        if config.get('enabled') is not True:
            raise ValueError('activation_policy_not_approved')
        if policy.get('pauseWhenUnmetered') is True and (
                policy.get('fallbackDecision') != 'pause_at_zero_when_unmetered' or
                not policy.get('fallbackDecisionReference')):
            raise ValueError('unmetered_fallback_not_approved')
        rate = decimal(policy.get('usdPerCredit'))
        target = decimal(policy.get('pauseAtUsd'))
        if rate is None or rate <= 0 or target is None or not 0 < target < 10:
            raise ValueError('valid_meter_required_for_activation')
    if config['policy'].get('usdPerCredit') is not None and not config['policy'].get('usdRateEvidence'):
        raise ValueError('unverified_dollar_conversion')


def run(config, state_dir, *, once=False, observe_only=False):
    validate_config(config, activate=False)
    state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (state_dir / 'observer.lock').open('a+') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        shared = None
        if not observe_only:
            # The original watcher already uses this lock. Retain its singleton
            # boundary across deployment, rollback, and accidental old restarts.
            shared = Path(config['sharedLock']).open('r')
            fcntl.flock(shared, fcntl.LOCK_EX | fcntl.LOCK_NB)
        transport = None
        try:
            while True:
                started = time.monotonic()
                health = {'observedAt': dt.datetime.now(dt.UTC).isoformat(), 'pid': os.getpid(),
                          'observeOnly': observe_only, 'accounts': {}}
                activation = ({'mode': 'observe_only'} if observe_only else delivery_status(config, state_dir))
                armed = activation['mode'] == 'active'
                if armed:
                    try:
                        validate_config(config, activate=True)
                    except ValueError:
                        armed = False
                        activation = {'mode': 'maintenance', 'reason': 'activation_policy_invalid'}
                health['delivery'] = activation
                if armed and transport is None:
                    transport = Transport(state_dir, config)
                    if os.environ.get('CODEX_APP_TOOLS_PIPE_PATH'):
                        try: publish_candidate(state_dir, config, os.environ)
                        except (OSError, ValueError): pass
                elif not armed and transport is not None:
                    transport.close(); transport = None
                bridge = None
                # Both profile reads start together; one slow/failing account cannot
                # indefinitely starve the other account's threshold check.
                with ThreadPoolExecutor(max_workers=2) as executor:
                    futures = {a['name']: executor.submit(read_account, a, node=config.get('nodeBinary', NODE)) for a in config['accounts']}
                    if transport:
                        try:
                            bridge = transport.connection()
                            health['transport'] = 'verified' if transport.health.get('healthy') else 'partial'
                        except Exception:
                            health['transport'] = 'unavailable'
                    alias_reading = None
                    for configured in config['accounts']:
                        account = configured
                        name = account['name']; path = state_dir / f'{name}.json'
                        observation_acquired = False
                        try:
                            try:
                                reading = futures[name].result()
                            except Exception:
                                if name != 'daybreak' or alias_reading is None:
                                    raise
                                # Default credentials may identify the same pinned
                                # account. Its already server-validated reading is
                                # valid evidence for that identity, never another one.
                                reading = alias_reading
                            observation_acquired = True
                            if account.get('dynamicDefault'):
                                account, state = select_main_identity(state_dir, account, reading)
                                daybreak = next(a for a in config['accounts'] if a['name'] == 'daybreak')
                                if identity_of(reading) == identity_of(daybreak):
                                    alias_reading = reading
                                    state['delegatedTo'] = 'daybreak'
                                    # Main's sample stays as it was, so the record keeps that sample's time.
                                    state['lastReadable'] = readable_record(state, reading, state.get('lastReadAt'))
                                    save(path, state)
                                    health['accounts'][name] = {'status': 'covered_by_daybreak', 'sampleAt': reading['observedAt']}
                                    continue
                            else:
                                state = json.loads(path.read_text()) if path.exists() else {}
                                try:
                                    account = {**account, 'alsoCurrentMain': default_identity() == {
                                        'email': account['email'], 'accountId': account['accountId']}}
                                except Exception:
                                    account = {**account, 'alsoCurrentMain': None}
                            release_path = state_dir / f'release-{name}.json'
                            release = json.loads(release_path.read_text()) if release_path.exists() else None
                            prior_episode = state.get('episode')
                            state = settle(state, reading, release)
                            if prior_episode and prior_episode.get('active') and not state['episode']['active']:
                                save(state_dir / ('closed-' + prior_episode['id'] + '.json'), state['episode'])
                            state, _ = advance(state, reading, account, now=time.time(), policy=config['policy'])
                            save(path, state)
                            if armed:
                                if bridge is None:
                                    raise RuntimeError('native_transport_unavailable')
                                dispatch(state, account, config, bridge, path,
                                         current_observation=reading,
                                         delivery_guard=lambda: delivery_status(config, state_dir)['mode'] == 'active',
                                         delivery_lock=lambda: decision_lock(state_dir))
                            health['accounts'][name] = {'status': 'healthy', 'observationStatus': 'healthy',
                                                       'deliveryStatus': health.get('transport', 'unavailable') if armed else activation['mode'],
                                                       'sampleAt': reading['observedAt'],
                                                       'email': reading['email'], 'accountId': reading['accountId']}
                        except Exception as error:
                            health['accounts'][name] = {'status': 'degraded',
                                                       'observationStatus': 'healthy' if observation_acquired else 'unavailable',
                                                       'sampleAt': reading['observedAt'] if observation_acquired else None,
                                                       'deliveryStatus': 'degraded' if armed else activation['mode'],
                                                       'errorType': type(error).__name__,
                                                       'reason': str(error) if isinstance(error, (RuntimeError, ValueError)) else 'read_or_dispatch_failed'}
                            if bridge is not None and connection_lost(error):
                                transport.close(); bridge = None
                            if not observation_acquired and armed and path.exists():
                                pause = None
                                try:
                                    retained = json.loads(path.read_text())
                                    if configured.get('dynamicDefault'):
                                        selected = json.loads((state_dir / 'main-selection.json').read_text())
                                        account = {**configured, 'email': selected['email'], 'accountId': selected['accountId'],
                                                   'identityGeneration': selected['generation']}
                                    if not ledger_belongs_to(retained, account):
                                        continue
                                    retained, new_events = observation_failed(retained, config['policy'])
                                    if new_events:
                                        pause = new_events[0]
                                    # Only a retry is left to Daybreak; a new pause never waits for it.
                                    elif not (configured.get('dynamicDefault') and
                                              daybreak_retries_for(account, config, state_dir)):
                                        pause = pause_due_after_failed_read(retained, config['policy'])
                                    if not pause:
                                        continue
                                    if configured.get('dynamicDefault') and default_identity() != identity_of(account):
                                        continue
                                    if new_events:
                                        save(path, retained)
                                    # Reuse this poll's recipient checks so a slow
                                    # quota failure cannot reset its route budget.
                                    if bridge is None:
                                        raise RuntimeError('native_transport_unavailable')
                                    dispatch(retained, account, config, bridge, path,
                                             fallback_event_ids={pause['id']},
                                             delivery_guard=lambda: delivery_status(config, state_dir)['mode'] == 'active',
                                             delivery_lock=lambda: decision_lock(state_dir))
                                except Exception as fallback_error:
                                    if bridge is not None and connection_lost(fallback_error):
                                        transport.close(); bridge = None
                                # Dispatch also raises for skipped backlog and for the
                                # parent; the Foreman's receipt says who has the pause.
                                receipt = (pause or {}).get('deliveries', {}).get('foreman', {})
                                health['accounts'][name]['fallbackDelivery'] = (
                                    'submitted' if receipt.get('status') == 'submitted' else 'unconfirmed')
                for name, account_health in health['accounts'].items():
                    account_health['protectiveStop'] = completion_status(config, state_dir, name)
                save(state_dir / 'health.json', health)
                if once:
                    return health
                time.sleep(max(0, config['intervalSeconds'] - (time.monotonic() - started)))
        finally:
            if transport is not None:
                transport.close()
            if shared is not None:
                shared.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    runtime_arguments(parser)
    parser.add_argument('--once', action='store_true')
    parser.add_argument('--observe-only', action='store_true')
    args = parser.parse_args()
    print(json.dumps(run(load_config(args.config, args.state_dir), Path(args.state_dir),
                         once=args.once, observe_only=args.observe_only)))
