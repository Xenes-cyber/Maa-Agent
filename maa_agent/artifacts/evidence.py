"""Associate captures with the final task outcome."""
import json


def attach_evidence(result, evidence):
    """Classify an immediate capture using the final executor and game result."""
    if result.get('executor') == 'completed' and not result.get('error') \
            and result.get('game_result') not in ('failed', 'partial_clear'):
        result['diagnostic_evidence'] = evidence
        result.pop('evidence', None)
    else:
        result['evidence'] = evidence
    return result


def restore_evidence(result, folder):
    evidence = folder / 'failure-evidence.json'
    capture = result.get('evidence') or result.get('diagnostic_evidence')
    if evidence.is_file() and (not capture or capture.get('status') == 'pending'):
        capture = json.loads(evidence.read_text(encoding='utf-8-sig'))
    if capture:
        attach_evidence(result, capture)
