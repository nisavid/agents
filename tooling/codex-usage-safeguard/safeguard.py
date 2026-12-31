#!/usr/bin/env python3
"""Deterministic quota-event policy. No reset redemption lives in this process."""
import copy
from decimal import Decimal, InvalidOperation
import math
import uuid


def number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def decimal(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        result = Decimal(str(value))
        return result if result.is_finite() else None
    except InvalidOperation:
        return None


def wait_budget(episode, sample, previous, now, policy):
    target = decimal(policy.get('pauseAtUsd', '8'))
    if target is None or not 0 < target < 10:
        raise ValueError('invalid_spend_threshold')
    used = decimal(episode.get('waitingCredits', '0'))
    if used is None or used < 0:
        raise ValueError('invalid_waiting_credits')
    balance = decimal((sample.get('credits') or {}).get('balance'))
    rate = decimal(policy.get('usdPerCredit'))
    last = decimal(episode.get('lastBalance'))
    fresh = now - previous.get('lastReadAt', now) <= 30
    if balance is None or rate is None or rate <= 0:
        episode['budgetStatus'] = 'unmetered_wait_blocked'
        return 'unmetered_confirmation_wait' if policy.get('pauseWhenUnmetered') is True else None
    if last is not None:
        used += max(Decimal(0), last - balance)
    episode.update(lastBalance=str(balance), waitingCredits=str(used), waitingSpendUsd=str(used * rate),
                   budgetStatus='estimated_from_balance_debits')
    if used * rate >= target:
        return 'waiting_spend_threshold'
    if not fresh:
        episode['budgetStatus'] = 'observed_debits_across_sampling_gap'
        if policy.get('pauseWhenUnmetered') is True:
            return 'unmetered_confirmation_wait'
    return None


def emit(episode, events, kind, reason=None):
    prior = [e for e in episode['events'] if e['kind'] == kind]
    if any(not e.get('invalidated') for e in prior):
        return
    suffix = ':' + str(len(prior) + 1) if prior else ''
    event = {'id': episode['id'] + ':' + kind + suffix, 'kind': kind}
    if reason:
        event['reason'] = reason
    episode['events'].append(event)
    events.append(event)


def settle(previous, sample, release):
    """Consume an exact operator release only when matching usage is restored."""
    state = copy.deepcopy(previous)
    episode = state.get('episode')
    if not episode or not episode.get('active') or not release:
        return state
    if (release.get('episodeId') != episode['id'] or release.get('accountId') != episode['accountId']
            or not release.get('evidenceReference') or sample.get('accountId') != episode['accountId']
            or sample.get('email') != episode['email']):
        return state
    paused = pause_requires_release(episode)
    if paused and release.get('holdReleased') is not True:
        return state
    rate = sample.get('rate_limit') or {}
    windows = [rate[k] for k in ('primary_window', 'secondary_window') if isinstance(rate.get(k), dict)]
    if (rate.get('allowed') is not True or not windows or
            not all(number(w.get('used_percent')) and 0 <= w['used_percent'] < 100 for w in windows)):
        return state
    episode.update(active=False, release=release, settledAt=sample['observedAt'])
    return state


def pause_requires_release(episode):
    """Unsent invalidated intents did not request a hold; attempts still may have."""
    return any(e['kind'] == 'foreman_pause_required' and (
        not e.get('invalidated') or 'foreman' in e.get('deliveries', {}))
        for e in episode['events'])


def invalidate_daybreak_pauses(episode, account, now):
    """Retain receipts while invalidating a main-only condition on a known switch."""
    changed = False
    if account['name'] == 'daybreak' and account.get('alsoCurrentMain') is False:
        for event in episode['events']:
            if (event['kind'] == 'foreman_pause_required' and
                    event.get('reason') == 'no_applicable_reset' and not event.get('invalidated')):
                event['invalidated'] = {'reason': 'daybreak_no_longer_main', 'at': now}
                changed = True
    return changed


def reset_count(sample):
    reset = sample.get('rate_limit_reset_credits') or {}
    count = reset.get('applicable_available_count')
    return count if isinstance(count, int) and not isinstance(count, bool) and count >= 0 else None


def fallback_applies(episode, policy):
    """The approved fallback applies only during an existing reset-confirmation wait."""
    return bool(episode and episode.get('active') and policy.get('pauseWhenUnmetered') is True
                and any(e['kind'] == 'reset_confirmation_required' for e in episode['events']))


def observation_failed(previous, policy):
    """Raise the fallback pause unless the episode already has a valid one."""
    state = copy.deepcopy(previous)
    episode = state.get('episode')
    events = []
    if fallback_applies(episode, policy):
        emit(episode, events, 'foreman_pause_required', 'observation_failed_during_confirmed_exhaustion')
    return state, events


def pause_due_after_failed_read(state, policy):
    """Return the pause that a failed-read poll may still deliver, or None.

    The pause's reason does not matter, but quota must be last known to be used
    up. Only recipients never attempted are due.
    """
    episode = state.get('episode')
    if not fallback_applies(episode, policy) or last_allowance(state) != 'exhausted':
        return None
    return next((e for e in episode['events'] if e['kind'] == 'foreman_pause_required'
                 and not e.get('invalidated')
                 and any(key not in e.get('deliveries', {}) for key in ('foreman', 'parent'))), None)


def exhausted(sample):
    """Only a finite core-window value at or above 100 is a zero allowance."""
    return any(isinstance(window, dict) and number(window.get('used_percent'))
               and window['used_percent'] >= 100
               for key, window in (sample.get('rate_limit') or {}).items()
               if key in ('primary_window', 'secondary_window'))


def allowance(sample):
    """Classify a reading; None means its quota value could not be read."""
    if exhausted(sample):
        return 'exhausted'
    windows = [v for k, v in (sample.get('rate_limit') or {}).items()
               if k in ('primary_window', 'secondary_window') and isinstance(v, dict)]
    readable = windows and all(number(w.get('used_percent')) and w['used_percent'] >= 0 for w in windows)
    return 'restored' if readable else None


def last_allowance(state):
    """Last readable allowance, or None.

    An exhausted reading opens every episode, so within one this is a reading
    from that episode. The record counts only if it is as recent as lastSample:
    older releases, including one restored by a rollback, update lastSample alone.
    """
    record = state.get('lastReadable')
    if record and record['asOf'] == state.get('lastReadAt'):
        return record['allowance']
    return allowance(state.get('lastSample') or {})


def readable_record(state, sample, as_of):
    """An unreadable sample keeps the last readable allowance."""
    return {'allowance': allowance(sample) or last_allowance(state), 'asOf': as_of}


def advance(previous, sample, account, *, now, policy=None):
    """Consume one fresh profile reading; emit persistent intents, never actions."""
    state = copy.deepcopy(previous)
    policy = policy or {}
    if sample.get('email') != account['email'] or sample.get('accountId') != account['accountId']:
        raise ValueError('account_mismatch')
    if state.get('accountId', account['accountId']) != account['accountId']:
        raise ValueError('state_account_mismatch')
    at_zero = exhausted(sample)
    main_scope = account['name'] == 'main' or account.get('alsoCurrentMain') is True
    state.update(accountId=account['accountId'], lastSample=sample, lastReadAt=now,
                 lastReadable=readable_record(state, sample, now))
    events = []
    episode = state.get('episode')
    if episode and episode.get('active'):
        invalidate_daybreak_pauses(episode, account, now)
        # An available blip never rearms. A deliberate, verified release is needed.
        if not at_zero:
            if allowance(sample) == 'restored':
                episode['budgetStatus'] = 'allowance_restored_pending_rearm'
                balance = decimal((sample.get('credits') or {}).get('balance'))
                if balance is not None:
                    episode['lastBalance'] = str(balance)
            else:
                episode['budgetStatus'] = 'quota_unknown_wait_blocked'
            return state, events
        count = reset_count(sample)
        pending = any(e['kind'] == 'reset_confirmation_required' for e in episode['events'])
        if not pending and count and count > 0:
            episode.update(resetCount=count, confirmationStartedAt=now)
            balance = decimal((sample.get('credits') or {}).get('balance'))
            episode.update(lastBalance=str(balance) if balance is not None else None,
                           waitingCredits='0', waitingSpendUsd='0')
            emit(episode, events, 'reset_confirmation_required')
            pending = True
        if not any(e['kind'] == 'foreman_pause_required' and not e.get('invalidated')
                   for e in episode['events']):
            if count == 0 and main_scope:
                reason = 'no_applicable_reset'
            elif pending:
                reason = wait_budget(episode, sample, previous, now, policy)
            else:
                episode['budgetStatus'] = 'no_reset_confirmation_pending'
                reason = None
            if reason:
                emit(episode, events, 'foreman_pause_required', reason)
        return state, events
    if not at_zero:
        return state, events
    count = reset_count(sample)
    episode = {'id': str(uuid.uuid4()), 'active': True, 'accountId': account['accountId'],
               'email': account['email'], 'openedAt': now, 'observedAt': sample['observedAt'],
               'resetCount': count, 'resetIdempotencyKey': str(uuid.uuid4()), 'events': []}
    state['episode'] = episode
    if count and count > 0:
        emit(episode, events, 'reset_confirmation_required')
    elif count == 0 and main_scope:
        emit(episode, events, 'foreman_pause_required', 'no_applicable_reset')
    elif count is None:
        emit(episode, events, 'reset_availability_unknown')
    if not count:
        episode['budgetStatus'] = 'no_reset_confirmation_pending'
        return state, events
    # Include debits since the preceding healthy sample to cover detection lag.
    prior_balance = decimal((previous.get('lastSample', {}).get('credits') or {}).get('balance'))
    if prior_balance is not None:
        episode['lastBalance'] = str(prior_balance)
    reason = wait_budget(episode, sample, previous, now, policy)
    if reason:
        emit(episode, events, 'foreman_pause_required', reason)
    return state, events
