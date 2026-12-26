"""Player hard-constraint policy enforcement and optional harness approval export."""
import json
import os
import sys
import tomllib
from pathlib import Path
from typing import Any

from .. import config
from ..config import option, read_json, write_json
from ..errors import ConfigurationError

# Each prefix is scoped to its actual effects; shell and raw UI retain approval.
COMMANDS = {
    'allow': [
        ('schema',), ('observe',), ('verify',), ('verify-uid',), ('poll',), ('runs',), ('why',), ('review-battle-frames',),
        ('cancel',), ('daemon', 'stop'), ('daemon', 'list'), ('daemon', 'status'), ('support-bundle',),
        ('doctor',), ('copilot', 'search'), ('copilot', 'lint'), ('copilot', 'fetch'),
        ('copilot', 'adapt'), ('copilot', 'strip'), ('guard', 'status'), ('ui', 'shot'), ('ui', 'wait-state'),
        ('intel', 'stage'), ('intel', 'sync'), ('plan-training',), ('policy', 'show'), ('policy', 'check'),
    ],
    'prompt': [
        ('mcp',), ('setup',), ('install-skills',), ('daily',), ('fight',), ('farm',), ('sync-account',), ('home',), ('stage',),
        ('reclamation',), ('sss',), ('save-auto-deploy',), ('runs', 'archive'), ('ui', 'click'), ('ui', 'clickword'),
        ('ui', 'swipe'), ('ui', 'batch'), ('ui', 'session'), ('raise-operator',), ('record-operator',),
        ('inspect-missing',), ('copilot', 'match'), ('policy', 'export'), ('policy', 'set'),
        ('inspect-operator',), ('navigate',), ('resume',), ('exit-battle',), ('gc',), ('sync-resources',),
        ('guard', 'record'), ('guard', 'acknowledge'), ('guard', 'check'), ('advance-stage',),
        ('advance-chain',), ('run-copilot',), ('annihilation',), ('roguelike',), ('daemon', 'start'),
        ('level-operator',), ('recover',), ('boss-override',), ('tap',), ('swipe',),
    ],
}

AUTO_DEPLOY_SAVE_MODES = ('prompt', 'deny', 'allow')
DEFAULT_POLICY: dict[str, Any] = {
    'allow_originite_prime': False,
    'auto_deploy_save': 'prompt',
    'max_potion_expiry_days': None,
    'avoid_operators': [],
    'sanity_reminder_threshold': 180,
    'high_pressure_min_elite': 2,
    'high_pressure_min_level': 60,
}


def policy_path() -> Path:
    configured = os.environ.get('MAA_AGENT_POLICY_FILE') or option('MAA_AGENT_POLICY_FILE')
    if configured:
        return config.project_path(configured)
    return (config.ROOT / 'config/policy.toml').resolve()


def parse_operator_names(values: str | list[str] | tuple[str, ...] | None) -> list[str]:
    if values is None:
        return []
    items = [values] if isinstance(values, str) else list(values)
    names: list[str] = []
    for raw in items:
        if not isinstance(raw, str):
            raise ValueError('Operator names require strings')
        for part in raw.replace('，', ',').split(','):
            cleaned = part.strip()
            if cleaned and cleaned not in names:
                names.append(cleaned)
    return names


