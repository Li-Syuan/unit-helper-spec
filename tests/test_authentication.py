import copy
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from desktop_app.authentication import authenticate, LoginSession, AuthenticationError
from desktop_app.config import DEFAULT
from desktop_app.web_session import WebSession
from desktop_app.web_bridge import WebBridge


def grant(subject='synthetic-a'):
    return dict(authenticated=True, allowed=True, subject=subject, employee_id='TEST001',
                name='合成測試帳號', expires_at=(datetime.now(timezone.utc)+timedelta(hours=1)).isoformat())


class AuthenticationTests(unittest.TestCase):
    def test_demo_fixture_isolation_outbound_denial_and_logout(self):
        from desktop_app.demo_login import authenticate_demo
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(AuthenticationError):authenticate_demo('admin','錯誤',folder)
            with self.assertRaises(AuthenticationError):authenticate('admin','admin')
            identity=authenticate_demo('admin','admin',folder)
            session=WebSession(directory=folder,config=copy.deepcopy(DEFAULT),demo_session=identity)
            try:
                api=WebBridge(session)
                self.assertEqual(api.call('state')['data']['identity']['mode'],'demo_login')
                with patch.object(session.profiles,'set_endpoint') as network:
                    for action in ('connection_save','company_probe','profile_key_save','profile_save','search_policy_save'):
                        self.assertFalse(api.call(action,{})['ok'])
                    network.assert_not_called()
                self.assertTrue(api.call('logout')['ok'])
                for action in ('state','new_chat','todo_save','send','dialogue_start'):
                    self.assertFalse(api.call(action,{})['ok'])
                with self.assertRaises(AuthenticationError):session.queries.run('synthetic',{})
                self.assertFalse(list(Path(folder).glob('assistants.json')))
            finally:session.close()

    def test_demo_rejects_company_config_existing_data_and_closed_grant(self):
        from desktop_app.demo_login import authenticate_demo
        with tempfile.TemporaryDirectory() as folder:
            identity=authenticate_demo('admin','admin',folder)
            config=copy.deepcopy(DEFAULT);config['identity_mode']='company'
            with self.assertRaises(ValueError):WebSession(directory=folder,config=config,demo_session=identity)
            self.assertFalse(list(Path(folder).glob('*.sqlite3')))
            (Path(folder)/'config.json').write_text('{}')
            with self.assertRaises(ValueError):WebSession(directory=folder,config=copy.deepcopy(DEFAULT),demo_session=identity)
            (Path(folder)/'config.json').unlink();identity.close()
            with self.assertRaises(AuthenticationError):WebSession(directory=folder,config=copy.deepcopy(DEFAULT),demo_session=identity)
            self.assertFalse(list(Path(folder).glob('*.sqlite3')))

    def test_strict_contract_denial_and_errors_without_secrets(self):
        secret='SYNTHETIC_PASSWORD_DO_NOT_LOG'
        for response in (True, {}, dict(grant(), allowed=False), dict(grant(), authenticated=1),
                         dict(grant(), expires_at='2099-01-01'), dict(grant(), subject='')):
            with self.subTest(response_type=type(response).__name__), self.assertRaises(AuthenticationError):
                authenticate('TEST001',secret,provider=lambda e,p: response)
        with self.assertRaisesRegex(AuthenticationError,'尚未開通使用權限'):
            LoginSession(dict(grant(),allowed=False))
        def fail(e,p):raise RuntimeError(secret+' https://private.invalid')
        with self.assertRaises(AuthenticationError) as error:authenticate('TEST001',secret,provider=fail)
        self.assertNotIn(secret,str(error.exception))
        with self.assertRaises(AuthenticationError):authenticate('TEST001',secret)
        session=authenticate('TEST001',secret,provider=lambda e,p: grant())
        self.assertEqual(session.current()['mode'],'company')
        self.assertNotIn(secret,repr(vars(session)))
        session.close()
        with self.assertRaises(AuthenticationError):session.current()

    def test_login_required_before_data_open_and_isolation(self):
        from desktop_app.web_app import launch
        with (
            tempfile.TemporaryDirectory() as directory,
            patch('desktop_app.config.data_directory', return_value=Path(directory)),
            patch('desktop_app.config.load_config', side_effect=ValueError('PRIVATE')) as load,
            patch('desktop_app.web_app.WebSession') as workspace,
            patch('ctypes.windll.user32.MessageBoxW') as message,
            patch('desktop_app.display.initialize_dpi'),
            patch('desktop_app.branding.set_windows_identity'),
        ):
            self.assertFalse(launch())
            load.assert_called_once()
            message.assert_called_once()
            self.assertNotIn('PRIVATE', str(message.call_args))
            workspace.assert_not_called()
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)/'untouched'
            config=copy.deepcopy(DEFAULT);config['identity_mode']='company'
            with self.assertRaises(ValueError):WebSession(directory=root,config=config)
            self.assertFalse(root.exists())
            first=WebSession(directory=root,config=config,login_session=LoginSession(grant()))
            cid=first.store.create_conversation('只屬於A',first.profiles.default_binding())
            first.close()
            second=WebSession(directory=root,config=config,login_session=LoginSession(grant('synthetic-b')))
            self.assertEqual(second.store.conversations(),[])
            self.assertNotEqual(first.directory,second.directory)
            second.close()
            reopened=WebSession(directory=root,config=config,login_session=LoginSession(grant()))
            self.assertEqual(reopened.store.conversation(cid)['title'],'只屬於A')
            reopened.close()
            self.assertFalse((root/'local-v1.sqlite3').exists())

    def test_expired_identity_blocks_dispatch_bridge_and_schedule(self):
        with tempfile.TemporaryDirectory() as folder:
            clock=[0.0]
            identity=LoginSession(grant(),clock=lambda:clock[0])
            config=copy.deepcopy(DEFAULT);config['identity_mode']='company'
            session=WebSession(directory=folder,config=config,login_session=identity)
            try:
                binding=session.profiles.default_binding()
                order=session.orders.create('demo','合成取消需求')
                with session.store.connection() as db:
                    db.execute("UPDATE work_orders SET state='planning' WHERE id=?",(order['id'],))
                clock[0]=40000
                api=WebBridge(session)
                self.assertFalse(api.call('new_chat')['ok'])
                with self.assertRaises(AuthenticationError):session.engine.tick()
                with self.assertRaises(AuthenticationError):session.queries.run('DEMO01',{})
                with self.assertRaises(AuthenticationError):session.profiles.respond([{'role':'user','content':'不派發'}],'chat',binding)
                self.assertEqual(session.store.tasks(),[])
                cancelled=api.call('order_cancel',{'id':order['id']})
                self.assertEqual(cancelled['data'],{'id':order['id'],'cancelled':True,'identity_expired':True})
                with session.store.connection() as db:
                    self.assertEqual(db.execute('SELECT state FROM work_orders WHERE id=?',(order['id'],)).fetchone()[0],'draft')
                with patch.object(api,'_host_close',create=True,return_value={'value':'exit','saved':False}) as close:
                    self.assertTrue(api.call('host_close',{'value':'exit'})['ok'])
                    close.assert_called_once_with('exit',False)
                    self.assertFalse(api.call('host_close',{'value':'execute'})['ok'])
                self.assertFalse(api.call('order_create',{'profile_id':'demo','goal':'不可派發'})['ok'])
                self.assertFalse(api.call('order_state',{'id':order['id']})['ok'])
                from desktop_app.cli import Workbench,execute_line
                from io import StringIO
                workbench=Workbench(session);workbench.order=order['id'];output=StringIO()
                self.assertTrue(execute_line(workbench,'/order-cancel',StringIO(),output))
                self.assertIn('"identity_expired": true',output.getvalue())
            finally:session.close()


    def test_webview_demo_login_rejects_invalid_input_without_company_or_store(self):
        from desktop_app.web_login import SignIn
        with tempfile.TemporaryDirectory() as folder, patch('desktop_app.web_login.authenticate') as company:
            opened = Mock()
            gate = SignIn(opened, Path(folder))
            self.assertIn('請輸入', gate.submit(' ', ''))
            self.assertIn('錯誤', gate.submit('admin', 'wrong'))
            opened.assert_not_called()
            self.assertEqual(gate.submit('admin', 'admin'), '')
            self.assertTrue(gate.submit('admin', 'admin'))
            opened.assert_called_once()
            identity, = opened.call_args.args
            self.addCleanup(identity.close)
            self.assertEqual(identity.current()['mode'], 'demo_login')
            company.assert_not_called()
            self.assertFalse(list(Path(folder).glob('*.sqlite3')))

    def test_webview_login_gate_preview_error_cancel_and_success(self):
        from desktop_app.web_login import SignIn
        opened = Mock()
        with patch('desktop_app.web_login.authenticate') as login:
            preview = SignIn(None)
            self.assertTrue(preview.submit('test','ignored'))
            login.assert_not_called()
            gate = SignIn(opened)
            gate._window = Mock()
            login.side_effect = RuntimeError('sensitive details')
            self.assertNotIn('sensitive', gate.submit('test','ignored'))
            opened.assert_not_called()
            session = LoginSession(grant())
            def cancel_while_signing_in(*args):
                self.assertTrue(gate.submit('test','second'))
                self.assertFalse(gate._closing_window())
                return session
            login.side_effect = cancel_while_signing_in
            self.assertTrue(gate.submit('test','ignored'))
            gate._window.destroy.assert_called_once()
            with self.assertRaises(AuthenticationError):
                session.current()
            opened.assert_not_called()
            gate = SignIn(opened)
            login.side_effect = None
            login.return_value = LoginSession(grant())
            self.assertEqual(gate.submit('test','ignored'),'')
            self.assertTrue(gate.submit('test','ignored'))
            opened.assert_called_once_with(login.return_value)
            login.return_value.close()
