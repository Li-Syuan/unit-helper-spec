"""WebView2 office journeys with synthetic text, real SQLite and private file fixtures."""
import json
import time
from unittest.mock import patch
from zipfile import ZipFile


def office_journey(session, api, window, capture, wait, report):
    js = window.evaluate_js
    report['not_tested'] = ['company_api', 'AD', 'physical_file_picker', 'human_usability', 'clipboard']
    def click(selector):
        target = f'document.querySelector({json.dumps(selector)})'
        wait(f"!!{target}?.getClientRects().length && !{target}.matches(':disabled') && !document.querySelector('#office-panel[inert]')")
        js(f"{target}.scrollIntoView({{block:'nearest'}});{target}.click()")

    def fill(selector, value):
        js(f"""(()=>{{
            const n=document.querySelector({json.dumps(selector)});
            n.value={json.dumps(value)};
            n.dispatchEvent(new Event('input',{{bubbles:true}}));
            n.dispatchEvent(new Event('change',{{bubbles:true}}));
        }})()""")

    def shot(name, selector):
        wait(f"!!document.querySelector('{selector}')")
        js(f"document.querySelector('{selector}').scrollIntoView({{block:'center'}})")
        time.sleep(.25)
        capture(name+'.png')
        assert js("""['#page-content','.work-tabs','#office-panel','#office-current','#office-summary',
            '#office-reply','#office-analyze','#office-deep','#office-export-xlsx','#office-todos',
            '#office-brief-start','#office-brief-query','#office-brief-text','#office-brief-save','#office-brief-refresh',
            '#office-editions','#office-edition-alerts','.edition-open','.edition-ack','.edition-pause']
            .map(s=>document.querySelector(s)).filter(n=>n?.getClientRects().length)
            .every(n=>n.getBoundingClientRect().left>=-1 && n.getBoundingClientRect().right<=innerWidth+1 &&
            (n.matches('textarea') || n.scrollWidth<=n.clientWidth+2))"""), name

    def archive():
        wait("!!document.getElementById('office-archive')")
        if not js("document.getElementById('office-archive').open"):
            click('#office-archive summary')

    def until_idle():
        for _ in range(80):
            time.sleep(.05)
            if not session.engine.has_inflight() and js("!document.querySelector('#office-panel[inert]')"):
                time.sleep(.12)
                return
        raise AssertionError('office_operation_did_not_finish')

    wait("!!window.qaDialogueContext().id && !document.querySelector('#modal').open")
    fill('#dialogue-input', '對話另有草稿')
    click('#office-open')
    wait("!!document.querySelector('#office-current')")
    shot('entry', '#office-current')
    click('#office-example')
    wait("document.querySelector('#office-summary')?.value.includes('-63')")
    assert js("document.querySelector('#office-details').textContent.includes('MT-102')")
    current = js("document.querySelector('#office-current').value")
    click('#office-filter')
    assert js("document.querySelectorAll('#office-details tbody tr').length===2")
    fill('#office-find', 'mt-102')
    assert js("document.querySelectorAll('#office-details tbody tr').length===1")
    fill('#office-find','')
    click('#office-filter')
    shot('table', '#office-summary')
    assert not session.store.todos() and not session.store.tasks()
    fill('#office-summary', '本期差額為 -63，請優先釐清 MT-102。')
    click('#office-save')
    wait("!!document.querySelector('.office-history-open')")
    until_idle()
    original = session.office.call('office_list', {}, None)['history']
    assert len(original)==1 and '優先' in original[0]['summary']
    report['checks'].append('example_table_totals_evidence_and_local_edited_snapshot')

    for fmt in ('xlsx', 'docx', 'md'):
        output = session.directory / ('辦公檢查.' + fmt)
        with patch.object(window, 'create_file_dialog', return_value=str(output)) as dialog:
            click('#office-export-' + fmt)
            until_idle()
            assert dialog.call_count == 1 and output.exists(), fmt
        if fmt == 'md':
            assert '優先' in output.read_text('utf-8-sig')
        else:
            with ZipFile(output) as zf:
                assert not zf.testzip()
                assert '優先' in ''.join(zf.read(k).decode('utf8') for k in zf.namelist() if k.endswith('.xml'))
    report['checks'].append('word_excel_markdown_exports_use_seen_summary_and_selected_new_file')
    # Trial is separate from consent. The bridge chooses a single source,
    # receives no filesystem path from JS and never contacts a provider.
    from datetime import datetime
    from desktop_app import office_routines
    recurring = session.directory / '每週試產.tsv'
    recurring.write_text(current, encoding='utf-8-sig')
    click('#office-routine-setup')
    fill('#office-routine-frequency', 'weekly')
    fill('#office-routine-weekday', '2')
    fill('#office-routine-time', '10:20')
    click('#office-routine-require')
    with patch.object(window, 'create_file_dialog', return_value=[str(recurring)]):
        click('#office-routine-preview')
        wait("!!document.querySelector('#office-routine-summary')")
    assert not session.office.call('office_list', {}, None)['routines']
    assert js("document.querySelector('#office-routine-confirm').disabled")
    assert js("document.querySelector('#modal-body').textContent.includes('每週試產.tsv')")
    assert str(session.directory) not in js("document.querySelector('#modal-body').textContent")
    capture('trial.png')
    click('#office-routine-reviewed')
    assert js("document.querySelector('#office-routine-confirm').disabled")
    click('#office-routine-consent')
    click('#office-routine-confirm')
    wait("!!document.querySelector('.office-routine-run')")
    until_idle()
    routine, = session.office.call('office_list', {}, None)['routines']
    assert (routine['frequency'],routine['time_hhmm'],routine['weekday'],routine['require_change']) == ('weekly','10:20',2,True)
    click('.office-routine-run')
    wait("!!document.querySelector('#office-checks [data-state=unchanged]')")
    assert not js("!!document.querySelector('.office-alert-ack')")
    report['checks'].append('single_local_trial_two_confirmations_weekly_no_duplicate')
    recurring.write_text(current.replace('265','385'), encoding='utf-8-sig')
    js("document.querySelector('#office-summary').focus()")
    with patch.object(office_routines, '_clock', return_value=datetime.fromisoformat(routine['next_fire'])):
        session.office.routines.tick()
        session.office.routines.tick()
    wait("!!document.querySelector('#office-alerts .office-alert-open')")
    wait("document.querySelector('[data-work-tab=office]')?.dataset.pending==='1'")
    assert js("document.querySelector('#office-summary').value.includes('優先')")
    assert js("!document.querySelector('#office-today').hidden")
    shot('routine-alert', '#office-alerts')
    click('#office-alerts .office-alert-open')
    wait("document.querySelector('#office-summary')?.value.includes('+120')")
    click('#office-alerts .office-alert-ack')
    wait("!document.querySelector('.office-alert-ack')")
    click('#office-kind-brief')
    click('#office-edition-toggle')
    click('#office-edition-new')
    wait("!!document.querySelector('#office-edition-title')")
    fill('#office-edition-title','試產交班')
    fill('#office-edition-day','2')
    fill('#office-edition-time','10:21')
    assert js("document.querySelector('#office-edition-preview').disabled")
    click('.edition-source input')
    with patch.object(office_routines, '_clock', return_value=datetime.fromisoformat(routine['next_fire'])):
        click('#office-edition-preview')
        wait("document.querySelector('#office-edition-sample')?.textContent.includes('+120')")
        assert js("document.querySelector('#office-edition-confirm').disabled")
        capture('edition-trial.png')
        click('#office-edition-reviewed')
        assert js("document.querySelector('#office-edition-confirm').disabled")
        click('#office-edition-consent')
        click('#office-edition-confirm')
        wait("!!document.querySelector('.edition-pause')")
        until_idle()
    edition, = session.office.call('office_list', {}, None)['editions']
    assert not session.office.call('office_brief_list', {}, None)
    with patch.object(office_routines, '_clock', return_value=datetime.fromisoformat(edition['next_fire'])):
        session.office.editions.tick()
        session.office.editions.tick()
    wait("!!document.querySelector('.edition-open')")
    wait("document.querySelector('#office-kind-brief')?.dataset.pending==='1'")
    assert js("document.querySelector('#office-kind-brief strong')?.dataset.pending==='1'")
    shot('edition-ready','#office-editions')
    click('.edition-open')
    wait("!!document.querySelector('#office-brief-manual')")
    assert js("document.querySelector('#office-brief-text').value.includes('+120')")
    assert js("!document.querySelector('#office-brief-refresh').getClientRects().length")
    click('.edition-ack')
    wait("!document.querySelector('.edition-ack')")
    click('.edition-pause')
    wait("!!document.querySelector('.edition-resume')")
    click('.edition-remove')
    click('#office-edition-remove-confirm')
    wait("!document.querySelector('.edition-resume')")
    click('#office-brief-library summary')
    assert js("!document.querySelector('.brief-reuse') && document.querySelectorAll('.brief-load').length===1")
    click('.brief-remove')
    click('#office-brief-delete-confirm')
    wait("!document.querySelector('.brief-load')")
    assert js("document.querySelectorAll('.brief-groups input:checked').length===5")
    click('#office-kind-table')
    report['checks'].append('timed_brief_consent_background_ready_open_ack_pause_remove_keep_one_copy')
    click('.office-routine-pause')
    wait("!!document.querySelector('.office-routine-resume')")
    click('.office-routine-resume')
    wait("!!document.querySelector('#office-routine-reviewed')")
    click('#office-routine-reviewed')
    click('#office-routine-consent')
    click('#office-routine-confirm')
    wait("!!document.querySelector('.office-routine-run')")
    click('.office-routine-remove')
    click('#office-routine-remove-confirm')
    wait("document.querySelector('#office-routines').hidden")
    assert js("document.querySelectorAll('.office-history-open').length===2")
    assert not session.store.todos() and not session.store.tasks() and not session.agents.list()
    assert recurring.read_text(encoding='utf-8-sig')==current.replace('265','385')
    report['checks'].append('clock_due_background_alert_open_ack_pause_resume_revoke_keep_original')
    archive()
    click('.office-history-delete')
    click('#office-delete-confirm')
    wait("document.querySelectorAll('.office-history-open').length===1")
    click('.office-history-open')
    wait("document.querySelector('#office-summary')?.value.includes('優先')")
    click('#office-next')
    wait("document.querySelector('#office-current').value==='' && !!document.querySelector('#office-previous').value")
    assert current==js("document.querySelector('#office-previous').value")
    assert js("document.querySelector('#office-threshold').value==='20'")
    source = session.directory / '報表.tsv'
    source.write_text(current.replace('265', '365'), encoding='utf-8-sig')
    with patch.object(window, 'create_file_dialog', return_value=[str(source)]):
        click('#office-import-current')
        wait("document.querySelector('#office-current').value.includes('365')")
    click('#office-analyze')
    wait("document.querySelector('#office-summary')?.value.includes('+100')")
    fill('#office-key', '找不到此欄')
    assert js("!document.querySelector('#office-save') || document.querySelector('#office-save').matches(':disabled')")
    report['checks'].append('next_period_preserves_columns_native_input_recompute_and_stale_guard')

    click('#office-kind-meeting')
    click('#office-example')
    wait("document.querySelector('#office-summary')?.value.includes('逾期 1')")
    click('#theme-toggle')
    wait("document.body.dataset.theme==='light'")
    window.resize(1000,700)
    time.sleep(.35)
    shot('meeting-small', '#office-todos')
    click('#office-todo-check-0')
    fill('#office-todo-owner-0', '合成甲')
    fill('#office-todo-due_date-0', '2020-04-08')
    click('#office-todo-check-1')
    fill('#office-todo-owner-1', '合成乙')
    click('#office-todos')
    until_idle()
    assert len(session.store.todos())==2
    archive()
    wait("!!document.querySelector('#office-followup-owner')")
    js("""(()=>{const s=document.querySelector('#office-followup-owner');
        s.value=[...s.options].find(o=>o.textContent.includes('合成甲')).value;
        s.dispatchEvent(new Event('change',{bubbles:true}))})()""")
    wait("document.querySelector('#office-reminder')?.value.includes('MT-102')")
    assert js("!document.querySelector('#office-reminder').value.includes('整理試產數據')")
    shot('reminder', '#office-reminder')
    report['checks'].append('two_selected_todos_and_only_one_owner_in_reminder_small_light')
    click('#office-kind-spec')
    click('#office-example')
    wait("document.querySelector('#office-summary')?.value.includes('98%')")
    window.maximize()
    time.sleep(.4)
    shot('spec', '#office-details')
    fill('#office-reply', '未寄出的回覆')
    click('[data-work-tab=todo]')
    wait("document.querySelector('[data-work-tab=todo]').classList.contains('primary')")
    click('[data-work-tab=office]')
    wait("document.querySelector('#office-reply')?.value==='未寄出的回覆'")
    click('#office-kind-table')
    wait("document.querySelector('#office-key')?.value==='找不到此欄'")
    click('#office-kind-spec')
    wait("document.querySelector('#office-reply')?.value==='未寄出的回覆'")
    report['checks'].append('spec_change_review_resize_template_and_tab_draft_isolation')

    # Assemble three independent report kinds. A private reply must stay out of every export.
    click('#office-save')
    wait("document.querySelectorAll('.office-history-open').length===2")
    click('#office-kind-meeting')
    click('#office-save')
    wait("document.querySelectorAll('.office-history-open').length===3")
    click('#office-kind-brief')
    wait("document.querySelectorAll('#office-brief-details tbody tr').length===5")
    assert js("!document.querySelector('#office-brief-save').disabled && !document.querySelector('#office-brief-docx').disabled")
    assert js("document.querySelector('#office-brief-text').value.includes('合成乙')")
    assert not js("document.querySelector('#office-brief-text').value.includes('未寄出的回覆')")
    click('#office-brief-choices summary')
    js("""[...document.querySelectorAll('.brief-source')].find(e=>e.textContent.includes('合成乙')).querySelector('input').click()""")
    assert js("document.querySelector('#office-brief-save').disabled")
    click('#office-brief-apply')
    wait("document.querySelectorAll('#office-brief-details tbody tr').length===4")
    click('#office-brief-refresh')
    until_idle()
    assert js("document.querySelectorAll('#office-brief-details tbody tr').length===4 && !document.querySelector('#office-brief-save').disabled")
    assert not js("document.querySelector('#office-brief-text').value.includes('合成乙')")
    shot('brief','#office-brief-text')
    fill('#office-brief-title','試產進度')
    fill('#office-brief-text','交班重點，請於週五前核對 MT-102。')
    click('#office-kind-spec')
    click('#office-kind-brief')
    wait("document.querySelector('#office-brief-text')?.value.includes('交班重點')")
    click('#office-brief-week')
    wait("!!document.querySelector('#office-brief-discard')")
    click('#modal-actions button:first-child')
    click('#office-brief-save')
    wait("document.querySelectorAll('.brief-load').length===1")
    until_idle()
    path=session.directory/'工作彙整.md'
    with patch.object(window,'create_file_dialog',return_value=str(path)):
        click('#office-brief-md')
        until_idle()
    text=path.read_text('utf-8-sig')
    assert '交班重點' in text and '合成甲' in text and '合成乙' not in text and '未寄出的回覆' not in text
    assert not session.store.tasks() and not session.agents.list()
    report['checks'].append('three_sources_exclude_owner_preserve_edit_and_export_snapshot_only')
    window.restore()
    time.sleep(.3)
    window.resize(1000,700)
    time.sleep(.35)
    click('#office-brief-library summary')
    click('.brief-reuse')
    wait("document.querySelectorAll('#office-brief-details tbody tr').length===5")
    fill('#office-brief-query','合成甲')
    assert js("document.querySelector('#office-brief-docx').disabled")
    click('#office-brief-refresh')
    wait("document.querySelectorAll('#office-brief-details tbody tr').length===1")
    assert js("!document.querySelector('#office-brief-docx').disabled && !document.querySelector('#office-brief-copy').disabled")
    click('#theme-toggle')
    wait("document.body.dataset.theme==='dark'")
    shot('brief-small','#office-brief-refresh')
    click('#office-brief-library summary')
    click('.brief-load')
    wait("document.querySelector('#office-brief-text')?.value.includes('交班重點')")
    click('#office-brief-evidence summary')
    wait("document.querySelectorAll('.brief-original').length===3")
    click('.brief-original')
    wait("!!document.querySelector('#office-discard')")
    click('#office-discard')
    wait("document.querySelector('#office-summary')?.value.includes('優先')")
    report['checks'].append('reuse_range_rebuild_by_owner_small_dark_restore_and_open_original')
    window.maximize()
    time.sleep(.35)
    click('#office-kind-spec')
    archive()
    fill('#office-history-find','不存在的紀錄')
    assert not js("document.querySelector('.office-history-open').getClientRects().length")
    fill('#office-history-find','產出追蹤')
    click('#office-history-find')
    js("document.querySelector('#office-archive .office-line:not([hidden])>.office-history-delete').click()")
    wait("!!document.querySelector('#office-delete-confirm')")
    click('#office-delete-confirm')
    wait("document.querySelectorAll('.office-history-open').length===2")
    assert len(session.store.todos())==2
    assert not any(h['kind']=='table' for h in session.office.call('office_list', {}, None)['history'])
    click('#office-kind-brief')
    wait("document.querySelector('#office-brief-text')?.value.includes('交班重點')")
    click('#office-brief-library summary')
    click('.brief-remove')
    click('#office-brief-delete-confirm')
    wait("!document.querySelector('.brief-load')")
    assert len(session.store.todos())==2 and len(session.office.call('office_list',{},None)['history'])==2
    click('#office-kind-spec')
    click('#office-deep')
    wait("!!document.querySelector('#deepTool') && !!document.querySelector('#agent-goal')")
    assert js("document.querySelector('#agent-goal').value.includes('98%')")
    assert js("!document.querySelector('#agent-goal').value.includes('未寄出的回覆')")
    assert not session.store.tasks() and not session.agents.list() and not session.store.schedules()
    click('#agent-back')
    wait("document.querySelector('#modal').open || !document.querySelector('#dialogue-page').classList.contains('agent-mode')")
    if js("document.querySelector('#modal').open"):
        click('#modal-actions button:last-child')
    wait("!document.querySelector('#dialogue-page').classList.contains('agent-mode')")
    assert js("document.querySelector('#dialogue-input').value==='對話另有草稿'")
    report['checks'].append('separate_todos_after_delete_deep_summary_draft_only_no_dispatch')