def _validate_policy(raw: dict[str, Any], source: str) -> dict[str, Any]:
    merged = {**DEFAULT_POLICY, 'avoid_operators': list(DEFAULT_POLICY['avoid_operators'])}
    unknown = set(raw) - set(DEFAULT_POLICY)
    if unknown:
        raise ConfigurationError(f'Unknown policy fields in {source}: {", ".join(sorted(unknown))}')
    if 'allow_originite_prime' in raw and raw['allow_originite_prime'] is not False:
        raise ConfigurationError(
            'policy_violation: allow_originite_prime cannot be enabled; Originite Prime is permanently locked to 0'
        )
    if 'auto_deploy_save' in raw:
        mode = raw['auto_deploy_save']
        if mode not in AUTO_DEPLOY_SAVE_MODES:
            raise ConfigurationError(f'policy auto_deploy_save must be one of {", ".join(AUTO_DEPLOY_SAVE_MODES)}')
        merged['auto_deploy_save'] = mode
    if 'max_potion_expiry_days' in raw and raw['max_potion_expiry_days'] is not None:
        days = raw['max_potion_expiry_days']
        if type(days) is not int or not 0 <= days <= 30:
            raise ConfigurationError('policy max_potion_expiry_days requires an integer between 0 and 30')
        merged['max_potion_expiry_days'] = days
    if 'avoid_operators' in raw:
        avoid = raw['avoid_operators']
        if not isinstance(avoid, list) or any(not isinstance(item, str) or not item.strip() for item in avoid):
            raise ConfigurationError('policy avoid_operators requires a list of non-empty operator names')
        merged['avoid_operators'] = parse_operator_names(avoid)
    if 'sanity_reminder_threshold' in raw:
        threshold = raw['sanity_reminder_threshold']
        if threshold is not None and (type(threshold) is not int or threshold < 0):
            raise ConfigurationError('policy sanity_reminder_threshold requires a nonnegative integer')
        merged['sanity_reminder_threshold'] = threshold
    if 'high_pressure_min_elite' in raw:
        elite = raw['high_pressure_min_elite']
        if type(elite) is not int or not 0 <= elite <= 2:
            raise ConfigurationError('policy high_pressure_min_elite requires 0, 1 or 2')
        merged['high_pressure_min_elite'] = elite
    if 'high_pressure_min_level' in raw:
        level = raw['high_pressure_min_level']
        if type(level) is not int or not 1 <= level <= 90:
            raise ConfigurationError('policy high_pressure_min_level requires an integer between 1 and 90')
        merged['high_pressure_min_level'] = level
    return merged


def load_policy() -> dict[str, Any]:
    combined: dict[str, Any] = {}
    sources: list[str] = []
    agent_settings = Path(os.environ.get('MAA_AGENT_SETTINGS', config.ROOT / 'config/agent.toml'))
    if agent_settings.is_file():
        parsed = tomllib.loads(agent_settings.read_text(encoding='utf-8-sig'))
        if isinstance(parsed.get('policy'), dict):
            combined.update(parsed['policy'])
            sources.append(str(agent_settings.resolve()))
    target = policy_path()
    if target.is_file():
        parsed = tomllib.loads(target.read_text(encoding='utf-8-sig'))
        table = parsed['policy'] if isinstance(parsed.get('policy'), dict) and set(parsed) == {'policy'} else parsed
        if not isinstance(table, dict):
            raise ConfigurationError(f'Invalid policy file: {target}')
        combined.update(table)
        sources.append(str(target))
    validated = _validate_policy(combined, ', '.join(sources) or 'defaults')
    return {
        **validated,
        'policy_file': str(target),
        'configured': bool(sources),
        'sources': sources,
    }


def _render_toml(policy_data: dict[str, Any]) -> str:
    lines = [
        '# Maa-Agent player hard constraints (enforced at CLI and workflow boundaries).',
        'allow_originite_prime = false',
        f'auto_deploy_save = {json.dumps(policy_data["auto_deploy_save"])}',
    ]
    if policy_data.get('max_potion_expiry_days') is not None:
        lines.append(f'max_potion_expiry_days = {policy_data["max_potion_expiry_days"]}')
    avoid_json = ', '.join(json.dumps(name, ensure_ascii=False) for name in policy_data.get('avoid_operators', []))
    lines.append(f'avoid_operators = [{avoid_json}]')
    if policy_data.get('sanity_reminder_threshold') is not None:
        lines.append(f'sanity_reminder_threshold = {policy_data["sanity_reminder_threshold"]}')
    lines.append(f'high_pressure_min_elite = {policy_data["high_pressure_min_elite"]}')
    lines.append(f'high_pressure_min_level = {policy_data["high_pressure_min_level"]}')
    return '\n'.join(lines) + '\n'


