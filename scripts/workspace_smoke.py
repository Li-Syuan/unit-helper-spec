"""rc4 UI journey for web-smoke.py; all data and model replies are synthetic."""
import json
import time
from unittest.mock import patch


def exercise(session,api,window,capture,wait,report):
    js=window.evaluate_js
    def click(selector):
        wait("!!document.querySelector("+json.dumps(selector)+")")
        js("document.querySelector("+json.dumps(selector)+").click()")
    wait("!!document.getElementById('demo-begin')")
    capture('exercise-start.png')
    assert not session.activation.status()['available']
    assert not api.call('connection_save',{'endpoint':'https://synthetic.invalid'})['ok']
    js("document.getElementById('demo-key').value='wrong'")
    click('#demo-begin')
    assert not session.agents.list()
    js("document.getElementById('demo-key').value='demo'")
    click('#demo-begin')
    click('#agent-preview')
    wait("!!document.getElementById('agent-confirm')")
    assert not session.store.tasks()
    click('#agent-confirm')
    wait("!!document.getElementById('agent-inspect')")
    before=session.agents.list()[0]
    assert before['budget']['actions']==['qa_action_1']
    assert session.workspace.jobs()[0]['progress']['next']=='inspect'
    capture('exercise-stop.png')
    click('#agent-inspect')
    wait("document.querySelector('#modal-actions').textContent.includes('接續原工作')")
    click('#modal-actions .primary')
    wait("document.getElementById('agent-job-result')?.textContent.includes('97.625%')")
    after=session.agents.list()[0]
    assert after['task']['state']=='succeeded' and before['task']['id']==after['task']['id']
    assert after['budget']['deadline']==before['budget']['deadline']
    assert after['budget']['actions']==['qa_action_1','qa_action_2']
    assert len(after['budget']['requests'])==4 and len(session.store.tasks())==1
    assert after['steps_status'][:2]==before['steps_status'][:2]
    capture('exercise-result.png')
    report['checks'].append('isolated_demo_three_fields_plan_confirm_checkpoint_inspect_resume_same_task_receipts_deadline')


