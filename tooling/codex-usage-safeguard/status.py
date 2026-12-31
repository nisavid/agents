#!/usr/bin/env python3
"""Read local safeguard health without waking a model or contacting accounts."""
import argparse
import json
from pathlib import Path
import time

from storage import read_private, read_private_strict
from activation import delivery_status
from pause_completion import completion_status, current_pause_event


def bind_shown_stop(stop, episode, live_stop=None):
    if not isinstance(stop, dict):
        return {'status': 'unconfirmed', 'reason': 'invalid_completion_status'}
    if stop.get('status') == 'unconfirmed':
        return stop
    if (not isinstance(episode, dict) or not isinstance(episode.get('id'), str)
            or not episode['id'].strip() or stop.get('episodeId') != episode.get('id')):
        return {'status': 'unconfirmed', 'reason': 'completion_episode_changed'}
    current_pause = current_pause_event(episode)
    current_pause_id = current_pause.get('id') if current_pause else None
    if (not isinstance(current_pause_id, str) or not current_pause_id.strip()
            or stop.get('eventId') != current_pause_id):
        return {'status': 'unconfirmed', 'reason': 'completion_event_changed'}
    if live_stop is not None and stop != live_stop:
        if live_stop.get('status') == 'unconfirmed':
            return dict(live_stop)
        return {'status': 'unconfirmed', 'reason': 'completion_record_superseded'}
    return stop


def status(config_path, state_dir, now=None):
    config = read_private_strict(config_path)
    root = Path(state_dir)
    if root.resolve() != Path(config['stateDir']).resolve():
        raise ValueError('configured_state_directory_mismatch')
    health = read_private(root / 'health.json', {})
    observer_accounts = health.get('accounts') if isinstance(health, dict) else None
    episodes = {}
    for name in ('main', 'daybreak'):
        episode = read_private(root / f'{name}.json', {}).get('episode')
        shown_stop = None
        if episode:
            episodes[name] = {key: episode.get(key) for key in ('id', 'active', 'budgetStatus', 'waitingSpendUsd')}
            shown_stop = bind_shown_stop(completion_status(config, root, name), episode)
            episodes[name]['protectiveStop'] = shown_stop
            episodes[name]['deliveries'] = {event['kind']: event.get('deliveries', {}) for event in episode['events']}
        if (isinstance(observer_accounts, dict) and isinstance(observer_accounts.get(name), dict)
                and 'protectiveStop' in observer_accounts[name]):
            observer_accounts[name]['protectiveStop'] = bind_shown_stop(
                observer_accounts[name]['protectiveStop'], episode, shown_stop)
    modified = (root / 'health.json').stat().st_mtime if (root / 'health.json').exists() else 0
    age = (time.time() if now is None else now) - modified
    return {'enabledInConfig': config.get('enabled') is True, 'delivery': delivery_status(config, root),
            'observer': health,
            'observerFresh': bool(modified and 0 <= age < max(120, config['intervalSeconds'] * 3)),
            'transport': read_private(root / 'transport' / 'health.json', {'healthy': False, 'reason': 'not_started'}),
            'episodes': episodes}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', required=True); parser.add_argument('--state-dir', required=True)
    args = parser.parse_args()
    print(json.dumps(status(args.config, args.state_dir), indent=2))
