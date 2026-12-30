"""Manager summaries cross two independent local stores. Use only isolated fixtures."""
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock
from zipfile import ZipFile

from desktop_app.config import DEFAULT
from desktop_app.web_bridge import WebBridge
from desktop_app.web_session import WebSession


class OfficeBriefTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.start(self.root/'desk')
        self.day = date(2028, 1, 10)
        self.clock = mock.patch('desktop_app.office_briefs.taipei_today', side_effect=self.today)
        self.clock.start()
        self.addCleanup(self.clock.stop)
        self.f = dict(start='2028-01-03', end='2028-01-09', query='',
                      groups=['table','meeting','spec','open','done'])

    def today(self, dt=None):
        if dt is None:
            return self.day
        from desktop_app.local_work import taipei_today
        return taipei_today(dt)

    def start(self, folder):
        self.s = WebSession(directory=folder, config=DEFAULT, start_scheduler=False)
        self.addCleanup(self.s.close)
        self.api = WebBridge(self.s)
        self.api._window = mock.Mock()
        self.forms = self.ok('list')['examples']

    def ok(self, name, **kw):
        r = self.api.call('office_'+name, kw)
        self.assertTrue(r['ok'], r)
        return r['data']

    def reject(self, name, **kw):
        r = self.api.call('office_brief_'+name, kw)
        self.assertFalse(r['ok'], r)
        self.assertNotIn(str(self.root), str(r))
        return r['error']

    def report(self, kind='table', title='測試報表', when='2028-01-03T01:00:00+00:00', text=None):
        item = self.ok('analyze', form=dict(self.forms[kind], title=title))
        with mock.patch('desktop_app.office.now', return_value=when):
            return self.ok('save', token=item['token'], summary=text or item['result']['summary'],
                           reply='絕不匯出這段回信')['id']

    def todo(self, title, due='', state='todo', owner='李四', created='2026-01-01T00:00:00+00:00',
             at='2028-01-03T02:00:00+00:00'):
        from uuid import uuid4
        request = 'office:'+uuid4().hex+uuid4().hex
        with mock.patch('desktop_app.local_work.now', return_value=created):
            t = self.s.store.create_todo(title,f'負責人：{owner}\n辦公流程：核心專案\n來源：不給主管',due,request_id=request)
        if state != 'todo':
            with mock.patch('desktop_app.local_work.now', return_value=at):
                self.s.store.set_todo_state(t['id'], state)
        return t['id']

    def preview(self, **filters):
        return self.ok('brief_prepare', filters=dict(self.f, **filters))

    @staticmethod
    def edit(p):
        return dict(token=p['token'],title='週會摘要',summary='確認後的主管稿')

    def test_period_uses_taipei_save_and_completion_dates_with_current_open_carryover(self):
        self.report(title='too early', when='2028-01-02T15:59:59+00:00')
        first = self.report(when='2028-01-02T16:00:00+00:00')
        last = self.report('spec', '規格', when='2028-01-09T15:59:59+00:00')
        self.report(title='too late', when='2028-01-09T16:00:00+00:00')
        old = self.todo('尚未完成', due='2028-01-09')
        done = self.todo('期間完成', state='done', at='2028-01-02T16:00:00+00:00')
        self.todo('早已完成',state='done', at='2028-01-02T15:59:59+00:00')
        self.todo('下週完成',state='done', at='2028-01-09T16:00:00+00:00')
        self.todo('上週還沒建立',created='2028-01-09T16:00:00+00:00')
        personal = self.s.store.create_todo('私人事項','私人事項')['id']
        out = self.preview()
        self.assertEqual([s['id'] for s in out['sources']], [first,last,old,done])
        self.assertNotIn(personal,str(out))
        for secret in ('絕不匯出這段回信','私人事項','不給主管','too late','too early','早已完成','下週完成'):
            self.assertNotIn(secret,str(out))
        summary = out['preview']['result']['summary']
        self.assertIn('逾期 1',summary)
        self.assertIn('本期完成 1',summary)
        self.assertEqual(4,len(out['preview']['result']['rows']))
        self.assertFalse(self.s.store.tasks() or self.s.agents.list() or self.s.store.schedules())

    def test_selection_permits_only_in_scope_and_canonical_order(self):
        a = self.report(title='A-工單')
        self.report('meeting',title='B-會議')
        c = self.todo('辦理A-採購')
        foreign = self.s.store.create_todo('私事','不可匯入')['id']
        data = self.preview(query='a-')
        self.assertEqual([r['id'] for r in data['sources']], [a,c])
        opts = dict(filters=data['filters'], version=data['version'])
        result = self.ok('brief_select',**opts,ids=[c])
        self.assertEqual(len(result['result']['rows']),1)
        self.assertNotIn('A-工單',str(result))
        for ids in ([],[a,a],[foreign],['bad'],[c,True]):
            self.reject('select',**opts,ids=ids)
        self.assertEqual(c,self.preview(query='李四')['sources'][0]['id'])
        self.assertEqual(c,self.preview(query='核心專案')['sources'][0]['id'])
        self.assertEqual([],self.preview(groups=['done'])['sources'])
        self.assertEqual([a,c],[s['id'] for s in self.ok('brief_select',**opts,ids=[c,a])['links']])
        self.reject('select',filters=self.f,version=opts['version'],ids=[a])

    def test_new_report_changed_todo_or_date_rejects_draft_but_preserves_edits(self):
        task = self.todo('安排送樣')
        p = self.preview()
        self.s.store.set_todo_state(task,'ongoing')
        self.reject('select',filters=p['filters'],version=p['version'],ids=[task])
        self.reject('check',token=p['preview']['token'])
        params = self.edit(self.preview()['preview'])
        self.report()
        self.reject('save',**params)
        self.reject('export',**params,format='md')
        self.api._window.create_file_dialog.assert_not_called()
        p = self.preview()['preview']
        self.day += timedelta(days=1)
        self.reject('check',token=p['token'])
        self.assertEqual(self.ok('brief_list'),[])

    def test_new_source_while_save_dialog_is_open_stops_export(self):
        task = self.todo('確認規格')
        path = self.root/'stale.xlsx'
        def changed(*a,**kw):
            self.s.store.set_todo_state(task,'done')
            return str(path)
        self.api._window.create_file_dialog.side_effect = changed
        self.reject('export',**self.edit(self.preview()['preview']),format='xlsx')
        self.assertFalse(path.exists())

    def test_immutable_sources_are_verified_again_for_modified_or_deleted_report(self):
        source = self.report()
        item = self.edit(self.preview()['preview'])
        with self.s.office._db() as db:
            db.execute("UPDATE reports SET content=content||' ' WHERE id=?", (source,))
        self.reject('save',**item)
        item = self.edit(self.preview()['preview'])
        self.ok('delete_confirm', token=self.ok('delete_preview',id=source)['token'])
        self.reject('save',**item)

    def test_pinned_snapshot_survives_deletion_of_sources_and_reopen_separate_versions(self):
        rid = self.report()
        task = self.todo('覆核樣本')
        edit = self.edit(self.preview()['preview'])
        a = self.ok('brief_save',**edit)
        self.assertEqual(a,self.ok('brief_save',**edit))
        self.ok('delete_confirm',token=self.ok('delete_preview',id=rid)['token'])
        self.s.store.delete_todo(task)
        self.s.close()
        self.start(self.root/'desk')
        p = self.ok('brief_get',id=a['id'])
        self.assertEqual(p['result']['summary'], edit['summary'])
        self.assertIn('覆核樣本',str(p['result']['rows']))
        self.assertTrue(self.ok('brief_check',token=p['token'])['valid'])
        b = self.ok('brief_save',**dict(self.edit(p),summary='修訂版'))
        self.assertNotEqual(a['id'],b['id'])
        self.assertEqual(edit['summary'],self.ok('brief_get',id=a['id'])['result']['summary'])
        self.assertEqual(2,len(self.ok('brief_list')))
        self.s.close()
        self.start(self.root/'other')
        self.assertFalse(self.ok('brief_list'))
        self.reject('get', id=a['id'])
        self.reject('check',token=p['token'])

    def test_delete_one_shot_checks_snapshot_leaves_todos_and_reports(self):
        self.report()
        self.todo('保留')
        p = self.preview()['preview']
        saved = self.ok('brief_save',**self.edit(p))
        ticket=self.ok('brief_delete_preview',id=saved['id'])
        self.reject('check',token=ticket['token'])
        with self.s.office._db() as db:
            db.execute("UPDATE office_briefs SET title='不同' WHERE id=?", (saved['id'],))
        self.reject('delete_confirm',token=ticket['token'])
        ticket=self.ok('brief_delete_preview',id=saved['id'])
        self.ok('brief_delete_confirm',token=ticket['token'])
        self.reject('delete_confirm',token=ticket['token'])
        self.reject('check',token=p['token'])
        self.assertEqual(len(self.ok('list')['history']),1)
        self.assertEqual(len(self.s.store.todos()),1)

    def test_expired_ticket_invalid_filters_oversize_and_cross_type_requests(self):
        for bad in (dict(start='2026-01-01'),dict(start='2028-01-10'),dict(query=True),
                    dict(end='2028-02-31'),dict(end='2028-01-11'),dict(groups=['done','done']),
                    dict(groups=[]),dict(groups=['unsupported']),dict(path='D:/'),dict(start=None)):
            self.reject('prepare',filters=dict(self.f,**bad))
        p=self.ok('analyze',form=self.forms['spec'])
        self.reject('save',**self.edit(p))
        self.report()
        p=self.preview()['preview']
        self.reject('export',**self.edit(p),format='pdf')
        self.reject('save',**dict(self.edit(p),title=''))
        self.reject('save',**dict(self.edit(p),summary='X'*20001))
        with mock.patch('desktop_app.office.time.monotonic',return_value=1e15):
            self.reject('check',token=p['token'])

    def test_export_only_chosen_rows_escaped_safe_and_no_absolute_path(self):
        selected=self.report(title='A-選取', text='本次決議甲')
        self.report(title='B-不選', text='私密工作乙')
        p=self.preview()
        token=self.ok('brief_select',filters=p['filters'],version=p['version'],ids=[selected])['token']
        values=dict(token=token,title='摘要',summary='=2+3\n<img src=x>')
        self.reject('export',**values,format='md',path=str(self.root/'a.md'))
        for fmt in ('xlsx','docx','md'):
            path=self.root/('新檔.'+fmt)
            self.api._window.create_file_dialog.return_value=str(path)
            self.assertTrue(self.ok('brief_export',**values,format=fmt)['saved'])
            if fmt=='md':
                body=path.read_text('utf-8-sig')
                self.assertIn('    <img src=x>',body)
            else:
                with ZipFile(path) as z:
                    self.assertIsNone(z.testzip())
                    body=''.join(z.read(n).decode('utf-8') for n in z.namelist() if n.endswith('.xml'))
                self.assertNotIn('<f>',body)
                self.assertNotIn('<img src=x>',body)
            self.assertIn('本次決議甲',body)
            self.assertIn('=2+3',body)
            for value in ('私密工作乙','絕不匯出這段回信','B-不選',selected,str(self.root)):
                self.assertNotIn(value,body)
            self.reject('export',**values,format=fmt)

    def test_over_limit_keeps_the_choice_list_and_accepts_a_subset(self):
        for i in range(61):
            self.report(title=f'測試 {i}')
        data=self.preview()
        self.assertIsNone(data['preview'])
        self.assertEqual(len(data['sources']),61)
        self.assertIn('60',data['message'])
        p=self.ok('brief_select',filters=self.f,version=data['version'],ids=[data['sources'][0]['id']])
        self.assertEqual(len(p['result']['rows']),1)
