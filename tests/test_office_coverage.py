"""Exercise real report links, including ON DELETE SET NULL, without any file reads."""
from datetime import datetime, timedelta
import json
import sqlite3
from unittest import TestCase

from desktop_app.core import TAIPEI, UTC
from desktop_app.office_coverage import select_coverage
from desktop_app.office_routines import OfficeRoutines


class OfficeCoverageTests(TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.execute('PRAGMA foreign_keys=ON')
        self.db.execute("""CREATE TABLE reports(id TEXT PRIMARY KEY, created_at TEXT, title TEXT,
                           kind TEXT, has_previous INTEGER, summary TEXT, content TEXT)""")
        OfficeRoutines.initialize(self.db)
        self.start = datetime(2027, 1, 1, tzinfo=TAIPEI)
        self.end = self.start + timedelta(days=1) - timedelta(microseconds=1)
        self.params = dict(start='2027-01-01', end='2027-01-01', as_of=self.end)
        self.report('base', self.start - timedelta(days=1))
        self.routine('a')

    def report(self, rid, stamp):
        self.db.execute("INSERT INTO reports VALUES(?,?,'共用名稱','spec',1,'私人摘要','私人正文')",
                        (rid, stamp.isoformat()))

    def routine(self, rid, require_change=False):
        self.db.execute("""INSERT INTO office_routines VALUES(?,1,'共用名稱','spec','私人路徑',?,?,
                        'base','active',?,NULL,'私人備註',?)""",
                        (rid, rid, json.dumps(dict(require_change=require_change)),
                         (self.start + timedelta(days=1)).isoformat(), self.start.isoformat()))

    def event(self, rid, stamp, status='saved', report=None, *, delay=2, note='私人事件', pending=0):
        if report:
            self.report(report, stamp + timedelta(seconds=delay))
        when = stamp.astimezone(UTC).isoformat()
        self.db.execute("""INSERT INTO office_events VALUES(?,?,?,?,?,?,?)""",
                        (str(self.db.total_changes), rid, when, status, note, report, pending))
        self.db.execute("""UPDATE office_routines SET last_at=?,baseline_id=coalesce(?,baseline_id),
                           revision=revision+1 WHERE id=?""", (when, report, rid))

    def inspect(self, *ids, **params):
        result = select_coverage(self.db, list(ids or ('a',)), **dict(self.params, **params))
        self.assertNotIn('私人', str(result))
        if not result['ready']:
            self.assertFalse(result['entries'])
            self.assertTrue(any(s['reason'] for s in result['sources']))
        return result

    def test_boundaries_use_check_time_even_if_saved_after_midnight(self):
        self.event('a', self.start - timedelta(microseconds=1), report='yesterday')
        self.event('a', self.start, report='first')
        self.event('a', self.end, 'attention', 'last', pending=1)
        self.event('a', self.end + timedelta(microseconds=1), report='tomorrow')
        self.report('manual', self.start)
        self.routine('other')
        self.event('other', self.start, report='unselected')
        self.db.execute('PRAGMA query_only=ON')
        result = self.inspect(as_of=self.end.astimezone(UTC))
        self.assertTrue(result['ready'])
        self.assertEqual([e['id'] for e in result['entries']], ['first', 'last'])
        self.assertEqual(set(result['entries'][0]), {'id', 'kind', 'title', 'created_at'})
        self.assertEqual(result['sources'], [dict(id='a', title='共用名稱', kind='spec', reason='', count=2)])
        earlier = self.inspect(as_of=self.end - timedelta(microseconds=1))
        self.assertEqual([e['id'] for e in earlier['entries']], ['first'])

    def test_same_name_sources_order_by_saved_instant_and_fail_together(self):
        self.routine('b')
        self.event('b', self.start - timedelta(seconds=1), report='old')
        self.event('b', self.start, 'unchanged')
        self.event('a', self.start, report='slow', delay=8)
        result = self.inspect('b', 'a')
        self.assertFalse(result['ready'] or result['waiting'])
        self.assertIn('沒有新報告', result['sources'][0]['reason'])
        self.assertEqual(result['sources'][1]['reason'], '')
        self.event('b', self.start + timedelta(seconds=1), report='fast')
        self.event('b', self.start + timedelta(seconds=5), 'unchanged')
        result = self.inspect('a', 'b')
        self.assertEqual([e['id'] for e in result['entries']], ['fast', 'slow'])
        self.assertTrue(self.inspect('a', 'missing')['sources'][1]['reason'])

    def test_pending_due_time_is_inclusive_and_only_for_active_routines(self):
        self.event('a', self.start, report='a1')
        self.db.execute('UPDATE office_routines SET next_fire=?', (self.end.astimezone(UTC).isoformat(),))
        self.assertTrue(self.inspect(as_of=self.end - timedelta(microseconds=1))['ready'])
        self.assertTrue(self.inspect()['waiting'])
        for state in ('paused', 'error'):
            self.db.execute('UPDATE office_routines SET state=?', (state,))
            blocked = self.inspect()
            self.assertFalse(blocked['ready'] or blocked['waiting'])

    def test_latest_failure_or_required_update_blocks_even_after_ack(self):
        self.routine('b', require_change=True)
        self.event('b', self.start, report='b1')
        for state in ('unchanged', 'error', 'stale'):
            self.event('b', self.start + timedelta(hours=1), state)
            self.assertFalse(self.inspect('b')['ready'])
        self.event('b', self.start + timedelta(hours=2), report='b2')
        self.assertTrue(self.inspect('b')['ready'])

    def test_missed_period_still_blocks_after_later_success(self):
        self.event('a', self.start, report='missed', note='錯過 2 期，只核對最近一期。私人事件')
        self.event('a', self.end, report='new')
        self.assertIn('錯過', self.inspect()['sources'][0]['reason'])

    def test_deleted_report_is_not_replaced_by_new_baseline(self):
        self.event('a', self.start, report='gone')
        self.event('a', self.end, report='new')
        self.db.execute("DELETE FROM reports WHERE id='gone'")
        self.assertIn('刪除', self.inspect()['sources'][0]['reason'])

    def test_reject_shared_report_mismatched_fields_or_replaced_baseline(self):
        self.event('a', self.start, report='a1')
        self.routine('b')
        self.event('b', self.start, report='b1')
        for sql in ("UPDATE office_events SET report_id='a1' WHERE routine_id='b'",
                    "UPDATE reports SET kind='table' WHERE id='a1'",
                    "UPDATE reports SET title='其他案' WHERE id='a1'",
                    "UPDATE reports SET created_at='bad' WHERE id='a1'",
                    "UPDATE office_events SET status='unchanged' WHERE routine_id='a'",
                    "UPDATE office_routines SET baseline_id='base' WHERE id='a'",
                    "UPDATE office_routines SET options='{}' WHERE id='a'"):
            with self.subTest(sql=sql):
                self.db.execute('SAVEPOINT fixture')
                self.db.execute(sql)
                self.assertFalse(self.inspect()['ready'])
                self.db.execute('ROLLBACK TO fixture')
                self.db.execute('RELEASE fixture')

    def test_version_tracks_revision_events_and_report_ids_but_not_ack_or_clock(self):
        self.event('a', self.start, 'attention', 'a1', pending=1)
        previous = self.inspect()['version']
        self.db.execute('UPDATE office_events SET pending=0')
        self.assertEqual(previous, self.inspect(as_of=self.start)['version'])
        self.report('a2', self.start)
        for sql in ("UPDATE office_routines SET revision=revision+1",
                    "UPDATE office_events SET id='replacement'",
                    "UPDATE office_events SET report_id='a2'; UPDATE office_routines SET baseline_id='a2'"):
            self.db.executescript(sql)
            current = self.inspect()
            self.assertTrue(current['ready'])
            self.assertNotEqual(previous, current['version'])
            previous = current['version']

    def test_reject_ambiguous_selection_period_or_time(self):
        for ids in ([], ['a', 'a'], [''], [str(i) for i in range(9)], ['a', None], 'a'):
            with self.assertRaises(ValueError):
                select_coverage(self.db, ids, **self.params)
        for params in (dict(start='2027-01-02'), dict(start='2027-1-1'), dict(as_of=self.end.replace(tzinfo=None))):
            with self.assertRaises(ValueError):
                self.inspect(**params)
