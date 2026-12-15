"""Portable guide examples must parse through the real command and plan interfaces."""
import argparse
import json
import re
import shlex

from maa_agent.accounts.training import validate_plan
from maa_agent.battle.manifest import validate_entry
from maa_agent.battle.navigation import read_route
from maa_agent.managed.roguelike import task_plan

from maa_agent import commands
from tests.regression_helpers import PROJECT_ROOT, IsolatedTest


class SkillContracts(IsolatedTest):
    def test_examples_in_all_guides_have_valid_arguments_and_json(self):
        parser = argparse.ArgumentParser()
        sub = parser.add_subparsers(dest='command', required=True)
        commands.add_entry_commands(sub)
        commands.add_commands(sub)
        guides = sorted((PROJECT_ROOT / 'skills').glob('*/SKILL.md'))
        self.assertEqual(len(guides), 5)
        for guide in guides:
            with self.subTest(skill=guide.parent.name):
                text = guide.read_text('utf8')
                self.assertIn('python_executable', text)
                examples = re.findall(r'^maa-agent (.+)$', text, re.M)
                self.assertTrue(examples)
                for example in examples:
                    parser.parse_args(shlex.split(example))
                records = [json.loads(raw) for raw in re.findall(r'```json\n(.*?)\n```', text, re.S)]
                self.assertTrue(records)
                for record in records:
                    if isinstance(record, list) and 'action' in record[0]:
                        read_route(self.save(self.root / 'route.json', record))
                    elif isinstance(record, list):
                        for index, entry in enumerate(record):
                            validate_entry(entry, index, {})
                    elif 'operator' in record:
                        validate_plan(record, planning='modules' in record)
                    elif 'tasks' in record:
                        task_plan(record)
