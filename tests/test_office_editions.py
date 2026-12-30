"""Timed local handover with the real source reader, bridge and isolated stores."""
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock
import sqlite3
import threading

from desktop_app.config import DEFAULT
from desktop_app.core import TAIPEI, UTC
from desktop_app.web_bridge import WebBridge
from desktop_app.web_session import WebSession


class OfficeEditionTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.dt = datetime(2027,1,4,8,0,tzinfo=TAIPEI).astimezone(UTC)
        for name,fn in [('office_routines._clock',lambda:self.dt),('office.now',lambda:self.dt.isoformat()),
                        ('local_work.now',lambda:self.dt.isoformat())]:
            patch = mock.patch('desktop_app.'+name,side_effect=fn)
            patch.start()
            self.addCleanup(patch.stop)
        self.start()
        self.options = dict(title='試產交班',frequency='daily',weekday=0,time_hhmm='10:00',
                            routine_ids=[],include_todos=False,query='')
        self.forms = self.call('list')['examples']
        self.files = {}

    def start(self):
        self.s = WebSession(directory=self.root/'workspace',config=DEFAULT,start_scheduler=False)
        self.addCleanup(self.s.close)
        self.bridge = WebBridge(self.s)
        self.bridge._window = mock.Mock()

    def call(self, name, **kw):
        r = self.bridge.call('office_'+name,kw)
        self.assertTrue(r['ok'],r)
        self.assertNotIn(str(self.root),str(r))
        return r['data']

    def reject(self,name,**kw):
        r = self.bridge.call('office_edition_'+name,kw)
        self.assertFalse(r['ok'])
        self.assertNotIn(str(self.root),str(r))
        return r['error']

    def add(self,kind='table',at='09:00'):
        case = self.forms[kind]
        obj = self.call('analyze',form=case)
        saved = self.call('save',token=obj['token'],summary=obj['result']['summary'],reply='不能進入稿件')
        path = self.root/(kind+str(len(self.files))+('.tsv' if kind=='table' else '.txt'))
        path.write_text(case['current'],'utf-8-sig')
        self.bridge._window.create_file_dialog.return_value=[str(path)]
        r = self.call('routine_preview',**saved,frequency='daily',weekday=0,time_hhmm=at,require_change=False)
        rid = self.call('routine_confirm',token=r['token'],reviewed=True,consent=True)['id']
        self.files[rid] = (path,case)
        self.options['routine_ids'].append(rid)
        return rid

    def update(self,rid,n=1):
        path,c=self.files[rid]
        if c['kind']=='table':
            text = c['current'].replace('265',str(265+100*n))
        elif c['kind']=='spec':
            text = c['current'].replace('80 件',str(80+n)+' 件')
        else:
            text = c['current']+f'\n決議：新決議 {n}'
        path.write_text(text,'utf-8-sig')
        r = next(r for r in self.call('list')['routines'] if r['id']==rid)
        return self.call('routine_run',id=rid,revision=r['revision'])

    def enable(self):
        preview=self.call('edition_preview',options=self.options)
        return self.call('edition_confirm',token=preview['token'],consent=True,reviewed=True)

    def current(self):
        r, = self.call('list')['editions']
        return dict(id=r['id'],revision=r['revision'])

    def tick(self):
        self.s.office.editions.tick()

    def test_consent_rejects_changed_inputs_cross_mode_and_unsupported_scope(self):
        self.reject('preview',options=self.options)
        a=self.add()
        for kw in (dict(routine_ids=[a,a]),dict(routine_ids=['other']),dict(time_hhmm='25:00'),
                   dict(query='查詢'),dict(include_todos=1),dict(title=' '),dict(path='private')):
            self.reject('preview',options=dict(self.options,**kw))
        p = self.call('edition_preview',options=self.options)
        self.assertIn('合計差額 -63',p['result']['summary'])
        self.assertFalse(self.call('brief_list'))
        for ok,review in [(False,True),(True,False),(1,True)]:
            self.reject('confirm',token=p['token'],consent=ok,reviewed=review)
        self.update(a)
        self.reject('confirm',token=p['token'],consent=True,reviewed=True)
        with mock.patch.object(self.s,'trial',True):
            self.reject('preview',options=self.options)
        p=self.call('edition_preview',options=self.options)
        self.dt+=timedelta(hours=2)
        self.reject('confirm',token=p['token'],consent=True,reviewed=True)
        p=self.call('edition_preview',options=self.options)
        with mock.patch('desktop_app.office.time.monotonic',return_value=1e15):
            self.reject('confirm',token=p['token'],consent=True,reviewed=True)
        self.assertFalse(self.call('list')['editions'])

    def test_same_deadline_waits_for_matching_reports_and_preserves_preview_slots(self):
        one,two=self.add(at='10:00'),self.add('spec',at='10:00')
        self.enable()
        self.update(one)
        self.update(two)
        self.dt+=timedelta(hours=2)
        self.tick()
        self.assertFalse(self.call('brief_list'))
        old,=self.call('list')['edition_alerts']
        self.assertIn('等待',old['note'])
        self.s.office.routines.tick()
        self.s.office.routines.tick()
        before=list(self.s.office._tokens)
        self.dt+=timedelta(seconds=5)
        self.tick()
        self.assertEqual(before,list(self.s.office._tokens))
        row,=self.call('brief_list')
        self.assertTrue(row['timed'])
        data=self.call('brief_get',id=row['id'])
        self.assertTrue(data['timed'])
        self.assertEqual([v['kind'] for v in data['links']],['table','spec'])
        self.assertIn('合計差額 +100',data['result']['summary'])
        self.assertNotIn('不能進入稿件',str(data))
        self.reject('ack',id=old['id'])
        self.assertEqual(self.s.office.routines.signal()['pending'],3)
        event,=self.call('list')['edition_alerts']
        self.call('edition_ack',id=event['id'])
        self.assertEqual(self.s.office.routines.signal()['pending'],2)
        self.assertFalse(self.s.store.tasks() or self.s.agents.list() or self.s.store.schedules())

    def test_no_new_report_blocked_then_same_day_arrival_automatically_completed_once(self):
        a=self.add()
        self.enable()
        self.dt+=timedelta(hours=2)
        self.s.office.routines.tick()
        self.tick()
        event,=self.call('list')['edition_alerts']
        self.assertEqual(event['status'],'missing')
        self.assertFalse(self.call('brief_list'))
        self.call('edition_ack',id=event['id'])
        self.dt+=timedelta(minutes=1)
        self.tick()
        self.assertFalse(self.call('list')['edition_alerts'])
        self.update(a)
        self.dt+=timedelta(minutes=1)
        self.tick()
        self.assertEqual(self.call('list')['edition_alerts'][0]['status'],'ready')
        self.s.close()
        self.start()
        self.tick()
        self.assertEqual(len(self.call('brief_list')),1)
        r=self.call('edition_change',**self.current(),action='recheck')
        self.assertEqual(r['status'],'unchanged')
        self.dt+=timedelta(minutes=1)
        self.update(a,2)
        r=self.call('edition_change',**self.current(),action='recheck')
        self.assertEqual(r['status'],'ready')
        self.assertEqual(len(self.call('brief_list')),2)
        self.assertEqual(len(self.call('brief_get',id=r['brief_id'])['links']),2)

    def test_manual_and_same_name_sources_not_included_explicit_todo_scope_only(self):
        a,b=self.add(),self.add()
        self.options.update(routine_ids=[a],include_todos=True,query='選定人')
        self.s.store.create_todo('私人待辦選定人')
        plan=self.call('edition_preview',options=self.options)
        meeting=self.call('analyze',form=self.forms['meeting'])
        self.call('todos',token=meeting['token'],items=[
            dict(index=0,title='追加測試',owner='選定人',due_date='2027-01-04'),
            dict(index=1,title='其他組',owner='排除我',due_date='')])
        self.reject('confirm',token=plan['token'],consent=True,reviewed=True)
        self.enable()
        self.dt+=timedelta(hours=2)
        self.update(a)
        self.update(b,3)
        self.tick()
        entry,=self.call('brief_list')
        body=self.call('brief_get',id=entry['id'])
        self.assertEqual(len(body['links']),2)
        self.assertIn('追加測試',str(body))
        self.assertIn('差額 +100',str(body))
        for word in ('其他組','私人待辦','排除我','差額 +300','差額 -63'):
            self.assertNotIn(word,str(body))

    def test_weekly_does_not_take_prior_week_or_missed_days_as_current(self):
        a=self.add()
        self.options.update(frequency='weekly',weekday=4)
        self.enable()
        self.dt+=timedelta(hours=2)
        for day in range(5):
            self.update(a,day+1)
            self.tick()
            self.dt+=timedelta(days=1)
        item,=self.call('brief_list')
        body=self.call('brief_get',id=item['id'])
        self.assertEqual(len(body['links']),5)
        self.assertEqual(body['filters']['start'],'2027-01-04')
        self.assertEqual(body['filters']['end'],'2027-01-08')
        self.dt+=timedelta(days=6)
        self.s.office.routines.tick()
        self.tick()
        self.assertEqual(len(self.call('brief_list')),1)
        self.assertIn('錯過',self.call('list')['editions'][0]['last_note'])

    def test_missed_holiday_periods_produce_one_warning_no_backfill_then_current_only(self):
        a=self.add()
        self.options.update(frequency='weekdays')
        self.enable()
        self.dt+=timedelta(days=7,hours=2)
        self.tick()
        old,=self.call('list')['edition_alerts']
        self.assertEqual(old['status'],'missed')
        self.assertIn('5 期',old['note'])
        self.tick()
        self.assertFalse(self.call('brief_list'))
        self.assertEqual(len(self.call('list')['edition_alerts']),2)
        self.assertEqual(self.current()['revision'],3)

    def test_atomic_failure_rolls_back_brief_and_does_not_advance_deadline(self):
        a=self.add()
        self.enable()
        self.dt+=timedelta(hours=2)
        self.update(a)
        before=self.current()
        with self.s.office._db() as db:
            db.execute("""CREATE TRIGGER fail_run BEFORE INSERT ON office_edition_runs BEGIN
                    SELECT RAISE(ABORT,'injected write failure'); END""")
        with self.assertRaises(sqlite3.Error):
            self.tick()
        self.assertEqual(before,self.current())
        self.assertFalse(self.call('brief_list'))
        with self.s.office._db() as db:
            db.execute('DROP TRIGGER fail_run')
        self.tick()
        self.assertEqual(len(self.call('brief_list')),1)

    def test_pause_fences_late_result_resume_and_removal_leave_independent_brief(self):
        a=self.add()
        self.enable()
        self.dt+=timedelta(hours=2)
        self.update(a)
        started,released=threading.Event(),threading.Event()
        original=self.s.office.briefs.compose
        errors=[]
        def blocked(*args):
            data=original(*args);started.set()
            if not released.wait(8):
                raise TimeoutError()
            return data
        def work():
            try:self.tick()
            except BaseException as exc:errors.append(exc)
        with mock.patch.object(self.s.office.briefs,'compose',side_effect=blocked):
            worker=threading.Thread(target=work)
            worker.start()
            try:
                self.assertTrue(started.wait(5))
                self.call('edition_change',**self.current(),action='pause')
            finally:
                released.set()
                worker.join(10)
        self.assertFalse(worker.is_alive() or errors)
        self.assertFalse(self.call('brief_list'))
        trial=self.call('edition_change',**self.current(),action='resume_preview')
        self.call('edition_confirm',token=trial['token'],consent=True,reviewed=True)
        self.dt+=timedelta(days=1)
        self.update(a,2)
        self.tick()
        saved,=self.call('brief_list')
        ticket=self.call('edition_change',**self.current(),action='remove_preview')
        self.call('edition_remove',token=ticket['token'])
        self.reject('remove',token=ticket['token'])
        self.assertFalse(self.call('list')['editions'] or self.call('list')['edition_alerts'])
        self.assertTrue(self.call('brief_get',id=saved['id'])['timed'])
        self.assertEqual(len(self.call('list')['routines']),1)
        self.assertTrue(self.call('brief_list')[0]['timed'])

    def test_revocation_or_mid_compose_change_does_not_commit_stale_brief(self):
        a=self.add()
        self.enable()
        self.dt+=timedelta(hours=2)
        self.update(a)
        original=self.s.office.briefs.compose
        def changed(*args):
            data=original(*args)
            self.update(a,2)
            return data
        with mock.patch.object(self.s.office.briefs,'compose',side_effect=changed):
            self.tick()
        self.assertFalse(self.call('brief_list'))
        with mock.patch.object(self.s.engine,'authorization',side_effect=ValueError('expired')):
            with self.assertRaises(ValueError):
                self.tick()
        self.assertFalse(self.call('brief_list'))
        self.tick()
        entry,=self.call('brief_list')
        self.assertEqual(len(self.call('brief_get',id=entry['id'])['links']),2)
