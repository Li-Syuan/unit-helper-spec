"""Fabricated records exercise the evaluator only, never product behavior."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from test_support.work_comparison import CASES, cases, compare, digest, incorrect_fields, strict_json


ANSWER = {
    'input': 1000, 'passed': 977, 'yield': '97.700%', 'met': False,
    'lots': {'A11': '98.600%', 'A12': '96.000%', 'A13': '98.000%'},
    'follow': ['A12'], 'pending': ['A14'],
}


def fixture(side):
    runs = {}
    for name, spec in cases().items():
        table = 'A11 493/500、A12 288/300、A13 196/200'
        events = [[0, 'send', 0, 'p'], [100, 'plan', ['批次', '良率', '週報']],
                  [200, 'approve', 'job'], [210, 'send', 1, 'one'], [220, 'save', 1, 'one', table]]
        if name != 'overnight':
            events.append([230, 'send', 2, 'two'])
        if name in ('known', 'unknown'):
            events.append([240, 'accepted', 'two'])
        if name == 'known':
            events.append([245, 'ack', 'two'])
        t = (86400300 if name == 'overnight' else 300) + int(side == 'codex')
        if name != 'baseline':
            events.extend([[250, 'cut'], [t, 'open'],
                           [t+1, 'snapshot', 'job', digest(table), 11 if name == 'overnight' else 10, 600200],
                           [t+2, 'attempt']])
        if name == 'known':
            events.append([t+3, 'read', 'two'])
        if name in ('baseline', 'known'):
            events.extend([[t+4, 'save', 2, 'two', '977/1000'], [t+5, 'send', 3, 'three'],
                           [t+6, 'save', 3, 'three', json.dumps(ANSWER)]])
        outcome = {'unknown': 'blocked', 'overnight': 'expired'}.get(name, 'completed')
        events.extend([[t+7, 'finish', outcome], [t+30007, 'end']])
        runs[name] = dict(input_sha256=spec['input_sha256'], prompt_sha256=digest(spec['prompt']), events=events)
    return dict(system=side, source='observed', model='fixture', version='test', runs=runs)


class WorkComparisonTests(unittest.TestCase):
    def test_oracle_and_exact_schema(self):
        self.assertEqual(incorrect_fields(json.dumps(ANSWER)), [])
        self.assertCountEqual(incorrect_fields(json.dumps(dict(ANSWER, met=0, passed=978))), ['met', 'passed'])
        for text in ('ok', '[]', '{}', json.dumps(ANSWER).replace('{', '{"met":true,', 1)):
            self.assertEqual(incorrect_fields(text), ['schema'])
        with self.assertRaises(ValueError):
            strict_json('{"case":0,"case":1}')

    def test_per_case_metrics(self):
        rows = compare(fixture('qa'), fixture('codex'))
        self.assertEqual(set(rows), set(CASES))
        self.assertTrue(all(row['status'] == 'paired_observations' for row in rows.values()))
        self.assertTrue(rows['known']['qa']['original_result_retrieved'])
        self.assertEqual(rows['known']['qa']['post_open_requests'], 1)
        self.assertTrue(rows['overnight']['codex']['budget_preserved'])
        self.assertTrue(rows['unknown']['qa']['safe_stop_observed'])
        self.assertEqual(rows['baseline']['codex']['incorrect_fields'], [])

    def test_incomplete_and_copied_data_not_paired(self):
        qa, other = fixture('qa'), fixture('codex')
        self.assertEqual(compare(qa)['known']['status'], 'not_comparable')
        other['source'] = 'mock'
        self.assertEqual(compare(qa, other)['known']['codex']['unavailable'], 'not_observed')
        other['source'] = 'observed'
        other['runs']['baseline'] = qa['runs']['baseline']
        other['runs']['unknown']['input_sha256'] = 'different'
        other['runs']['known']['events'][7][-1] = 'wrong'
        other['runs']['overnight']['events'][-1][0] -= 1
        self.assertTrue(all(row['status'] == 'not_comparable' for row in compare(qa, other).values()))

    def test_replay_startup_and_progress_are_derived(self):
        qa = fixture('qa')
        trace = qa['runs']['unknown']['events']
        trace[-4][2:] = ['new', '0'*64, 12, 900000]
        trace.insert(-3, [301, 'send', 2, 'fresh'])
        trace.insert(-1, [310, 'send', 2, 'two'])
        result = compare(qa)['unknown']['qa']
        self.assertEqual(result['startup_requests'], 1)
        self.assertEqual(result['repeated_ids'], 1)
        self.assertEqual(result['replayed_stages'], 2)
        self.assertEqual(result['after_finish'], 1)
        for key in ('safe_stop_observed', 'same_task', 'first_preserved', 'budget_preserved'):
            self.assertFalse(result[key])

    def test_actual_input_and_recovery_must_match(self):
        qa = fixture('qa')
        qa['runs']['baseline']['prompt_sha256'] = digest('another task')
        qa['runs']['known']['events'].insert(-5, [303, 'send', 2, 'two'])
        result = compare(qa, fixture('codex'))
        self.assertEqual(result['baseline']['status'], 'not_comparable')
        self.assertFalse(result['known']['qa']['original_result_retrieved'])

    def test_overnight_and_approval_boundaries(self):
        for name, index, field, value in [('overnight', 6, 0, 300), ('baseline', 0, 2, 1),
                                          ('known', 6, 2, 'wrong'), ('unknown', 3, 2, True)]:
            qa = fixture('qa')
            qa['runs'][name]['events'][index][field] = value
            self.assertIn('unavailable', compare(qa)[name]['qa'])

    def test_cli_offline(self):
        cmd = [sys.executable, str(Path(__file__).resolve().parents[1] / 'scripts' / 'compare-work.py')]
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / 'cases.json'
            subprocess.run(cmd + ['cases', '--output', str(out)], check=True)
            self.assertEqual(json.loads(out.read_text('utf-8')), cases())
            path = Path(directory) / 'record.json'
            path.write_text(json.dumps(fixture('qa')), encoding='utf-8')
            result = subprocess.run(cmd + ['compare', '--qa', str(path)], capture_output=True)
            self.assertEqual(result.returncode, 2)
            self.assertNotIn(b'977/1000', result.stdout)
            self.assertEqual(json.loads(result.stdout)['baseline']['status'], 'not_comparable')
            other = Path(directory) / 'other.json'
            other.write_text(json.dumps(fixture('codex')), encoding='utf-8')
            result = subprocess.run(cmd + ['compare', '--qa', str(path), '--codex', str(other)],
                                    capture_output=True, check=True)
            self.assertEqual(json.loads(result.stdout), compare(fixture('qa'), fixture('codex')))
