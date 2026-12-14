"""Validate advance-chain manifests and apply per-stage option precedence."""
from pathlib import Path

from ..config import read_json

STAGE_OPTIONS = ('practice_first', 'zero_ap', 'difficulty', 'formation', 'skip_story', 'timeout',
                 'activity', 'stage_id', 'reuse_practice_formation', 'frame_interval', 'navigation', 'startup', 'event')
OPT_IN_OPTIONS = ('borrow_missing', 'save_auto_deploy')


def load_entries(source, from_stage):
    # Validate the entire selected suffix before acquiring the device.
    entries = read_json(source)
    if not isinstance(entries, list) or not entries:
        raise ValueError('A chain is a nonempty array of {stage, file} entries')
    skipped = []
    if from_stage is not None:
        matches = [index for index, entry in enumerate(entries) if isinstance(entry, dict)
                   and isinstance(entry.get('stage'), str) and entry['stage'].strip().upper() == from_stage.strip().upper()]
        if len(matches) != 1:
            raise ValueError(f'--from requires one unique stage in the manifest: {from_stage}; matches={len(matches)}')
        skipped, entries = entries[:matches[0]], entries[matches[0]:]
    return entries, skipped


def validate_entry(entry, index, options):
    if not isinstance(entry, dict) or not isinstance(entry.get('stage'), str) or not entry['stage'].strip():
        raise ValueError(f'Chain entry {index} requires a stage string')
    if entry.get('type', 'battle') not in ('battle', 'story'):
        raise ValueError(f'Chain entry {index} type must be battle or story')
    if entry.get('type', 'battle') == 'battle' and (not isinstance(entry.get('file'), str) or not entry['file'].strip()):
        raise ValueError(f'Chain battle entry {index} requires a copilot file')
    for key in ('practice_first', 'zero_ap', 'formation', 'skip_story', 'reuse_practice_formation',
                'borrow_missing', 'save_auto_deploy', 'startup'):
        value = entry.get(key, options.get(key))
        if type(value) is not bool and (value is not None or key in entry and key != 'zero_ap'):
            raise ValueError(f'{key} requires a JSON boolean')
    borrow = entry.get('borrow_missing', options.get('borrow_missing', False))
    save = entry.get('save_auto_deploy', options.get('save_auto_deploy', False))
    formation = entry.get('formation', options.get('formation', True))
    if borrow and (save or not formation):
        raise ValueError('Support-assisted clearing uses automatic formation and a separate proxy-recording goal')
    if entry.get('navigation') is not None and not isinstance(entry['navigation'], str):
        raise ValueError('navigation requires a route filename')


def manifest_path(directory, value):
    path = Path(value)
    return path if path.is_absolute() else directory / path


def entry_options(entry, defaults, first, directory):
    options = dict(defaults)
    for key in STAGE_OPTIONS + OPT_IN_OPTIONS:
        if key in entry:
            options[key] = entry[key]
    for key, value in first.items():
        options.setdefault(key, value)
    if options.get('navigation'):
        options['navigation'] = manifest_path(directory, options['navigation'])
    return options
