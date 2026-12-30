import copy
import json
import ssl
import tempfile
import unittest
from urllib.parse import urlsplit
from unittest.mock import Mock, patch

from desktop_app.activation import Activation, deployment, resolve_destination
from desktop_app.config import DEFAULT
from desktop_app.web_session import WebSession


BASE = 'https://fixture.example.test:8443/org/v1'
RESOURCE = BASE + '/assistants/asst_fixture'


class ActivationInputTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.session = WebSession(directory=tmp.name, config=copy.deepcopy(DEFAULT), start_scheduler=False)
        self.addCleanup(self.session.close)
        self.activation = self.session.activation
        self.profiles = self.session.profiles
        self.profiles.vault = Mock()
        self.profiles.respond = Mock(side_effect=AssertionError('no model request'))
        self.profiles.inspect_assistant = Mock(side_effect=AssertionError('no metadata request'))

    def test_first_use_preview_then_two_values_save_no_requests(self):
        with self.assertRaisesRegex(ValueError, '尚未設定端點'):
            self.activation.save('asst_fixture', 'synthetic')
        expected = {'assistant_id': 'asst_fixture', 'endpoint': BASE, 'changed': False}
        self.assertEqual(self.activation.resolve(' ' + RESOURCE + '/ '), expected)
        self.assertEqual(self.activation.resolve(RESOURCE, ''), expected)
        self.assertEqual(self.profiles.vault.mock_calls, [])
        self.assertFalse(self.profiles.path.exists())
        saved = self.activation.save(RESOURCE, 'synthetic-first-secret')
        self.assertTrue(saved['saved'])
        self.assertEqual(self.profiles.data['endpoint'], BASE)
        self.assertEqual(self.profiles.data['wire_mode'], 'assistants')
        profile = self.profiles.items()[1]
        self.assertEqual(profile['assistant_id'], 'asst_fixture')
        self.assertEqual(profile['credential_mode'], 'individual')
        self.profiles.vault.set.assert_called_once_with(profile['credential_id'], 'synthetic-first-secret')
        self.assertNotIn('synthetic-first-secret', self.profiles.path.read_text('utf-8') + str(saved))
        self.assertEqual(self.activation.status()['chat_profiles'][0]['chat_status'], 'not_tested')
        self.profiles.respond.assert_not_called()
        self.profiles.inspect_assistant.assert_not_called()

    def test_deployment_and_resource_match_keep_exact_destination(self):
        config = {'endpoint': BASE + '/', 'ca_bundle': None}
        with patch('desktop_app.activation.deployment', return_value=config):
            activation = Activation(self.session)
        saved = activation.save('asst_fixture', 'synthetic-first')
        old = self.profiles.snapshot(saved['profile_id'])
        updated = activation.save(RESOURCE.replace('fixture.', 'FIXTURE.'), 'synthetic-second')
        self.assertEqual(updated['profile_id'], saved['profile_id'])
        self.assertEqual(self.profiles.data['endpoint'], BASE + '/')
        self.assertEqual(len(self.profiles.data['profiles']), 1)
        with self.assertRaises(ValueError):
            self.profiles.validate(old)
        self.assertEqual(resolve_destination('https://host.test/assistants/id')['endpoint'], 'https://host.test')

    def test_resource_cannot_replace_host_port_or_tenant_even_with_stray_confirmation(self):
        self.activation.save(RESOURCE, 'synthetic-first')
        old = self.profiles.path.read_bytes()
        old_key = self.profiles.items()[1]['credential_id']
        self.profiles.vault.reset_mock()
        other = BASE.replace('/org/', '/other/')
        for destination in (BASE.replace('fixture.', 'other.'), BASE.replace('8443', '443'), other):
            link = destination + '/assistants/asst_fixture'
            for endpoint, confirmed in ((None, False), (None, True), ('', True), (BASE, True), (destination, False)):
                with self.subTest(destination=destination, endpoint=endpoint, confirmed=confirmed):
                    with self.assertRaises(ValueError):
                        self.activation.save(link, 'synthetic-second', endpoint, confirmed)
        self.assertEqual(self.profiles.path.read_bytes(), old)
        self.assertEqual(self.profiles.vault.mock_calls, [])
        link = other + '/assistants/asst_fixture'
        self.assertTrue(self.activation.resolve(link, other)['changed'])
        self.activation.save(link, 'synthetic-second', other, True)
        self.profiles.vault.remove.assert_any_call(old_key)
        self.assertEqual(self.profiles.data['endpoint'], other)

    def test_reject_malformed_addresses_before_writing_and_do_not_echo_input(self):
        for invalid in (
            'http://host.test/assistants/id', 'https://@host.test/assistants/id',
            'https://user:PRIVATE@host.test/assistants/id', 'https://host.test:99999/assistants/id',
            'https://api.openai.com/v1/assistants/id', 'https://host.test\\@other.test/assistants/id',
            RESOURCE + '?key=PRIVATE', RESOURCE + '#PRIVATE', RESOURCE + '\n', RESOURCE + '/runs',
            BASE + '/assistants/', BASE + '/assistants/%2e%2e', BASE + '/../assistants/id',
            BASE + '/assistants/a%2fb', BASE + '/assistants/' + 'a'*257, BASE + '/threads/id',
            None, False, ['id'],
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError) as error:
                self.activation.save(invalid, 'synthetic-PRIVATE')
            self.assertNotIn('PRIVATE', str(error.exception))
        self.assertFalse(self.profiles.path.exists())
        self.assertEqual(self.profiles.vault.mock_calls, [])

    def test_preview_does_not_authorize_save_after_destination_or_session_changes(self):
        preview = self.activation.resolve(RESOURCE)
        self.profiles.set_endpoint('https://another.test/v1')
        with self.assertRaises(ValueError):
            self.activation.save(preview['assistant_id'], 'synthetic', preview['endpoint'])
        with patch.object(self.session.engine, 'has_inflight', return_value=True):
            with self.assertRaisesRegex(ValueError, '背景請求'):
                self.activation.save('asst_fixture', 'synthetic')
        with patch.object(self.session, 'activation_enabled', False):
            with self.assertRaises(ValueError):
                self.activation.resolve(RESOURCE)
            with self.assertRaises(ValueError):
                self.activation.save(RESOURCE, 'synthetic', BASE, True)
        self.assertEqual(self.profiles.data['endpoint'], 'https://another.test/v1')
        self.assertEqual(self.profiles.vault.mock_calls, [])

    def test_escaped_endpoint_round_trip_and_path_guards(self):
        endpoint='https://intranet.test/quality%20control/%E6%B8%AC%E8%A9%A6/v1'
        self.activation.save('asst_fixture','synthetic',endpoint)
        self.assertEqual(self.activation.resolve('asst_fixture')['endpoint'],endpoint)
        original=self.profiles.path.read_bytes()
        self.profiles.vault.reset_mock()
        for tail in ('/%2e./v1','/%00','/%2Fv1','/%5cv1','/%2','/%252e%252e',
                     '/..%20/v1','/%20./v1','/%20','/%2E%2E%3Bv1','/%23foo','/%3Fkey',
                     '/%40other','/a%3Ab','/%EF%BC%8F','/%EF%BC%8E%EF%BC%8E','/%C0%AF',
                     '/%E2%80%AEname','/%FF','/%25xx'):
            with self.subTest(tail=tail), self.assertRaises(ValueError):
                self.activation.save('asst_fixture','replacement',BASE+tail,True)
        with self.assertRaises(ValueError):
            self.activation.save('asst_fixture','replacement',endpoint.replace('quality','other'))
        with self.assertRaises(ValueError):
            self.activation.save(endpoint.replace('quality','other')+'/assistants/asst_fixture',
                                 'replacement', endpoint, True)
        self.assertEqual(self.profiles.path.read_bytes(),original)
        self.assertEqual(self.profiles.vault.mock_calls,[])

    @patch.dict('os.environ', {'SSLKEYLOGFILE':''})
    def test_existing_escaped_deployment_rotates_key_without_changing_sdk_destination(self):
        import httpx
        from desktop_app.profiles import Profiles
        from test_support.assistants_mock import AssistantsMock
        from tests.test_profiles import MemoryVault

        endpoint='https://fixture.example.test:8443/quality%20control/%E6%B8%AC%E8%A9%A6/v1/'
        config=self.session.directory/'deployment.json'
        config.write_text(json.dumps({'version':1,'protocol':'assistants',
                                     'endpoint':endpoint,'ca_bundle':None}), encoding='utf-8')
        vault=self.profiles.vault=MemoryVault()
        with patch.dict('os.environ', {'UNITHELPER_DEPLOYMENT_FILE':str(config)}):
            activation=Activation(self.session)
        saved=activation.save('asst_fixture','synthetic-old')
        pid=saved['profile_id']
        old=self.profiles.snapshot(pid)
        self.assertFalse(activation.resolve('asst_fixture')['changed'])
        self.assertEqual(activation.save('asst_fixture','synthetic-new',endpoint)['profile_id'],pid)
        self.profiles.respond.assert_not_called()
        self.profiles.inspect_assistant.assert_not_called()
        self.assertEqual(list(vault.values.values()),['synthetic-new'])
        profiles=Profiles(self.profiles.path,vault=vault)
        with self.assertRaises(ValueError):
            profiles.validate(old)
        self.assertEqual(profiles.data['endpoint'],endpoint)
        self.assertNotIn('synthetic-',profiles.path.read_text('utf-8'))

        # Keep the production Profiles -> AssistantsGateway -> SDK client. Only
        # substitute the HTTP transport. Capture raw paths before fixture routing.
        fixture=AssistantsMock(reply='合成測試')
        seen=[]
        settings=[]
        prefix=urlsplit(endpoint).path.rstrip('/').encode('ascii')
        def handle(request):
            path=request.url.raw_path.partition(b'?')[0]
            seen.append((request.url.scheme,request.url.host,request.url.port,
                         path,request.headers.get('authorization')))
            status,data=fixture.dispatch(request.method,path.removeprefix(prefix).decode('ascii'),
                                         json.loads(request.content) if request.content else {})
            return httpx.Response(status,json=data)
        original=httpx.Client.__init__
        def offline(client,*args,**kwargs):
            settings.append((kwargs.get('verify'),kwargs.get('follow_redirects')))
            original(client,*args,**kwargs,transport=httpx.MockTransport(handle),trust_env=False)
        with patch.object(httpx.Client,'__init__',offline):
            result=profiles.respond([{'role':'user','content':'合成測試'}],'chat',profiles.snapshot(pid),
                                    {'conversation_id':'synthetic','request_id':'one'})
        self.assertEqual(result,'合成測試')
        self.assertEqual(len(settings),1)
        tls,redirects=settings[0]
        self.assertEqual(tls.verify_mode,ssl.CERT_REQUIRED)
        self.assertTrue(tls.check_hostname)
        self.assertFalse(redirects)
        self.assertEqual(seen,[('https','fixture.example.test',8443,prefix+path,'Bearer synthetic-new')
                               for path in (b'/threads',b'/threads/thread_mock_1/messages',
                                            b'/threads/thread_mock_1/runs',b'/threads/thread_mock_1/messages')])
        config.write_text(json.dumps({'version':1,'protocol':'assistants',
                                     'endpoint':endpoint+'%2e%2e/','ca_bundle':None}),encoding='utf-8')
        with self.assertRaises(ValueError):
            deployment(config)

    def test_invalid_dns_labels_never_revoke_existing_credentials(self):
        self.activation.save(RESOURCE, 'synthetic-first')
        old = self.profiles.path.read_bytes()
        self.profiles.vault.reset_mock()
        for host in ('host..test', '.test', 'host.test..', 'a'*64 + '.test'):
            endpoint = 'https://' + host + '/v1'
            with self.subTest(host=host):
                with self.assertRaises(ValueError):
                    resolve_destination(endpoint + '/assistants/asst_fixture')
                with self.assertRaises(ValueError):
                    self.activation.save('asst_fixture', 'synthetic-second', endpoint, True)
        self.assertEqual(self.profiles.path.read_bytes(), old)
        self.assertEqual(self.profiles.vault.mock_calls, [])
        for host in ('host.test.', 'intranet', '[::1]:8443'):
            endpoint = 'https://' + host + '/v1'
            self.assertEqual(resolve_destination(endpoint + '/assistants/id')['endpoint'], endpoint)
