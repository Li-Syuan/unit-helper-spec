"""Exercise the production host in an isolated workspace, without a live service."""
import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import traceback
import uuid
from unittest.mock import patch

import httpx
import webview

ROOT = Path(__file__).resolve().parents[1]
parser=argparse.ArgumentParser()
parser.add_argument('--login',action='store_true')
parser.add_argument('--partial',action='store_true',help='Verify normal chat when routing works but planning fails')
parser.add_argument('--slow-start',action='store_true',help='Delay the initial dialogue while the user fills in settings')
parser.add_argument('--staged',action='store_true',help='Exercise staged composition, a lost reply, and inline re-planning')
parser.add_argument('--windows-vault',action='store_true',help='Use an isolated synthetic Windows credential and delete it after the run')
parser.add_argument('--package',type=Path,help='Extracted QA-agent/app to exercise instead of the working source')
options=parser.parse_args()
if sum([options.login,options.partial,options.staged])>1 or (options.login and options.slow_start):
    parser.error('Use one of --login, --partial or --staged. --slow-start requires the main workspace.')
app_root=(options.package or ROOT).resolve()
if not (app_root/'desktop_app/web_app.py').is_file():
    raise ValueError('Missing packaged app')
sys.path[:0]=[str(app_root),str(ROOT)]
from desktop_app import web_app
from desktop_app.web_session import WebSession
assert Path(web_app.__file__).resolve().parents[1]==app_root
from test_support.company_fixture import CompanyFixture
from tests.test_profiles import MemoryVault


