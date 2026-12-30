"""Run an approved synthetic job in a disposable child, then open its live SQLite files.

The child exits without calling any application shutdown hooks. The parent never edits
the workflow DB, graph checkpoint, or client request ledger. The simulated provider's
state lives separately, so a successful POST is not undone by the client dying.
"""
import argparse
from contextlib import contextmanager, ExitStack
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

import httpx

ROOT = Path(__file__).resolve().parents[1]
CRASH = 73
DEEP = ('deep-parallel','deep-known','deep-unknown','deep-replan','deep-expired')
CASES = ('between', 'decision-transaction', 'action-transaction', 'known', 'unknown', 'final', 'overnight') + DEEP


@contextmanager
def workspace(folder, fault=None, *, deep=False):
    from desktop_app.web_session import WebSession
    from desktop_app.autonomous import AutonomousRun
    from desktop_app import agent_execution
    from desktop_app import deep_run
    from test_support.company_fixture import CompanyFixture
    from tests.test_profiles import MemoryVault

    data = folder / 'workspace'
    data.mkdir(exist_ok=True)
    server_state = folder / 'synthetic-provider.json'
    vault = MemoryVault()
    fixture = CompanyFixture(data, staged=True, drop_reply=False)
    if server_state.is_file():
        previous = json.loads(server_state.read_text('utf-8'))
        fixture.server.runs = previous['runs']
        fixture.server.threads = previous['threads']
        vault.values = {name: 'synthetic-only' for name in previous['accounts']}

    def snapshot():
        temp = server_state.with_suffix('.tmp')
        temp.write_text(json.dumps(dict(threads=fixture.server.threads, runs=fixture.server.runs,
                                        accounts=list(vault.values))), encoding='utf-8')
        temp.replace(server_state)

    def crash():
        assert fault in CASES and os.environ.get('QA_SMOKE_CHILD') == folder.name
        snapshot()
        os._exit(CRASH)  # Test child only. Never invoke application cleanup or turn it into a handled error.

    def handle(request):
        if deep and len(fixture.server.runs)>=8:
            assert request.url.path.startswith('/api/assts/v1/')
            assert request.headers['authorization']=='Bearer synthetic-only'
            with fixture.server.lock:
                if request.method=='POST' and request.url.path.endswith('/runs'):
                    i=len(fixture.server.runs)
                    assert json.loads(request.content)['tool_choice']=='none'
                    if i==8:
                        pid=json.loads((data/'assistants.json').read_text('utf8'))['default']
                        reply=dict(message='核對交班資料',questions=[],steps=[
                            dict(id='handoff',title='整合',kind='assistant',role='compose',profile_id=pid,
                                 instruction='核對日期與數量',inputs=[])])
                    elif i in (12,16):
                        reply=dict(decision='revise' if i==12 else 'complete',reason='核對限制',
                                   replan='補列批號' if i==12 else '')
                    else:
                        reply=dict(text='第一次交班' if i<12 else '已補列批號 DEEP-204',facts={})
                    fixture.server.reply=json.dumps(reply)
                response=fixture.server.handle(request)
                if len(fixture.server.runs)==12:
                    if fault=='deep-known' and request.method=='GET' and request.url.path.endswith('/messages'):
                        crash()
                    if fault=='deep-unknown' and request.method=='POST' and request.url.path.endswith('/runs'):
                        crash()
                return response
        response = fixture.request(request)
        if len(fixture.server.runs) == 14:
            if fault == 'known' and request.method == 'GET' and request.url.path.endswith('/messages'):
                crash()
            if fault == 'unknown' and request.method == 'POST' and request.url.path.endswith('/runs'):
                crash()
        return response

    original_act = AutonomousRun.act
    original_group = deep_run._group

    def group(service, task, pairs, outputs, pool):
        first=pairs[0][1]
        if fault=='deep-replan' and first['round']==2:
            crash()
        original_group(service,task,pairs,outputs,pool)
        if fault in ('deep-parallel','deep-expired') and first['action']=='parallel':
            crash()

    def act(run, index):
        result = original_act(run, index)
        if (fault in ('between','overnight') and index == 0) or (fault == 'final' and index == 2):
            crash()
        return result

    def start_step(db, tid, step_id, *args, **kwargs):
        value = original_start(db, tid, step_id, *args, **kwargs)
        if step_id == {'decision-transaction':'qa_decide_2','action-transaction':'qa_action_2'}[fault]:
            assert db.in_transaction
            crash()
        return value

    with ExitStack() as stack:
        stack.enter_context(patch.dict(os.environ, {'UNITHELPER_DATA_DIR':str(data),
            'UNITHELPER_DEPLOYMENT_FILE':str(folder/'no-defaults.json'), 'SSLKEYLOGFILE':''}))
        stack.enter_context(patch('desktop_app.profiles.CredentialVault', return_value=vault))
        stack.enter_context(patch.object(httpx.Client, '_transport_for_url', return_value=httpx.MockTransport(handle)))
        if fault in DEEP:
            stack.enter_context(patch.object(deep_run,'_group',group))
        if fault in ('between','final','overnight'):
            stack.enter_context(patch.object(AutonomousRun,'act',act))
        if fault in ('decision-transaction','action-transaction'):
            original_start = agent_execution._start_autonomous_step
            stack.enter_context(patch.object(agent_execution,'_start_autonomous_step',start_step))
        session = WebSession(directory=data, start_scheduler=False)
        try:
            yield session, fixture.server
        finally:
            session.close()
            snapshot()


