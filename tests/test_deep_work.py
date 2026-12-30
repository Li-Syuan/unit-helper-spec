"""DaVinci contracts and deep work through the same allowlisted WebView bridge."""
import copy
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from desktop_app.activation import davinci_endpoint, resolve_destination
from desktop_app.config import DEFAULT
from desktop_app.core import dumps
from desktop_app.web_bridge import WebBridge
from desktop_app.web_session import WebSession
from test_support.company_fixture import CompanyFixture
from tests.test_profiles import MemoryVault


SETTINGS = dict(hours=48, parallel=2, rounds=3, learn=True, tool_token='')
BASE = 'https://company-smoke.test/api/assts/v1'


class LocalSession:
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.session = WebSession(tmp.name, copy.deepcopy(DEFAULT), start_scheduler=False)
        self.session.profiles.vault = MemoryVault()
        self.addCleanup(self.session.close)
        self.bridge = WebBridge(self.session)
        self.pid = 'demo'

    def call(self, name, **args):
        result = self.bridge.call(name, args)
        self.assertTrue(result['ok'], result.get('error'))
        return result['data']

    def wait(self, oid):
        end = time.monotonic() + 30
        while self.session.engine.has_inflight() and time.monotonic() < end:
            time.sleep(.02)
        self.assertFalse(self.session.engine.has_inflight())
        return self.call('agent_state', id=oid)

    def numbers(self):
        return self.call('agent_deep_tool', consent=True, profile_id=self.pid,
                         tool_id='numbers', parameters=dict(values='100.23 101.26\n9.01 10.02'))

    def plan(self, **params):
        created = self.call('agent_create', profile_id=self.pid, goal='比較兩欄數值',
                            autonomous=True, deep=dict(SETTINGS, **params))
        job = self.wait(created['id'])
        self.assertEqual(job['state'], 'ready', job.get('error'))
        return job

    def approve(self, job):
        ref = dict(id=job['id'], revision=job['revision'])
        preview = self.call('agent_preview', **ref)
        self.assertTrue(preview['ready'], preview['error'])
        self.call('agent_confirm', **ref, consent=True)
        return self.wait(job['id'])