def exercise(directory, login, vault):
    fixture = CompanyFixture(directory, staged=options.staged)
    if options.partial:
        # Both chat checks and intent routing pass. The work probe gets ordinary text.
        fixture.replies.activation_reply=lambda *args,**kwargs:'合成一般聊天回覆'
    initial=threading.Event()
    release=threading.Event()
    actual=web_app.WebBridge.call
    def slow_call(self,name,payload=None):
        result=actual(self,name,payload)
        if name=='chat_start_confirm' and not initial.is_set():
            initial.set()
            if not release.wait(30):raise AssertionError('startup barrier was not released')
        return result
    def davinci(request):
        assert request.url.path.startswith('/api/assts/v1/')
        return fixture.request(request)
    transport = httpx.MockTransport(davinci)
    original = webview.start
    checks, errors = [], []
    def wait(predicate, label):
        end = time.monotonic()+50
        while time.monotonic()<end:
            if predicate():
                return
            time.sleep(.12)
        raise AssertionError(label)

    def inspect():
        window = webview.windows[0]
        try:
            if login:
                js = window.evaluate_js
                wait(lambda:js("!!window.pywebview?.api?.submit && !!document.getElementById('submit')"), 'login')
                assert not js("!!window.pywebview.api.call")
                js("document.getElementById('employee').value='admin';document.getElementById('password').value='wrong';document.getElementById('submit').click()")
                wait(lambda:js("document.getElementById('status').textContent.includes('錯誤')"), 'denied')
                assert len(webview.windows)==1
                js("document.getElementById('password').value='admin';document.getElementById('submit').click()")
                wait(lambda:len(webview.windows)==1 and webview.windows[0] is not window, 'new workspace')
                window = webview.windows[0]
                wait(lambda:window.evaluate_js("!!window.qaDialogueContext?.().id"), 'demo workspace')
                checks.append('WebView login rejects invalid credentials and opens isolated workspace')
                return
            js = window.evaluate_js
            def ready(script):
                wait(lambda:js(script), script)
            def click(selector):
                ready("!!document.querySelector("+json.dumps(selector)+")")
                js("document.querySelector("+json.dumps(selector)+").click()")
            def fill(name, value):
                js("(()=>{const n=document.getElementById("+json.dumps(name)+");n.value="+json.dumps(value)+";n.dispatchEvent(new Event('input',{bubbles:true}));})()")
            def capture_stages(filename, focus='.agent-stages', modal=None):
                # Only synthetic job views may be captured, never activation or credential forms.
                from System import Action
                from System.IO import FileStream, FileMode
                from Microsoft.Web.WebView2.Core import CoreWebView2CapturePreviewImageFormat
                if focus:
                    js("document.querySelector("+json.dumps(focus)+").scrollIntoView({block:'center'})")
                time.sleep(.35)
                if modal:
                    assert modal in ('agent-brief','agent-progress-picker')
                    assert js("!!document.querySelector('#modal[open] #"+modal+"')?.getClientRects().length")
                else:
                    assert not js("document.getElementById('modal').open")
                assert not js("Array.from(document.querySelectorAll('.activation-setup,#activation-api-key,input[type=password]')).some(el=>el.getClientRects().length)")
                directory = ROOT/'artifacts'/'web-smoke'
                directory.mkdir(parents=True,exist_ok=True)
                stream = FileStream(str(directory/filename),FileMode.Create)
                pending = []
                def start_capture():
                    pending.append(window.native.webview.CoreWebView2.CapturePreviewAsync(
                        CoreWebView2CapturePreviewImageFormat.Png,stream))
                try:
                    window.native.Invoke(Action(start_capture))
                    assert pending[0].Wait(10000)
                finally:
                    stream.Dispose()
            if options.slow_start:
                assert initial.wait(20)
                if not js("document.getElementById('modal').open"):
                    js("document.dispatchEvent(new Event('qa-activation-open'))")
            ready("!!document.getElementById('activation-endpoint') && document.getElementById('modal').open")
            fill('activation-endpoint','http://company-smoke.test/v1')
            fill('activation-assistant-id','asst_synthetic')
            fill('activation-api-key','synthetic-only')
            if options.slow_start:
                release.set()
                ready("!!window.qaDialogueContext().id")
                assert js("document.getElementById('modal').open"), 'initial thread closed settings'
                assert js("document.getElementById('activation-api-key').value==='synthetic-only'")
                assert js("document.getElementById('activation-assistant-id').value==='asst_synthetic'")
                assert js("document.getElementById('activation-endpoint').value==='http://company-smoke.test/v1'")
                checks.append('delayed initial dialogue preserved the open settings and all three fields')
            click('.activation-setup .primary')
            ready("document.querySelector('.activation-target')?.textContent.includes('HTTPS')")
            assert not fixture.server.requests and not (directory/'assistants.json').exists()
            fill('activation-endpoint','https://company-smoke.test')
            click('#activation-davinci-path')
            ready("document.getElementById('activation-endpoint').value==='https://company-smoke.test/api/assts/v1'")
            assert not fixture.server.requests
            checks.append('DaVinci host shortcut built /api/assts/v1 without sending credentials')
            click('.activation-setup .primary')
            ready("!!document.querySelector('.activation-progress .primary')")
            if options.partial:
                assert len(fixture.server.runs)==3
                assert js("document.querySelector('.capability-summary').textContent.includes('自動交辦：待檢查')")
                checks.append('chat and routing passed, invalid planning response stopped checks after three calls')
                click('.activation-progress .primary')
                ready("window.qaDialogueContext().assistant_id.startsWith('company:')")
                assert js("window.qaDialogueContext().mode==='chat' && document.getElementById('dialogue-examples').hidden")
                assert js("document.getElementById('dialogue-notice').textContent.includes('一般聊天')")
                fill('dialogue-input','請簡短回答')
                click('#dialogue-send')
                ready("document.getElementById('dialogue-messages').textContent.includes('合成一般聊天回覆') && !window.qaDialogueContext().busy")
                assert not js("!!document.getElementById('agent-confirm')")
                assert len(fixture.server.runs)==4
                checks.append('one plain reply without routing, planning or a task')
                return
            assert len(fixture.server.runs)==8, (len(fixture.server.runs),js("document.querySelector('.activation-progress').textContent"))
            assert js("document.querySelector('.capability-summary').textContent.includes('自動交辦：可用')")
            assert js("Array.from(document.querySelectorAll('.activation-profile button')).some(b=>b.textContent.includes('另行測試核准搜尋') && b.disabled)")
            assert js("document.getElementById('activation-api-key').value===''")
            assert 'synthetic-only' not in (directory/'assistants.json').read_text('utf-8')
            checks.append('three fields, invalid endpoint blocked, explicit consent, eight tool-free model calls')
            click('.activation-progress .primary')
            ready("window.qaDialogueContext().assistant_id.startsWith('company:')")
            assert js("document.getElementById('work-attention-count').hidden && document.getElementById('welcome-attention').hidden")
            original='請整理試產筆記。A57 投入 800，合格 780。更正為 781，排除未結案批次。'
            fill('dialogue-input',original)
            click('#dialogue-send')
            ready("!!document.getElementById('agent-confirm')")
            assert len(fixture.server.runs)==10
            sent_messages=[body['content'] for method,path,body in fixture.server.requests
                           if method=='POST' and path.endswith('/messages')]
            assert any('需求與明確選入資料' in text and json.dumps(original,ensure_ascii=False) in text
                       and '辨識建議' in text for text in sent_messages)
            assert js("document.querySelector('#agent-job-heading h2').textContent")==original
            checks.append('original corrections survive a shortened routing suggestion in the planner and visible goal')
            if options.staged:
                assert js("document.querySelector('.agent-approval').textContent.includes('共 3 段')")
            click('#agent-confirm')
            if options.staged:
                ready("!!document.getElementById('agent-inspect')")
                assert fixture.dropped and len(fixture.server.runs)==14
                assert js("document.querySelector('.agent-stages h4').textContent.includes('1／3')")
                assert js("document.querySelector('.agent-stages').textContent.includes('原始合成表 A57')")
                before = len(fixture.server.requests)
                source_thread = js('window.qaDialogueContext().id')
                ready("document.querySelector('#work-attention-count')?.textContent==='1'")
                click('#navigation [data-page=work]')
                ready("document.querySelector('.work-progress')?.textContent.includes('1／3')")
                assert js("document.querySelectorAll('.stage-track .saved').length===1")
                fill('work-search','stale filter')
                assert js("document.querySelector('.work-order').hidden")
                click('#new-chat')
                ready("window.qaDialogueContext().id!=="+json.dumps(source_thread)+" && document.getElementById('welcome-attention').getClientRects().length>0")
                draft_thread = js("window.qaDialogueContext().id")
                fill('dialogue-input','這份草稿留在原對話，不加入恢復工作')
                capture_stages('company-work-return.png', None)
                click('#welcome-attention')
                ready("document.getElementById('work-status-filter')?.value==='attention' && document.querySelector('.work-order')?.getClientRects().length>0")
                assert js("document.getElementById('work-search').value===''")
                assert not js("document.body.innerText.includes('目前沒有這類工作')")
                capture_stages('company-work-attention.png', None)
                js("Array.from(document.querySelector('.work-progress').closest('article').querySelectorAll('button')).find(b=>b.textContent==='查看工作').click()")
                # The old panel may still be hidden while the selected job loads.
                # Require the same visible controls a person could actually use.
                ready("window.qaDialogueContext().id==="+json.dumps(source_thread)+" && document.querySelector('.agent-stages')?.getClientRects().length>0")
                assert not js("document.getElementById('dialogue-input').value")
                ready("document.getElementById('agent-inspect')?.getClientRects().length>0 && document.getElementById('agent-brief-open')?.getClientRects().length>0")
                capture_stages('company-stages-interrupted.png')
                click('#agent-brief-open')
                ready("document.querySelector('#agent-brief')?.textContent.includes('1／3 段')")
                assert js("document.querySelector('#agent-brief').textContent.includes('我的助理')")
                assert js("document.querySelector('#agent-brief').textContent.includes('4／12 次模型請求')")
                assert js("document.querySelector('#agent-brief').textContent.includes('核對批號、產出週報')")
                click('#agent-brief summary')
                assert js("document.querySelector('#agent-brief details[open]').innerText.includes('原始合成表 A57')")
                capture_stages('company-work-brief.png', None, modal='agent-brief')
                click('#modal-actions button')
                ready("!document.getElementById('modal').open")
                assert len(fixture.server.requests)==before
                checks.append('work list, status filter, reopen and local summary of progress, budget and saved text use zero HTTP')
                click('#agent-inspect')
                ready("document.querySelector('#modal-actions').textContent.includes('接續原工作')")
                assert all(m=='GET' for m,_,_ in fixture.server.requests[before:])
                click('#modal-actions .primary')
            # The third step's receipt is visible before the workflow commits
            # its final report. Verify the report itself, not the step text.
            ready("document.querySelector('#agent-job-result .agent-result-text')?.textContent.includes('已完成合成週報')")
            assert len(fixture.server.runs)==(16 if options.staged else 12)
            checks.append('SDK chat to proposal, explicit approval, autonomous decision and composition')
            if options.staged:
                assert js("document.querySelector('.agent-stages h4').textContent.includes('3／3')")
                assert js("document.querySelectorAll('.agent-stage[data-state=succeeded]').length===3")
                assert js("document.querySelector('.agent-result-text').textContent==='已完成合成週報 A57'")
                ready("document.getElementById('work-attention-count').hidden && document.getElementById('welcome-attention').hidden")
                capture_stages('company-stages-completed.png')
                assert any(m=='GET' and path.endswith('/runs/run_mock_14') for m,path,_ in fixture.server.requests[before:])
                assert sum(m=='POST' and path.endswith('/runs') for m,path,_ in fixture.server.requests[before:])==2
                checks.append('three stages, lost middle reply, read original run, only final decision and action posted')
                fixture.draft_thread = draft_thread
                ready("!document.getElementById('dialogue-send').disabled")
                fixture.new_thread=js("window.qaDialogueContext().id")
                fill('dialogue-input','請整理交班內容')
                click('#dialogue-send')
                ready("!!document.getElementById('agent-confirm')")
                assert js("document.querySelector('.agent-approval').textContent.includes('共 3 段')")
                click('#agent-confirm')
                ready("!!document.getElementById('agent-restart-draft')")
                assert len(fixture.server.runs)==23
                assert js("document.querySelectorAll('.agent-stage[data-state=succeeded]').length===2")
                assert js("document.querySelector('.agent-stage:last-child').textContent.includes('待補充')")
                before = len(fixture.server.requests)
                click('#agent-restart-draft')
                ready("!!document.getElementById('agent-create') && !!document.getElementById('agent-pick-progress')")
                goal = "document.getElementById('agent-goal').value"
                original_goal = js(goal)
                assert original_goal=='請整理交班內容'
                assert len(fixture.server.requests)==before

                boxes = "document.querySelectorAll('#agent-progress-picker input[type=checkbox]')"
                preview = "document.getElementById('agent-progress-preview')"
                apply_button = "document.getElementById('agent-progress-apply')"
                def open_picker():
                    click('#agent-pick-progress')
                    ready("!!document.querySelector('#modal[open] #agent-progress-picker')")
                    assert js(boxes+".length===2 && Array.from("+boxes+").every(n=>!n.checked)")
                    assert js(preview+".readOnly && "+apply_button+".disabled")
                def dismiss_picker():
                    click('#agent-progress-cancel')
                    ready("!document.getElementById('modal').open")
                    assert len(fixture.server.requests)==before

                open_picker()
                js(boxes+"[0].click()")
                ready(preview+".value.includes('A57-local-ONLY')")
                assert 'B92-reviewed' not in js(preview+'.value')
                dismiss_picker()
                assert js(goal)==original_goal

                # A full draft must never be silently truncated to make room for selected text.
                full_goal = '測'*js("document.getElementById('agent-goal').maxLength")
                fill('agent-goal',full_goal)
                open_picker()
                js(boxes+"[1].click()")
                assert js(boxes+"[1].checked && "+apply_button+".disabled")
                dismiss_picker()
                assert js(goal)==full_goal
                fill('agent-goal',original_goal)

                open_picker()
                js(boxes+"[1].click()")
                ready("!"+apply_button+".disabled && "+preview+".value.includes('B92-reviewed')")
                selected_goal = js(preview+'.value')
                assert original_goal in selected_goal and '產出交班清單' in selected_goal
                assert '已核對交班項目 B92-reviewed' in selected_goal and 'A57-local-ONLY' not in selected_goal
                capture_stages('company-work-pick.png', None, modal='agent-progress-picker')
                click('#agent-progress-apply')
                ready("!document.getElementById('modal').open")
                assert js(goal)==selected_goal and len(fixture.server.requests)==before
                click('#agent-create')
                ready("!!document.querySelector('#modal[open] #agent-progress-confirm')")
                click('#agent-progress-back')
                ready("!document.getElementById('modal').open")
                assert js(goal)==selected_goal and len(fixture.server.requests)==before
                click('#agent-create')
                ready("!!document.querySelector('#modal[open] #agent-progress-confirm')")
                assert len(fixture.server.requests)==before
                checks.append('local restart, optional stages, cancel, overflow, exact preview and return to editing use zero HTTP')
                click('#agent-progress-send')
                ready("!document.getElementById('agent-create') && document.getElementById('agent-job-panel').textContent.includes('是早班嗎') && !!document.querySelector('#agent-job-panel select')&&!document.getElementById('dialogue-send').disabled")
                assert len(fixture.server.runs)==24
                def check_planner_messages(start):
                    messages = [body['content'] for method,path,body in fixture.server.requests[start:]
                                if method=='POST' and path.endswith('/messages')]
                    assert all('A57-local-ONLY' not in text for text in messages)
                    # The fixed planning prompt carries the approved draft in a JSON field.
                    assert any(json.dumps(selected_goal,ensure_ascii=False) in text for text in messages)
                check_planner_messages(before)
                answer_start = len(fixture.server.requests)
                js("(()=>{const c=document.querySelector('#agent-job-panel select');c.value='true';c.dispatchEvent(new Event('input'));})()")
                fill('dialogue-input','只整理早班')
                click('#dialogue-send')
                ready("!!document.getElementById('agent-confirm')")
                assert len(fixture.server.runs)==25
                check_planner_messages(answer_start)
                checks.append('both planner requests include the selected second stage and exclude the first stage')
                checks.append('stopped work to fresh draft, new question and inline answer, no implicit approval')
        except Exception as exc:
            print('Synthetic check failed:', type(exc).__name__,
                  [(Path(frame.filename).name,frame.lineno) for frame in traceback.extract_tb(exc.__traceback__)])
            if not login:
                print('Synthetic run count:',len(fixture.server.runs), 'checks:',checks)
            errors.append(type(exc).__name__)
        finally:
            release.set()
            for w in list(webview.windows):
                if not login:
                    w.evaluate_js("void window.pywebview.api.call('host_close',{value:'exit'})")
                else:
                    w.destroy()

    def start(**kwargs):
        return original(inspect, **kwargs)

    with patch.dict(os.environ, {'UNITHELPER_DATA_DIR':str(directory),
                                'UNITHELPER_DEPLOYMENT_FILE':str(directory/'no-defaults.json')}), \
         patch.object(webview,'start',start), \
         patch.object(web_app.WebBridge,'call',slow_call if options.slow_start else actual), \
         patch('desktop_app.profiles.CredentialVault',return_value=vault), \
         patch.object(httpx.Client,'_transport_for_url',return_value=transport):
        assert web_app.launch(demo_login=login)
        assert checks and not errors
        if not login:
            before=len(fixture.server.requests)
            session=WebSession(directory=directory,start_scheduler=False)
            try:
                if options.partial:
                    assert not session.store.tasks() and not session.workspace.jobs()
                    p=session.activation.status()['chat_profiles'][0]
                    assert p['chat_status']==p['routing_status']=='passed'
                    assert 'planner' not in p['skill_roles']
                    assert len(fixture.server.requests)==before
                    checks.append('partial capability restored without remote calls')
                    return checks
                assert len(session.store.tasks())==(2 if options.staged else 1)
                if options.staged:
                    assert session.dialogue.state(fixture.draft_thread)['draft_text']=='這份草稿留在原對話，不加入恢復工作'
                    checks.append('home and nav attention count clears after resume, local search reset and unrelated draft retained')
                    jobs=session.workspace.jobs()
                    complete=next(j for j in jobs if j['state']=='succeeded')
                    assert complete['progress']['completed']==complete['progress']['stages_count']==3
                    selected=session.workspace.state(fixture.new_thread)['work']
                    assert selected['state']=='ready' and not selected['task']
                    stopped=next(j for j in jobs if j['state']=='failed')
                    assert stopped['progress']['completed']==2 and stopped['progress']['stages_count']==3
                    assert selected['prior_task_id']==stopped['task_id']
                    assert 'B92-reviewed' in selected['goal'] and 'A57-local-ONLY' not in selected['goal']
                    assert '只整理早班' in str(selected['authority']['requirements'])
                else:
                    assert session.workspace.jobs()[0]['state']=='succeeded'
                profile=session.activation.status()['chat_profiles'][0]
                assert profile['chat_status']=='passed' and profile['routing_status']=='passed'
                assert 'autonomous' in profile['skill_roles']
                assert session.profiles.key(session.profiles.snapshot(profile['id']))=='synthetic-only'
                assert not session.activation.status()['needed']
                assert len(fixture.server.requests)==before
                checks.append('reopen saved binding and result without requests')
            finally:
                session.close()
    return checks


if __name__=='__main__':
    with tempfile.TemporaryDirectory() as tmp:
        from desktop_app.profiles import CredentialVault

        class TestVault(CredentialVault):
            SERVICE='QAagent.SyntheticCheck.'+uuid.uuid4().hex
            def __init__(self):
                super().__init__()
                self.accounts=set()
            def set(self,name,key):
                assert key=='synthetic-only'
                self.accounts.add(name)
                super().set(name,key)

        vault=TestVault() if options.windows_vault else MemoryVault()
        try:
            result=exercise(Path(tmp),options.login,vault)
        finally:
            if options.windows_vault:
                for account in vault.accounts:
                    vault.remove(account)
                    assert vault.get(account) is None
        print(json.dumps({'checks':result,'status':'passed','company':'not_tested',
                          'vault':'isolated-windows' if options.windows_vault else 'in-memory'}))
