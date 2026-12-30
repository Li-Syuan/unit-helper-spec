"""Real temporary source files, workspace SQLite, clock boundaries and cancellation."""
from datetime import datetime, timedelta
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import threading
from unittest import TestCase, mock

from desktop_app.config import DEFAULT
from desktop_app.core import TAIPEI
from desktop_app import office_routines as routine
from desktop_app.web_bridge import WebBridge
from desktop_app.web_session import WebSession


class OfficeRoutineTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.clock = datetime(2027, 1, 1, 7, 59, tzinfo=TAIPEI).astimezone(routine.UTC)  # Friday
        patched = mock.patch.object(routine, '_clock', side_effect=lambda: self.clock)
        patched.start()
        self.addCleanup(patched.stop)
        self.open()
        self.file = self.root / '試產表.tsv'
        self.configure_base()
        self.opts = dict(frequency='daily', weekday=0, time_hhmm='08:00', require_change=False)

    def open(self):
        self.s = WebSession(directory=self.root/'work', config=DEFAULT, start_scheduler=False)
        self.addCleanup(self.s.close)
        self.api = WebBridge(self.s)
        self.api._window = mock.Mock()
        self.routines = self.s.office.routines

    def call(self, name, **p):
        data = self.api.call('office_' + name, p)
        self.assertTrue(data['ok'], data)
        self.assertNotIn(str(self.root), str(data))
        return data['data']

    def reject(self, name, **p):
        data = self.api.call('office_' + name, p)
        self.assertFalse(data['ok'])
        self.assertNotIn(str(self.root), str(data))
        return data['error']

    def configure_base(self, kind='table', custom=None):
        form = custom or self.call('list')['examples'][kind]
        r = self.call('analyze', form=form)
        self.base = self.call('save', token=r['token'], summary='核對過的摘要', reply='留存')['id']
        self.original = form['current']
        self.file = self.root / ('試產表.tsv' if kind == 'table' else '紀錄.txt')
        self.write(self.original)

    def write(self, text):
        self.file.write_text(text, 'utf-8-sig')

    def preview(self, **kw):
        self.api._window.create_file_dialog.return_value = [str(self.file)]
        return self.call('routine_preview', id=self.base, **dict(self.opts, **kw))

    def enable(self, **kw):
        token = self.preview(**kw)['token']
        return self.call('routine_confirm', token=token, consent=True, reviewed=True)

    def current(self):
        row, = self.call('list')['routines']
        return dict(id=row['id'], revision=row['revision'])

    def test_no_arbitrary_path_and_consent_after_trial_only(self):
        self.assertTrue(self.preview()['unchanged'])
        api = self.api._window.create_file_dialog
        api.reset_mock()
        self.reject('routine_preview', id=self.base, path=str(self.file), **self.opts)
        for param in ({'weekday':True}, {'frequency':'minute'}, {'time_hhmm':'24:00'}, {'require_change':1}):
            self.reject('routine_preview', id=self.base, **dict(self.opts, **param))
        api.assert_not_called()
        api.return_value = None
        self.assertTrue(self.call('routine_preview', id=self.base, **self.opts)['cancelled'])
        preview = self.preview()
        self.assertEqual(preview['label'], self.file.name)
        for reviewed, consent in [(False, True), (True, False), (1, True)]:
            self.reject('routine_confirm', token=preview['token'], reviewed=reviewed, consent=consent)
        self.write(self.original.replace('265', '366'))
        self.reject('routine_confirm', token=preview['token'], reviewed=True, consent=True)
        self.write(self.original)
        self.reject('routine_confirm', token=preview['token'], reviewed=True, consent=True)
        token = self.preview()['token']
        with mock.patch('desktop_app.office.time.monotonic', return_value=10**13):
            self.reject('routine_confirm', token=token, reviewed=True, consent=True)
        self.assertFalse(self.call('list')['routines'])
        self.assertFalse(self.s.store.tasks())
        self.assertFalse(self.s.agents.list())

    def test_daily_without_change_quiet_then_above_threshold_and_ack(self):
        enabled = self.enable()
        self.assertEqual(datetime.fromisoformat(enabled['next_fire']), self.clock + timedelta(minutes=1))
        self.assertEqual(self.routines.signal()['active'], 1)
        with mock.patch.object(routine, 'load_source', wraps=routine.load_source) as reader:
            self.routines.tick()
            reader.assert_not_called()
            self.clock += timedelta(minutes=1)
            self.routines.tick()
            self.routines.tick()
            reader.assert_called_once()
        data = self.call('list')
        self.assertEqual(len(data['history']), 1)
        self.assertEqual(data['recent_checks'][0]['status'], 'unchanged')
        self.assertFalse(data['alerts'])
        self.write(self.original.replace('265', '269'))
        self.clock += timedelta(days=1)
        self.routines.tick()
        self.assertEqual(self.call('list')['recent_checks'][0]['status'], 'saved')
        self.assertFalse(self.call('list')['alerts'])
        self.write(self.original.replace('265', '299'))
        self.clock += timedelta(days=1)
        self.routines.tick()
        data = self.call('list')
        self.assertEqual(len(data['history']), 3)
        self.assertEqual(self.routines.signal()['pending'], 1)
        alert, = data['alerts']
        report = self.call('get', id=alert['report_id'])
        self.assertIn('269', report['form']['previous'])
        self.assertIn('合計差額 +30', report['result']['summary'])
        self.assertEqual(len(self.call('list')['alerts']), 1)
        self.call('routine_ack', id=alert['id'])
        self.reject('routine_ack', id=alert['id'])
        self.assertEqual(self.routines.signal()['pending'], 0)
        self.assertFalse(self.s.store.todos())
        self.assertFalse(self.s.agents.list())

    def test_restart_skips_old_slots_and_stale_is_opt_in(self):
        self.enable(require_change=True, frequency='weekdays')
        self.s.close()
        self.clock += timedelta(days=4, minutes=1)  # Fri, Mon, Tue
        self.open()
        with mock.patch.object(routine, 'load_source', wraps=routine.load_source) as reader:
            self.assertFalse(self.call('list')['alerts'])
            reader.assert_not_called()
            self.routines.tick()
            self.routines.tick()
            reader.assert_called_once()
        row, = self.call('list')['alerts']
        self.assertIn('錯過 2 期', row['note'])
        self.assertEqual(row['status'], 'stale')
        self.assertIsNone(row['report_id'])
        self.assertEqual(len(self.call('list')['history']), 1)
        self.assertEqual(datetime.fromisoformat(self.call('list')['routines'][0]['next_fire']),
                         self.clock + timedelta(days=1))
        self.s.close()
        self.open()
        self.routines.tick()
        self.assertEqual(len(self.call('list')['alerts']), 1)
        self.assertEqual(self.routines.signal()['pending'], 1)

    def test_bad_data_pauses_preserves_baseline_and_needs_new_read_consent(self):
        self.enable()
        self.write(self.original.replace('265', ''))
        self.clock += timedelta(minutes=1)
        self.routines.tick()
        state = self.call('list')
        item, = state['routines']
        self.assertEqual((item['state'], item['baseline_id']), ('error', self.base))
        self.assertIn('數值欄', item['last_note'])
        self.assertEqual(len(state['history']), 1)
        self.reject('routine_run', **self.current())
        for bad in (self.original.splitlines()[0],self.original.replace('MT-102','MT-101'),
                    self.original.replace('合格數','神祕數字')):
            self.write(bad)
            self.reject('routine_change', **self.current(), action='resume_preview')
        self.file.unlink()
        self.reject('routine_change', **self.current(), action='resume_preview')
        self.write(self.original.replace('265','365'))
        with mock.patch.object(routine, 'load_source') as reader:
            self.clock += timedelta(days=5)
            self.routines.tick()
            reader.assert_not_called()
        args = self.call('routine_change', **self.current(), action='resume_preview')
        self.assertIn('+100', args['summary'])
        self.assertEqual(self.call('list')['routines'][0]['state'], 'error')
        self.call('routine_confirm', token=args['token'], reviewed=True, consent=True)
        run = self.call('routine_run', **self.current())
        self.assertEqual(run['status'], 'attention')
        self.assertEqual(len(self.call('list')['history']), 2)
        self.assertEqual(self.call('routine_run', **self.current())['status'], 'unchanged')
        self.assertEqual(len(self.call('list')['history']), 2)

    def test_identity_expiry_and_pause_during_real_file_read_drop_late_output(self):
        self.enable()
        original = self.current()
        self.write(self.original.replace('265','398'))
        ready, release = threading.Event(), threading.Event()
        actual = routine.load_source
        def wait_read(binding):
            value = actual(binding)
            ready.set()
            self.assertTrue(release.wait(10))
            return value
        responses = []
        with mock.patch.object(routine, 'load_source', side_effect=wait_read):
            thread = threading.Thread(target=lambda: responses.append(self.api.call('office_routine_run', original)))
            thread.start()
            try:
                self.assertTrue(ready.wait(5))
                self.assertTrue(self.s.engine.has_inflight())
                self.reject('routine_run', **original)
                self.call('routine_change', action='pause', **original)
                self.reject('routine_change', action='pause', **original)
            finally:
                release.set()
                thread.join(5)
        self.assertEqual(responses[0]['data']['status'], 'superseded')
        self.assertFalse(self.s.engine.has_inflight())
        self.assertFalse(self.call('list')['recent_checks'])
        preview = self.call('routine_change', action='resume_preview', **self.current())
        self.call('routine_confirm', token=preview['token'], reviewed=True, consent=True)
        def expire(binding):
            value = actual(binding)
            self.s.engine.authorization = mock.Mock(side_effect=ValueError('到期'))
            return value
        with mock.patch.object(routine, 'load_source', side_effect=expire):
            self.reject('routine_run', **self.current())
        self.s.engine.authorization = self.s.assert_identity
        self.assertEqual(len(self.call('list')['history']), 1)
        self.assertFalse(self.call('list')['recent_checks'])

    def test_weekly_removal_stale_preview_and_report_protection(self):
        row = self.enable(frequency='weekly', weekday=0)
        self.assertEqual(datetime.fromisoformat(row['next_fire']), self.clock+timedelta(days=3,minutes=1))
        preview = self.preview()['token']
        self.reject('routine_confirm', token=preview, reviewed=True, consent=True)
        self.reject('delete_preview', id=self.base)
        remove = self.call('routine_change', **self.current(), action='remove_preview')
        self.call('routine_change', **self.current(), action='pause')
        self.reject('routine_remove', token=remove['token'])
        new = self.call('routine_change', **self.current(), action='remove_preview')
        self.call('routine_remove', token=new['token'])
        self.reject('routine_remove', token=new['token'])
        with mock.patch.object(routine,'load_source') as reader:
            self.clock += timedelta(days=21)
            self.routines.tick()
            reader.assert_not_called()
        self.assertEqual(self.routines.signal()['active'], 0)
        self.assertEqual(self.call('get', id=self.base)['form']['current'], self.original)
        self.assertTrue(self.call('delete_preview', id=self.base)['token'])

    def test_commit_failure_does_not_split_report_from_event_or_advance_due(self):
        self.enable()
        self.write(self.original.replace('265','398'))
        self.clock += timedelta(minutes=1)
        with sqlite3.connect(self.s.office.path) as db:
            db.execute("""CREATE TRIGGER reject BEFORE INSERT ON office_events
                          BEGIN SELECT RAISE(ABORT, 'synthetic'); END""")
        with self.assertRaises(sqlite3.Error):
            self.routines.tick()
        self.assertEqual(len(self.call('list')['history']), 1)
        self.assertEqual(self.current()['revision'], 1)
        with sqlite3.connect(self.s.office.path) as db:
            db.execute('DROP TRIGGER reject')
        self.routines.tick()
        self.assertEqual(self.current()['revision'], 2)
        self.assertEqual(len(self.call('list')['history']), 2)
        self.assertEqual(len(self.call('list')['alerts']), 1)

    def test_legacy_auto_columns_are_fixed_and_other_kinds_alert(self):
        self.configure_base(custom=dict(kind='table', current='ID,Q,X\n1,27,34'))
        with sqlite3.connect(self.s.office.path) as db:
            old = json.loads(db.execute('SELECT content FROM reports WHERE id=?', (self.base,)).fetchone()[0])
            old['result'].pop('selection')
            db.execute('UPDATE reports SET content=? WHERE id=?', (json.dumps(old), self.base))
        self.enable()
        self.write('ID,X,Q\n1,34,30')
        run = self.call('routine_run', **self.current())
        output = self.call('get', id=run['report_id'])
        self.assertEqual(output['form']['metric'], 'Q')
        self.assertIn('合計差額 +3', output['result']['summary'])
        for kind in ('meeting','spec'):
            self.configure_base(kind)
            record = self.enable()
            self.write(self.original + ('\n風險：延誤' if kind=='meeting' else '\n新條件：三天前回覆'))
            out = self.call('routine_run', id=record['id'], revision=1)
            self.assertEqual(out['status'], 'attention')
            self.assertEqual(self.call('get', id=out['report_id'])['form']['kind'],kind)
        self.assertFalse(self.s.store.todos())
        self.assertFalse(self.s.store.tasks())

    def test_missed_preview_time_and_identity_denied_reopening(self):
        trial = self.preview()
        self.clock += timedelta(minutes=1)
        self.reject('routine_confirm', token=trial['token'], consent=True, reviewed=True)
        self.assertFalse(self.call('list')['routines'])
        self.enable()
        self.clock += timedelta(days=1)
        with mock.patch.object(self.s.engine, 'authorization', side_effect=ValueError('已到期')), \
                mock.patch.object(routine, 'load_source') as reader:
            with self.assertRaises(ValueError):
                self.routines.tick()
            reader.assert_not_called()
        self.assertFalse(self.call('list')['recent_checks'])

    def test_real_session_tick_after_reopen_runs_once_and_preserves_normal_engine(self):
        self.enable()
        self.write(self.original.replace('265', '380'))
        self.clock += timedelta(minutes=2)
        self.s.close()
        fired = threading.Event()
        original = routine.OfficeRoutines._execute
        def execute(service, *args, **kwargs):
            value = original(service, *args, **kwargs)
            fired.set()
            return value
        with mock.patch.object(routine.OfficeRoutines, '_execute', execute):
            checking = WebSession(directory=self.root/'work', config=DEFAULT, start_scheduler=True)
            try:
                self.assertTrue(fired.wait(12))
                self.assertFalse(checking.scheduler_error)
                self.assertTrue(checking.scheduler.is_alive())
                state = checking.office.call('office_list', {}, None)
                self.assertEqual(len(state['history']), 2)
                self.assertEqual(state['alerts'][0]['note'], '達變動門檻 1 筆')
                self.assertFalse(checking.store.tasks())
                self.assertFalse(checking.store.schedules())
            finally:
                checking.close()
        self.assertFalse(checking.scheduler.is_alive())
