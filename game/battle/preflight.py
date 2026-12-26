"""Resolve a single manifest snapshot before a chain can take the device."""
from dataclasses import dataclass, field
from pathlib import Path

from ..config import read_json
from ..execution.runner import validate_frame_interval, validate_stall_timeout
from ..operations.policy import (
    check_strategy_avoid,
    enforce_auto_deploy_save,
    enforce_potion_expiry,
)
from ..operations.resources import metadata
from .copilot import (
    AmbiguousStage,
    decode_content,
    filter_avoided_groups,
    operator_specs,
    stage_ids,
    validate,
)
from .hard_stages import field_notes
from .manifest import entry_options, load_entries, manifest_path, validate_entry
from .sandbox import validate_sandbox_options


@dataclass
class StagePlan:
    index: int
    code: str
    options: dict
    path: Path | None
    kind: str
    document: dict | None = None
    issues: list = field(default_factory=list)

    def issue(self, code, message, remedy):
        self.issues.append({'code': code, 'message': str(message), 'next': remedy})

    @property
    def status(self):
        if any(item['code'] != 'ambiguous_stage' for item in self.issues):
            return 'blocked'
        if self.issues:
            return 'needs_confirmation'
        return 'story' if self.path is None else 'ready'

    def summary(self):
        notes = field_notes(self.code)
        return {'index': self.index, 'stage': self.code, 'type': self.kind,
                **({'field_notes': notes} if notes else {}),
                'difficulty': self.options.get('difficulty', 'standard'), 'status': self.status,
                'stage_id': self.document['stage_name'] if self.document else None, 'issues': self.issues}


@dataclass
class ChainPlan:
    stages: list[StagePlan]
    scope: dict

    def report(self):
        valid = all(stage.status in ('ready', 'story') for stage in self.stages)
        return {'valid': valid, 'device_access': False, 'stages': [stage.summary() for stage in self.stages],
                **self.scope, **({} if valid else {'error_code': 'chain_preflight'})}


def _check_options(stage):
    options = stage.options
    try:
        if options.get('difficulty', 'standard') not in ('standard', 'adverse'):
            raise ValueError('difficulty must be standard or adverse')
        timeout = options.get('timeout', 2400)
        if type(timeout) is not int or timeout <= 0:
            raise ValueError('timeout must be a positive integer')
        interval = options.get('frame_interval', 0)
        if type(interval) not in (int, float):
            raise ValueError('frame_interval must be numeric')
        validate_frame_interval(interval)
        validate_stall_timeout(options.get('stall_timeout'))
        enforce_potion_expiry(options.get('potion_max_expiry_days'))
        enforce_auto_deploy_save(bool(options.get('save_auto_deploy', False)))
        for key in ('activity', 'stage_id', 'event', 'borrow_operator', 'account'):
            if options.get(key) is not None and (not isinstance(options[key], str) or (key in ('borrow_operator', 'account') and not options[key].strip())):
                raise ValueError(f'{key} requires text')
        validate_sandbox_options(
            bool(options.get('sandbox', False)),
            options.get('sandbox_lv1', 'auto'),
            options.get('sandbox_lv2', 'auto'),
            options.get('sandbox_skip_scored', True),
            save_auto_deploy=bool(options.get('save_auto_deploy', False)),
        )
    except (ValueError, TypeError, OverflowError) as error:
        stage.issue('invalid_options', error, 'check_manifest_options')
    if options.get('navigation'):
        from .navigation import read_route
        try:
            if options.get('event'):
                raise ValueError('Choose an event-name navigator or an inspected route')
            read_route(options['navigation'])
        except (OSError, ValueError, TypeError, OverflowError) as error:
            stage.issue('invalid_navigation', error, 'check_navigation_route')