class DeepWorkTests(LocalSession, unittest.TestCase):
    def test_endpoint_shortcut_is_explicit_local_and_preserves_custom_paths(self):
        self.assertEqual(davinci_endpoint('https://company-smoke.test/'), BASE)
        self.assertEqual(davinci_endpoint(BASE), BASE)
        self.assertEqual(resolve_destination('a', 'https://company-smoke.test/v1')['endpoint'],
                         'https://company-smoke.test/v1')
        for invalid in ('http://bad.test', 'https://host.test/wiki', 'https://secret@host.test',
                        'https://bad.test?key=s', 'https://docs.atlassian.net', 'https://host.test/v1'):
            with self.assertRaises(ValueError):
                davinci_endpoint(invalid)
        for invalid in (BASE+'/pluginapi', BASE+'/threads', 'https://docs.atlassian.net/wiki',
                        'https://host.test/v1/chat/completions','https://host.test/v1/responses'):
            with self.assertRaises(ValueError):
                resolve_destination('a',invalid)
        for key in ('Bearer', 'Bearer Bearer KEY', 'one\nanother', 'a b'):
            with self.assertRaises(ValueError):
                self.session.activation.save('a',key,BASE)
        self.assertFalse(self.session.profiles.vault.values)

    def test_bound_summary_no_raw_input_one_use_and_approval(self):
        result = self.numbers()
        token = result['token']
        self.assertEqual(result['summary']['numeric_totals']['差額_B減A'], '2.04')
        result['summary']['numeric_totals'].clear()
        job = self.plan(tool_token=token)
        self.assertEqual(job['authority']['version'],3)
        self.assertEqual(job['authority']['deep']['tools'][0]['numeric_totals']['A'],'109.24')
        self.assertNotIn('100.23', dumps(job))
        self.assertNotIn(token, dumps(job))
        self.assertFalse(job['task'])
        with self.assertRaises(ValueError):
            self.session.agents.create('demo','重送',deep=dict(SETTINGS,tool_token=token))
        with self.assertRaises(ValueError):
            self.session.agents.confirm(job['id'],job['revision'],True)
        done=self.approve(job)
        self.assertEqual(done['task']['state'],'succeeded',done['task']['error'])
        self.assertEqual(len(done['budget']['requests']),8)
        self.assertEqual(done['limits']['timeout_seconds'],172800)
        self.assertNotIn('100.23',dumps(done))
        self.assertEqual(self.session.workspace.jobs()[0]['progress']['completed'],8)
        self.assertEqual(self.session.agents.confirm(job['id'],job['revision'],True)['task']['id'],done['task']['id'])
        self.assertFalse(self.bridge.call('agent_schedule',dict(id=job['id'],revision=job['revision'],
                         time_hhmm='10:00',reviewed=True,consent=True))['ok'])

    def test_no_spoofed_data_or_expanded_limits(self):
        self.assertFalse(self.bridge.call('agent_deep_tool',dict(profile_id='demo',tool_id='numbers',
                                      parameters=dict(values='1\n2')))['ok'])
        for field,value in [('hours',True),('hours',96),('rounds',6),('parallel',1),('learn',1),
                            ('tools',[{'summary':'fake'}]),('lessons',[]),('tool_token','x')]:
            with self.assertRaises(ValueError):
                self.session.agents.create('demo','需求',deep=dict(SETTINGS,**{field:value}))
        for options in (dict(autonomous=False),dict(limits_value={}),dict(progress={})):
            with self.assertRaises(ValueError):
                self.session.agents.create('demo','需求',deep=SETTINGS,**options)
        preview = self.numbers()
        with patch('desktop_app.deep_work.time.monotonic',return_value=time.monotonic()+601):
            with self.assertRaises(ValueError):
                self.session.agents.create('demo','需求',deep=dict(SETTINGS,tool_token=preview['token']))
        self.assertEqual(self.session.agents.list(),[])

    def test_tool_tracks_real_future_without_blocking_bridge_and_rejects_profile_changes(self):
        started, release = threading.Event(), threading.Event()
        def blocking(*args):
            started.set()
            if not release.wait(5):raise AssertionError('blocked')
            return dict(tool_id='numbers',source='本機',summary='ok',numeric_totals={})
        with patch('desktop_app.deep_tools.run_tool',side_effect=blocking):
            worker = threading.Thread(target=self.numbers)
            worker.start()
            try:
                self.assertTrue(started.wait(5))
                self.assertTrue(self.session.engine.has_inflight())
                self.assertTrue(self.call('activation_status')['available'])
                with self.assertRaises(ValueError):
                    self.session.activation.save('asst_synthetic','synthetic-only',BASE)
            finally:
                release.set()
                worker.join(5)
        self.assertFalse(worker.is_alive())
        self.assertFalse(self.session.engine.has_inflight())

    def test_lessons_are_opt_in_at_creation_fixed_for_execution_and_isolated(self):
        job = self.plan()
        with patch('desktop_app.deep_run._demo', return_value={'bad':True}):
            failure = self.approve(job)
        self.assertEqual(failure['task']['state'],'failed')
        previous = self.call('agent_deep_catalog',profile_id='demo')['lessons']
        self.assertTrue(previous)
        self.assertNotIn('比較兩欄數值',dumps(previous))
        self.assertEqual(self.plan(learn=False)['authority']['deep']['lessons'],[])
        next_job = self.plan()
        with patch('desktop_app.deep_tools.lessons',return_value=[]):
            done = self.approve(next_job)
        self.assertEqual(done['task']['state'],'succeeded')
        prompt = done['steps_status'][0]['input']['messages'][0]['content']
        self.assertIn(previous[0]['advice'],prompt)
        self.assertNotIn(failure['id'],prompt)
        self.assertEqual(self.session.agents.state(job['id'])['authority']['deep']['lessons'],[])


