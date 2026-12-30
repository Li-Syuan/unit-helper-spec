"""Offline integration of the deep runner with real SQLite, LangGraph and workflow futures."""
import copy
import json
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

from desktop_app.config import DEFAULT
from desktop_app.core import dumps, stamp, uid, utcnow
from desktop_app.deep_run import check_recovery, is_complete
from desktop_app.gateways import GatewayError
from desktop_app.web_session import WebSession


class DeepRunTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.session = WebSession(directory=folder.name, config=copy.deepcopy(DEFAULT), start_scheduler=False)
        self.addCleanup(self.session.close)
        self.service = self.session.workflows
        self.store = self.session.store
        self.calls = []
        self.network = patch('httpx.Client.send', side_effect=AssertionError('unexpected network'))
        self.network.start()
        self.addCleanup(self.network.stop)

    def spec(self, demo=False, search=False):
        from tests.test_search_tools import SEARCH_TOOL
        if demo:
            main = self.session.skills.binding('demo')
        else:
            profiles = self.session.profiles
            profiles.set_endpoint('https://synthetic.example.test/v1')
            profiles.set_wire_mode('assistants')
            pid = profiles.save('合成測試', 'asst_test')
            if search:
                profiles.set_search_policy(profiles.snapshot(pid), {'tools': [SEARCH_TOOL]})
            revision = profiles.snapshot(pid)['revision']
            roles = ['planner', 'compose', 'assess', 'autonomous'] + (['rag'] if search else [])
            with self.store.connection() as db:
                db.execute('INSERT INTO skill_capabilities VALUES(?,?,?,?,?)',
                           (pid, revision, 'proof', dumps(roles), stamp()))
            main = self.session.skills.binding(pid, search)
        deep = dict(hours=48, parallel=2, rounds=3, tools=[{'summary': '合成合計', 'numeric_totals': {'A': '1.01'}}],
                    lessons=['列明日期'])
        agent = dict(version=3, deep=deep, team=[], memories=['筆記'], method={'instructions': '列證據'},
                     requirements=['期間固定'], values={'period': 'Q2'}, order_id=uid(),
                     search=search, search_tools=self.session.profiles.validate(main)['search_policy']['tools'] if search else [],
                     limits=dict(max_actions=120, max_requests=160, timeout_seconds=172800))
        final = dict(id='report', kind='assistant', title='彙整', instruction='列出依據與缺口',
                     role='compose', inputs=[], binding=main)
        steps = [final]
        if search:
            steps.insert(0, dict(final, id='source', role='rag', title='搜尋', instruction='核准來源'))
            final['inputs'] = ['source']
        return dict(id=uid(), revision=1, agent=agent, goal='檢查合成資料', planner=main, steps=steps)

    def insert(self, spec):
        with self.store.connection() as db:
            return self.service._insert_task(db, spec, uid())[0]

    def answer(self, messages, purpose, binding, context):
        sid = context['step_id']
        self.calls.append((sid, messages, context))
        if purpose == 'workflow_plan':
            return dumps(dict(decision='complete', reason='條件符合', replan=''))
        return dumps(dict(text=sid + ' https://example.test/report', facts={'1.A': '1.01'}))

    def work(self, tid, respond=None):
        with patch.object(self.session.profiles, 'respond', side_effect=respond or self.answer):
            self.service.work(tid)
        return self.store.task(tid)

    def wait(self):
        until = time.monotonic() + 10
        while self.session.engine.has_inflight() and time.monotonic() < until:
            time.sleep(.01)
        self.assertFalse(self.session.engine.has_inflight())

    def test_demo_replans_and_reconciles_all_receipts(self):
        spec = self.spec(demo=True)
        final = spec['steps'][0]
        spec['steps'].insert(0, dict(final, id='first', title='整理', instruction='列出原文'))
        final['inputs'] = ['first']
        tid = self.insert(spec)
        task = self.work(tid)
        self.assertEqual(task['state'], 'succeeded', task['error'])
        self.assertFalse(self.calls)
        rows = self.service.get_task_steps(tid)
        self.assertEqual(len(rows), 10)
        self.assertTrue(is_complete(rows))
        self.assertFalse(is_complete(rows[:-1]))
        self.assertEqual(rows[4]['output']['decision']['decision'], 'revise')
        self.assertIn(rows[4]['output']['decision']['replan'], dumps(rows[5]['input']))
        self.assertIn('離線示範', task['result']['report'])
        check_recovery(task, rows)
        for change in ('messages', 'actions', 'budget', 'output', 'step', 'omit', 'tools'):
            with self.subTest(change=change), self.assertRaises(ValueError):
                t, r = copy.deepcopy(task), copy.deepcopy(rows)
                budget = t['payload']['agent_budget']
                if change == 'messages':
                    r[1]['input']['messages'][0]['content'] += '新增條件'
                elif change == 'actions':
                    budget['actions'].pop()
                elif change == 'budget':
                    budget['deadline'] = stamp(utcnow() + timedelta(days=4))
                elif change == 'output':
                    r[-1]['output']['decision']['reason'] = '偽造'
                elif change == 'step':
                    r[0]['input']['definition']['binding']['profile_id'] = 'another'
                elif change == 'tools':
                    budget['requests'].append(rows[-1]['step_id'] + ':tools:' + '0'*64)
                else:
                    r.pop(2)
                check_recovery(t, r)

    def test_parallel_calls_keep_scope_and_single_request_deadline(self):
        tid = self.insert(self.spec())
        gate = threading.Barrier(2, timeout=5)

        def respond(messages, purpose, binding, context):
            if context['step_id'] in ('qa_deep_1_1', 'qa_deep_1_2'):
                gate.wait()
            return self.answer(messages, purpose, binding, context)

        task = self.work(tid, respond)
        self.assertEqual(task['state'], 'succeeded', task['error'])
        budget = task['payload']['agent_budget']
        self.assertEqual(datetime.fromisoformat(budget['deadline']) - datetime.fromisoformat(budget['started_at']),
                         timedelta(hours=48))
        self.assertEqual(len(self.calls), 4)
        self.assertEqual(set(budget['requests']), {sid for sid, _, _ in self.calls})
        for sid, messages, context in self.calls:
            body = json.loads(messages[0]['content'].split('核准工作與輸入：')[1])
            self.assertEqual(body['conditions']['period'], 'Q2')
            self.assertEqual(body['memory_snapshot'], ['筆記'])
            self.assertEqual(body['confirmed_requirements'], ['期間固定'])
            self.assertEqual(body['lessons'], ['列明日期'])
            self.assertEqual(body['method']['instructions'], '列證據')
            self.assertEqual(context['request_deadline_seconds'], 600)
            self.assertFalse(context.get('search_authorized'))
            self.assertNotIn('reserve_tool_round', context)

    def test_cancel_drains_parallel_futures_and_rejects_late_results(self):
        tid = self.insert(self.spec())
        gate, release = threading.Barrier(3, timeout=6), threading.Event()

        def respond(messages, purpose, binding, context):
            gate.wait()
            release.wait(6)
            return self.answer(messages, purpose, binding, context)

        with patch.object(self.session.profiles, 'respond', side_effect=respond):
            with self.session.engine._lock:
                self.session.engine._submit(tid)
            try:
                gate.wait()
                self.session.engine.cancel_task(tid)
                self.assertTrue(self.session.engine.has_inflight())
            finally:
                release.set()
                self.wait()
        self.assertEqual(self.store.task(tid)['state'], 'cancelled')
        self.assertEqual(len(self.calls), 2)
        self.assertTrue(all(r['state'] == 'cancelled' and r['output'] is None
                            for r in self.service.get_task_steps(tid)))

    def test_team_only_receives_selected_sources_and_main_owns_verification(self):
        spec = self.spec()
        profiles = self.session.profiles
        pid = profiles.save('合成分析', 'asst_team')
        profiles.set_workflow_capability(pid, ['analysis'], True, 'fixture-only')
        team = profiles.workflow_binding(pid)
        spec['agent']['team'] = [dict(binding=team, roles=['analysis'])]
        final = spec['steps'][0]
        spec['steps'] = [dict(final, id='a'), dict(final, id='b'),
                         dict(final, id='c', role='analysis', inputs=['b'], binding=team),
                         dict(final, inputs=['a', 'b', 'c'])]
        task = self.work(self.insert(spec))
        self.assertEqual(task['state'], 'succeeded', task['error'])
        rows = self.service.get_task_steps(task['id'])
        self.assertEqual(rows[2]['input']['definition']['binding'], team)
        prompt = rows[2]['input']['messages'][0]['content']
        body = json.loads(prompt.split('核准工作與輸入：')[1])
        self.assertEqual(set(body['sources']), {'qa_deep_1_2'})
        self.assertNotIn('approved_scope', body)
        self.assertTrue(all(r['input']['definition']['binding'] == spec['planner'] for r in rows[3:]))
        spec['steps'][2]['role'] = 'compose'
        self.calls.clear()
        rejected = self.work(self.insert(spec))
        self.assertEqual(rejected['state'], 'failed')
        self.assertFalse(self.calls)

    def test_all_failed_branches_are_visible_unknown_post_blocks_resume(self):
        tid = self.insert(self.spec())

        def fail(messages, purpose, binding, context):
            raise GatewayError('未知原請求 ' + context['step_id'])

        task = self.work(tid, fail)
        rows = self.service.get_task_steps(tid)
        self.assertEqual([r['state'] for r in rows], ['failed', 'failed'])
        for row in rows:
            self.assertIn(row['step_id'], task['error'])
        with patch.object(self.session.profiles, 'inspect_request',
                          side_effect=[{'recoverable': True, 'state': 'polling'}, {'recoverable': False}]):
            self.assertFalse(self.service.recovery(tid)['eligible'])
        with patch.object(self.session.profiles, 'respond') as network, self.assertRaises(ValueError):
            self.service.resume(tid)
        network.assert_not_called()

    def test_known_original_only_after_expiry(self):
        tid = self.insert(self.spec())

        def interrupt(messages, purpose, binding, context):
            if purpose == 'workflow_plan':
                raise GatewayError('原驗收請求中斷')
            return self.answer(messages, purpose, binding, context)

        task = self.work(tid, interrupt)
        self.assertEqual(task['state'], 'failed')
        payload = task['payload']
        then = utcnow() - timedelta(days=3)
        payload['agent_budget'].update(started_at=stamp(then), deadline=stamp(then+timedelta(days=2)))
        previous = copy.deepcopy(payload['agent_budget'])
        with self.store.connection() as db:
            db.execute('UPDATE tasks SET payload=? WHERE id=?', (dumps(payload), tid))
        checked = {'recoverable': True, 'state': 'polling', 'checked_receipt': 'checked'}
        with patch.object(self.session.profiles, 'inspect_request', side_effect=lambda *a, **kw: dict(checked)), \
                patch.object(self.session.profiles, 'respond', side_effect=self.answer):
            self.service.resume(tid)
            self.wait()
        task = self.store.task(tid)
        self.assertEqual(task['state'], 'succeeded', task['error'])
        self.assertEqual(task['payload']['agent_budget'], previous)
        self.assertEqual(len(self.calls), 4)
        self.assertTrue(self.calls[-1][2]['recovery_read_only'])
        self.assertEqual(self.calls[-1][2]['checked_receipt'], 'checked')

    def test_partial_fanout_resume_reuses_one_original_without_replaying_other(self):
        tid = self.insert(self.spec())

        def interrupt(messages, purpose, binding, context):
            value = self.answer(messages, purpose, binding, context)
            if context['step_id'] == 'qa_deep_1_1':
                raise GatewayError('原請求中斷')
            return value

        task = self.work(tid, interrupt)
        self.assertEqual(task['state'], 'failed')
        checked = {'recoverable': True, 'state': 'polling', 'checked_receipt': 'pinned'}
        with patch.object(self.session.profiles, 'inspect_request', side_effect=lambda *a, **kw: dict(checked)), \
                patch.object(self.session.profiles, 'respond', side_effect=self.answer):
            self.service.resume(tid)
            self.wait()
        task = self.store.task(tid)
        self.assertEqual(task['state'], 'succeeded', task['error'])
        calls = [entry for entry in self.calls if entry[0] == 'qa_deep_1_1']
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0][1], calls[1][1])
        self.assertTrue(calls[1][2]['resume'])
        self.assertEqual(calls[1][2]['checked_receipt'], 'pinned')
        self.assertEqual(len([x for x in self.calls if x[0] == 'qa_deep_1_2']), 1)
        self.assertEqual(len(task['payload']['agent_budget']['requests']), 4)

    def test_pause_waits_for_both_workers_reopen_and_resume_original(self):
        tid = self.insert(self.spec())
        with self.assertRaises(ValueError):
            self.service.request_pause(tid)
        gate, release = threading.Barrier(3, timeout=6), threading.Event()

        def respond(messages, purpose, binding, context):
            gate.wait()
            release.wait(6)
            return self.answer(messages, purpose, binding, context)

        with patch.object(self.session.profiles, 'respond', side_effect=respond):
            with self.session.engine._lock:
                self.session.engine._submit(tid)
            try:
                gate.wait()
                self.assertEqual(self.service.request_pause(tid), tid)
                requested = self.store.task(tid)
                self.assertEqual(requested['state'], 'running')
                self.assertTrue(requested['payload']['pause_requested'])
                self.assertFalse(self.service.recovery(tid)['eligible'])
                budget = requested['payload']['agent_budget']
            finally:
                release.set()
                self.wait()
        task = self.store.task(tid)
        self.assertEqual(task['state'], 'paused', task['error'])
        self.assertEqual(task['payload']['agent_budget'], budget)
        rows = self.service.get_task_steps(tid)
        self.assertEqual([r['state'] for r in rows], ['succeeded', 'succeeded'])
        directory = self.session.directory
        self.session.close()
        self.session = WebSession(directory=directory, config=copy.deepcopy(DEFAULT), start_scheduler=False)
        self.addCleanup(self.session.close)
        self.service, self.store = self.session.workflows, self.session.store
        self.assertEqual(self.store.task(tid)['state'], 'paused')
        self.assertFalse(self.session.engine.has_inflight())
        with patch.object(self.session.profiles, 'inspect_request') as inspect, \
                patch.object(self.session.profiles, 'respond', side_effect=self.answer):
            self.assertTrue(self.service.recovery(tid)['eligible'])
            self.assertEqual(self.service.inspect_recovery(tid)['steps'], [])
            self.assertEqual(self.service.resume(tid), tid)
            self.wait()
            inspect.assert_not_called()
        task = self.store.task(tid)
        self.assertEqual(task['state'], 'succeeded', task['error'])
        self.assertNotIn('pause_requested', task['payload'])
        self.assertNotIn('pause_receipt', task['payload'])
        self.assertEqual(task['payload']['agent_budget']['deadline'], budget['deadline'])
        self.assertEqual(task['payload']['agent_budget']['requests'][:2], budget['requests'])
        self.assertEqual(self.service.get_task_steps(tid)[:2], rows)
        self.assertEqual(len(set(sid for sid, _, _ in self.calls)), 4)
        self.assertEqual(len(self.calls), 4)

    def test_paused_expiry_and_cancel_never_dispatch(self):
        spec = self.spec()

        def pause(messages, purpose, binding, context):
            self.service.request_pause(context['run_id'])
            return self.answer(messages, purpose, binding, context)

        for abandon in (False, True):
            tid = self.insert(spec)
            task = self.work(tid, pause)
            self.assertEqual(task['state'], 'paused', task['error'])
            with patch('desktop_app.agent_execution.utcnow', return_value=utcnow()+timedelta(days=3)), \
                    patch.object(self.session.profiles, 'respond') as respond:
                self.assertIn('AGENT_TIME_LIMIT', self.service.recovery(tid)['message'])
                with self.assertRaises(ValueError):
                    self.service.resume(tid)
                if abandon:
                    self.service.abandon(tid)
                else:
                    self.session.engine.cancel_task(tid)
                self.assertEqual(self.store.task(tid)['state'], 'cancelled')
                respond.assert_not_called()

    def test_pause_does_not_mask_failure_or_terminal_assessment(self):
        spec = self.spec()
        for fail in (True, False):
            def respond(messages, purpose, binding, context):
                if fail and context['step_id'] == 'qa_deep_1_1':
                    self.service.request_pause(context['run_id'])
                    raise GatewayError('原請求有錯誤')
                if purpose == 'workflow_plan':
                    self.service.request_pause(context['run_id'])
                return self.answer(messages, purpose, binding, context)

            task = self.work(self.insert(spec), respond)
            self.assertEqual(task['state'], 'failed' if fail else 'succeeded', task['error'])
            if fail:
                self.assertIn('原請求有錯誤', task['error'])
            self.assertNotIn('pause_receipt', task['payload'])

    def test_strict_review_and_duplicate_revision_stop(self):
        spec = self.spec()
        for mode, reason in [('extra', '驗收格式'), ('question', 'AGENT_NEEDS_INPUT'),
                             ('repeat', 'AGENT_NO_PROGRESS'), ('wrong_facts', '工具數值'),
                             ('limit', 'AGENT_ROUND_LIMIT')]:
            def respond(messages, purpose, binding, context):
                if mode == 'wrong_facts':
                    return dumps(dict(text='數值', facts={'1.A': '1.02'}))
                if purpose != 'workflow_plan':
                    return self.answer(messages, purpose, binding, context)
                if mode == 'extra':
                    return dumps(dict(decision='complete', reason='通過', replan='', command='unsupported'))
                if mode == 'question':
                    return dumps(dict(decision='needs_input', reason='缺少資料', replan=''))
                return dumps(dict(decision='revise', reason='需要核對',
                                  replan='補充事證' if mode == 'repeat' else context['step_id']))

            with self.subTest(mode=mode):
                task = self.work(self.insert(spec), respond)
                self.assertEqual(task['state'], 'failed')
                self.assertIn(reason, task['error'])

    def test_search_requires_approved_receipt_and_exact_citation(self):
        from desktop_app.assistant_sessions import AssistantSessions
        from desktop_app.assistants_gateway import session_context
        from desktop_app.search_tools import fingerprint
        spec = self.spec(search=True)
        for mode in ('absent', 'wrong', 'ok'):
            def respond(messages, purpose, binding, context):
                if context.get('search_authorized'):
                    signature = fingerprint(['same batch'])
                    context['reserve_tool_round'](signature)
                    context['reserve_tool_round'](signature)
                    if mode != 'absent':
                        key, rid, _, _ = session_context(binding, purpose, context)
                        call = dict(state='completed', name='internet_search', result='https://example.test/report')
                        AssistantSessions(self.store.path.with_name('assistant-sessions.sqlite3')).save(
                            key, {'thread_id': 'test'}, rid, dict(state='completed',
                            search_fingerprint=fingerprint(spec['agent']['search_tools']),
                            tool_batches=[dict(submit_state='submitted', calls=[call])]))
                if mode == 'wrong' and context['step_id'] == 'qa_deep_1_4':
                    return dumps(dict(text='https://example.test/other', facts={'1.A': '1.01'}))
                return self.answer(messages, purpose, binding, context)

            with self.subTest(mode=mode):
                task = self.work(self.insert(spec), respond)
                self.assertEqual(task['state'], 'succeeded' if mode == 'ok' else 'failed', task['error'])
                budget = task['payload']['agent_budget']
                self.assertEqual(len(budget['requests']), len(budget['actions'])+1)
                if mode != 'ok':
                    self.assertIn('AGENT_NEEDS_INPUT', task['error'])
                else:
                    budget['requests'] = list(budget['actions'])
                    with self.assertRaises(ValueError):
                        check_recovery(task, self.service.get_task_steps(task['id']))
