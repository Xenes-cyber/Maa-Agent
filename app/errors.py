"""Stable CLI exit meanings while keeping game outcomes separate from queries."""
from subprocess import TimeoutExpired


class InterventionRequired(ValueError):
    code, exit_status = 'intervention_required', 3


class NotFound(ValueError):
    code, exit_status = 'not_found', 2


class PendingOperation(TimeoutError):
    """Completion is uncertain. Observe before retrying an input."""
    code, exit_status = 'intervention_required', 3


def error_code(error):
    if isinstance(error, (InterventionRequired, NotFound, PendingOperation)):
        return error.code, error.exit_status
    if isinstance(error, FileNotFoundError):
        return 'not_found', 2
    lowered = str(error).lower()
    if isinstance(error, (TimeoutError, TimeoutExpired)):
        if lowered.startswith(('daemon_stop_pending', 'executor_stop_not_verified')):
            return 'intervention_required', 3
        return 'timeout', 1
    if 'device_busy' in lowered:
        return 'device_busy', 4
    if 'upstream_format' in lowered:
        return 'upstream_format', 5
    if lowered.startswith('not_found:'):
        return 'not_found', 2
    if any(word in lowered for word in ('currency_', 'unknown_page', 'not_verified', 'precondition_failed',
                                       'resume_required', 'settlement_context_required', 'story_waiting_for_user', 'auto_deploy_save_waiting_for_user', 'battle_active', 'battle_context_required', 'ambiguous stage', 'special_training_required', 'no_progress', 'theme_entry_blocked')):
        return 'intervention_required', 3
    if isinstance(error, (OSError, ImportError)) or any(word in lowered for word in
            ('game_data_missing', 'not found:', 'core_dir', 'resource load failed', 'adb connection failed',
             'maa_agent_profile', 'profile not', 'configure', 'configuration')):
        return 'environment', 5
    if isinstance(error, (ValueError, TypeError)):
        return 'bad_arguments', 2
    return 'execution_failed', 1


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


def result_exit(result, command, operation=None):
    if command in ('poll', 'why', 'review-battle-frames', 'observe', 'verify', 'runs') \
            or command == 'daemon' and operation in ('status', 'list'):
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
    if result.get('game_result') in ('failed', 'partial_clear'):
        if command == 'roguelike' and result.get('executor') == 'completed':
            return 0
        result.setdefault('error_code', 'execution_failed')
        return 1
    if result.get('error') or result.get('executor') in ('failed', 'cancelled', 'timed_out', 'error', 'stalled'):
        code, status = error_code(RuntimeError(str(result.get('error', 'execution_failed'))))
        result.setdefault('error_code', code)
        return status
    return 0