def idle(session):
    end = time.monotonic() + 60
    while session.engine.has_inflight():
        if time.monotonic() > end:
            raise TimeoutError('Synthetic job has not stopped')
        time.sleep(.05)


def seed(folder, deep=False):
    with workspace(folder, deep=deep) as (session, server):
        profile = session.activation.save('asst_synthetic','synthetic-only','https://company-smoke.test/api/assts/v1')
        checked = session.activation.run(profile['profile_id'],True)
        assistant = checked['assistant_id']
        assert session.workspace.allowed(assistant) and len(server.runs) == 8
        if deep:
            job=session.agents.create(profile['profile_id'],'整理合成交班單',deep=dict(
                hours=48,parallel=2,rounds=3,learn=True,tool_token=''))
            idle(session)
            assert session.agents.state(job['id'])['state']=='ready' and len(server.runs)==9
            return job['id'],None
        source = session.dialogue.start('auto',assistant)['id']
        session.workspace.send(source,'請整理試產筆記','synthetic-restart-1')
        idle(session)
        job = session.workspace.state(source)['work']
        assert job['state'] == 'ready' and not session.store.tasks() and len(server.runs) == 10
        return job['id'], source


def child(folder, fault):
    if not folder or folder.name != os.environ.get('QA_SMOKE_CHILD') or not (folder/'synthetic-provider.json').is_file():
        raise ValueError('Run this check from the parent harness')
    with workspace(folder, fault, deep=fault in DEEP) as (session, server):
        job, = session.agents.list()
        assert not server.requests
        approval = session.agents.preview(job['id'],job['revision'])
        assert approval['ready']
        if fault in DEEP:
            assert approval['authority']['version']==3
        else:
            assert len(approval['authority']['composition_stages']) == 3
        session.agents.confirm(job['id'],job['revision'],True)
        idle(session)
        raise AssertionError('Expected simulated process exit did not occur')


