"""Offline trial API and WebBridge contracts using synthetic keys."""
import json
from pathlib import Path
import ssl
import tempfile
import time
import unittest
from unittest.mock import patch

import httpx
from openai import OpenAI

from desktop_app.gateways import GatewayError
from desktop_app.trial import ENDPOINT, MODEL, GroqAssistant, TrialProfiles, read_key
from desktop_app.web_bridge import WebBridge
from desktop_app.web_session import WebSession


class TrialTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.env = Path(self.temp.name)/'.env'

    def tearDown(self):
        self.temp.cleanup()

    def test_env_literal_and_no_environment_side_effect(self):
        self.env.write_text('\ufeff# local only\nGROQ_API_KEY="test-key"\nENDPOINT=ignored\n', encoding='utf-8')
        with patch.dict('os.environ', {'GROQ_API_KEY':'other-key'}):
            self.assertEqual(read_key(self.env), 'test-key')
            self.assertEqual(__import__('os').environ['GROQ_API_KEY'], 'other-key')

    def test_bad_env_never_discloses_content(self):
        for content in ('', 'GROQ_API_KEY=', 'GROQ_API_KEY=secret-marker\nGROQ_API_KEY=other',
                        'GROQ_API_KEY=$(secret-marker)', 'GROQ_API_KEY="secret-marker',
                        'GROQ_API_KEY=secret marker', 'x'*65537):
            self.env.write_text(content, encoding='utf-8')
            with self.assertRaises(GatewayError) as error: read_key(self.env)
            self.assertNotIn('secret-marker', str(error.exception))
        self.env.unlink()
        with self.assertRaises(GatewayError): read_key(self.env)

    def adapter(self, handler):
        sdk = OpenAI(api_key='synthetic-key', base_url=ENDPOINT, max_retries=0,
                     http_client=httpx.Client(transport=httpx.MockTransport(handler)))
        client = GroqAssistant(client=sdk)
        self.addCleanup(client.close)
        return client

    @staticmethod
    def response(content='合成測試回答', finish='stop', **fields):
        return httpx.Response(200, json={'id':'test', 'object':'chat.completion', 'created':1,
            'model':MODEL, 'choices':[{'index':0, 'finish_reason':finish,
            'message':{'role':'assistant', 'content':content, **fields}}]})

    def test_real_sdk_request_and_context_isolation(self):
        seen=[]
        def handler(request):
            self.assertEqual(str(request.url), ENDPOINT+'/chat/completions')
            seen.append(json.loads(request.content))
            return self.response()
        client=self.adapter(handler)
        self.assertEqual(client.respond([{'role':'user','content':'first'}]), '合成測試回答')
        client.respond([{'role':'user','content':'second'}], 'rewrite')
        for request in seen:
            self.assertEqual(request['model'], MODEL)
            self.assertFalse(request['stream'])
            self.assertFalse(request['include_reasoning'])
            self.assertEqual(request['max_completion_tokens'], 2048)
            self.assertNotIn('tools', request)
            self.assertNotIn('reasoning_format', request)
        self.assertNotIn('first', json.dumps(seen[1]))

    @patch.dict('os.environ', {'SSLKEYLOGFILE': ''})  # No TLS key logging for this isolated fixture.
    def test_tls_and_retry_configuration(self):
        with patch('desktop_app.trial.read_key',return_value='synthetic'), patch('httpx.Client') as http, patch('openai.OpenAI') as sdk:
            GroqAssistant()
        context=http.call_args.kwargs['verify']
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(context.check_hostname)
        self.assertFalse(http.call_args.kwargs['follow_redirects'])
        self.assertEqual(sdk.call_args.kwargs['max_retries'],0)
        self.assertEqual(sdk.call_args.kwargs['base_url'],ENDPOINT)

    def test_status_errors_redacted_and_no_retry(self):
        for code, label in ((401,'認證'),(403,'認證'),(429,'額度'),(500,'拒絕')):
            calls=[]
            def handler(request):
                calls.append(1)
                return httpx.Response(code,json={'error':{'message':'secret-provider-body'}})
            client=self.adapter(handler)
            with self.assertRaisesRegex(GatewayError,label) as error:
                client.respond([{'role':'user','content':'hello'}])
            self.assertNotIn('secret-provider-body',str(error.exception))
            self.assertEqual(len(calls),1)

    def test_timeout_and_connection_redacted(self):
        for cls,label in ((httpx.ReadTimeout,'逾時'),(httpx.ConnectError,'連線')):
            def handler(request): raise cls('secret-network-detail',request=request)
            with self.assertRaisesRegex(GatewayError,label) as error:
                self.adapter(handler).respond([{'role':'user','content':'hello'}])
            self.assertNotIn('secret-network-detail',str(error.exception))

    def test_empty_malformed_incomplete_and_tools_rejected(self):
        responses=[self.response(''),self.response(None),self.response(finish='length'),
            self.response(tool_calls=[{'id':'x','type':'function','function':{'name':'run','arguments':'{}'}}]),
            httpx.Response(200,json={'choices':[]}),httpx.Response(200,json={'unexpected':'value'})]
        for response in responses:
            with self.assertRaises(GatewayError):
                self.adapter(lambda request:response).respond([{'role':'user','content':'hello'}])

    def test_validation_prevents_network_and_silent_truncation(self):
        def handler(request): self.fail('Must not dispatch')
        client=self.adapter(handler)
        for messages in ([],[{'role':'system','content':'x'}],[{'role':'user','content':'x'*6001}]):
            with self.assertRaises(GatewayError): client.respond(messages)
        with self.assertRaises(GatewayError): client.respond([{'role':'user','content':'x'}],'unknown')

    def test_profiles_readonly_and_stale_binding(self):
        profiles=TrialProfiles(self.env)
        self.assertEqual(profiles.default_binding(), {'profile_id':'groq-trial','revision':1})
        for operation,args in ((profiles.save,('x','y')),(profiles.set_endpoint,('https://other.invalid',)),
                               (profiles.save_key,('secret',)),(profiles.set_default,('demo',)),(profiles.remove_key,())):
            with self.assertRaises(GatewayError): operation(*args)
        with self.assertRaises(GatewayError): profiles.validate({'profile_id':'groq-trial','revision':2})
        with self.assertRaises(GatewayError): profiles.validate({'profile_id':'company','revision':1})
        self.assertFalse(self.env.exists())

    def test_missing_key_fails_without_demo_fallback(self):
        profiles=TrialProfiles(self.env)
        with self.assertRaises(GatewayError):
            profiles.respond([{'role':'user','content':'hello'}],'chat',profiles.default_binding())


class TrialWebTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        for name in ('config.json', 'assistants.json'):
            (self.base / name).write_text('company-original', encoding='utf-8')
        client = patch('desktop_app.trial.GroqAssistant')
        self.client = client.start()
        self.addCleanup(client.stop)
        key = patch('desktop_app.trial.read_key', return_value='synthetic')
        key.start()
        self.addCleanup(key.stop)
        self.respond = self.client.return_value.respond
        self.respond.return_value = '測試替身回答'
        self.session = WebSession(directory=self.base, groq_trial=True, start_scheduler=False)
        self.addCleanup(self.session.close)
        self.bridge = WebBridge(self.session)

    def call(self, name, **params):
        result = self.bridge.call(name, params)
        self.assertTrue(result['ok'], result)
        return result['data']

    def wait_for_task(self, tid):
        until = time.monotonic() + 8
        while self.session.engine.has_inflight() and time.monotonic() < until:
            time.sleep(.01)
        task = self.session.store.task(tid)
        self.assertEqual(task['state'], 'succeeded', task)
        self.assertIn('測試替身回答', str(task))
        self.assertEqual(self.respond.call_count, 1)

    def test_workspace_and_settings_isolated_without_network_on_start(self):
        state = self.call('state')
        self.assertEqual(self.session.directory, self.base / 'groq-trial')
        self.assertIn('Groq 外部', state['mode'])
        self.assertTrue(state['settings']['trial'])
        self.assertEqual(state['settings']['endpoint'], '')
        self.assertEqual(state['conversation']['binding']['profile_id'], 'groq-trial')
        self.assertFalse(self.bridge.call('connection_save', {'endpoint':'https://synthetic.invalid'})['ok'])
        self.client.assert_not_called()
        for name in ('config.json', 'assistants.json'):
            self.assertEqual((self.base / name).read_text('utf-8'), 'company-original')

    def test_plan_approval_and_single_dispatch(self):
        cid = self.call('new_chat')
        result = self.call('send', cid=cid, text='請整理這筆虛構文字', planned=True, seq=1, request_id='trial-plan')
        plan = self.call('plan_preview', plan_id=result['plan_id'])
        self.assertEqual(self.session.store.tasks(), [])
        self.client.assert_not_called()
        approval = dict(plan_id=plan['id'], revision=plan['revision'], request_id='trial-test')
        tid = self.call('plan_confirm', **approval)
        self.wait_for_task(tid)
        self.assertEqual(self.call('plan_confirm', **approval), tid)
        self.assertEqual(len(self.session.store.tasks()), 1)
        self.assertEqual(self.respond.call_count, 1)

    def test_draft_is_local_until_explicit_send(self):
        cid = self.call('new_chat')
        request = dict(cid=cid, text='虛構：已完成報告，明天檢查資料。', purpose='summarize')
        self.call('save_draft', seq=1, **request)
        self.client.assert_not_called()
        tid = self.call('send', seq=2, request_id='trial-draft', **request)['task_id']
        self.wait_for_task(tid)
