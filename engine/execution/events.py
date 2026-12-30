"""Native completion facts survive truncation of the diagnostic event stream."""
import json

from ..contracts import CoreExecution, Object


def completion_events(execution: CoreExecution) -> list[Object]:
    """An empty completion list is authoritative. Only legacy runs need the fallback."""
    return execution.get('completion_events', execution.get('events', []))


def append_diagnostic(events, event):
    # Keep the same bounded tail during live callbacks and rotated log replay.
    events.append(event)
    if len(events) > 4096:
        del events[:1024]


def completion_event(event):
    body = event.get('body', {})
    task = str(body.get('details', {}).get('task', '')).rsplit('@', 1)[-1]
    return ((body.get('what') in ('OperBoxInfo', 'DepotInfo') and body.get('details', {}).get('done') is True)
            or body.get('what') in ('OperProgressDetail', 'StageDrops', 'FightTimes', 'SanityBeforeStage', 'RoguelikeSettlement',
                                   'RoguelikeCombatEnd', 'MonthlySquadCompleted', 'DeepExplorationCompleted',
                                   'RoguelikeInvestment', 'RoguelikeInvestmentReachLimit', 'RoguelikeInvestmentReachFull')
            or event.get('message') == 20002 and task == 'RA1-FinishConstruction'
            or event.get('message') == 20001 and task in ('GamePass', 'MissionFailedFlag2')
            or event.get('message') in (0, 1, 10000, 10002))


def retain_completion(result):
    events = result.pop('events', [])
    result.setdefault('event_count', len(events))
    if 'completion_events' not in result:
        result['completion_events'] = [event for event in events if completion_event(event)]


def restore_events(result, folder, *, partial):
    result['events'] = []
    recover_completion = 'completion_events' not in result
    logged_completion = []
    segments = sorted(folder.glob('events.*.jsonl'))
    if (folder / 'events.jsonl').is_file():
        segments.append(folder / 'events.jsonl')
    for path in segments:
        try:
            with path.open(encoding='utf-8-sig', errors='replace') as events:
                for line in events:
                    try:
                        event = json.loads(line)
                        if not isinstance(event, dict):
                            raise ValueError('Native events require JSON objects')
                        body = event.get('body', {})
                        if not isinstance(body, dict) or not isinstance(body.get('details', {}), dict):
                            raise ValueError('Native event body and details require JSON objects')
                        append_diagnostic(result['events'], event)
                        if recover_completion and completion_event(event):
                            logged_completion.append(event)
                    except ValueError:
                        partial = True
        except FileNotFoundError:
            partial = True
    result['events_truncated'] = partial or len(result['events']) != result.get('event_count', len(result['events']))
    if recover_completion:
        result['completion_events'] = logged_completion