def _check_battle(stage, maps, resource_error):
    try:
        stage.document = decode_content({'content': validate(read_json(stage.path))})
    except FileNotFoundError as error:
        stage.issue('missing_copilot', error, 'check_manifest_file')
    except (OSError, ValueError, TypeError) as error:
        stage.issue('invalid_copilot', error, 'check_copilot')
    borrow_op = stage.options.get('borrow_operator')
    borrow_target = borrow_op.strip() if isinstance(borrow_op, str) else None
    if stage.document and borrow_target and not any(
            spec.get('name') == borrow_target for spec in operator_specs(stage.document)):
        stage.issue('invalid_options', f'Borrowed operator {borrow_target} is not declared in this strategy',
                    'check_manifest_options')
    if stage.document and stage.options.get('allow_avoid') is not True:
        avoid_report = check_strategy_avoid(stage.document, borrow_operator=borrow_target or None)
        if not avoid_report['allowed']:
            violations = (avoid_report['blocked_borrow_operator'] or avoid_report['blocked_fixed_operators']
                          or avoid_report['blocked_groups'])
            stage.issue('policy_avoid_operator',
                        f"Strategy uses policy-avoided operators: {violations}",
                        'adapt_strategy_or_allow_avoid')
        else:
            filter_avoided_groups(stage.document, avoid_report)
    if not maps:
        stage.issue('map_index_unavailable', resource_error or 'Map index is missing or empty', 'check_or_sync_resources')
        return
    if any(item['code'] == 'invalid_options' for item in stage.issues):
        return
    selection = {key: stage.options.get(key) for key in ('activity', 'stage_id', 'difficulty')}
    sandbox = bool(stage.options.get('sandbox')) or bool(stage.document and str(stage.document.get('stage_name', '')).endswith('#s'))
    try:
        candidates = stage_ids(None, stage.code, maps=maps, sandbox=sandbox, **selection)
    except AmbiguousStage as error:
        candidates = error.candidates
        stage.issue('ambiguous_stage', error, 'select_activity_or_stage_id')
    except ValueError as error:
        stage.issue('stage_unavailable', error, 'check_selection_or_sync_resources')
        return
    if stage.document and stage.document['stage_name'] not in candidates:
        stage.issue('stage_mismatch', f"Copilot {stage.document['stage_name']} does not match {sorted(candidates)}",
                    'select_matching_copilot')


def prepare_chain(settings, manifest, from_stage, options, *, collect_invalid=False):
    source = Path(manifest).resolve()
    entries, skipped = load_entries(source, from_stage)
    scope = {}
    if from_stage is not None:
        scope = {'from_stage': entries[0]['stage'], 'completion_scope': 'selected_manifest_suffix',
                 'skipped_stages': [entry.get('stage') for entry in skipped if isinstance(entry, dict)]}
    defaults = options.copy()
    first = {key: defaults.pop(key, None) for key in ('navigation', 'startup', 'event')}
    stages = []
    maps, resource_error = None, None
    for offset, entry in enumerate(entries):
        index = len(skipped) + offset + 1
        try:
            validate_entry(entry, index, options)
        except ValueError as error:
            if not collect_invalid:
                raise
            code = entry.get('stage') if isinstance(entry, dict) else None
            stage = StagePlan(index, code if isinstance(code, str) else '', {}, None, 'invalid')
            stage.issue('invalid_entry', error, 'check_manifest_entry')
            stages.append(stage)
            continue
        effective = entry_options(entry, defaults, first if not offset else {}, source.parent)
        story = entry.get('type') == 'story'
        path = None if story else manifest_path(source.parent, entry['file'])
        stage = StagePlan(index, entry['stage'], effective, path, entry.get('type', 'battle'))
        stages.append(stage)
        _check_options(stage)
        if story:
            effective['timeout'] = entry.get('timeout', 120)
            continue
        if maps is None:
            try:
                maps = metadata(settings)
            except (OSError, ValueError) as error:
                maps, resource_error = [], str(error)
        _check_battle(stage, maps, resource_error)
    return ChainPlan(stages, scope)
