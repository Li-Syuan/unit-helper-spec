"""One tested company assistant, no search, no other profiles or new roles."""
import copy
import json
import tempfile
import time
import unittest
from unittest.mock import patch

from desktop_app.autonomous import DEFAULT_LIMITS, validate_decision
from desktop_app.config import DEFAULT
from desktop_app.core import dumps, stamp
from desktop_app.web_bridge import WebBridge
from desktop_app.web_session import WebSession


class CompositionStageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.open()
        self.addCleanup(lambda: self.session.close())
        profiles = self.session.profiles
        profiles.set_endpoint('https://stages.test/v1')
        profiles.set_wire_mode('assistants')
        self.pid = profiles.save('合成文字助理','asst_single')
        binding = profiles.snapshot(self.pid)
        roles = ['planner','assess','compose','autonomous']
        with self.session.store.connection() as db:
            db.execute('INSERT INTO skill_capabilities VALUES(?,?,?,?,?)',
                       (self.pid,binding['revision'],'test',dumps(roles),stamp()))
        self.calls = []
        self.planned = 3
        self.ask = None
        self.bad_source = None

    def open(self):
        self.session = WebSession(directory=self.tmp.name,config=copy.deepcopy(DEFAULT),start_scheduler=False)
        self.jobs = self.session.agents
        self.workflows = self.session.workflows

    def wait_for(self, oid):
        end = time.monotonic()+30
        while self.session.engine.has_inflight() and time.monotonic()<end:
            time.sleep(.01)
        self.assertFalse(self.session.engine.has_inflight())
        return self.jobs.state(oid)

    def respond(self, messages, purpose, binding, context=None):
        sid = context['step_id']
        self.assertFalse(context.get('search_authorized'))
        self.assertEqual(binding['profile_id'],self.pid)
        prompt = messages[0]['content']
        self.calls.append(sid)
        if sid=='planner':
            self.assertIn('單一助理文字工作',prompt)
            steps = [{'kind':'assistant','id':f'm{i}','title':f'核對第 {i} 段','role':'compose',
                      'instruction':f'產出第 {i} 段的檢查表','profile_id':self.pid,
                      'inputs':[] if i in (1,3) else [f'm{i-1}']} for i in range(1,self.planned+1)]
            return dumps({'message':'合成規劃','questions':[],'steps':steps})
        i = int(sid.rsplit('_',1)[1])
        if sid.startswith('qa_decide_'):
            data = json.loads(prompt.split('\n工作資料：',1)[1])
            stage = data['current_stage']
            self.assertEqual(set(data['tools']),{'ask','compose'})
            self.assertEqual(stage['number'],i)
            self.assertEqual(stage['final'],i==self.planned)
            self.assertEqual(data['remaining_action_pairs'],7-i)
            if self.ask==i:
                return dumps({'action':'ask','role':'','profile_id':'','instruction':'請補資料',
                              'inputs':[], 'reason':'資料未齊'})
            return dumps({'action':'compose','role':'compose','profile_id':self.pid,
                          'instruction':f'第 {i} 段文字整理','reason':f'合成段落 {i}',
                          'inputs':[] if i==self.bad_source else stage['inputs']})
        self.assertEqual(purpose,'workflow_step')
        inputs = json.loads(prompt.split('核准工作與輸入：',1)[1])
        stage = inputs['definition']['stage']
        expected = ([f'qa_action_{j}' for j in range(1,i)] if i==self.planned else
                    [] if i in (1,3) else [f'qa_action_{i-1}'])
        self.assertEqual(stage['inputs'],expected)
        self.assertEqual(set(inputs['sources']),set(expected))
        self.assertEqual(stage['id'],f'm{i}')
        return dumps({'text':f'合成產出 {i}','facts':{}})

    def plan(self):
        r = self.jobs.create(self.pid,'整理資料，核對後交付完整報告。')
        ready = self.wait_for(r['id'])
        self.assertEqual(ready['state'],'ready',ready['error'])
        preview = self.jobs.preview(r['id'],ready['revision'])
        self.assertTrue(preview['ready'],preview['error'])
        self.assertEqual(preview['authority']['composition_stages'],[f'm{i}' for i in range(1,self.planned+1)])
        self.assertEqual(preview['steps'][-1]['inputs'],[f'm{i}' for i in range(1,self.planned)])
        self.assertIsNone(preview['task'])
        return preview

    def run_job(self, preview):
        self.jobs.confirm(preview['id'],preview['revision'],True)
        return self.wait_for(preview['id'])

    def test_full_six_stage_limit_uses_one_profile_and_only_final_report(self):
        self.planned = 6
        with patch.object(self.session.profiles,'respond',side_effect=self.respond):
            r = self.plan()
            self.assertEqual(self.calls,['planner'])
            finished = self.run_job(r)
        task = finished['task']
        self.assertEqual(task['state'],'succeeded',task['error'])
        self.assertEqual(task['result']['report'],'合成產出 6')
        self.assertEqual(finished['budget']['requests'],self.calls[1:])
        self.assertEqual(len(self.calls),13)
        self.assertEqual(self.session.workspace.jobs()[0]['progress']['completed'],6)
        self.assertEqual([s['input']['definition']['stage']['final'] for s in finished['steps_status'][1::2]],
                         [False]*5+[True])

    def test_missing_input_ask_or_wrong_dependency_never_runs_the_next_stage(self):
        for kind in ('ask','bad_source'):
            self.ask = self.bad_source = None
            setattr(self,kind,2)
            self.calls.clear()
            with self.subTest(kind=kind),patch.object(self.session.profiles,'respond',side_effect=self.respond):
                job = self.run_job(self.plan())
                self.assertEqual(job['task']['state'],'failed')
                self.assertEqual(job['task']['result']['report'],'')
                self.assertEqual(self.calls,['planner','qa_decide_1','qa_action_1','qa_decide_2'])
                self.assertEqual(job['steps_status'][1]['output']['text'],'合成產出 1')
                self.assertIn('AGENT_NEEDS_INPUT' if kind=='ask' else '已批准的輸入',job['task']['error'])

    def progress_fixture(self):
        self.ask=3
        with patch.object(self.session.profiles,'respond',side_effect=self.respond):
            job=self.run_job(self.plan())
        self.assertEqual(job['next_action'],'supplement')
        self.bridge=WebBridge(self.session)
        self.assertEqual([s['state'] for s in job['steps_status']],['succeeded']*5)
        return job,{'id':job['id'],'stage_ids':['m2'],'profile_id':self.pid,
                    'goal':job['goal']+'\n只需繼續第 3 段\n參考資料：合成產出 2',
                    'prior_task_id':job['task']['id']}

    def test_explicit_progress_preview_transfers_only_the_edited_text_once(self):
        job,p=self.progress_fixture()
        with patch.object(self.session.profiles,'respond',side_effect=self.respond) as network:
            resp=self.bridge.call('agent_progress_preview',p)
            self.assertTrue(resp['ok'],resp)
            preview=resp['data']
            self.assertEqual(preview['titles'],['核對第 2 段'])
            self.assertEqual(preview['goal'],p['goal'])
            self.assertNotIn('合成產出 1',dumps(preview))
            self.assertEqual(len(self.jobs.list()),1)
            progress={'token':preview['token'],'consent':False}
            send=dict(p,progress=progress)
            self.assertFalse(self.bridge.call('agent_create',send)['ok'])
            network.assert_not_called()
            progress['consent']=True
            accepted=self.bridge.call('agent_create',send)
            self.assertTrue(accepted['ok'],accepted)
            nxt=self.wait_for(accepted['data']['id'])
            self.assertIsNone(nxt['task'])
            self.assertEqual(nxt['state'],'ready')
            self.assertEqual(nxt['restart_goal'],job['goal'])
            self.assertEqual(nxt['prior_task_id'],job['task']['id'])
            self.assertIn('合成產出 2',str(network.call_args))
            self.assertNotIn('合成產出 1',str(network.call_args))
            self.assertFalse(self.bridge.call('agent_create',send)['ok'])
            network.assert_called_once()
        self.assertEqual(len(self.session.store.tasks()),1)
        self.assertEqual(self.session.store.task(job['task']['id']),job['task'])

    def test_progress_rejects_unfinished_stale_expired_and_changed_inputs(self):
        job,p=self.progress_fixture()
        with patch.object(self.session.profiles,'respond') as network:
            for ids in ([],['m3'],['m1','m1'],['m2','m1'],['qa_action_1'],[0]):
                result=self.bridge.call('agent_progress_preview',dict(p,stage_ids=ids))
                self.assertFalse(result['ok'],ids)
            for change in ({'goal':'修改預覽內容'},{'profile_id':'demo'},{'autonomous':False},
                           {'limits':dict(DEFAULT_LIMITS,timeout_seconds=45)},{'prior_task_id':'unknown'}):
                token=self.bridge.call('agent_progress_preview',p)['data']['token']
                send=dict(p,progress={'consent':True,'token':token},**change)
                self.assertFalse(self.bridge.call('agent_create',send)['ok'],change)
            def request():
                token=self.bridge.call('agent_progress_preview',p)['data']['token']
                return dict(p,progress={'consent':True,'token':token})
            send=request()
            with patch('desktop_app.skills.time.monotonic',return_value=time.monotonic()+601):
                self.assertFalse(self.bridge.call('agent_create',send)['ok'])
            send=request()
            # Even a structurally valid replacement must invalidate an earlier preview.
            output=copy.deepcopy(job['steps_status'][3]['output'])
            output['text']=output['transfer']['text']='已變動的成果'
            with self.session.store.connection() as db:
                db.execute('UPDATE workflow_steps SET output=? WHERE task_id=? AND step_id=?',
                           (dumps(output),job['task']['id'],'qa_action_2'))
            self.assertFalse(self.bridge.call('agent_create',send)['ok'])
            self.assertEqual(len(self.jobs.list()),1)
            network.assert_not_called()

    def test_preview_rejects_impossible_budget_and_incomplete_final_dependencies(self):
        with patch.object(self.session.profiles,'respond',side_effect=self.respond):
            r = self.plan()
        for override in ({'max_requests':5},{'max_actions':2}):
            with self.assertRaisesRegex(ValueError,'兩次模型請求'):
                self.jobs.edit(r['id'],r['revision'],r['steps'],dict(DEFAULT_LIMITS,**override))
        r['steps'][-1]['inputs'].pop()
        with self.assertRaisesRegex(ValueError,'所有前面階段'):
            self.jobs.edit(r['id'],r['revision'],r['steps'])
        self.assertFalse(self.session.store.tasks())

    def test_reopen_after_first_receipt_does_not_skip_or_repeat_a_stage(self):
        from desktop_app.autonomous import AutonomousRun
        original = AutonomousRun.act
        def interrupt(run, index):
            original(run,index)
            raise OSError('synthetic loss after receipt')
        with patch.object(self.session.profiles,'respond',side_effect=self.respond), \
                patch.object(AutonomousRun,'act',interrupt):
            job = self.run_job(self.plan())
        self.assertIn('WORKFLOW_RECOVERY_REQUIRED',job['task']['error'])
        self.session.close()
        self.open()
        tid = job['task']['id']
        with patch.object(self.session.profiles,'respond',side_effect=self.respond):
            self.assertTrue(self.jobs.inspect(job['id'])['eligible'])
            self.assertEqual(self.calls,['planner','qa_decide_1','qa_action_1'])
            self.jobs.recover(job['id'])
            done = self.wait_for(job['id'])
        self.assertEqual(done['task']['state'],'succeeded',done['task']['error'])
        self.assertEqual(done['task']['id'],tid)
        self.assertEqual(done['budget']['deadline'],job['budget']['deadline'])
        self.assertEqual(self.calls[1:],done['budget']['requests'])
        self.assertEqual(len(self.calls),7)
        self.assertEqual(done['task']['result']['report'],'合成產出 3')
        # No forged terminal marker can turn a partial stage into the final one.
        from desktop_app.agent_execution import check_autonomous_recovery
        check_autonomous_recovery(done['task'],done['steps_status'])
        done['steps_status'][1]['input']['definition']['stage']['final'] = True
        with self.assertRaisesRegex(ValueError,'收據不一致'):
            check_autonomous_recovery(done['task'],done['steps_status'])

    def test_approved_legacy_work_without_stage_marker_keeps_one_final_compose(self):
        with patch.object(self.session.profiles,'respond',side_effect=self.respond):
            r = self.plan()
        spec = {'steps':r['steps'],'agent':r['authority'],'planner':r['steps'][0]['binding']}
        spec['agent'].pop('composition_stages')
        value = {'action':'compose','role':'compose','profile_id':self.pid,'inputs':[],
                 'instruction':'整合','reason':'依原批准'}
        self.assertEqual(validate_decision(value,spec,{}),value)
        from desktop_app.autonomous import composition_stage
        self.assertIsNone(composition_stage(spec,0))
