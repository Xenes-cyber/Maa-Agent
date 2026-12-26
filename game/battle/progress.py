"""Durable chain progress. Child runs own their full evidence and game results."""
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from ..config import write_json
from ..execution.runner import process_owner


def _now():
    return datetime.now(UTC).isoformat()


class ChainProgress:
    def __init__(self, runs, manifest, plan, *, folder=None):
        self.folder = folder or runs / uuid4().hex
        self.cancel_paths = (self.folder / 'cancel',)
        self.nodes = []
        for stage in plan.stages:
            info = stage.summary()
            self.nodes.append({key: info[key] for key in ('index', 'stage', 'type', 'difficulty', 'stage_id')}
                              | {'status': 'pending', 'phases': []})
        self.progress = {'total': len(self.nodes), 'completed': 0, 'current': None, 'stages': self.nodes}
        context = {'kind': 'advance-chain', 'manifest': str(Path(manifest).resolve())}
        self.result = {'run_id': self.folder.name, 'context': context, 'executor': 'running',
                       'progress': self.progress, 'completed': False, 'evidence_dir': str(self.folder), **plan.scope}
        write_json(self.folder / 'request.json', {'context': context, 'preflight': plan.report(), 'owner': process_owner()})
        self.save()

    def save(self):
        self.progress['updated_at'] = _now()
        write_json(self.folder / 'result.json', self.result)

    def start(self, position):
        self.progress['current'] = self.nodes[position]
        self.phase('opening', status='running')

    def phase(self, phase=None, **facts):
        node = self.progress['current']
        if phase and node.get('phase') != phase:
            node['phases'].append({'phase': phase, 'started_at': _now()})
            node['phase'] = phase
        node.update(facts)
        self.save()

    @property
    def run_id(self):
        return self.folder.name

    def end_stage(self, child, cleared):
        node = self.progress['current']
        node.update({key: child[key] for key in ('run_id', 'executor', 'game_result', 'story_result', 'error', 'error_code', 'next')
                     if key in child})
        if cleared:
            node['status'] = 'completed'
            self.progress['completed'] += 1
        else:
            state = child['executor']
            node['status'] = state if state in ('cancelled', 'timed_out') else 'failed'
        node['ended_at'] = _now()
        self.progress['current'] = None
        self.save()

    def finish(self, stopped=None):
        if stopped is not None:
            if self.progress['current'] is not None:
                self.end_stage(stopped, False)
            for node in self.nodes:
                if node['status'] == 'pending':
                    node['status'] = 'skipped'
            state = stopped['executor']
            self.result.update(executor='failed' if state == 'completed' else state,
                               error=stopped.get('error') or 'Chain stopped at the last reported stage; inspect or adapt that strategy')
            for field in ('error_code', 'next', 'practice_diagnosis'):
                if field in stopped:
                    self.result[field] = stopped[field]
            if state == 'cancelled':
                self.result['game_stopped'] = False
        else:
            self.result.update(completed=True, executor='completed')
        self.save()
        return self.result
