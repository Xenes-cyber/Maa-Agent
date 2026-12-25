"""Validate advance-chain manifests and apply per-stage option precedence."""
from pathlib import Path

from ..config import read_json
from ..execution.runner import validate_stall_timeout
from ..operations.policy import enforce_auto_deploy_save, enforce_potion_expiry
from .sandbox import validate_sandbox_options

STAGE_OPTIONS = ('practice_first', 'zero_ap', 'difficulty', 'formation', 'skip_story', 'timeout',
                 'activity', 'stage_id', 'reuse_practice_formation', 'frame_interval', 'navigation', 'startup', 'event',
                 'borrow_operator', 'account', 'sandbox_lv1', 'sandbox_lv2', 'sandbox_skip_scored',
                 'stall_timeout', 'potion_max_expiry_days')
OPT_IN_OPTIONS = ('borrow_missing', 'save_auto_deploy', 'sandbox', 'allow_avoid')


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
                'borrow_missing', 'save_auto_deploy', 'startup', 'sandbox', 'sandbox_skip_scored', 'allow_avoid'):
        value = entry.get(key, options.get(key))
        if type(value) is not bool and (value is not None or key in entry and key != 'zero_ap'):
            raise ValueError(f'{key} requires a JSON boolean')
    for key in ('borrow_operator', 'account'):
        value = entry.get(key, options.get(key))
        if value is not None and (not isinstance(value, str) or not value.strip()):
            raise ValueError(f'{key} requires a non-empty string')
    validate_stall_timeout(entry.get('stall_timeout', options.get('stall_timeout')))
    enforce_potion_expiry(entry.get('potion_max_expiry_days', options.get('potion_max_expiry_days')))
    borrow_op = entry.get('borrow_operator', options.get('borrow_operator'))
    borrow = bool(entry.get('borrow_missing', options.get('borrow_missing', False)) or borrow_op)
    save = entry.get('save_auto_deploy', options.get('save_auto_deploy', False))
    enforce_auto_deploy_save(bool(save))
    formation = entry.get('formation', options.get('formation', True))
    if borrow and (save or not formation):
        raise ValueError('Support-assisted clearing uses automatic formation and a separate proxy-recording goal')
    sandbox = bool(entry.get('sandbox', options.get('sandbox', False)))
    if entry.get('type') == 'story' and sandbox:
        raise ValueError('Story entries do not support sandbox simulation')
    lv1 = entry.get('sandbox_lv1', options.get('sandbox_lv1', 'auto'))
    lv2 = entry.get('sandbox_lv2', options.get('sandbox_lv2', 'auto'))
    skip_scored = entry.get('sandbox_skip_scored', options.get('sandbox_skip_scored', True))
    validate_sandbox_options(sandbox, 'auto' if lv1 is None else lv1, 'auto' if lv2 is None else lv2,
                             True if skip_scored is None else skip_scored, save_auto_deploy=bool(save))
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