def verify(folder, fault, oid, source):
    with ExitStack() as stack:
        if fault == 'overnight':
            # Simulate an expired client clock without modifying the database or system clock.
            stack.enter_context(patch('desktop_app.agent_execution.utcnow',
                                      return_value=datetime.now(timezone.utc)+timedelta(days=1)))
        session, server = stack.enter_context(workspace(folder))
        job = session.workspace.state(source)['work']
        tid = job['task']['id']
        before = job['budget']
        entries = session.workspace.jobs()
        assert len(entries) == 1 and entries[0]['id'] == oid == job['id']
        assert job['task']['state'] == 'failed' and '應用程式已中斷' in job['task']['error']
        assert not server.requests and len(session.store.tasks()) == 1
        progress = entries[0]['progress']
        expected = {'between':2,'overnight':2,'decision-transaction':2,'action-transaction':3,'known':4,'unknown':4,'final':6}[fault]
        assert len(server.runs) == 10 + expected == 10 + len(before['requests'])
        assert progress['completed'] == (3 if fault == 'final' else 1)
        assert progress['remaining_requests'] == 12 - expected
        assert progress['deadline'] == before['deadline']
        if fault in ('unknown','overnight'):
            assert not job['recovery']['eligible']
            assert progress['next'] == job['next_action'] == ('supplement' if fault=='overnight' else None)
            from desktop_app.web_bridge import WebBridge
            draft=job['goal']+'\n原始合成表 A57'
            selected=WebBridge(session).call('agent_progress_preview',{
                'id':oid,'source_thread':source,'profile_id':job['profile_id'],
                'prior_task_id':tid,'stage_ids':['table'],'goal':draft})
            if fault=='overnight':
                assert selected['ok'] and selected['data']['titles']==['整理試產筆記']
                assert selected['data']['goal']==draft
            else:
                assert not selected['ok']
            assert not server.requests
            attempts = [lambda:session.agents.inspect(oid), lambda:session.agents.recover(oid)]
            if fault == 'unknown':
                attempts.append(lambda:session.workspace.restart(source,oid,tid,job['profile_id'],'禁止重送'))
            for operation in attempts:
                try:
                    operation()
                except ValueError:
                    pass
                else:
                    raise AssertionError('Original task could be replayed')
            idle(session)
            assert not server.requests and session.store.task(tid)['state'] == 'failed'
            assert session.store.task(tid)['payload']['agent_budget']==before and len(session.agents.list())==1
            return {'case':fault,'startup_calls':0,'new_runs':0,'blocked_replay':True,
                    'local_preview':selected['ok'],'next':progress['next']}

        assert progress['next'] == 'inspect' and job['recovery']['eligible']
        inspection = session.agents.inspect(oid)
        assert inspection['eligible'] and all(method=='GET' for method,_,_ in server.requests)
        if fault == 'known':
            assert any(path.endswith('/runs/run_mock_14') for _,path,_ in server.requests)
        else:
            assert not server.requests
        session.agents.recover(oid)
        idle(session)
        finished = session.agents.state(oid)
        assert finished['task']['state'] == 'succeeded', finished['task']['error']
        assert finished['task']['id'] == tid and len(session.store.tasks()) == 1
        assert finished['task']['result']['report'] == '已完成合成週報 A57'
        progress = session.workspace.jobs()[0]['progress']
        assert progress['completed'] == 3 and not progress['next']
        assert finished['budget']['deadline'] == before['deadline']
        assert finished['budget']['started_at'] == before['started_at']
        assert finished['budget']['requests'] == [
            f'qa_{kind}_{i}' for i in range(1,4) for kind in ('decide','action')]
        assert finished['budget']['actions'] == [f'qa_action_{i}' for i in range(1,4)]
        posts = [path for method,path,_ in server.requests if method=='POST']
        assert len(server.runs) == 16
        assert sum(path.endswith('/runs') for path in posts) == 6 - expected
        assert len(posts) == (6 - expected) * 3  # one thread, one message and one run per new request
        assert not session.store.schedules()
    with workspace(folder) as (reopened, server):
        assert reopened.workspace.state(source)['work']['task']['id'] == tid
        assert reopened.workspace.jobs()[0]['progress']['completed'] == 3
        assert not server.requests
    return {'case':fault,'startup_calls':0,'new_runs':6-expected,'same_task_and_deadline':True}