def update_policy(
    *,
    auto_deploy_save: str | None = None,
    max_potion_expiry_days: int | None = None,
    avoid: list[str] | None = None,
    clear_avoid: bool = False,
    sanity_reminder_threshold: int | None = None,
    high_pressure_min_elite: int | None = None,
    high_pressure_min_level: int | None = None,
) -> dict[str, Any]:
    current = {k: load_policy()[k] for k in DEFAULT_POLICY}
    if auto_deploy_save is not None:
        current['auto_deploy_save'] = auto_deploy_save
    if max_potion_expiry_days is not None:
        current['max_potion_expiry_days'] = max_potion_expiry_days
    if clear_avoid:
        current['avoid_operators'] = []
    if avoid:
        current['avoid_operators'] = parse_operator_names([*current['avoid_operators'], *avoid])
    if sanity_reminder_threshold is not None:
        current['sanity_reminder_threshold'] = sanity_reminder_threshold
    if high_pressure_min_elite is not None:
        current['high_pressure_min_elite'] = high_pressure_min_elite
    if high_pressure_min_level is not None:
        current['high_pressure_min_level'] = high_pressure_min_level
    validated = _validate_policy(current, 'policy set')
    target = policy_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(_render_toml(validated), encoding='utf-8')
    return load_policy()


def enforce_auto_deploy_save(requested_save: bool) -> str:
    policy = load_policy()
    mode = policy['auto_deploy_save']
    if requested_save and mode == 'deny':
        raise ValueError('policy_blocked: auto_deploy_save is set to deny in player policy')
    return mode


def enforce_potion_expiry(requested_days: int | None) -> int | None:
    policy = load_policy()
    if requested_days is None:
        return None
    if type(requested_days) is not int or isinstance(requested_days, bool) or not 1 <= requested_days <= 30:
        raise ValueError('--potion-max-expiry-days requires an integer between 1 and 30')
    ceiling = policy.get('max_potion_expiry_days')
    if ceiling == 0:
        raise ValueError('policy_blocked: sanity potion consumption is disabled by policy (max_potion_expiry_days=0)')
    if type(ceiling) is int and requested_days > ceiling:
        raise ValueError(
            f'policy_blocked: requested --potion-max-expiry-days {requested_days} exceeds policy max_potion_expiry_days={ceiling}'
        )
    return requested_days


def check_strategy_avoid(document: dict[str, Any], extra_avoid: list[str] | tuple[str, ...] = (), *,
                         borrow_operator: str | None = None) -> dict[str, Any]:
    policy = load_policy()
    avoid_set = set(policy['avoid_operators']) | set(parse_operator_names(list(extra_avoid)))
    if borrow_operator is not None:
        if not isinstance(borrow_operator, str) or not borrow_operator.strip():
            raise ValueError('borrow_operator requires a non-empty operator name')
        borrow_operator = borrow_operator.strip()
    blocked_borrow = borrow_operator if borrow_operator in avoid_set else None
    fixed_hits = [name for name in _operator_names(document) if name in avoid_set]
    blocked_groups = []
    filtered_groups = []
    for group in document.get('groups') or []:
        if not isinstance(group, dict):
            continue
        members = _operator_names(group)
        avoided_members = [m for m in members if m in avoid_set]
        if avoided_members:
            if len(avoided_members) == len(members):
                blocked_groups.append({'group': group.get('name'), 'members': members})
            else:
                filtered_groups.append({'group': group.get('name'), 'avoided': avoided_members,
                                        'remaining': [m for m in members if m not in avoid_set]})
    return {
        'avoid_operators': sorted(avoid_set),
        'blocked_fixed_operators': fixed_hits,
        'blocked_borrow_operator': blocked_borrow,
        'blocked_groups': blocked_groups,
        'filtered_groups': filtered_groups,
        'allowed': not fixed_hits and not blocked_groups and not blocked_borrow,
    }


def _operator_names(container: dict[str, Any]) -> list[str]:
    return [op['name'].strip() for op in container.get('opers') or []
            if isinstance(op, dict) and isinstance(op.get('name'), str) and op['name'].strip()]


def enforce_strategy_policy(document: dict[str, Any], *, allow_avoid: bool = False,
                            borrow_operator: str | None = None,
                            extra_avoid: list[str] | tuple[str, ...] = ()) -> dict[str, Any]:
    report = check_strategy_avoid(document, extra_avoid=extra_avoid, borrow_operator=borrow_operator)
    if not allow_avoid and not report['allowed']:
        reasons = []
        if report['blocked_fixed_operators']:
            reasons.append(f"fixed operators {report['blocked_fixed_operators']}")
        if report['blocked_borrow_operator']:
            reasons.append(f"borrowed operator {report['blocked_borrow_operator']}")
        if report['blocked_groups']:
            reasons.append(f"groups with only avoided operators {[g['group'] for g in report['blocked_groups']]}")
        raise ValueError(f"policy_blocked: strategy uses avoided {', '.join(reasons)}; "
                         'choose/adapt another strategy or pass --allow-avoid')
    return report


