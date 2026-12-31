"""Stable CLI exit meanings while keeping game outcomes separate from queries."""
import re
from subprocess import TimeoutExpired

_UID_MASKED = re.compile(r'^[1-9][0-9]\*{4}[0-9]{2}$')
_UID_ALIAS = re.compile(
    r'^\s*[0-9](?:[\s-]*[0-9]){5,15}\s*$'
    r'|(?:^|[\W_])[Uu]?[Ii][Dd][\s_:：-]*[0-9](?:[\s_-]*[0-9]){5,15}(?![0-9])'
)
_UID_SIX_DIGITS = re.compile(r'[0-9](?:[\s-]*[0-9]){5}')
_UID_VERIFIED_KEYS = frozenset({
    'account', 'status', 'can_write', 'reason', 'page_states',
    'observed_uid_masked', 'expected_uid_masked', 'frames_checked',
    'roi', 'game_input', 'binding_source', 'next',
})


class CommandError(ValueError):
    code, exit_status = 'bad_arguments', 2


class InterventionRequired(CommandError):
    code, exit_status = 'intervention_required', 3


class ApprovalRequired(InterventionRequired):
    """A spending action needs an approved, current preview."""


class NotFound(CommandError):
    code, exit_status = 'not_found', 2


class UpstreamFormat(CommandError):
    code, exit_status = 'upstream_format', 5


class ConfigurationError(CommandError):
    code, exit_status = 'environment', 5


class EnvironmentFailure(RuntimeError):
    code, exit_status = 'environment', 5


class PendingOperation(TimeoutError):
    """Completion is uncertain. Observe before retrying an input."""
    code, exit_status = 'intervention_required', 3


_INTERVENTIONS = {
    'currency_guard_stopped', 'currency_evidence_required', 'unknown_page', 'not_verified',
    'precondition_failed', 'resume_required', 'settlement_context_required', 'story_waiting_for_user',
    'auto_deploy_save_waiting_for_user', 'battle_active', 'battle_context_required', 'stage_selection',
    'special_training_required', 'no_progress', 'theme_entry_blocked', 'identity_not_verified',
}
_EXIT_CODES = {cls.code: cls.exit_status for cls in (
    CommandError, InterventionRequired, NotFound, UpstreamFormat, ConfigurationError)}
_EXIT_CODES.update(device_busy=4, currency_guard_stopped=3, no_progress=3, timeout=1, execution_failed=1)


def _legacy_category(message):
    """Compatibility for records and workers that only carry a message."""
    prefix = message.strip().lower().partition(':')[0]
    if prefix in ('device_busy', 'upstream_format', 'not_found'):
        return prefix
    if (prefix in _INTERVENTIONS or prefix.isidentifier() and prefix.endswith('_not_verified')
            or prefix.startswith('ambiguous stage ')):
        return 'intervention_required'
    if prefix in ('game_data_missing', 'adb not found', 'maa cli not found', 'maa profile not found',
                  'maacore resource load failed', 'maacore adb connection failed') or prefix.startswith(
            ('maa cli not found;', 'set core_dir in ', 'maa_agent_profile must be ')):
        return 'environment'
    return None


def error_code(error):
    if isinstance(error, (CommandError, EnvironmentFailure, PendingOperation)):
        return error.code, error.exit_status
    if isinstance(error, FileNotFoundError):
        return 'not_found', 2
    if isinstance(error, (TimeoutError, TimeoutExpired)):
        if str(error).lower().partition(':')[0] in ('daemon_stop_pending', 'executor_stop_not_verified'):
            return 'intervention_required', 3
        return 'timeout', 1
    if isinstance(error, (OSError, ImportError)):
        return 'environment', 5
    if code := _legacy_category(str(error)):
        return code, _EXIT_CODES[code]
    if isinstance(error, (ValueError, TypeError)):
        return 'bad_arguments', 2
    return 'execution_failed', 1


def task_error(error: Exception) -> dict[str, str]:
    """Preserve the category while the original exception type is available."""
    return {'error': str(error), 'error_code': error_code(error)[0]}


def saved_error_code(result):
    """Recover a task's failure category without changing its query or game outcome."""
    native = result.get('native')
    code = result.get('error_code') or (native.get('error_code') if isinstance(native, dict) else None)
    if code:
        return code if isinstance(code, str) else None
    if result.get('executor') == 'timed_out':
        return 'timeout'
    message = result.get('error')
    if not isinstance(message, str) or not message.strip():
        return None
    # Older workers saved only str(exception). Match the task's own prefixes,
    # never arbitrary occurrences of "timeout" in a filename or OCR text.
    prefix = message.strip().lower().partition(':')[0]
    if prefix.startswith('framework operation timed out') or prefix in ('daemon_stop_pending', 'executor_stop_not_verified'):
        return 'intervention_required'
    if (prefix in ('timeout', 'timed_out', 'timed out', 'ra-1 navigation timeout', 'ra-1 task timeout')
            or prefix.startswith('file lock wait exceeded ') or (prefix.endswith('_timeout') and prefix.isidentifier())):
        return 'timeout'
    return error_code(RuntimeError(message))[0]