class DaVinciIntegrationTests(LocalSession, unittest.TestCase):
    """Real Python SDK, auth header, typed responses, two simultaneous threads. No network."""

    def test_davinci_plugin_path_only_on_explicit_search_and_paired_submission(self):
        from test_support.search_mock import SearchMock, SEARCH_TOOL
        server = SearchMock()
        calls = []
        def handle(request):
            self.assertEqual(request.url.host,'company-smoke.test')
            self.assertEqual(request.headers['authorization'],'Bearer synthetic-only')
            self.assertTrue(request.url.path.startswith('/api/assts/v1/'))
            if request.method=='POST':
                calls.append((request.url.path,dict(request.url.params),json.loads(request.content)))
            return server.handle(request)
        pid=self.session.activation.save('asst_synthetic','synthetic-only',BASE)['profile_id']
        profiles=self.session.profiles
        profiles.set_search_policy(profiles.snapshot(pid),{'tools':[SEARCH_TOOL]})
        binding=profiles.snapshot(pid)
        with patch.object(httpx.Client,'_transport_for_url',return_value=httpx.MockTransport(handle)):
            profiles.respond([dict(role='user',content='只規劃')],'workflow_plan',binding,
                             dict(run_id='plan',step_id='p',search_authorized=True))
            self.assertFalse(server.plugin_requests)
            profiles.respond([dict(role='user',content='核准搜尋')],'workflow_step',binding,
                             dict(run_id='work',step_id='s',search_authorized=True))
        self.assertEqual(len(server.plugin_requests),1)
        self.assertEqual(calls[-2],('/api/assts/v1/pluginapi',
                         dict(tid='thread_mock_2',aid='asst_synthetic',pid='internet_search'),{'query':'合成新聞'}))
        self.assertEqual(calls[-1][0],'/api/assts/v1/threads/thread_mock_2/runs/run_mock_2/submit_tool_outputs')
        self.assertEqual(calls[-1][2]['tool_outputs'],[dict(tool_call_id='call_search',output=server.plugin_reply)])

    def test_three_inputs_to_parallel_revision_using_official_paths(self):
        fixture = CompanyFixture(self.path, staged=False)
        server = fixture.server
        barrier = threading.Barrier(2,timeout=15)
        prompts, lanes = [], []
        lock = threading.RLock()
        def handle(request):
            self.assertEqual(request.url.host,'company-smoke.test')
            path = request.url.path
            self.assertTrue(path.startswith('/api/assts/v1/'))
            self.assertEqual(request.headers['authorization'],'Bearer synthetic-only')
            if len(server.runs)<8:
                return fixture.request(request)
            if request.method!='POST' or not path.endswith('/runs'):
                return server.handle(request)
            body = json.loads(request.content)
            self.assertEqual(body['assistant_id'],'asst_synthetic')
            self.assertEqual(body['tool_choice'],'none')
            self.assertNotIn('model',body)
            tid=path.split('/')[-2]
            prompt=server.threads[tid][-1]['content'][0]['text']['value']
            if '核准工作與輸入：' in prompt:
                data=json.loads(prompt.split('\n核准工作與輸入：',1)[1])
                prompts.append(data)
                if not data['sources']:
                    lanes.append(tid)
                    barrier.wait()
                if '角色：assess' in prompt:
                    first=data['round']==1
                    reply={'decision':'revise' if first else 'complete','reason':'檢查缺口','replan':'補上差額' if first else ''}
                else:
                    facts={'1.'+k:v for k,v in data['tool_summaries'][0]['numeric_totals'].items()}
                    reply={'text':('初稿' if data['round']==1 else '已補上差額 2.04'),'facts':facts}
            else:
                self.assertNotIn('109.24',prompt)
                reply={'message':'核對數字','questions':[],'steps':[dict(id='final',title='整合',kind='assistant',
                        profile_id=self.pid,role='compose',instruction='按欄位比較',inputs=[])]}
            with lock:
                server.reply=dumps(reply)
                return server.handle(request)

        with patch.object(httpx.Client,'_transport_for_url',return_value=httpx.MockTransport(handle)):
            saved = self.call('activation_save',assistant_id='asst_synthetic',api_key='Bearer synthetic-only',endpoint=BASE)
            self.pid = saved['profile_id']
            checked = self.call('activation_run',profile_id=self.pid,consent=True,
                                revision=self.session.profiles.snapshot(self.pid)['revision'])
            self.assertTrue(all(s['passed'] for s in checked['stages']),checked['stages'])
            self.assertEqual(len(server.runs),8)
            preview=self.numbers()
            self.assertEqual(len(server.runs),8)
            planned=self.plan(tool_token=preview['token'])
            self.assertEqual(len(server.runs),9)
            self.assertEqual(len(prompts),0)
            done=self.approve(planned)
            self.assertEqual(done['task']['state'],'succeeded',done['task']['error'])
            self.assertEqual(len(server.runs),17)
            self.assertEqual(len(set(lanes)),4)
            self.assertEqual(len(prompts),8)
            self.assertTrue(all('100.23' not in dumps(d) for d in prompts))
            self.assertTrue(all(d['revision_request']['replan']=='補上差額' for d in prompts if d['round']==2))
            self.assertIn('2.04',dumps(done['task']['result']))
            self.assertNotIn('synthetic-only',(self.path/'assistants.json').read_text('utf8'))
