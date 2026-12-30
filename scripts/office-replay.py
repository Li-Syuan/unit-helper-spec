"""Replay 156 synthetic weekly closes against the real bridge and isolated SQLite files."""
import argparse
from datetime import date, timedelta
import json
from pathlib import Path
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]


def replay(app, scheduled=False, briefs=False, editions=False):
    sys.path[:0] = [str(app)]
    from desktop_app import office
    from desktop_app.config import DEFAULT
    from desktop_app.web_bridge import WebBridge
    from desktop_app.web_session import WebSession
    if Path(office.__file__).resolve().parents[1] != app or not __debug__:
        raise RuntimeError('Office replay requires the selected app and enabled assertions.')

    def call(name, **payload):
        reply = api.call('office_' + name, payload)
        assert reply['ok'], (name, reply.get('error'))
        return reply['data']

    def generate(kind, week):
        close = date(2027, 1, 1) + timedelta(weeks=week)
        if kind == 'table':
            return f'料號\t合格數\nMT-102\t{10000 + week * 25}\nMT-105\t80'
        if kind == 'meeting':
            return f'決議：第 {week} 週送樣\n待辦：核對第 {week} 週結果｜測試負責人｜{close}'
        return f'交期：{close}\n允收率：98%'

    if briefs:
        from datetime import datetime
        from unittest.mock import patch
        from desktop_app import local_work, office_briefs
        from desktop_app.core import TAIPEI, UTC
        if Path(office_briefs.__file__).resolve().parents[1] != app:
            raise RuntimeError('The selected package must supply the briefing service.')
        def day(stamp=None):
            return local_work.taipei_today(stamp if stamp is not None else clock)

        def stamp():
            return clock.astimezone(UTC).isoformat()

        begin=time.perf_counter()
        clock=datetime(2027,1,8,16,0,tzinfo=TAIPEI)
        first=None
        with tempfile.TemporaryDirectory(prefix='qa-brief-') as temp, \
                patch.object(office_briefs,'taipei_today',side_effect=day), \
                patch.object(office,'taipei_today',side_effect=day), \
                patch.object(office,'now',side_effect=stamp), \
                patch.object(local_work,'now',side_effect=stamp), \
                patch.object(office_briefs,'now',side_effect=stamp):
            for quarter in range(12):
                session=WebSession(directory=temp,config=DEFAULT,start_scheduler=False)
                try:
                    api=WebBridge(session)
                    if first:
                        assert call('brief_get',id=first['id'])['result']==first['result']
                    else:
                        session.store.create_todo('私人備忘，不應納入','私人待辦')
                    for week in range(quarter*13+1,quarter*13+14):
                        report_ids=[]
                        for kind,example in call('list')['examples'].items():
                            form=dict(example,previous=generate(kind,week-1),current=generate(kind,week))
                            p=call('analyze',form=form)
                            r=p['result']
                            if kind=='meeting':
                                item={k:r['items'][0][k] for k in ('title','owner','due_date')}
                                added=call('todos',token=p['token'],items=[dict(index=0,**item)])
                                assert added==dict(created=1,existing=0)
                                if week%3:
                                    todo,=session.store.todos(item['title'])
                                    assert api.call('todo_state',{'id':todo['id'],'state':'done'})['ok']
                            report_ids.append(call('save',token=p['token'],summary=r['summary'],
                                                   reply='私人回信，不應納入')['id'])
                        filters=dict(start=(day()-timedelta(days=4)).isoformat(),end=day().isoformat(),
                                     query='',groups=['table','meeting','spec','open','done'])
                        data=call('brief_prepare',filters=filters)
                        draft=data['preview']
                        n=week//3
                        done=int(bool(week%3))
                        assert [s['id'] for s in data['sources'][:3]]==report_ids
                        assert len(draft['result']['rows'])==3+n+done and '私人' not in str(draft)
                        txt=draft['result']['summary']
                        assert '合計差額 +25' in txt and f'本期完成 {done} 項' in txt
                        assert f'尚有 {n} 項未完成' in txt and f'第 {week} 週送樣' in txt
                        edited=dict(title=f'第 {week} 週',summary=txt,token=draft['token'])
                        saved=call('brief_save',**edited)
                        assert call('brief_save',**edited)==saved
                        proof=call('brief_get',id=saved['id'])
                        assert proof['result']==draft['result']
                        if first is None:
                            first=proof
                        clock+=timedelta(weeks=1)
                    assert len(call('brief_list'))==week
                    assert not session.store.tasks() and not session.agents.list() and not session.store.schedules()
                finally:
                    session.close()
        print(json.dumps(dict(status='passed',weeks=156,briefs=week,reports=week*3,sessions=12,
                              current_open=n,completed=week-n,duplicate_saves=week,
                              seconds=round(time.perf_counter()-begin,2),
                              company='not_tested',scope='synthetic_briefs')))
        return

    if scheduled or editions:
        from datetime import datetime
        from unittest.mock import Mock, patch
        from desktop_app import office_routines
        from desktop_app.core import UTC, TAIPEI
        start = time.perf_counter()
        elapsed = datetime(2027, 1, 1, 8, 0, tzinfo=TAIPEI).astimezone(UTC)
        with tempfile.TemporaryDirectory(prefix='qa-automatic-weeks-') as temp, \
                patch.object(office,'now',side_effect=lambda:elapsed.isoformat()), \
                patch.object(office_routines, '_clock', side_effect=lambda: elapsed):
            sources = {kind:Path(temp)/(kind+suffix) for kind,suffix in
                       (('table','.tsv'),('meeting','.txt'),('spec','.txt'))}
            for quarter in range(12):
                session = WebSession(directory=Path(temp)/'workspace', config=DEFAULT, start_scheduler=False)
                try:
                    api = WebBridge(session)
                    if not quarter:
                        api._window = Mock()
                        for kind, sample in call('list')['examples'].items():
                            form = dict(sample, previous='', current=generate(kind,0))
                            obj = call('analyze',form=form)
                            saved = call('save',token=obj['token'],summary=obj['result']['summary'],reply='合成測試')
                            sources[kind].write_text(form['current'],encoding='utf-8-sig')
                            api._window.create_file_dialog.return_value = [str(sources[kind])]
                            preview = call('routine_preview', **saved, frequency='weekly',weekday=4,
                                           time_hhmm='09:00',require_change=False)
                            assert preview['unchanged']
                            call('routine_confirm',token=preview['token'],reviewed=True,consent=True)
                        if editions:
                            settings = dict(title='試產週報',frequency='weekly',weekday=4,time_hhmm='09:05',
                                            routine_ids=[r['id'] for r in call('list')['routines']],
                                            include_todos=False,query='')
                            plan = call('edition_preview',options=settings)
                            call('edition_confirm',token=plan['token'],reviewed=True,consent=True)
                            assert not call('brief_list')
                    elif editions:
                        restored=call('brief_get',id=first['id'])
                        assert {k:v for k,v in restored.items() if k!='token'} == first
                    for week in range(quarter*13+1,quarter*13+14):
                        for kind, source in sources.items():
                            pending = source.with_suffix('.tmp')
                            pending.write_text(generate(kind,week),encoding='utf-8-sig')
                            pending.replace(source)
                        elapsed = datetime(2027,1,1,9,0,tzinfo=TAIPEI).astimezone(UTC)+timedelta(weeks=week-1)
                        # The production scheduler claims one due routine on each tick.
                        for _ in range(5):
                            session.office.routines.tick()
                        state = call('list')
                        assert len(state['history']) == week*3+3
                        assert len(state['routines']) == 3 and len(state['alerts']) == 3
                        for r in state['routines']:
                            saved = call('get', id=r['baseline_id'])
                            kind = r['kind']
                            def norm(text):
                                return text.replace('\r\n', '\n')
                            assert norm(saved['form']['previous']) == generate(kind,week-1)
                            assert norm(saved['form']['current']) == generate(kind,week)
                            assert r['state']=='active'
                            assert datetime.fromisoformat(r['next_fire'])==elapsed+timedelta(weeks=1)
                            if kind=='table':
                                assert '合計差額 +25' in saved['result']['summary']
                        for event in state['alerts']:
                            assert event['status']=='attention'
                            assert event['report_id'] in [r['baseline_id'] for r in state['routines']]
                            call('routine_ack',id=event['id'])
                        assert not session.office.routines.signal()['pending']
                        if editions:
                            elapsed += timedelta(minutes=5)
                            session.office.editions.tick()
                            session.office.editions.tick()
                            alert, = call('list')['edition_alerts']
                            assert alert['status']=='ready' and datetime.fromisoformat(alert['slot'])==elapsed
                            draft=call('brief_get',id=alert['brief_id'])
                            assert draft['timed'] and len(draft['links'])==3
                            assert {row['id'] for row in draft['links']}=={r['baseline_id'] for r in state['routines']}
                            txt=draft['result']['summary']
                            assert '合計差額 +25' in txt and f'第 {week} 週送樣' in txt
                            assert len(call('brief_list'))==week
                            if week==1:
                                first={k:v for k,v in draft.items() if k!='token'}
                            call('edition_ack',id=alert['id'])
                            assert not session.office.routines.signal()['pending']
                    assert not session.store.tasks() and not session.store.todos() and not session.agents.list()
                    with session.office._db() as db:
                        assert db.execute('SELECT count(*) FROM office_events').fetchone()[0] == week*3
                finally:
                    session.close()
        print(json.dumps(dict(status='passed', weeks=156, routines=3, initial_reports=3, scheduled_reports=468,
                              alerts_checked=468, sessions=12, source_replacements=468,
                              seconds=round(time.perf_counter()-start,2),
                              scope='synthetic_editions' if editions else 'synthetic_scheduled_files',
                              editions=week if editions else 0, company='not_tested')))
        return

    sessions, checked, current, first = 0, 0, {}, {}
    start = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix='qa-office-weeks-') as temp:
        # Re-open the same directory every quarter. The clock does not advance.
        for quarter in range(12):
            session = WebSession(directory=temp, config=DEFAULT, start_scheduler=False)
            sessions += 1
            try:
                api = WebBridge(session)
                examples = call('list')['examples']
                for week in range(quarter * 13 + 1, quarter * 13 + 14):
                    for kind, example in examples.items():
                        if kind in current:
                            form = call('get', **current[kind])['form']
                            assert form['current'] == generate(kind, week - 1)
                            form['previous'] = form['current']
                        else:
                            form = dict(example, previous=generate(kind, 0))
                        form['current'] = generate(kind, week)
                        preview = call('analyze', form=form)
                        value = preview['result']
                        if kind == 'table':
                            assert value['rows'][0][4] == '+25' and '合計差額 +25' in value['summary']
                        elif kind == 'spec':
                            assert value['rows'][0][0] == '修改' and '期限' in value['rows'][0][1]
                        else:
                            item = {k: value['items'][0][k] for k in ('title', 'owner', 'due_date')}
                            assert item['title'] == f'核對第 {week} 週結果'
                            items = [dict(index=0, **item)]
                            added = call('todos', token=preview['token'], items=items)
                            assert added == {'created': 1, 'existing': 0}
                            assert call('todos', token=preview['token'], items=items) == {'created': 0, 'existing': 1}
                            if week % 3:
                                todo, = session.store.todos(item['title'])
                                assert api.call('todo_state', {'id': todo['id'], 'state': 'done'})['ok']
                        record = dict(token=preview['token'], summary=value['summary'], reply=value['reply'])
                        current[kind] = call('save', **record)
                        assert current[kind] == call('save', **record)
                        first.setdefault(kind, current[kind])
                        checked += 1
                for kind, saved in first.items():
                    assert call('get', **saved)['form']['current'] == generate(kind, 1)
                data = call('list')
                assert len(data['history']) == checked and len(data['followups']) == week // 3
                assert len(session.store.todos()) == week
                assert not session.store.tasks() and not session.store.schedules() and not session.agents.list()
            finally:
                session.close()
        print(json.dumps(dict(status='passed', weeks=156, reports=checked, sessions=sessions, todos=week,
                              outstanding=len(data['followups']), repeated_additions=week,
                              seconds=round(time.perf_counter() - start, 2),
                              scope='synthetic_weekly_data', company='not_tested')))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--package', type=Path, default=ROOT)
    flow = parser.add_mutually_exclusive_group()
    flow.add_argument('--scheduled', action='store_true', help='Replay three approved local file routines')
    flow.add_argument('--briefs', action='store_true', help='Replay manager summaries with current and completed todos')
    flow.add_argument('--editions', action='store_true', help='Replay scheduled drafts with three updated sources')
    args = parser.parse_args()
    replay(args.package.resolve(),args.scheduled,args.briefs,args.editions)
