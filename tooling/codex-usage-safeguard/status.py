#!/usr/bin/env python3
"""Read local safeguard health without waking a model or contacting accounts."""
import argparse
import json
from pathlib import Path
import time

from storage import read_private, read_private_strict
from activation import delivery_status
from pause_completion import completion_status, current_pause_event


def status(config_path, state_dir, now=None):
    config = read_private_strict(config_path)
    root = Path(state_dir)
    if root.resolve() != Path(config['stateDir']).resolve():
        raise ValueError('configured_state_directory_mismatch')
    health = read_private(root / 'health.json', {})
    episodes = {}
    for name in ('main', 'daybreak'):
        episode = read_private(root / f'{name}.json', {}).get('episode')
        if episode:
            episodes[name] = {key: episode.get(key) for key in ('id', 'active', 'budgetStatus', 'waitingSpendUsd')}
            stop = completion_status(config, root, name)
            current_pause = current_pause_event(episode)
            current_pause_id = current_pause.get('id') if current_pause else None
            if stop.get('status') != 'unconfirmed':
                if (not isinstance(episode.get('id'), str) or not episode['id'].strip()
                        or stop.get('episodeId') != episode.get('id')):
                    stop = {'status': 'unconfirmed', 'reason': 'completion_episode_changed'}
                elif (not isinstance(current_pause_id, str) or not current_pause_id.strip()
                      or stop.get('eventId') != current_pause_id):
                    stop = {'status': 'unconfirmed', 'reason': 'completion_event_changed'}
            episodes[name]['protectiveStop'] = stop
            episodes[name]['deliveries'] = {event['kind']: event.get('deliveries', {}) for event in episode['events']}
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