def journey(session,api,window,capture,wait,report):
    js=window.evaluate_js
    def click(label,scope='body'):
        js("(()=>{const b=Array.from(document.querySelectorAll("+json.dumps(scope+' button')+")).find(n=>n.textContent==="+json.dumps(label)+");if(!b)throw Error('button_missing');b.click();})()")
    def value(selector,text):
        js("(()=>{const n=document.querySelector("+json.dumps(selector)+");n.value="+json.dumps(text)+";n.dispatchEvent(new Event('input',{bubbles:true}));})()")
    def send(text):
        value('#dialogue-input',text);js("document.getElementById('dialogue-send').click()")
    def nav(page):js("window.qaSkillUI.navigate("+json.dumps(page)+")")
    def fits(selector):
        return js("(()=>{const e=document.querySelector("+json.dumps(selector)+");const r=e.getBoundingClientRect();return r.width>0&&r.height>0&&r.left>=0&&r.right<=innerWidth+2&&r.bottom<=innerHeight+2;})()")
    if js("document.getElementById('modal').open"):click('返回工作區','#modal-actions')
    wait("window.qaDialogueContext()?.id && document.getElementById('workspace-skill').options.length>1")
    assert js("Array.from(document.querySelectorAll('#navigation [data-page]')).map(n=>n.dataset.page)")==['dialogue','work']
    assert session.dialogue.state(js('window.qaDialogueContext().id'))['mode']=='auto'
    capture('workspace-empty-dark.png')
    assert fits('#dialogue-examples [data-example=minutes]')
    value('#dialogue-input','既有稿')
    js("document.querySelector('#dialogue-examples [data-example=yield]').click()")
    example=js("document.getElementById('dialogue-input').value")
    assert example.startswith('既有稿') and 'A01' in example and 'A02' in example
    assert not js("document.getElementById('draft-length').hidden")
    assert not session.dialogue.state(js('window.qaDialogueContext().id'))['messages']
    assert not session.agents.list() and not session.store.tasks()
    value('#dialogue-input','')
    send('你好')
    wait("document.querySelectorAll('#dialogue-messages article').length===2&&!window.qaDialogueContext().busy")
    assert not session.agents.list() and not session.store.tasks()
    send('請整理本週工作報告，不搜尋；只整理已完成的介面調整')
    wait("!!document.getElementById('agent-confirm')&&!document.getElementById('dialogue-send').disabled")
    tid=js('window.qaDialogueContext().id');job=session.workspace.state(tid)['work'];assert job['state']=='ready' and not session.store.tasks()
    assert js("!document.getElementById('workspace-composing').hidden && !document.getElementById('dialogue-input').closest('[hidden]')")
    assert not js("!!document.getElementById('agent-preview')")
    # Pending composer text must never be mistaken for approved changes.
    value('#dialogue-input','尚未送出的補充');js("document.getElementById('agent-confirm').click()")
    time.sleep(.2);assert not session.store.tasks()
    value('#dialogue-input','');click('修改步驟與限制','#agent-job-panel')
    wait("document.getElementById('modal').open && !!document.getElementById('agent-edit-save')")
    value('#modal-body textarea','依原始已提供文字整理，不編造原因與負責人。')
    js("document.getElementById('agent-edit-save').click()")
    wait("!document.getElementById('modal').open&&!!document.getElementById('agent-confirm')")
    assert session.workspace.state(tid)['work']['revision']>job['revision'] and not session.store.tasks()
    js("document.getElementById('agent-confirm').scrollIntoView({block:'end'});document.getElementById('toast').hidden=true")
    assert fits('#agent-confirm')
    capture('workspace-plan-dark.png')
    js("document.getElementById('agent-confirm').click();document.getElementById('agent-confirm')?.click()")
    wait("document.getElementById('agent-job-result')?.textContent.includes('離線示範')&&!window.qaDialogueContext().busy")
    for _ in range(100):
        if not session.engine.has_inflight():break
        time.sleep(.05)
    assert len(session.store.tasks())==1 and session.store.tasks()[0]['state']=='succeeded'
    wait("document.querySelector('#agent-job-result h3')?.textContent==='這次成果'")
    wait("document.getElementById('workspace-composing').hidden")
    value('#dialogue-input','下一件工作尚未送出')
    js("document.getElementById('theme-toggle').click()")
    wait("document.body.dataset.theme==='light'")
    assert js("document.getElementById('dialogue-input').value")=='下一件工作尚未送出'
    window.resize(1050,700);time.sleep(.3)
    assert fits('#dialogue-send') and fits('#workspace-skill')
    js("document.getElementById('agent-job-result').scrollIntoView({block:'start'});document.getElementById('toast').hidden=true")
    capture('workspace-result-light.png')
    nav('work');wait("!!document.getElementById('work-status-filter')")
    assert js("document.getElementById('page-content').textContent.includes('介面調整')")
    wait("document.querySelector('#page-content .work-progress')?.textContent.includes('最近完成 整理成果')")
    value('#work-search','zzz-no-match')
    assert js("document.querySelector('.work-order').hidden&&!document.querySelector('.work-match').hidden")
    value('#work-search','介面調整')
    assert js("!document.querySelector('.work-order').hidden")
    value('#work-search','')
    js("document.querySelector('.work-count[data-scope=pending]').click()")
    wait("document.getElementById('work-status-filter').value==='pending'")
    assert not js("!!document.querySelector('.work-order')")
    js("document.querySelector('.work-count[data-scope=pending]').click()")
    wait("document.getElementById('work-status-filter').value==='all' && !!document.querySelector('.work-order')")
    report['checks'].append('examples_append_draft_only_local_job_search_and_reversible_status_filter')
    click('自動工作','#page-content');wait("document.querySelector('[data-work-tab=schedule]').classList.contains('primary')")
    click('待辦','#page-content');wait("document.querySelector('[data-work-tab=todo]').classList.contains('primary')")
    click('工作','#page-content');wait("!!document.getElementById('work-status-filter')")
    click('查看工作','#page-content');wait("window.qaDialogueContext().id==="+json.dumps(tid)+"&&!document.getElementById('dialogue-page').hidden")
    assert js("document.getElementById('dialogue-input').value")=='下一件工作尚未送出'
    js("document.getElementById('workspace-more').click()")
    wait("document.getElementById('modal').open")
    assert js("document.getElementById('modal-body').textContent.includes('查詢')")
    click('關閉','#modal-actions')
    report['checks'].append('two_primary_entries_unified_chat_plan_edit_approval_dedup_result_work_tabs_draft_preserved_small_light')
    import copy
    from desktop_app.skills import TEMPLATE
    method=copy.deepcopy(TEMPLATE);method.update(name='合成選項方法',search=False,fields=[{'id':'include','text':'是否保留問題？','type':'boolean','options':[]}])
    skill=session.skills.save_confirm(session.skills.save_preview(method)['token'])
    js('window.qaDialogueNew()');wait('window.qaDialogueContext().id!=='+json.dumps(tid))
    wait("Array.from(document.querySelectorAll('#workspace-skill option')).some(n=>n.value==="+json.dumps(skill['id'])+")")
    assert fits('#dialogue-examples [data-example=minutes]')
    capture('workspace-empty-light.png')
    js("document.getElementById('workspace-skill').value="+json.dumps(skill['id'])+";document.getElementById('workspace-skill').dispatchEvent(new Event('change'))")
    send('請整理文字工作報告')
    wait("!!document.querySelector('#agent-job-panel select')&&!window.qaDialogueContext().busy&&!document.getElementById('dialogue-send').disabled")
    assert not js("document.getElementById('dialogue-input').value")
    js("const c=document.querySelector('#agent-job-panel select');c.value='true';c.dispatchEvent(new Event('input'));document.getElementById('dialogue-send').click()")
    wait("!!document.getElementById('agent-confirm')")
    assert len(session.store.tasks())==1
    js("document.getElementById('agent-cancel').click()")
    wait("document.getElementById('workspace-composing').hidden")
    assert len(session.store.tasks())==1
    js('window.qaDialogueOpen('+json.dumps(tid)+')')
    wait('window.qaDialogueContext().id==='+json.dumps(tid)+"&&document.getElementById('workspace-skill').value===''")
    js('window.qaDialogueNew()');time.sleep(.3)
    send('幫我處理一下');wait("Array.from(document.querySelectorAll('.workspace-route button')).some(n=>n.textContent==='直接回答')")
    click('直接回答','.workspace-route');wait("document.getElementById('dialogue-input').value.includes('請直接回答')")
    assert len(session.store.tasks())==1
    report['checks'].append('skill_composer_choice_only_supplement_cancel_and_ambiguous_request_zero_execution')
    # Real integrated activation service; only transport returns fixture replies.
    from tests.test_workspace_turns import WorkspaceTurnTests
    fixture=WorkspaceTurnTests();fixture.calls=[]
    from tests.test_profiles import MemoryVault
    # Saving key uses an isolated in-memory credential fixture, never user keyring.
    secrets=MemoryVault()
    original=session.profiles.vault
    session.profiles.vault=secrets
    try:
        with patch.object(session.profiles,'respond',side_effect=fixture.activation_reply):
            assert not session.profiles.data['endpoint']
            js("document.dispatchEvent(new Event('qa-activation-open'))")
            wait("document.getElementById('modal').open&&!!document.getElementById('activation-endpoint')")
            assert js("Array.from(document.querySelectorAll('#modal-body .activation-setup .field input')).filter(n=>!n.closest('details:not([open])')&&n.getClientRects().length).map(n=>n.id)")==['activation-endpoint','activation-assistant-id','activation-api-key']
            assert js("document.getElementById('activation-assistant-id').previousElementSibling.textContent")=='Assistant ID'
            value('#activation-assistant-id','synthetic-ui')
            value('#activation-endpoint','https://synthetic.example.test/v1')
            value('#activation-api-key','synthetic-only')
            js("document.querySelector('#modal-body .activation-setup .primary').scrollIntoView({block:'end'})")
            capture('workspace-connect.png')
            click('只保存，稍後檢查','#modal-body')
            wait("!!document.querySelector('.activation-profile')")
            assert session.profiles.data['endpoint']=='https://synthetic.example.test/v1'
            assert js("document.querySelector('#modal-body #activation-api-key').value===''")
            assert not fixture.calls
            from tests.test_search_tools import SEARCH_TOOL
            with patch.object(session.profiles,'inspect_assistant',return_value={'search_candidates':[SEARCH_TOOL]}):
                js("document.querySelector('.activation-search').open=true")
                click('讀取這位助理的工具宣告','#modal-body')
                wait("document.querySelectorAll('.activation-search input').length===2")
                js("document.querySelectorAll('.activation-search input').forEach(n=>n.checked=true)")
                click('保存選取的搜尋核准','#modal-body')
                wait("document.querySelector('.capability-summary').textContent.includes('已核准，待測試')")
            assert not fixture.calls
            click('測試並開始使用','#modal-body');time.sleep(.1);assert not fixture.calls
            js("document.querySelector('.activation-tests input[type=checkbox]').checked=true")
            click('測試並開始使用','#modal-body')
            wait("Array.from(document.querySelectorAll('.activation-progress button')).some(b=>b.textContent==='開始使用')")
            assert len(fixture.calls)==8 and not any(c.get('search_authorized') for _,c in fixture.calls)
            assert js("document.querySelector('.capability-summary').textContent.includes('自動交辦：可用')")
            js("document.querySelector('.activation-progress').scrollIntoView({block:'end'});document.getElementById('toast').hidden=true")
            capture('workspace-activation-light.png')
            click('開始使用','.activation-progress')
            wait("!document.getElementById('modal').open&&window.qaDialogueContext().assistant_id.startsWith('company:')")
            assert session.dialogue.state(js('window.qaDialogueContext().id'))['mode']=='auto'
            assert not js("document.getElementById('dialogue-send').disabled")
    finally:session.profiles.vault=original
    nav('work');wait("!!document.getElementById('work-status-filter')")
    js("document.getElementById('theme-toggle').click()")
    wait("document.body.dataset.theme==='dark'")
    window.maximize();time.sleep(.3);capture('workspace-work-dark.png')
    assert fits('#work-status-filter')
    report['checks'].append('three_field_first_run_save_search_policy_before_eight_explicit_synthetic_checks_start_auto_chat_maximized')
    report['not_tested']=['real_DVC','AD','source_quality','human_usability','physical_IME']
    from diagnostics_smoke import journey as diagnostics_journey
    diagnostics_journey(session,api,window,capture,wait,report)
