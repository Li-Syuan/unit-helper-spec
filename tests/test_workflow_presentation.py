"""WebBridge workflow snapshots with synthetic replies and no network."""
import json
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from desktop_app.web_bridge import WebBridge
from desktop_app.web_session import WebSession
from desktop_app.workflow_presenter import detail_text, step_rows


class WorkflowPresentationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.session = WebSession(directory=temp.name, start_scheduler=False, deployment_defaults=False)
        guard = patch.object(self.session.profiles, 'workflow_call', side_effect=AssertionError('Unexpected dispatch'))
        guard.start()
        self.addCleanup(guard.stop)
        self.addCleanup(self.session.close)
        self.bridge = WebBridge(self.session)
        self.pid = self.session.profiles.save('品質分析助理', 'synthetic-id')
        self.session.profiles.set_workflow_capability(
            self.pid, ['planner', 'analysis', 'compose'], verified=True, evidence='synthetic-test-only')
        self.cid = self.call('new_chat')

    def target(self, binding):
        self.assertEqual(binding['profile_id'], self.pid)
        return '品質分析助理'

    def call(self, name, **params):
        result = self.bridge.call(name, params)
        self.assertTrue(result['ok'], result)
        return result['data']

    def wait(self):
        end = time.monotonic() + 30
        while self.session.engine.has_inflight() and time.monotonic() < end:
            time.sleep(.01)
        self.assertFalse(self.session.engine.has_inflight())

    def answer(self,messages,role,binding,context):
        if role=='planner':
            return json.dumps({'message':'請核對資料來源，批准後才執行。','questions':[], 'steps':[
                {'id':'s1','title':'分析資料','kind':'assistant','role':'analysis','profile_id':self.pid,'instruction':'分析原始需求','inputs':[]},
                {'id':'s2','title':'產生日報','kind':'assistant','role':'compose','profile_id':self.pid,'instruction':'整理前置成果','inputs':['s1']}]},ensure_ascii=False)
        return json.dumps({'text':'合成成果 '+role,'facts':{}},ensure_ascii=False)

    def snapshot(self):
        record, = self.call('state', cid=self.cid)['workflows']
        return record, step_rows(record, self.target)

    def prepare(self):
        with patch.object(self.session.profiles, 'workflow_call', side_effect=self.answer) as requests:
            self.call('workflow_discuss', cid=self.cid, text='請分析虛構筆記，再整理日報', planner_id=self.pid)
            self.wait()
            record, rows = self.snapshot()
            self.assertEqual(record['state'], 'ready')
            self.assertEqual(requests.call_count, 1)
            self.assertEqual(self.session.store.tasks(), [])
            self.assertEqual(self.session.store.schedules(), [])
            self.assertEqual([r['state'] for r in rows], ['unapproved', 'unapproved'])
            self.assertIn('待批准', rows[0]['label'])
            self.assertEqual(rows[0]['actor'], '品質分析助理')
            text = detail_text(rows[1], record)
            for expected in ('s1 · 分析資料', '整理前置成果', '尚無紀錄'):
                self.assertIn(expected, text)
            approval = dict(wid=record['id'], revision=record['revision'])
            self.assertFalse(self.bridge.call('workflow_confirm', approval)['ok'])
            self.assertTrue(self.call('workflow_preview', **approval)['ready'])
            requests.assert_called_once()
            return approval

    def test_one_explicit_confirmation_runs_only_displayed_plan_once(self):
        approval = self.prepare()
        with patch.object(self.session.profiles, 'workflow_call', side_effect=self.answer) as requests:
            tid = self.call('workflow_confirm', **approval)
            self.wait()
            self.assertEqual(self.call('workflow_confirm', **approval), tid)
            self.assertEqual(requests.call_count, 2)
        with patch.object(self.session.profiles, 'workflow_call') as requests:
            record, rows = self.snapshot()
            self.assertEqual(len(self.session.store.tasks()), 1)
            self.assertEqual(record['task']['state'], 'succeeded')
            self.assertEqual([row['state'] for row in rows], ['succeeded', 'succeeded'])
            self.assertIn('合成成果 compose', detail_text(rows[1], record))
            requests.assert_not_called()

    def test_actual_running_and_failed_steps_are_retained(self):
        approval = self.prepare()
        started, release = threading.Event(), threading.Event()

        def fail(*args):
            started.set()
            release.wait(8)
            raise ValueError('合成失敗')

        with patch.object(self.session.profiles, 'workflow_call', side_effect=fail):
            self.call('workflow_confirm', **approval)
            try:
                # The first task in a fresh process imports the graph runtime.
                self.assertTrue(started.wait(30))
                _, rows = self.snapshot()
                self.assertEqual([row['state'] for row in rows], ['running', 'queued'])
            finally:
                release.set()
            self.wait()
        record, rows = self.snapshot()
        self.assertEqual(record['task']['state'], 'failed')
        self.assertEqual([row['state'] for row in rows], ['failed', 'blocked'])
        self.assertTrue(rows[0]['observed']['error'])
        self.assertIn(rows[0]['observed']['error'], detail_text(rows[0], record))

    def test_unknown_and_cancelled_are_not_misreported_and_details_do_not_truncate(self):
        binding={'profile_id':self.pid,'revision':1}
        long_text='長篇工作成果\n'*2500
        record={'id':'fixture','state':'approved','task':{'id':'task','state':'failed'},'steps':[
            {'id':'one','title':'保留原文','kind':'assistant','binding':binding,'instruction':long_text,'inputs':[]}],
            'steps_status':[]}
        row=step_rows(record,self.target)[0]
        self.assertEqual(row['state'],'unknown');self.assertIn(long_text,detail_text(row,record))
        record.update(task=None,state='cancelled')
        self.assertEqual(step_rows(record,self.target)[0]['state'],'cancelled')