def uid_verified(result):
    if not isinstance(result, dict) or not (set(result) <= _UID_VERIFIED_KEYS):
        return False
    frames, states = result.get('frames_checked'), result.get('page_states')
    observed, expected = result.get('observed_uid_masked'), result.get('expected_uid_masked')
    account, reason, roi = result.get('account'), result.get('reason'), result.get('roi')
    valid_roi = (isinstance(roi, (list, tuple)) and len(roi) == 4 and all(type(n) is int for n in roi)
                 and 0 < roi[2] <= 500 and 0 < roi[3] <= 110
                 and 0 <= roi[0] <= 1280 - roi[2] and 0 <= roi[1] <= 720 - roi[3])
    valid_next = ('next' not in result
                  or (isinstance(result['next'], str) and not _UID_SIX_DIGITS.search(result['next'])))
    return (isinstance(account, str) and bool(account.strip()) and not _UID_ALIAS.search(account)
            and isinstance(reason, str) and bool(reason.strip()) and not _UID_SIX_DIGITS.search(reason)
            and valid_roi and valid_next
            and result.get('status') == 'matched' and result.get('can_write') is True
            and result.get('game_input') is False
            and isinstance(observed, str) and bool(_UID_MASKED.fullmatch(observed))
            and isinstance(expected, str) and bool(_UID_MASKED.fullmatch(expected))
            and observed == expected
            and result.get('binding_source') in ('roster', 'verified_isolation')
            and type(frames) is int and frames >= 2
            and isinstance(states, list) and len(states) >= 2 and all(state == 'home' for state in states))


def result_exit(result, command, operation=None):
    if command == 'verify-uid':
        if uid_verified(result):
            return 0
        if not result.get('error_code'):
            result['error_code'] = 'intervention_required'
        return 3
    if command in ('poll', 'why', 'review-battle-frames', 'observe', 'verify', 'runs') \
            or command == 'daemon' and operation in ('status', 'list'):
        return 0
    if command == 'cancel' and 'exit_verified' in result:
        if not result.get('error') and result.get('exit_verified') is True and (
                'stage' not in result or result['stage'].get('stage_verified') is True):
            return 0
        result.setdefault('error_code', 'intervention_required')
        return 3
    if command == 'cancel' and result.get('executor') == 'cancelled' and not result.get('error'):
        return 0
    if command == 'daemon' and operation == 'stop' and not result.get('error') and (
            result.get('scheduler_removed') is True or result.get('stop_after_current') in ('armed', 'already_stopped')
            or result.get('stop_after_battle') in ('armed', 'already_stopped')):
        return 0
    if command == 'exit-battle' and not result.get('error'):
        # executor describes the previous run; the current goal is the observed exit and optional reopen.
        if result.get('exit_verified') is True and ('stage' not in result or result['stage'].get('stage_verified') is True):
            return 0
        result.setdefault('error_code', 'intervention_required')
        return 3
    if result.get('goal_status') == 'theme_entry_blocked':
        result.setdefault('error_code', 'intervention_required')
        return 3
    if command == 'doctor' and result.get('ok') is False:
        result.setdefault('error_code', 'environment')
        return 1
    if result.get('executor') == 'timed_out':
        result.setdefault('error_code', 'timeout')
        return 1
    if result.get('valid') is False:
        result.setdefault('error_code', 'invalid_copilot')
        return 2
    if command == 'copilot' and operation == 'match' and saved_error_code(result) == 'intervention_required':
        result.setdefault('error_code', 'intervention_required')
        return 3
    # An investment exit can report a lost game. Preserve the executor's own
    # outcome, including any subsequent recovery or handoff error.
    if (result.get('game_result') in ('failed', 'partial_clear')
            and not (command == 'roguelike' and result.get('executor'))):
        result.setdefault('error_code', 'execution_failed')
        return 1
    if result.get('error') or result.get('executor') in ('failed', 'cancelled', 'timed_out', 'error', 'stalled'):
        code = saved_error_code(result) or 'execution_failed'
        result.setdefault('error_code', code)
        return _EXIT_CODES.get(code, 1)
    return 0
