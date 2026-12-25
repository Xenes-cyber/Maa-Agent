"""Export Draft 2020-12 JSON Schemas directly from the public TypedDicts."""
from types import UnionType
from typing import (
    Annotated,
    Any,
    Literal,
    NotRequired,
    Required,
    Union,
    get_args,
    get_origin,
    get_type_hints,
    is_typeddict,
)

from . import contracts as c

DRAFT = 'https://json-schema.org/draft/2020-12/schema'
INPUTS: dict[str, Any] = {
    'manifest': Annotated[list[c.StageEntry], ('minItems', 1)],
    'route': Annotated[list[c.NavigationStep], ('minItems', 1)],
    'training-plan': c.BudgetPlan | Annotated[list[c.BudgetPlan], ('minItems', 1)],
    'raise-plan': c.TrainingPlan | Annotated[list[c.TrainingPlan], ('minItems', 1)],
}
OUTPUTS: dict[str, Any] = {
    'error': c.Failure, 'observe': c.Observation, 'result': c.TaskResult, 'handoff': c.Handoff,
    'poll': c.Poll, 'daemon-status': c.DaemonStatus, 'plan-training': c.TrainingEstimate, 'intel-stage': c.StageSummary,
    'copilot-search': c.SearchSummary, 'spending-preview': c.SpendingPreview,
    'copilot-match': c.StrategyMatch, 'inspect-missing': c.InspectionBatch, 'verify-uid': c.UidVerification,
}
_PRIMITIVES = {str: 'string', int: 'integer', float: 'number', bool: 'boolean', type(None): 'null'}


def _when(key: str, value: Any, **rules: Any) -> c.Object:
    return {'if': {'required': [key], 'properties': {key: {'const': value}}}, 'then': rules}


def _constraints(shape: Any, obj: c.Object) -> None:
    """Express structural dependencies. Workflow validators retain the final say."""
    fields = obj['properties']
    if shape is c.NativeTargets:
        obj['additionalProperties'] = False
    elif shape in (c.TrainingPlan, c.BudgetPlan):
        goals = [{'required': ['level']}, {'required': ['steps'], 'properties': {'steps': {'minItems': 1}}},
                 {'required': ['native'], 'properties': {'native': {'anyOf': [
                     {'required': [key]} for key in ('elite', 'skill_level', 'skill_mastery')]}}}]
        if shape is c.BudgetPlan:
            goals.append({'required': ['modules']})
            fields['modules']['propertyNames'] = {'pattern': r'\S'}
        else:
            obj['not'] = {'required': ['modules']}
        obj['anyOf'] = goals
    elif shape is c.ImageInfo:
        obj['dependentRequired'] = {'sha256': ['omitted'], 'omitted': ['sha256']}
        obj['dependentSchemas'] = {'omission_reason': {'required': ['omitted'], 'properties': {'omitted': {'const': True}}}}
        fields['roi']['prefixItems'] = [{'minimum': 0}, {'minimum': 0}, {'minimum': 1}, {'minimum': 1}]
    elif shape is c.UidVerification:
        from .device.recognition.uid import UID_ALIAS_RE
        obj['additionalProperties'] = False
        fields['account']['not'] = {'pattern': UID_ALIAS_RE.pattern}
        for field in (fields['reason'], fields['page_states']['items'], fields['error_code'], fields['next']):
            field['not'] = {'pattern': r'[0-9](?:[\s-]*[0-9]){5}'}
        fields['roi']['prefixItems'] = [{'type': 'integer', 'minimum': low, 'maximum': high}
                                        for low, high in ((0, 1279), (0, 719), (1, 500), (1, 110))]
        obj.update(_when('status', 'matched', required=['binding_source'], properties={
            'can_write': {'const': True}, 'error_code': False, 'observed_uid_masked': {'type': 'string'},
            'expected_uid_masked': {'type': 'string'}, 'binding_source': {'enum': ['roster', 'verified_isolation']},
            'frames_checked': {'minimum': 2}, 'page_states': {'minItems': 2, 'items': {'const': 'home'}}}))
        obj['else'] = {'properties': {'can_write': {'const': False}}}
    elif shape is c.SpendingPreview:
        obj['allOf'] = [
            _when('confirmation_required', True, required=['confirmation_token', 'expires_in_seconds', 'next']),
            _when('confirmation_required', False, properties={
                'command': {'const': 'daily'}, 'confirmation_token': False, 'expires_in_seconds': False}),
            _when('command', 'daily', required=['risks']),
            _when('command', 'raise-operator', required=['estimate', 'batch']),
            _when('command', 'level-operator', required=['estimate', 'from_current']),
        ]
    elif shape is c.TrainingStep:
        obj['allOf'] = [_when('kind', kind, properties={'target': {'minimum': low, 'maximum': high}})
                        for kind, low, high in [('level', 1, 90), ('skill', 1, 7), ('module', 0, 3)]]
        obj['allOf'].append(_when('kind', 'module', required=['module']))
    elif shape is c.StageEntry:
        obj['anyOf'] = [{'required': ['file']}, {'required': ['type'], 'properties': {'type': {'const': 'story'}}}]
        obj['allOf'] = [
            _when('borrow_missing', True, properties={
                'formation': {'const': True}, 'save_auto_deploy': {'const': False}}),
            _when('sandbox', True, properties={'save_auto_deploy': {'const': False}}),
        ]
        fields['frame_interval']['anyOf'] = [{'const': 0}, {'minimum': 2}]
    elif shape is c.NavigationStep:
        obj['anyOf'] = [{'properties': {'action': {'const': 'home'}}}, {'required': ['expect_state']},
                        {'required': ['before'], 'properties': {'before': {'minItems': 1}}}]
        obj['allOf'] = [_when('action', 'clickword', required=['text'])]
        for action, low, high in [('click', 2, 2), ('swipe', 4, 5)]:
            obj['allOf'].append(_when('action', action, required=['values'],
                                      properties={'values': {'minItems': low, 'maxItems': high}}))


def _node(shape: Any) -> c.Object:
    origin, args = get_origin(shape), get_args(shape)
    if origin is Annotated:
        return {**_node(args[0]), **dict(args[1:])}
    if origin in (Required, NotRequired):
        return _node(args[0])
    if origin in (Union, UnionType):
        return {'anyOf': [_node(choice) for choice in args]}
    if origin is Literal:
        return {'enum': list(args)}
    if origin is list:
        return {'type': 'array', 'items': _node(args[0])}
    if origin is dict:
        return {'type': 'object', 'additionalProperties': _node(args[1])}
    if is_typeddict(shape):
        fields = get_type_hints(shape, include_extras=True)
        obj = {'type': 'object', 'properties': {key: _node(value) for key, value in fields.items()},
               'required': sorted(shape.__required_keys__)}
        _constraints(shape, obj)
        return obj
    if shape is Any:
        return {}
    return {'type': _PRIMITIVES[shape]}


def schema(name: str | None = None) -> c.Object:
    if name is None:
        return {'draft': DRAFT, 'inputs': sorted(INPUTS), 'outputs': sorted(OUTPUTS)}
    shapes = INPUTS | OUTPUTS
    if name not in shapes:
        raise ValueError('Unknown schema. Run maa-agent schema to list the available names')
    return {'$schema': DRAFT, 'title': name, **_node(shapes[name])}
