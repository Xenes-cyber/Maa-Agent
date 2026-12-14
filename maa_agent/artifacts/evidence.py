"""Associate captures with the final task outcome."""
from ..config import read_json


def attach_evidence(result, evidence):
    """Classify an immediate capture using the final executor and game result."""
    if result.get('executor') == 'completed' and not result.get('error') \
            and result.get('game_result') not in ('failed', 'partial_clear'):
        result['diagnostic_evidence'] = evidence
        result.pop('evidence', None)
    else:
        result['evidence'] = evidence
    return result


def copy_evidence(result, execution):
    """Carry native evidence into a parent task without changing its classification."""
    for key in ('evidence', 'diagnostic_evidence'):
        if execution.get(key):
            result[key] = execution[key]


def restore_evidence(result, folder):
    evidence = folder / 'failure-evidence.json'
    capture = result.get('evidence') or result.get('diagnostic_evidence')
    if evidence.is_file() and (not capture or capture.get('status') == 'pending'):
        capture = read_json(evidence)
    if capture:
        attach_evidence(result, capture)
