"""Offline guidance, manual and preference contracts."""
import json
from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import patch

from desktop_app.experience import manual_sections
from desktop_app.guidance import CHAPTERS, work_hint
from desktop_app.preferences import load_page_hints, save_page_hint, load_theme, save_theme
from desktop_app.web_bridge import WebBridge
from desktop_app.web_session import WebSession


class GuidanceDataTests(TestCase):
    def test_preferences_preserve_legacy_theme_and_unknown_fields(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'ui-preferences.json';legacy={'version':1,'status':'invited'}
            path.write_text(json.dumps({'theme':'light','onboarding':legacy,'future':12}),encoding='utf-8')
            self.assertTrue(all(load_page_hints(path).values()))
            save_page_hint(path,'chat',False);save_theme(path,'dark');save_page_hint(path,'query',False)
            self.assertFalse(load_page_hints(path)['chat']);self.assertFalse(load_page_hints(path)['query'])
            self.assertTrue(load_page_hints(path)['work']);self.assertEqual(load_theme(path),'dark')
            self.assertEqual(json.loads(path.read_text())['future'],12)
            self.assertEqual(json.loads(path.read_text())['onboarding'],legacy)
            with patch('desktop_app.preferences.os.replace',side_effect=OSError('blocked')):
                with self.assertRaises(OSError):save_page_hint(path,'chat',True)
            self.assertFalse(load_page_hints(path)['chat'])
            for value in ('[]','{"page_hints":3}','{"page_hints":{"chat":"false","query":0}}','broken'):
                path.write_text(value,encoding='utf-8');self.assertTrue(all(load_page_hints(path).values()))
            with self.assertRaises(ValueError):save_page_hint(path,'unknown',True)
            with self.assertRaises(ValueError):save_page_hint(path,'chat','false')
    def test_manual_has_required_workflows_and_all_page_links(self):
        sections=dict(manual_sections())
        for title in (*CHAPTERS.values(),'快速開始','資料保存與金鑰'):self.assertIn(title,sections)
        text='\n'.join(sections.values())
        for word in ('Shift+Enter','不是真正 AI 分析','只存本機','不保證'):self.assertIn(word,text)

    def test_web_help_only_reads_bundled_documents_without_launching_a_process(self):
        with tempfile.TemporaryDirectory() as temp, patch('subprocess.Popen') as process:
            session = WebSession(directory=temp, start_scheduler=False, deployment_defaults=False)
            try:
                bridge = WebBridge(session)
                for name in ('USER-GUIDE', 'DATA-USAGE', 'THIRD-PARTY-LICENSES', 'SKILLS'):
                    result = bridge.call('help', {'name': name})
                    self.assertTrue(result['ok'], result)
                    self.assertTrue(result['data']['html'])
                self.assertFalse(bridge.call('help', {'name': '../config'})['ok'])
                self.assertEqual(session.store.tasks(), [])
                self.assertEqual(session.store.plans(), [])
                process.assert_not_called()
            finally:
                session.close()

    def test_work_hints_distinguish_pending_success_failure_and_cancel(self):
        self.assertIn('尚未執行',work_hint('plan',{'state':'ready'}))
        self.assertIn('不能批准',work_hint('plan',{'state':'expired'}))
        for state,word in [('queued','排隊'),('running','執行'),('succeeded','已完成'),('failed','未完成'),('cancelled','取消')]:
            self.assertIn(word,work_hint('task',{'state':state}))
        self.assertIsNone(work_hint(None,None))
