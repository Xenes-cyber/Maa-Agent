"""The repository layout is part of the maintenance contract."""
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[2]


class RepositoryLayoutTests(unittest.TestCase):
    def test_agent_guide_stays_short_and_routes_to_packaged_skills(self):
        guide = (ROOT / 'AGENTS.md').read_text(encoding='utf-8')
        self.assertLessEqual(len(guide.splitlines()), 60)
        for skill in (ROOT / 'skills').glob('*/SKILL.md'):
            self.assertIn(skill.relative_to(ROOT).as_posix(), guide)

    @unittest.skipUnless((ROOT / '.git').exists() and shutil.which('git'), 'Requires a Git checkout')
    def test_tracked_directories_stay_with_their_owners(self):
        paths = subprocess.check_output(['git', 'ls-files', '-z'], cwd=ROOT).decode('utf-8')
        actual = {str(parent) for name in paths.split('\0') if name
                  for parent in PurePosixPath(name).parents if parent.parts}
        expected = {
            '.github', '.github/workflows',
            'app', 'app/command_groups',
            'docs', 'docs/adr', 'docs/assets', 'docs/examples',
            'engine', 'engine/artifacts', 'engine/device', 'engine/device/recognition',
            'engine/execution', 'engine/operations',
            'game', 'game/accounts', 'game/battle', 'game/managed',
            'scripts', 'skills', 'skills/maa-agent', 'skills/maa-agent-account',
            'skills/maa-agent-battle', 'skills/maa-agent-diagnostics', 'skills/maa-agent-roguelike',
            'tasks', 'tests', 'tests/accounts', 'tests/artifacts', 'tests/battle', 'tests/device',
            'tests/execution', 'tests/managed', 'tests/operations', 'tests/workflows',
        }
        self.assertSetEqual(actual, expected)