def verify_deep(folder, fault, oid, source):
    with ExitStack() as stack:
        if fault=='deep-expired':
            stack.enter_context(patch('desktop_app.agent_execution.utcnow',
                return_value=datetime.now(timezone.utc)+timedelta(hours=49)))
        session,server=stack.enter_context(workspace(folder,deep=True))
        job=session.agents.state(oid)
        tid=job['task']['id']
        assert job['task']['state']=='failed' and not server.requests
        before=job['budget']
        count={'deep-parallel':2,'deep-known':3,'deep-unknown':3,'deep-replan':4,'deep-expired':2}[fault]
        assert len(before['requests'])==count and len(server.runs)==9+count
        assert len(session.workspace.jobs())==1 and not server.requests
        if fault in ('deep-unknown','deep-expired'):
            assert not job['recovery']['eligible']
            for operation in (session.agents.inspect,session.agents.recover):
                try:operation(oid)
                except ValueError:pass
                else:raise AssertionError('should refuse to replay')
            assert not server.requests and session.store.task(tid)['payload']['agent_budget']==before
            return dict(case=fault,startup_calls=0,new_runs=0,blocked_replay=True)
        assert job['next_action']=='inspect',job['recovery']
        assert session.agents.inspect(oid)['eligible'] and all(m=='GET' for m,_,_ in server.requests)
        session.agents.recover(oid)
        idle(session)
        done=session.agents.state(oid)
        assert done['task']['state']=='succeeded',done['task']['error']
        assert done['task']['id']==tid and len(session.store.tasks())==1
        assert done['budget']['deadline']==before['deadline'] and done['budget']['requests'][:count]==before['requests']
        assert len(set(done['budget']['requests']))==8 and len(server.runs)==17
        assert len([m for m,_,_ in server.requests if m=='POST'])==3*(8-count)
        assert 'DEEP-204' in done['task']['result']['report']
        assert done['steps_status'][3]['output']['decision']['decision']=='revise'
    with workspace(folder,deep=True) as (session,server):
        assert session.agents.state(oid)['task']['state']=='succeeded' and not server.requests
    return dict(case=fault,startup_calls=0,new_runs=8-count,same_task_and_deadline=True)


def main():
    if not __debug__:
        raise RuntimeError('Assertions must be enabled')
    parser = argparse.ArgumentParser()
    parser.add_argument('--package',type=Path,default=ROOT)
    parser.add_argument('--case',action='append',choices=CASES)
    parser.add_argument('--child',type=Path,help=argparse.SUPPRESS)
    args = parser.parse_args()
    app = args.package.resolve()
    sys.path[:0] = [str(app), str(ROOT)]
    from desktop_app import web_session
    assert Path(web_session.__file__).resolve().parents[1] == app
    if args.child:
        child(args.child, args.case[0])
        return
    with tempfile.TemporaryDirectory(prefix='qa-restart-') as tmp:
        seeds={}
        for name in args.case or CASES:
            deep=name in DEEP
            base=Path(tmp)/('seed-deep' if deep else 'seed')
            if deep not in seeds:
                base.mkdir()
                seeds[deep]=seed(base,deep)
            oid,source=seeds[deep]
            folder = Path(tmp)/name
            shutil.copytree(base, folder)
            result = subprocess.run([sys.executable,'-E','-X','utf8',str(Path(__file__).resolve()),
                '--child',str(folder),'--case',name,'--package',str(app)],
                env=dict(os.environ, QA_SMOKE_CHILD=folder.name), timeout=120)
            if result.returncode != CRASH:
                raise AssertionError(f'{name}: child exit {result.returncode}')
            print(json.dumps((verify_deep if deep else verify)(folder, name, oid, source)),flush=True)
    print(json.dumps({'status':'passed','cases':len(args.case or CASES),'company':'not_tested'}))


if __name__ == '__main__':
    main()
