"""Public registration order and dispatch for the high-level CLI."""
from .command_groups import account, battle, managed, operations, ui
from .config import Settings as Settings


def add_entry_commands(sub):
    schema = sub.add_parser('schema', help='List or print a JSON Schema for a CLI input or result')
    schema.add_argument('name', nargs='?', help='Omit to list names')
    sub.add_parser('mcp', help='Serve read-only tools over stdio (requires the mcp extra)')
    operations.add_gui(sub)
    operations.add_doctor(sub)
    ui.add_observation(sub)
    battle.add_jobs(sub)
    operations.add_job_control(sub)
    battle.add_exit(sub)
    ui.add_verify(sub)
    account.add_verify_uid(sub)


def add_commands(sub):
    operations.add_runs(sub)
    account.add_daily(sub)
    battle.add_save_auto_deploy(sub)
    managed.add_commands(sub)
    battle.add_strategies(sub)
    operations.add_diagnostics(sub)
    battle.add_navigation(sub)
    operations.add_policy(sub)
    account.add_guard(sub)
    operations.add_resources(sub)
    account.add_training(sub)
    battle.add_fight(sub)
    account.add_record_operator(sub)
    operations.add_gc(sub)
    ui.add_commands(sub)


def dispatch(args):
    for group in (managed, battle, account, operations, ui):
        handled, result = group.dispatch(args)
        if handled:
            return True, result
    return False, None
