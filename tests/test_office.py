"""Real per-workspace report library and personal todos. No network or real files."""
import copy
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import threading
from unittest import TestCase, mock

from desktop_app.config import DEFAULT
from desktop_app.web_bridge import WebBridge
from desktop_app.web_session import WebSession


class OfficeDeskTests(TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.start(self.directory)

    def start(self, directory):
        self.session = WebSession(directory=directory, config=copy.deepcopy(DEFAULT), start_scheduler=False)
        self.addCleanup(self.session.close)
        self.bridge = WebBridge(self.session)
        self.examples = self.ok('list')['examples']

    def ok(self, name, **args):
        call = self.bridge.call('office_' + name, args)
        self.assertTrue(call['ok'], call)
        return call['data']

    def fail_call(self, name, **args):
        call = self.bridge.call('office_' + name, args)
        self.assertFalse(call['ok'])
        self.assertNotIn(self.temp.name, str(call))
        return call['error']

    def report(self, kind='table'):
        value = self.ok('analyze', form=self.examples[kind])
        result = value['result']
        return dict(token=value['token'], summary=result['summary'], reply=result['reply'])

    def test_example_to_repeat_report_across_reopen_no_dispatch(self):
        for kind in self.examples:
            draft = self.report(kind)
            self.assertTrue(draft['reply'])
        self.assertEqual(self.ok('list')['history'], [])
        self.assertEqual(self.session.store.todos(), [])
        draft = self.report()
        self.assertIn('-63', draft['summary'])
        draft.update(summary='覆核摘要', reply='定稿')
        saved = self.ok('save', **draft)
        self.assertEqual(self.ok('save', **draft), saved)
        self.fail_call('save', **dict(draft, summary='不改歷史'))
        self.assertEqual(len(self.ok('list')['history']), 1)
        self.assertEqual(self.session.store.tasks(), [])
        self.assertEqual(self.session.agents.list(), [])
        self.session.close()
        self.start(self.directory / 'other')
        self.fail_call('get', **saved)
        self.assertEqual(self.ok('list')['history'], [])
        self.session.close()
        self.start(self.directory)
        self.fail_call('save', **draft)
        previous = self.ok('get', **saved)
        self.assertEqual(previous['result']['reply'], '定稿')
        self.assertEqual(previous['result']['summary'], '覆核摘要')
        form = previous['form']
        self.assertEqual(form, self.examples['table'])
        form.update(previous=form['current'], current=form['current'].replace('265', '315'))
        self.assertIn('50', self.ok('analyze', form=form)['result']['summary'])
        self.assertNotEqual(self.ok('get', **saved)['form'], form)

    def test_todos_atomic_explicit_idempotent_and_still_independent(self):
        draft = self.report('meeting')
        token = draft['token']
        first = dict(index=0, title='補驗 MT-102', due_date='2020-07-01', owner='甲')
        second = dict(index=1, title='第二項', due_date='', owner='乙')
        for items in ([], [first, dict(second, due_date='2025-02-29')], [first, first],
                      [dict(first, index=True)], [dict(first, index=500)], [dict(first, owner='甲\n乙')]):
            self.fail_call('todos', token=token, items=items)
        self.assertEqual(self.session.store.todos(), [])
        self.assertEqual(self.ok('todos', token=token, items=[first]), {'created': 1, 'existing': 0})
        self.fail_call('todos', token=token, items=[second, dict(first, title='改寫')])
        self.assertEqual(len(self.session.store.todos()), 1)
        saved = self.ok('save', **draft)
        self.session.close()
        self.start(self.directory)
        token = self.ok('get', **saved)['token']
        self.assertEqual(self.ok('todos', token=token, items=[first, second]), {'created': 1, 'existing': 1})
        self.assertEqual(self.ok('todos', token=self.report('meeting')['token'], items=[first]),
                         {'created': 0, 'existing': 1})
        self.session.store.create_todo('無關')
        a, b = self.ok('list')['followups']
        self.assertTrue(a['overdue'])
        self.assertFalse(b['overdue'])
        self.assertEqual(a['owner'], '甲')
        self.session.store.set_todo_state(a['id'], 'done')
        self.assertEqual(self.ok('list')['followups'], [b])
        delete = self.ok('delete_preview', **saved)['token']
        self.fail_call('delete_confirm', token=token)
        self.assertTrue(self.ok('delete_confirm', token=delete)['deleted'])
        self.fail_call('delete_confirm', token=delete)
        self.fail_call('get', **saved)
        self.fail_call('todos', token=token, items=[first])
        self.assertEqual(len(self.session.store.todos()), 3)
        self.assertEqual(self.ok('list')['history'], [])

    def test_snapshot_expiry_and_changed_content_do_not_authorize_deletion(self):
        draft = self.report('spec')
        saved = self.ok('save', **draft)
        token = self.ok('delete_preview', **saved)['token']
        with sqlite3.connect(self.session.office.path) as db:
            db.execute("UPDATE reports SET summary='changed'")
        self.fail_call('delete_confirm', token=token)
        token = self.ok('delete_preview', **saved)['token']
        with mock.patch('desktop_app.office.time.monotonic', return_value=10**13):
            self.fail_call('delete_confirm', token=token)
            self.fail_call('save', **draft)
        self.assertEqual(len(self.ok('list')['history']), 1)

    def test_no_supplied_paths_or_injected_items(self):
        self.bridge._window = mock.Mock()
        self.fail_call('import', path='C:/whatever.csv')
        self.fail_call('get', id=['non-string'])
        self.fail_call('analyze', form={'kind': 'shell', 'current': 'hello'})
        self.fail_call('analyze', form=dict(self.examples['spec'], current='X' * 100001))
        self.fail_call('analyze', form=dict(self.examples['table'], path='somewhere'))
        draft = self.report()
        self.fail_call('save', **draft, rows=[['x']])
        self.fail_call('export', format='xlsx', path='file.xlsx', **draft)
        self.fail_call('export', format='bat', **draft)
        self.fail_call('export', format='docx', **dict(draft, token='unknown'))
        self.bridge._window.create_file_dialog.assert_not_called()

    def test_single_native_choice_and_new_file_only(self):
        window = self.bridge._window = mock.Mock()
        choose = window.create_file_dialog
        original = self.directory / '資料.csv'
        original.write_text('料號,數量\nA,10\n', 'utf-8-sig')
        choose.return_value = [str(original)]
        source = self.ok('import')
        self.assertEqual(source['text'].splitlines(), ['料號\t數量', 'A\t10'])
        self.assertNotIn(str(original), str(source))
        draft = self.report()
        choose.return_value = None
        self.assertTrue(self.ok('import')['cancelled'])
        self.assertFalse(self.ok('export', format='xlsx', **draft)['saved'])
        choose.return_value = [str(original), str(original)]
        self.fail_call('import')
        choose.return_value = str(original)
        self.fail_call('export', format='md', **draft)
        for fmt in ('md', 'xlsx', 'docx'):
            path = self.directory / ('合成報告.' + fmt)
            choose.return_value = str(path)
            draft['summary'] = '<img src="secret">\n[link](https://example.invalid)'
            self.assertTrue(self.ok('export', format=fmt, **draft)['saved'])
            before = path.read_bytes()
            self.assertTrue(before.startswith(b'PK') if fmt != 'md' else b'    <img' in before)
            self.fail_call('export', format=fmt, **dict(draft, summary='不得改寫'))
            self.assertEqual(before, path.read_bytes())

    def test_file_picker_does_not_block_bridge_or_bypass_identity(self):
        seen, done = threading.Event(), threading.Event()
        def wait_for_choice(*args, **kw):
            seen.set()
            done.wait(5)
            return str(self.directory / '不得寫入.md')
        self.bridge._window = mock.Mock()
        self.bridge._window.create_file_dialog.side_effect = wait_for_choice
        result = []
        args = dict(self.report(), format='md')
        thread = threading.Thread(target=lambda: result.append(self.bridge.call('office_export', args)))
        thread.start()
        try:
            self.assertTrue(seen.wait(4))
            self.assertTrue(self.session.engine.has_inflight())
            self.assertTrue(self.bridge._lock.acquire(timeout=.3))
            self.bridge._lock.release()
            self.assertIn('正忙', self.fail_call('list'))
            self.session.engine.authorization = mock.Mock(side_effect=ValueError('已到期'))
        finally:
            done.set()
            thread.join(5)
        self.assertFalse(result[0]['ok'])
        self.assertFalse((self.directory / '不得寫入.md').exists())
        self.assertFalse(self.session.engine.has_inflight())