def check_policy(strategy_file: Path | None = None) -> dict[str, Any]:
    current = load_policy()
    result: dict[str, Any] = {'valid': True, 'policy': current, 'game_input': False}
    if strategy_file is not None:
        from ..battle.copilot import validate
        doc = validate(read_json(strategy_file))
        strategy_report = check_strategy_avoid(doc)
        result['strategy_check'] = {'file': str(Path(strategy_file).resolve()), **strategy_report}
        result['valid'] = strategy_report['allowed']
    return result


def attach_policy_reminders(observation: dict[str, Any]) -> dict[str, Any]:
    sanity = observation.get('sanity')
    if type(sanity) is not int:
        return observation
    try:
        policy = load_policy()
    except ConfigurationError:
        return observation
    threshold = policy.get('sanity_reminder_threshold')
    if type(threshold) is int and threshold > 0 and sanity >= threshold:
        reminders = list(observation.get('policy_reminders') or [])
        if not any(item.get('kind') == 'high_sanity_training_or_farming' for item in reminders):
            reminders.append({
                'kind': 'high_sanity_training_or_farming',
                'sanity': sanity,
                'threshold': threshold,
                'message': f'当前理智 {sanity} >= {threshold}，可按计划推进关卡、刷取养成材料或安排干员专精/训练。',
            })
            observation['policy_reminders'] = reminders
    return observation


def export(directory):
    directory = Path(directory).expanduser().resolve()
    claude: dict[str, dict[str, list[str]]] = {'permissions': {'allow': [], 'ask': []}}
    codex = ['# Generated by maa_agent.policy; review before installing into a harness.']
    programs: list[tuple[str, ...]] = [
        ('maa-agent',), ('maa-agent.exe',), ('python', '-m', 'maa_agent'),
        ('scripts/maa-agent.cmd',), ('scripts\\maa-agent.cmd',),
        ('./scripts/maa-agent.cmd',), ('.\\scripts\\maa-agent.cmd',),
        ('.venv/Scripts/python.exe', '-m', 'maa_agent'), ('.venv\\Scripts\\python.exe', '-m', 'maa_agent'),
    ]
    interpreters = [config.ROOT / '.venv/Scripts/python.exe']
    if sys.executable:
        current = Path(sys.executable)
        interpreters.extend((current.absolute(), current.resolve()))
    spellings = (name for path in interpreters for name in (str(path), path.as_posix()))
    for spelling in dict.fromkeys(spellings):
        programs.append((spelling, '-m', 'maa_agent'))
    for decision, prefixes in COMMANDS.items():
        for program in programs:
            for prefix in prefixes:
                command = (*program, *prefix)
                rendered = ' '.join(f'"{arg}"' if ' ' in arg else arg for arg in command)
                for shell in ('Bash', 'PowerShell'):
                    for tail in ('', ' *'):
                        claude['permissions']['allow' if decision == 'allow' else 'ask'].append(
                            shell + '(' + rendered + tail + ')')
                codex.append(f'prefix_rule(pattern={json.dumps(command)}, decision={json.dumps(decision)})')
    claude_path = directory / '.claude/settings.json'
    codex_path = directory / '.codex/rules/maa-agent.rules'
    for path in (claude_path, codex_path):
        if path.exists():
            raise ValueError('Choose a fresh export directory to preserve existing harness settings')
    write_json(claude_path, claude)
    codex_path.parent.mkdir(parents=True, exist_ok=True)
    codex_path.write_text('\n'.join(codex) + '\n', encoding='utf-8')
    return {'files': [str(claude_path), str(codex_path)], 'installed': False,
            'scope': 'Terminal approval preferences; game/resource authorization still follows the user task',
            'windows_shell': 'Host shell parsing determines executable-prefix matching; inspect the harness approval display'}
