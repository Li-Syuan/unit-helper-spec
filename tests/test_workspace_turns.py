"""Unified workspace journeys; synthetic providers only, no live services."""
import copy
import json
import re
import sqlite3
import tempfile
import threading
import time
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch
from desktop_app.config import DEFAULT
from desktop_app.web_session import WebSession
from desktop_app.web_bridge import WebBridge
from desktop_app.dialogue_store import DialogueStore
from desktop_app.dialogue_service import DialogueService
from desktop_app.dialogue_provider import ProfileDialogueProvider
from desktop_app.dialogue_routing import parse
from desktop_app.core import dumps,stamp,utcnow
from tests.test_dialogue_recovery import SyntheticProfiles
from test_support.assistants_mock import AssistantsMock


def envelope(kind='chat',text='合成答案',goal='',search=False):
    return json.dumps(dict(version=1,kind=kind,text=text,goal=goal,search=search),ensure_ascii=False,indent=2)


class WorkspaceTurnTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.s=WebSession(directory=self.root,config=copy.deepcopy(DEFAULT),start_scheduler=False)
        self.d=self.s.dialogue;self.w=self.s.workspace
    def tearDown(self):self.s.close();self.tmp.cleanup()
    def wait(self):
        deadline=time.monotonic()+8
        while self.s.engine.has_inflight() and time.monotonic()<deadline:time.sleep(.01)
        self.assertFalse(self.s.engine.has_inflight())
    def profile(self):
        p=self.s.profiles;p.set_endpoint('https://synthetic.example.test/v1');p.set_wire_mode('assistants')
        return p.save('合成助理','asst_synthetic')

    def planner_profile(self):
        pid=self.profile()
        with self.s.store.connection() as db:
            db.execute('INSERT INTO skill_capabilities VALUES(?,?,?,?,?)',
                       (pid,self.s.profiles.snapshot(pid)['revision'],'proof',dumps(['planner','compose','assess','autonomous']),stamp()))
        return pid

    def test_single_turn_plan_confirmation_reopen_dedup_and_independent_deletion(self):
        t=self.d.start('auto');tid=t['id']
        r=self.w.send(tid,'請整理本週已完成的文字工作報告','work-1');self.wait()
        r=self.w.state(tid);job=r['work'];self.assertTrue(r['composing_work']);self.assertFalse(self.s.store.tasks())
        again=self.w.propose(tid,'work-1');self.assertEqual(again['work']['id'],job['id']);self.assertEqual(len(self.s.agents.list()),1)
        self.assertEqual(self.w.send(tid,'請整理本週已完成的文字工作報告','work-1')['work']['id'],job['id'])
        with self.assertRaises(ValueError):self.w.send(tid,'不同內容','work-1')
        self.s.agents.preview(job['id'],job['revision']);self.s.agents.confirm(job['id'],job['revision'],True);self.wait()
        r=self.w.state(tid);self.assertEqual(r['work']['task']['state'],'succeeded');self.assertFalse(r['composing_work'])
        progress=self.w.jobs()[0]['progress']
        self.assertEqual(progress['last_role'],'compose')
        self.assertEqual(progress['completed'],1)
        self.assertEqual(progress['remaining_requests'],10)
        self.assertIsNone(progress['next'])
        before=len(self.s.store.tasks());self.s.close()
        self.s=WebSession(directory=self.root,config=copy.deepcopy(DEFAULT),start_scheduler=False);self.w=self.s.workspace;self.d=self.s.dialogue
        self.assertEqual(self.w.state(tid)['work']['id'],job['id']);self.assertEqual(len(self.s.store.tasks()),before)
        p=self.d.preview_delete('threads',[tid]);self.d.confirm_delete(p['token'])
        self.assertTrue(self.s.agents.state(job['id'])['source_deleted']);self.assertEqual(len(self.s.store.tasks()),before)

    def test_router_summary_cannot_replace_original_lots_corrections_and_format(self):
        from test_support.work_comparison import PROMPT
        tid=self.d.start('auto')['id']
        hint='請將 A12 合格 289 件整理為週報'
        raw=envelope('work',goal=hint)
        response=dict(text='合成答案',answers={},route=parse(raw),wire=raw)
        with patch.object(self.d.provider,'respond_context',return_value=response):
            self.w.send(tid,PROMPT,'batch-correction')
            self.wait()
        job=self.w.state(tid)['work']
        self.assertEqual(job['goal'],PROMPT)
        self.assertEqual(job['routing_hint'],hint)
        self.assertEqual(job['authority']['goal'],PROMPT)
        self.assertNotIn(hint,dumps(job['authority']))
        self.assertEqual(self.w.propose(tid,'batch-correction')['work']['id'],job['id'])
        self.assertFalse(self.s.store.tasks())
        self.assertEqual(self.d.state(tid)['messages'][0]['text'],PROMPT)
        self.assertEqual(self.w.state(tid)['routes'][0]['proposal']['goal'],hint)

    def test_jobs_bulk_progress_and_latest_occurrence(self):
        from contextlib import contextmanager
        store=self.s.store
        now=stamp()
        with store.connection() as db:
            for n in range(100):
                flow='flow'+str(n)
                job={'kind':'agent-v1','workflow_id':flow,'source_thread':None}
                db.execute("INSERT INTO work_orders VALUES(?,1,'draft',?,?,?)",(flow,dumps(job),now,now))
                db.execute("INSERT INTO workflows VALUES(?,?,?,1,'approved',?,'[]','[]','[]','',?,NULL,?,?)",
                           (flow,'cid',flow,'{}',flow,now,now))
                payload={'workflow':{'id':flow,'agent':{'version':2,'limits':{'max_requests':12,'max_actions':6}}},
                         'agent_budget':{'actions':['qa_action_1'],'requests':['qa_decide_1','qa_action_1']}}
                db.execute("INSERT INTO tasks(id,kind,state,payload,result,request_hash,created_at) VALUES(?,'workflow','succeeded',?,?,?,?)",
                           (flow,dumps(payload),dumps({'report':'x'*8000}),'hash',now))
                db.execute("INSERT INTO workflow_steps VALUES(?,?,1,'succeeded',?,NULL,'')",
                           (flow,'qa_action_1',dumps({'definition':{'role':'compose'}})))
            db.execute("INSERT INTO tasks(id,kind,state,payload,request_hash,created_at) VALUES('latest','workflow','running',?,'hash',?)",
                       (dumps(payload),now))
        queries=[]
        connection=store.connection
        @contextmanager
        def observe():
            with connection() as db:
                db.set_trace_callback(queries.append)
                yield db
        with patch.object(store,'connection',observe):
            jobs=self.w.jobs()
        self.assertEqual(len(jobs),100)
        self.assertEqual(len(queries),1)
        last=next(job for job in jobs if job['workflow_id']=='flow99')
        self.assertEqual((last['state'],last['task_id']),('running','latest'))
        self.assertEqual(sum(job['progress']['completed'] for job in jobs),99)
        self.assertNotIn('xxxx',dumps(jobs))

    def test_inline_restart_selects_new_plan_before_questions_and_survives_reopen(self):
        tid=self.d.start('auto')['id']
        self.w.send(tid,'請整理本週已完成的文字工作報告','first-work')
        self.wait()
        original=self.w.state(tid)['work']
        ask={'action':'ask','profile_id':'','role':'','instruction':'請指定日期','inputs':[],'reason':'缺日期'}
        with patch.object(self.s.workflows.profiles,'workflow_call',return_value=dumps(ask)):
            self.s.agents.preview(original['id'],original['revision'])
            self.s.agents.confirm(original['id'],original['revision'],True)
            self.wait()
        failed=self.w.state(tid)['work']['task']
        self.assertIn('AGENT_NEEDS_INPUT',failed['error'])
        bridge=WebBridge(self.s)
        payload={'source_thread':tid,'job_id':original['id'],'prior_task_id':failed['id'],
                 'profile_id':'demo','goal':'只整理本週資料'}
        question={'id':'day','text':'哪一天？','type':'text','options':[]}
        with patch.object(self.s.agents,'planning',return_value={'message':'請指定','questions':[question],'steps':[]}) as plan:
            other=self.d.start('auto')['id']
            self.assertFalse(bridge.call('workspace_restart',dict(payload,source_thread=other))['ok'])
            self.assertFalse(bridge.call('workspace_restart',dict(payload,prior_task_id='changed'))['ok'])
            plan.assert_not_called()
            result=bridge.call('workspace_restart',payload)
            self.assertTrue(result['ok'],result)
            self.wait()
            self.assertFalse(bridge.call('workspace_restart',payload)['ok'])
            plan.assert_called_once()
        state=self.w.state(tid)
        new=state['work']
        self.assertEqual(state['active_job'],result['data']['id'])
        self.assertEqual(new['prior_task_id'],failed['id'])
        self.assertEqual(state['routes'][0]['job_id'],original['id'])
        self.assertFalse(new['memory_snapshot'])
        self.assertNotIn('請指定日期',dumps(new['discussion']))
        self.assertTrue(bridge.call('workspace_reply',{'id':tid,'job_id':new['id'],'revision':new['revision'],
                                                      'text':'限定一天','answers':{'day':'週三'}})['ok'])
        self.wait()
        self.s.close()
        self.s=WebSession(directory=self.root,config=copy.deepcopy(DEFAULT),start_scheduler=False)
        self.w=self.s.workspace;self.d=self.s.dialogue
        restored=self.w.state(tid)['work']
        self.assertEqual(restored['id'],new['id'])
        self.assertEqual(restored['state'],'ready')
        self.assertIn('週三',dumps(restored['discussion']))
        self.assertIsNone(restored['task'])
        self.assertEqual(len(self.s.store.tasks()),1)

    def test_shared_source_stays_protected_until_both_create_and_reply_finish(self):
        tid=self.d.start('auto')['id']
        first=self.s.agents.create('demo','第一份',source_thread=tid)
        self.wait()
        first=self.s.agents.state(first['id'])
        entered=[threading.Event(),threading.Event()]
        release=[threading.Event(),threading.Event()]
        plan=self.s.agents.planning
        def blocked(flow,resume=False):
            index=int(flow['goal']=='第二份')
            entered[index].set()
            release[index].wait(10)
            return plan(flow,resume=resume)
        with patch.object(self.s.agents,'planning',side_effect=blocked):
            try:
                self.s.agents.reply(first['id'],first['revision'],'補充條件')
                self.s.agents.create('demo','第二份',source_thread=tid)
                self.assertTrue(all(event.wait(3) for event in entered))
                with self.assertRaises(ValueError):self.d.preview_delete('threads',[tid])
                future=self.s.workflows.planning[first['workflow_id']]
                release[0].set()
                future.result(5)
                with self.assertRaises(ValueError):self.d.preview_delete('threads',[tid])
            finally:
                for event in release:event.set()
                self.wait()
        self.assertTrue(self.d.preview_delete('threads',[tid])['token'])

    def test_done_planning_does_not_block_while_callback_is_draining(self):
        from concurrent.futures import Future
        tid=self.d.start('auto')['id']
        future=Future()
        entered=threading.Event()
        released=threading.Event()
        def hold_callback(_):
            entered.set()
            released.wait(10)
        future.add_done_callback(hold_callback)
        self.d.watch_planning(tid,future)
        self.assertTrue(self.d.planning_pending(tid))
        thread=threading.Thread(target=future.set_result,args=(None,))
        thread.start()
        try:
            self.assertTrue(entered.wait(3))
            self.assertFalse(self.d.planning_pending(tid))
            self.assertTrue(self.d.preview_delete('threads',[tid])['token'])
        finally:
            released.set()
            thread.join(5)
        self.assertFalse(thread.is_alive())

    def test_recovered_planning_guards_source_even_after_cancel(self):
        tid=self.d.start('auto')['id']
        pid=self.planner_profile()
        with patch.object(self.s.profiles,'respond',side_effect=RuntimeError('interrupted')):
            order=self.s.agents.create(pid,'規劃測試',source_thread=tid)
            self.wait()
        self.assertEqual(self.s.agents.state(order['id'])['state'],'draft')
        entered=threading.Event();release=threading.Event()
        def block(*args,**kwargs):
            entered.set();release.wait(10)
            raise RuntimeError('stopped')
        with patch.object(self.s.profiles,'inspect_request',return_value={'recoverable':True,'state':'polling'}), \
                patch.object(self.s.profiles,'respond',side_effect=block) as response:
            try:
                self.s.agents.recover(order['id'])
                self.assertTrue(entered.wait(3))
                self.assertTrue(response.call_args.kwargs['context']['resume'])
                self.s.agents.cancel(order['id'])
                with self.assertRaises(ValueError):self.d.preview_delete('threads',[tid])
            finally:
                release.set();self.wait()
        self.assertTrue(self.d.preview_delete('threads',[tid])['token'])

    def interrupted_stages(self,after=1,*,ask=False):
        from desktop_app.autonomous import AutonomousRun
        tid=self.d.start('auto')['id']
        pid=self.planner_profile()
        steps=[dict(id=f's{i}',title=f'階段{i}',kind='assistant',role='compose',profile_id=pid,
                    instruction=f'產出第{i}段',inputs=[] if i==1 else ['s1']) for i in (1,2)]
        replies=[dumps(dict(message='分段整理',questions=[],steps=steps))]
        for i in (1,2):
            replies.extend([dumps(dict(action='compose',role='compose',profile_id=pid,reason='整理',
                                       instruction=f'整理第{i}段',inputs=[] if i==1 else ['qa_action_1'])),
                            dumps(dict(text=f'原階段成果{i}',facts={}))])
        if ask:
            replies[3:]=[dumps(dict(action='ask',role='',profile_id='',reason='缺少日期',
                                    instruction='請補日期',inputs=[]))]
        act=AutonomousRun.act
        def interrupt(run,index):
            done=act(run,index)
            if not ask and index+1==after:raise OSError('synthetic interruption after commit')
            return done
        with patch.object(self.s.profiles,'respond',side_effect=replies),patch.object(AutonomousRun,'act',interrupt):
            job=self.s.agents.create(pid,'原分段工作',source_thread=tid)
            self.wait()
            job=self.w.select(tid,job['id'])['work']
            self.s.agents.preview(job['id'],job['revision'])
            self.s.agents.confirm(job['id'],job['revision'],True)
            self.wait()
        work=self.w.state(tid)['work']
        self.assertIn('AGENT_NEEDS_INPUT' if ask else 'WORKFLOW_RECOVERY_REQUIRED',work['task']['error'])
        self.assertEqual(len(work['steps_status']),3 if ask else 2*after)
        return tid,work

    def test_staged_ask_allows_only_new_plan_with_matching_receipts(self):
        tid,work=self.interrupted_stages(ask=True)
        task=work['task']
        with patch.object(self.s.profiles,'respond') as network, \
                patch.object(self.s.profiles,'inspect_request') as inspect, \
                patch.object(self.s.workflows,'discuss') as plan:
            self.assertEqual(work['next_action'],'supplement')
            self.assertEqual(self.w.jobs()[0]['progress']['next'],'supplement')
            with self.assertRaisesRegex(ValueError,'補充資料'):self.s.agents.recover(work['id'])
            for case in ('extra','missing','tools','transfer','wrong_error','nonterminal_ask'):
                payload=copy.deepcopy(task['payload'])
                requests=payload['agent_budget']['requests']
                output=copy.deepcopy(work['steps_status'][1]['output'])
                decision=copy.deepcopy(work['steps_status'][0]['output'])
                if case=='extra':requests.append('qa_action_2')
                if case=='missing':requests.pop()
                if case=='tools':requests.append('qa_action_1:tools:unexpected')
                if case=='transfer':output['transfer']['text']='錯置資料'
                if case=='nonterminal_ask':decision=work['steps_status'][2]['output']
                with self.s.store.connection() as db:
                    db.execute('UPDATE tasks SET payload=?,error=? WHERE id=?',
                               (dumps(payload),'AGENT_TIME_LIMIT：到期' if case=='wrong_error' else task['error'],task['id']))
                    db.execute('UPDATE workflow_steps SET output=? WHERE task_id=? AND position=1',(dumps(output),task['id']))
                    db.execute('UPDATE workflow_steps SET output=? WHERE task_id=? AND position=0',(dumps(decision),task['id']))
                with self.subTest(case=case):
                    self.assertIsNone(self.w.jobs()[0]['progress']['next'])
                    self.assertIsNone(self.w.state(tid)['work']['next_action'])
                    with self.assertRaises(ValueError):self.w.restart(tid,work['id'],task['id'],work['profile_id'],'不允許')
            plan.assert_not_called()
            with self.s.store.connection() as db:
                db.execute('UPDATE tasks SET payload=?,error=? WHERE id=?',(dumps(task['payload']),task['error'],task['id']))
                for row in work['steps_status'][:2]:
                    db.execute('UPDATE workflow_steps SET output=? WHERE task_id=? AND position=?',
                               (dumps(row['output']),task['id'],row['position']))
            new=self.w.restart(tid,work['id'],task['id'],work['profile_id'],'補上日期後的新需求')
            plan.assert_called_once()
            self.assertEqual(new['prior_task_id'],task['id'])
            self.assertIsNone(new['task'])
            self.assertEqual(self.s.store.task(task['id']),task)
            inspect.assert_not_called()
            network.assert_not_called()

    def test_staged_local_limit_cannot_hide_orphan_or_unknown_request(self):
        tid,work=self.interrupted_stages()
        task=work['task']
        with patch('desktop_app.agent_execution.utcnow',return_value=utcnow()+timedelta(days=1)), \
                patch.object(self.s.profiles,'inspect_request',return_value={'recoverable':False,'state':'run_outcome_unknown'}) as inspect, \
                patch.object(self.s.workflows,'discuss') as plan:
            for case in ('valid','extra','missing','tools','transfer','unverified','unknown'):
                payload=copy.deepcopy(task['payload'])
                requests=payload['agent_budget']['requests']
                output=copy.deepcopy(work['steps_status'][1]['output'])
                if case=='extra':requests.append('qa_decide_2')
                if case=='missing':requests.pop()
                if case=='tools':requests.append('qa_action_1:tools:unexpected')
                if case=='transfer':output['transfer']={}
                if case=='unverified':output['unverified']=True
                with self.s.store.connection() as db:
                    db.execute('UPDATE tasks SET payload=?,error=? WHERE id=?',(dumps(payload),'AGENT_TIME_LIMIT：到期',task['id']))
                    db.execute('UPDATE workflow_steps SET state=?,output=? WHERE task_id=? AND position=1',
                               ('failed' if case=='unknown' else 'succeeded',None if case=='unknown' else dumps(output),task['id']))
                with self.subTest(case=case):
                    expected='supplement' if case=='valid' else None
                    self.assertEqual(self.w.jobs()[0]['progress']['next'],expected)
                    self.assertEqual(self.w.state(tid)['work']['next_action'],expected)
                    if case!='valid':
                        with self.assertRaises(ValueError):self.w.restart(tid,work['id'],task['id'],work['profile_id'],'不允許')
            self.assertTrue(inspect.called)
            self.assertTrue(all(not call.kwargs.get('remote') for call in inspect.call_args_list))
            plan.assert_not_called()

    def test_expired_interrupted_stage_boundary_allows_only_a_new_proposal(self):
        tid,work=self.interrupted_stages()
        task=work['task']
        def check(action):
            self.assertEqual(self.w.jobs()[0]['progress']['next'],action)
            self.assertEqual(self.w.state(tid)['work']['next_action'],action)
        with patch.object(self.s.profiles,'respond') as network,patch.object(self.s.profiles,'inspect_request') as inspect:
            check('inspect')
            with self.assertRaises(ValueError):
                self.w.restart(tid,work['id'],task['id'],work['profile_id'],'不得搶先重規劃')
            with patch('desktop_app.agent_execution.utcnow',return_value=utcnow()+timedelta(days=1)):
                check('supplement')
                with self.s.store.connection() as db:
                    db.execute("UPDATE tasks SET error='應用程式已中斷；未自動重送。' WHERE id=?",(task['id'],))
                check('supplement')
                prior=self.s.store.task(task['id'])
                with self.assertRaises(ValueError):self.s.agents.recover(work['id'])
                with patch.object(self.s.agents,'planning',return_value={'message':'補問','questions':[
                        {'id':'day','text':'哪一天？','type':'text','options':[]}],'steps':[]}) as plan:
                    self.w.restart(tid,work['id'],task['id'],work['profile_id'],'按新日期規劃')
                    self.wait()
                    plan.assert_called_once()
                new=self.w.state(tid)['work']
                self.assertEqual(new['prior_task_id'],task['id'])
                self.assertIsNone(new['task'])
                self.assertNotIn('原階段成果',dumps(new['discussion']))
                self.assertEqual(self.s.store.task(task['id']),prior)
                self.assertEqual(len(self.s.store.tasks()),1)
            network.assert_not_called()
            inspect.assert_not_called()

    def test_expired_stages_reject_damaged_receipts_and_outstanding_requests(self):
        tid,work=self.interrupted_stages()
        task=work['task']
        with patch('desktop_app.agent_execution.utcnow',return_value=utcnow()+timedelta(days=1)), \
                patch.object(self.s.profiles,'inspect_request',return_value={'recoverable':False,'state':'run_outcome_unknown'}), \
                patch.object(self.s.workflows,'discuss') as plan:
            for case in ('extra','missing','unknown','transfer','tools','wrong_error'):
                payload=copy.deepcopy(task['payload'])
                requests=payload['agent_budget']['requests']
                output=copy.deepcopy(work['steps_status'][1]['output'])
                if case=='extra':requests.append('qa_decide_2')
                if case=='missing':requests.pop()
                if case=='tools':requests.append('qa_action_1:tools:unexpected')
                if case=='transfer':output['transfer']={}
                with self.s.store.connection() as db:
                    db.execute('UPDATE tasks SET payload=?,error=? WHERE id=?',
                               (dumps(payload),'WORKFLOW_STEP_FAILED' if case=='wrong_error' else task['error'],task['id']))
                    db.execute('UPDATE workflow_steps SET state=?,output=? WHERE task_id=? AND position=1',
                               ('interrupted' if case=='unknown' else 'succeeded',None if case=='unknown' else dumps(output),task['id']))
                with self.subTest(case=case):
                    self.assertIsNone(self.w.jobs()[0]['progress']['next'])
                    self.assertIsNone(self.w.state(tid)['work']['next_action'])
                    with self.assertRaises(ValueError):self.w.restart(tid,work['id'],task['id'],work['profile_id'],'不允許')
            plan.assert_not_called()

    def test_expired_final_stage_still_uses_original_recovery(self):
        tid,work=self.interrupted_stages(after=2)
        with patch('desktop_app.agent_execution.utcnow',return_value=utcnow()+timedelta(days=1)):
            self.assertEqual(self.w.jobs()[0]['progress']['next'],'inspect')
            self.assertEqual(self.w.state(tid)['work']['next_action'],'inspect')
            with self.assertRaises(ValueError):
                self.w.restart(tid,work['id'],work['task']['id'],work['profile_id'],'不可重規劃完整成果')

    def test_expired_reserved_request_does_not_unlock_a_new_plan(self):
        tid=self.d.start('auto')['id']
        pid=self.planner_profile()
        plan=dumps({'message':'合成計畫','questions':[],'steps':[
            {'id':'compose','title':'整理','kind':'assistant','role':'compose',
             'profile_id':pid,'instruction':'只整理提供的資料','inputs':[]}]})
        with patch.object(self.s.profiles,'respond',side_effect=[plan,ValueError('AGENT_TIME_LIMIT：合成逾時')]):
            job=self.s.agents.create(pid,'原工作',source_thread=tid)
            self.wait()
            job=self.w.select(tid,job['id'])['work']
            self.s.agents.preview(job['id'],job['revision'])
            self.s.agents.confirm(job['id'],job['revision'],True)
            self.wait()
        failed=self.w.state(tid)['work']['task']
        self.assertIn('AGENT_TIME_LIMIT',failed['error'])
        with patch.object(self.s.workflows,'discuss',side_effect=AssertionError('new plan')) as discuss:
            for state in ('run_outcome_unknown','polling','not_found','tool_submit_unknown'):
                with self.subTest(state=state), patch.object(self.s.profiles,'inspect_request',
                        return_value={'state':state,'recoverable':state=='polling'}) as inspect:
                    expected='inspect' if state=='polling' else None
                    self.assertEqual(self.w.jobs()[0]['progress']['next'],expected)
                    self.assertEqual(self.w.state(tid)['work']['next_action'],expected)
                    with self.assertRaisesRegex(ValueError,'送出結果未明'):
                        self.w.restart(tid,job['id'],failed['id'],pid,'另開工作')
                    self.assertTrue(all(not call.kwargs.get('remote') for call in inspect.call_args_list))
            discuss.assert_not_called()
        self.assertEqual(len(self.s.agents.list()),1)

    def test_ambiguity_cancel_stale_source_and_no_provider_authority(self):
        for raw in [envelope()+"x",envelope('chat',goal='execute'),envelope('work',goal='x').replace('"search": false','"search": 1'),dumps({'version':1,'kind':'work','text':'x','goal':'x','search':False,'approved':True})]:
            with self.assertRaises(ValueError):parse(raw)
        for raw in [envelope(kind=[]),envelope(text='  '),envelope().replace('"version": 1','"version": 1,"version": 1')]:
            with self.assertRaises(ValueError):parse(raw)
        t=self.d.start('auto');r=self.w.send(t['id'],'幫我處理一下','clarify')
        self.assertIsNone(r['work']);self.assertFalse(self.s.store.tasks())
        self.w.choose(t['id'],'clarify','chat')
        with self.assertRaises(ValueError):self.w.choose(t['id'],'clarify','work')
        self.assertFalse(self.s.agents.list())
        t=self.d.start('auto');self.w.send(t['id'],'幫我處理一下','old');self.w.send(t['id'],'你好','new')
        with self.assertRaises(ValueError):self.w.choose(t['id'],'old','work')
        with self.assertRaises(ValueError):self.w.choose(t['id'],'old','chat')

    def test_raw_json_history_ten_turns_two_threads_real_sdk_mock_and_reopen(self):
        raw=envelope(text='字元及格式保留\n合成回覆');mock=AssistantsMock(reply=raw)
        provider=ProfileDialogueProvider(SyntheticProfiles(self.root/'profiles.json',mock.handle))
        path=self.root/'wire.sqlite3';d=DialogueService(DialogueStore(path),provider);d.routing_allowed=lambda _:True
        a=d.start('auto','company:fixture:1',memory_snapshot=[{'text':'合成固定記憶'}]);b=d.start('auto','company:fixture:1')
        try:
            for n in range(10):
                for t in (a,b):d.send(t['id'],'第'+str(n)+'輪',t['id']+str(n))
                if n==4:d.close();d=DialogueService(DialogueStore(path),provider);d.routing_allowed=lambda _:True
            self.assertEqual(len(mock.runs),20);self.assertEqual(len(mock.threads),2)
            self.assertEqual(d.state(a['id'])['messages'][1]['text'],'字元及格式保留\n合成回覆')
            with d.store.connect() as db:self.assertEqual(db.execute('SELECT wire FROM dialogue_routes LIMIT 1').fetchone()[0],raw)
            posts=[r for r in mock.requests if r[0]=='POST' and r[1].endswith('/runs')]
            self.assertTrue(all(r[2]['tool_choice']=='none' for r in posts))
            self.assertEqual(sum('合成固定記憶' in r[2].get('content','') for r in mock.requests if r[0]=='POST'),1)
        finally:d.close()

    def test_unknown_send_and_late_cancel_never_create_jobs(self):
        t=self.d.start('auto');tid=t['id'];entered=threading.Event();release=threading.Event();errors=[]
        def responder(*a):
            entered.set();release.wait(3);raw=envelope('work',goal='合成工作');return dict(text='合成答案',answers={},route=parse(raw),wire=raw)
        def run():
            try:self.w.send(tid,'請整理文字','pending')
            except ValueError as ex:errors.append(ex)
        with patch.object(self.d.provider,'respond_context',side_effect=responder):
            worker=threading.Thread(target=run);worker.start();self.assertTrue(entered.wait(2));self.d.stop(tid)
            with self.assertRaises(ValueError):self.d.preview_delete('threads',[tid])
            release.set();worker.join(3)
        self.assertTrue(errors);self.assertFalse(self.s.agents.list());self.assertFalse(self.s.store.tasks())
        with patch.object(self.d.provider,'respond_context',side_effect=AssertionError('must not retry')):
            with self.assertRaises(ValueError):self.w.send(tid,'請整理文字','pending')

    def test_local_link_failure_reconciles_without_second_plan_or_dispatch(self):
        t=self.d.start('auto');tid=t['id'];entered=threading.Event();release=threading.Event()
        original=self.s.agents.planning
        def blocked(*args,**kwargs):
            entered.set();release.wait(3);return original(*args,**kwargs)
        with self.d.store.connect() as db:
            db.execute("CREATE TRIGGER fail_link BEFORE UPDATE OF job_id ON dialogue_routes BEGIN SELECT RAISE(ABORT,'synthetic write failure'); END")
        with patch.object(self.s.agents,'planning',side_effect=blocked):
            try:
                with self.assertRaises(sqlite3.IntegrityError):self.w.send(tid,'請整理文字工作報告','stable')
                self.assertTrue(entered.wait(2))
                with self.assertRaises(ValueError):self.d.preview_delete('threads',[tid])
            finally:release.set();self.wait()
        job=self.s.agents.list()[0]
        with self.d.store.connect() as db:db.execute('DROP TRIGGER fail_link')
        with patch.object(self.s.workflows,'discuss',side_effect=AssertionError('repeat planning')):
            r=self.w.state(tid);self.assertEqual(r['routes'][0]['job_id'],job['id'])
            r=self.w.propose(tid,'stable');self.assertEqual(r['work']['id'],job['id'])
        self.assertEqual(len(self.s.agents.list()),1);self.assertFalse(self.s.store.tasks())

    def test_schema4_backup_and_failed_upgrade_roll_back(self):
        path=self.root/'old.sqlite3'
        with sqlite3.connect(path) as db:
            DialogueStore._upgrade(db);DialogueStore._continuity_upgrade(db);DialogueStore._folders_upgrade(db)
            db.execute("INSERT INTO threads VALUES('old','chat','demo-general','{}',1,'now')")
        original=DialogueStore._workspace_upgrade
        def fail(db):original(db);raise RuntimeError('synthetic rollback')
        with patch.object(DialogueStore,'_workspace_upgrade',side_effect=fail):
            with self.assertRaises(RuntimeError):DialogueStore(path)
        with sqlite3.connect(path) as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0],4)
            self.assertIsNone(db.execute("SELECT name FROM sqlite_master WHERE name='dialogue_routes'").fetchone())
        store=DialogueStore(path);self.assertEqual(DialogueService(store).state('old')['mode'],'chat')
        backups=list(self.root.glob('old.sqlite3.pre-v5-*.bak'));self.assertEqual(len(backups),2)
        for p in backups:
            with sqlite3.connect(p) as db:self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0],'ok')

    def activation_reply(self,messages,purpose,binding,context=None):
        self.calls.append((purpose,context));pid=binding['profile_id'];sid=context.get('step_id','')
        if context.get('operation')=='activation':
            marker=re.search(r'QA-[a-f0-9]+',dumps(messages)).group()
            second=context['request_id'].endswith(':1')
            return envelope('work' if second else 'chat',marker if second else 'OK',marker if second else '')
        if sid=='planner':return dumps({'message':'合成','questions':[],'steps':[{'id':'compose','title':'整理','kind':'assistant','role':'compose','profile_id':pid,'instruction':'指定文字','inputs':[]}]})
        if sid=='compose':return dumps({'text':'合成','facts':{'sample':'6.60'}})
        if sid=='assess':return dumps({'decision':'needs_input','step_id':'','reason':'缺少來源'})
        return dumps({'action':'ask' if sid=='decision_3' else 'compose','profile_id':'' if sid=='decision_3' else pid,'role':'' if sid=='decision_3' else 'compose','instruction':'合成案例','inputs':['qa_action_1'] if sid=='decision_2' else [],'reason':'合成'})

    def test_activation_eight_calls_separate_proofs_no_search_and_version_guard(self):
        pid=self.profile();self.calls=[]
        with self.assertRaises(ValueError):self.s.activation.run(pid,False)
        with patch.object(self.s.profiles,'respond',side_effect=self.activation_reply):r=self.s.activation.run(pid,True)
        self.assertEqual(len(self.calls),8);self.assertEqual(len(r['stages']),3);self.assertTrue(all(x['passed'] for x in r['stages']))
        self.assertTrue(all(not c.get('search_authorized') for _,c in self.calls));aid=r['assistant_id'];self.assertTrue(self.w.allowed(aid))
        self.assertFalse(self.s.store.tasks());self.assertFalse(self.s.store.schedules())
        from tests.test_search_tools import SEARCH_TOOL
        self.s.profiles.set_search_policy(self.s.profiles.snapshot(pid),{'tools':[SEARCH_TOOL]})
        current=self.s.profiles.snapshot(pid);self.assertFalse(self.w.allowed(f"company:{pid}:{current['revision']}"))

    def test_partial_activation_chat_only_and_cancel_stops_later_requests(self):
        pid=self.profile();self.calls=[]
        def plain(messages,purpose,binding,context=None):
            if context.get('operation')=='activation':return 'OK' if context['request_id'].endswith(':0') else re.search(r'QA-[a-f0-9]+',dumps(messages)).group()
            return 'bad format'
        with patch.object(self.s.profiles,'respond',side_effect=plain):r=self.s.activation.run(pid,True)
        self.assertTrue(r['stages'][0]['passed']);self.assertFalse(r['stages'][0]['routing_passed']);self.assertFalse(r['stages'][1]['passed'])
        self.assertEqual(self.s.activation.status()['chat_profiles'][0]['chat_status'],'passed');self.assertFalse(self.w.allowed(r['assistant_id']))
        def cancel(messages,purpose,binding,context=None):
            value=self.activation_reply(messages,purpose,binding,context);self.s.activation.cancel(pid);return value
        with patch.object(self.s.profiles,'respond',side_effect=cancel):r=self.s.activation.run(pid,True)
        self.assertEqual(len(self.calls),1);self.assertTrue(r['cancelled']);self.assertFalse(r['stages'][0]['passed'])

    def test_new_threads_require_the_full_work_contract_without_rewriting_old_threads(self):
        pid=self.profile();self.calls=[]
        bridge=WebBridge(self.s)
        def modes(aid):
            web=bridge.call('dialogue_catalog')['data']['assistants']
            cli=bridge.call('workspace_catalog')['data']
            self.assertEqual(web,cli)
            return next(row for row in web if row['id']==aid)['automatic']
        with patch.object(self.s.profiles,'respond',side_effect=self.activation_reply):
            result=self.s.activation.test(pid,True,routing=True)
            aid=result['assistant_id']
            self.assertTrue(self.w.allowed(aid))
            self.assertFalse(modes(aid))
            self.s.agents.probe(pid,True)
            self.assertFalse(modes(aid))
            self.s.agents.autonomy_probe(pid,True)
            self.assertTrue(modes(aid))
        self.assertEqual(len(self.calls),8)
        previous=self.d.start('auto',aid)
        with patch.object(self.s.profiles,'respond',return_value='invalid action'):
            self.assertFalse(self.s.agents.autonomy_probe(pid,True)['passed'])
        with patch.object(self.s.profiles,'respond',side_effect=AssertionError('unexpected request')):
            self.assertFalse(modes(aid))
            self.assertTrue(self.w.allowed(aid))
            preview=self.s.continuity.continuation_preview(previous['id'],aid,'手動保留的摘要')
            new=self.s.continuity.continuation_confirm(preview['token'])
            self.assertEqual((new['mode'],new['draft_text']),('chat','手動保留的摘要'))
            self.assertEqual(self.d.state(previous['id'])['mode'],'auto')
            self.assertFalse(self.s.store.tasks())

    def test_activation_rejects_missing_or_mismatched_revision_and_a_change_between_stages(self):
        pid=self.profile();self.calls=[]
        revision=self.s.profiles.snapshot(pid)['revision']
        bridge=WebBridge(self.s)
        payload={'profile_id':pid,'consent':True}
        with patch.object(self.s.profiles,'respond',side_effect=self.activation_reply):
            for wrong in ({},{'revision':None},{'revision':True},{'revision':revision+1}):
                self.assertFalse(bridge.call('activation_run',{**payload,**wrong})['ok'])
            self.assertFalse(self.calls)
            probe=self.s.agents.probe
            def changed_before_reservation(*args,**kwargs):
                from tests.test_search_tools import SEARCH_TOOL
                self.s.profiles.set_search_policy(self.s.profiles.snapshot(pid),{'tools':[SEARCH_TOOL]})
                return probe(*args,**kwargs)
            with patch.object(self.s.agents,'probe',side_effect=changed_before_reservation):
                result=bridge.call('activation_run',dict(payload,revision=revision))
        self.assertFalse(result['ok'])
        self.assertIn('版本已變更',result['error'])
        self.assertEqual(len(self.calls),2)
        self.assertFalse(self.s.activation.progress(pid)['running'])
        self.assertEqual(self.s.activation.status()['chat_profiles'][0]['chat_status'],'not_tested')
