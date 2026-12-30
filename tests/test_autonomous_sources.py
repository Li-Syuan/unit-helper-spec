"""Offline provenance checks against the same request ledger used in production."""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import httpx
from openai import OpenAI

from desktop_app.assistant_sessions import AssistantSessions
from desktop_app.assistants_gateway import AssistantsGateway, session_context
from desktop_app.autonomous import AutonomousRun, validate_result
from desktop_app.search_tools import policy
from test_support.search_mock import SEARCH_TOOL, SearchMock, call


class AutonomousSourceTests(unittest.TestCase):
    url = 'https://example.test/article_(2026)?id=42&lang=zh'
    invented = 'https://invented.example.test/article'

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.binding = {'profile_id': 'synthetic', 'revision': 2}
        self.context = {'run_id': 'task1', 'step_id': 'qa_action_1', 'search_authorized': True}
        self.search = {'role': 'rag', 'action': 'search', 'id': self.context['step_id'], 'binding': self.binding}
        self.compose = {'role': 'compose', 'action': 'compose', 'id': 'qa_action_2'}
        tools = policy({'tools': [SEARCH_TOOL]})['tools']
        self.spec = {'planner': self.binding, 'agent': {'search': True, 'search_tools': tools}}
        self.service = SimpleNamespace(store=SimpleNamespace(path=Path(directory.name) / 'tasks.sqlite3'),
                                       get_task_steps=lambda tid: [{'step_id': self.search['id'],
                                                                    'input': {'definition': self.search}}])
        self.ledger = AssistantSessions(self.service.store.path.with_name('assistant-sessions.sqlite3'))
        self.key, self.rid, *_ = session_context(self.binding, 'workflow_step', self.context)

    def run_search(self, reply, source):
        transport = SearchMock()
        transport.reply = json.dumps({'text': reply, 'facts': {}})
        transport.plugin_reply = source
        transport.batches = [[call()], [call('second')]]
        endpoint = 'https://synthetic.example.test/v1'
        sdk = OpenAI(base_url=endpoint, api_key='synthetic', max_retries=0,
                     http_client=httpx.Client(transport=httpx.MockTransport(transport.handle)))
        self.addCleanup(sdk.close)
        gateway = AssistantsGateway({'base_url': endpoint, 'assistant_id': 'asst_test',
                                     'search_policy': {'tools': [SEARCH_TOOL]}},
                                    'synthetic', self.ledger, self.binding, client=sdk)
        result = gateway.respond([{'role': 'user', 'content': '合成測試'}], 'workflow_step', self.context)
        self.assertEqual(len(transport.plugin_requests), 2)
        return json.loads(result)

    def verify(self, result, final=None):
        if final is None:
            validate_result(self.service, self.spec, 'task1', self.search, result, {})
        else:
            validate_result(self.service, self.spec, 'task1', self.compose, {'text': final},
                            {self.search['id']: result})

    def test_escaped_json_and_exact_markdown_url_with_query(self):
        tool = json.dumps({'rows': [{'url': self.url}]}).replace('/', r'\/')
        result = self.run_search('資料來源 [原文](' + self.url + ')。', tool)
        self.verify(result)
        self.verify(result, '核對來源：' + self.url + '；日期仍須核對。')
        with self.assertRaisesRegex(ValueError, 'AGENT_NEEDS_INPUT'):
            self.verify(result, self.url.split('?')[0])

    def test_search_summary_cannot_supply_its_own_evidence_even_after_resume(self):
        result = self.run_search(self.url + ' ' + self.invented, '工具來源：' + self.url)
        with self.assertRaisesRegex(ValueError, 'AGENT_NEEDS_INPUT'):
            self.verify(result)
        with self.assertRaisesRegex(ValueError, 'AGENT_NEEDS_INPUT'):
            self.verify(result, self.invented)

    def test_exact_query_and_path_survive_citation_parsing(self):
        sources = ['https://source.test/funds?id[]=1', "https://source.test/news/o'brien",
                   'https://source.test/news?value=confirmed.']
        result = self.run_search(' '.join(sources), json.dumps({'urls':sources}))
        self.verify(result)
        self.verify(result, "來源 [" + sources[0] + "]、'" + sources[1] + "'、[原文](" + sources[2] + ")。")
        for changed in ['https://source.test/funds?id[]=2', "https://source.test/news/o'donnell",
                        'https://source.test/news?value=confirmed']:
            with self.subTest(changed=changed):
                with self.assertRaisesRegex(ValueError, 'AGENT_NEEDS_INPUT'):
                    self.verify({'text':changed})
                with self.assertRaisesRegex(ValueError, 'AGENT_NEEDS_INPUT'):
                    self.verify(result, changed)

    def test_prose_is_not_a_data_uri_or_network_reference(self):
        result = self.run_search('Metadata:Q4, year end\n' + self.url, self.url)
        self.verify(result)
        self.verify(result, 'Profile:QA Metadata:Q4, year end 2024//2025\n' + self.url)
        for invalid in ('[外部](data:text/plain,abc)', '[外部](//host.test/path)', '來源//host.test/path'):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, 'AGENT_NEEDS_INPUT'):
                self.verify(result, self.url + '\n' + invalid)

    def test_checkpoint_with_cached_final_report_rechecks_citations_without_dispatch(self):
        search = self.run_search(self.url, self.url)
        rows = []
        for index, (step, output) in enumerate([(self.search, search), (self.compose, {'text': self.url})]):
            rows.append({'position': 2 * index, 'step_id': f'qa_decide_{index + 1}',
                         'state': 'succeeded', 'output': {'text': '合成決策'}})
            rows.append({'position': 2 * index + 1, 'step_id': step['id'], 'state': 'succeeded',
                         'input': {'definition': step}, 'output': output})
        self.service.get_task_steps = lambda tid: rows
        runner = AutonomousRun(self.service, {'id': 'task1', 'payload': {'workflow': self.spec}}, self.fail, self.fail)
        runner.validate_receipts()
        rows[-1]['output']['text'] += ' ' + self.invented
        with self.assertRaisesRegex(ValueError, 'AGENT_NEEDS_INPUT'):
            runner.validate_receipts()

    def test_valid_url_does_not_hide_an_unsafe_or_unseen_citation(self):
        result = self.run_search(self.url, self.url + ' http://bad.test http://valid.test')
        self.verify(result)
        for extra in [self.invented, 'http://bad.test', 'HTTPS://user:secret@example.test/news',
                      'https://@example.test/news', 'https://example.test:99999/source',
                      'https://example.test:wrong', '[原文](javascript:alert(1))',
                      '[原文](//example.test)', 'ftp://example.test', 'https://example.test\\news']:
            with self.subTest(extra=extra), self.assertRaisesRegex(ValueError, 'AGENT_NEEDS_INPUT') as error:
                self.verify(result, self.url + '\n' + extra)
            self.assertNotIn(extra, str(error.exception))

    def test_another_task_changed_policy_or_incomplete_second_batch_cannot_prove_search(self):
        result = self.run_search(self.url, self.url)
        self.verify(result)
        with self.assertRaisesRegex(ValueError, 'AGENT_NEEDS_INPUT'):
            validate_result(self.service, self.spec, 'task2', self.search, result, {})
        original = self.ledger.get_request(self.key, self.rid)
        session = self.ledger.get_session(self.key)
        for field in ['search_fingerprint', 'submit_state', 'state', 'name', 'result']:
            row = copy.deepcopy(original)
            last = row['tool_batches'][-1]
            if field == 'search_fingerprint':
                row[field] = 'another-policy'
            elif field == 'submit_state':
                last[field] = 'unknown'
            else:
                last['calls'][0][field] = '' if field == 'result' else 'unknown'
            self.ledger.save(self.key, session, self.rid, row)
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, 'AGENT_NEEDS_INPUT'):
                self.verify(result)
