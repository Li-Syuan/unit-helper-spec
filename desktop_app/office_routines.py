"""Opt-in local comparisons driven by the existing WebSession clock.

One read-only source per routine. A run and the report it produces are committed
together, fenced against pause, deletion, stale previews and session expiry.
"""
from datetime import datetime, timedelta
import json
import re
import sqlite3
import threading
from uuid import uuid4

from .core import Engine, TAIPEI, UTC
from .office import _encode, _form, _hash
from .office_analysis import _read, _number, analyze
from .office_source import bind_source, load_source, SourceError


def _clock():
    return datetime.now(UTC)


def _next(options, after):
    value = Engine._next_fire(options, after)
    if options['frequency'] == 'weekdays':
        while value.astimezone(TAIPEI).weekday() >= 5:
            value += timedelta(days=1)
    return value


def _elapsed(options, due, now):
    """Count elapsed slots in Taipei without iterating over years of backlog."""
    if now < due:
        return 0
    days = (now - due).days
    if options['frequency'] == 'weekly':
        return 1 + days // 7
    if options['frequency'] == 'weekdays':
        weeks, extra = divmod(days + 1, 7)
        start = due.astimezone(TAIPEI).weekday()
        return weeks * 5 + sum((start + i) % 7 < 5 for i in range(extra))
    return days + 1


def _options(frequency, weekday, time_hhmm, require_change):
    if (frequency not in ('daily', 'weekdays', 'weekly') or type(weekday) is not int or weekday not in range(7)
            or not isinstance(time_hhmm, str) or not re.fullmatch(r'(?:[01][0-9]|2[0-3]):[0-5][0-9]', time_hhmm)
            or type(require_change) is not bool):
        raise ValueError('請確認執行頻率、星期及台北時間。')
    return dict(frequency=frequency, weekday=weekday, time_hhmm=time_hhmm, require_change=require_change)


def _same_text(left, right):
    def clean(text):
        return text.replace('\r\n', '\n').replace('\r', '\n').rstrip('\n')
    return clean(left) == clean(right)


class _NeedsReview(ValueError):
    """A fixed safe message about an invalid comparison boundary."""


def _prepare(saved, source):
    base = _form(saved['form'])
    form = dict(base, previous=base['current'], current=source['text'], source_warnings=source['warnings'])
    same = _same_text(form['previous'], form['current'])
    if base['kind'] == 'table':
        # Preserve exactly what the user reviewed, even when the manual form
        # auto-selected a column. Do not silently choose another metric next week.
        selection = saved['result'].get('selection')
        if selection is None:
            # Legacy reports have no selected-column metadata. Recalculate from
            # the original inputs and require an exact header match.
            prior = analyze('table', base['current'], base['previous'], key=base['key'],
                            metric=base['metric'], threshold=base['threshold'])
            if prior['headers'] != saved['result']['headers']:
                raise _NeedsReview('請先重新核對並保存含欄名的報表。')
            selection = prior['selection']
        form['key'], form['metric'] = selection['key'], selection['metric']
        columns, records = _read(form['current'], '本期')
        previous, old = _read(form['previous'], '上期')
        if not records or not old or set(columns) != set(previous):
            raise _NeedsReview('資料列缺失或欄名已改變。請先人工核對並重新設定。')
        for group in (old, records):
            keys = [row[form['key']].strip() for _, row in group]
            if '' in keys or len(set(keys)) != len(keys):
                raise _NeedsReview('比對主鍵空白或重複。請修正來源，原基準保留。')
            if form['metric'] and any(not _number(r[form['metric']]) for _, r in group):
                raise _NeedsReview('本期或基準的數值欄有空白或無法辨識的資料，請先核對。')
        if not same and columns == previous:
            same = [r for _, r in old] == [r for _, r in records]
    return _form(form), same


def _flags(kind, result):
    rows = result['rows']
    if kind == 'table':
        # Each exception belongs to one group. Do not put raw cells into event logs.
        checks = dict.fromkeys(('資料待確認', '達變動門檻', '新增', '移除', '其他欄位變動'), 0)
        for row in rows:
            if '待確認' in row[5]:
                checks['資料待確認'] += 1
            elif '達門檻' in row[5]:
                checks['達變動門檻'] += 1
            elif row[0] in ('新增', '移除'):
                checks[row[0]] += 1
            elif row[0] == '變更' and (row[6] or not result['selection']['metric']):
                checks['其他欄位變動'] += 1
        return '、'.join(f'{name} {n} 筆' for name, n in checks.items() if n)
    if kind == 'meeting':
        checks = ('風險', '待辦', '前次待辦', '備註')
        return '、'.join(f'{k} {n} 項' for k in checks if (n := sum(r[0] == k for r in rows)))
    count = sum(r[0] != '不變' for r in rows)
    focus = sum(bool(r[1]) for r in rows)
    text = f'{count} 行規格有異動' if count else ''
    return text + (f'，其中 {focus} 行涉及數字或期限' if focus else '')


class OfficeRoutines:
    def __init__(self, desk):
        self.desk = desk
        self._running = threading.Lock()
        self._signal_lock = threading.Lock()
        self._signal = None
        self._wakeup = None

    @property
    def available(self):
        return not (self.desk.session.trial or self.desk.session.demo_session)

    def _check(self):
        self.desk._check()
        if not self.available:
            raise ValueError('試用與隔離展示工作區不啟用例行核對。')

    @staticmethod
    def initialize(db):
        db.execute("""CREATE TABLE IF NOT EXISTS office_routines(
            id TEXT PRIMARY KEY, revision INTEGER NOT NULL, title TEXT NOT NULL, kind TEXT NOT NULL,
            binding TEXT NOT NULL, source_key TEXT NOT NULL UNIQUE, options TEXT NOT NULL,
            baseline_id TEXT NOT NULL REFERENCES reports(id) ON DELETE RESTRICT,
            state TEXT NOT NULL CHECK(state IN ('active','paused','error')),
            next_fire TEXT, last_at TEXT, last_note TEXT NOT NULL, created_at TEXT NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS office_events(
            id TEXT PRIMARY KEY, routine_id TEXT NOT NULL REFERENCES office_routines(id) ON DELETE CASCADE,
            occurred_at TEXT NOT NULL, status TEXT NOT NULL, note TEXT NOT NULL,
            report_id TEXT REFERENCES reports(id) ON DELETE SET NULL, pending INTEGER NOT NULL)""")
        db.execute('CREATE INDEX IF NOT EXISTS office_event_pending ON office_events(pending,occurred_at)')
        db.execute('CREATE INDEX IF NOT EXISTS office_event_reports ON office_events(report_id)')

    @staticmethod
    def check_deletable(db, rid):
        if db.execute('SELECT 1 FROM office_routines WHERE baseline_id=?', (rid,)).fetchone():
            raise ValueError('例行核對仍以這份報告為基準。請先移除該例行設定。')
        if db.execute('SELECT 1 FROM office_events WHERE report_id=? AND pending=1', (rid,)).fetchone():
            raise ValueError('請先查看並確認此報告的例行提醒。')

    def _invalidate(self):
        with self._signal_lock:
            self._signal = None
            self._wakeup = None

    def signal(self):
        with self._signal_lock:
            return self._cached_signal()

    def _cached_signal(self):
        if self._signal is not None:
            return self._signal
        if not self.available or not self.desk.path.exists():
            return dict(version='', pending=0, active=0)
        try:
            with self.desk._db() as db:
                counts = db.execute("""SELECT
                    (SELECT count(*) FROM office_events WHERE pending=1)
                    + (SELECT count(*) FROM office_edition_runs WHERE pending=1),
                    (SELECT count(*) FROM office_routines WHERE state='active')""").fetchone()
            self._signal = dict(version=uuid4().hex, pending=counts[0], active=counts[1])
            return self._signal
        except sqlite3.Error:
            return dict(version='error', pending=0, active=0, unavailable=True)

    def catalog(self, db):
        routines = []
        for row in db.execute('SELECT * FROM office_routines ORDER BY created_at DESC'):
            routines.append(dict(**{k: row[k] for k in ('id','title','revision','kind','state','baseline_id',
                                                         'next_fire','last_note','last_at')},
                                 label=json.loads(row['binding'])['label'], **json.loads(row['options'])))
        query = """SELECT e.id,e.routine_id,e.occurred_at,e.status,e.note,e.report_id,r.title
                   FROM office_events e JOIN office_routines r ON r.id=e.routine_id"""
        alerts = [dict(r) for r in db.execute(query + ' WHERE pending=1 ORDER BY occurred_at DESC')]
        recent = [dict(r) for r in db.execute(query + ' ORDER BY occurred_at DESC LIMIT 20')]
        return dict(routines=routines, alerts=alerts, recent_checks=recent, routines_available=self.available)

    @staticmethod
    def _row(db, rid, revision):
        if not isinstance(rid, str) or type(revision) is not int:
            raise ValueError('例行核對識別錯誤。')
        row = db.execute('SELECT * FROM office_routines WHERE id=? AND revision=?', (rid, revision)).fetchone()
        if row is None:
            raise ValueError('例行設定已更新或移除，請重新整理。')
        return dict(row)

    def _compare(self, form, dt):
        result = self.desk._result(form, dt.astimezone(TAIPEI).date().isoformat())
        if form['kind'] == 'table' and result['selection'] != dict(key=form['key'], metric=form['metric']):
            raise _NeedsReview('自動選取的欄位有變動，請重新核對並指定欄位。')
        if form['kind'] == 'meeting' and not any(r[0] in ('決議','風險','待辦','已完成') for r in result['rows']):
            raise _NeedsReview('找不到本次的決議、交辦或風險標記，請先確認會議內容。')
        return result

    def _trial(self, row, binding, options, existing=None):
        source = load_source(binding)
        form, same = _prepare(json.loads(row['content']), source)
        dt = _clock()
        result = self._compare(form, dt)
        self._check()
        fire = _next(options, dt).isoformat()
        ticket = dict(id=row['id'], fire=fire, baseline_hash=_hash(row), binding=binding, options=options,
                      digest=source['digest'], existing=existing)
        token = self.desk._token('routine', ticket, 600)
        return dict(token=token, title=form['title'], label=binding['label'], kind=form['kind'],
                    unchanged=same, summary=result['summary'], warnings=result['warnings'],
                    attention='' if same else _flags(form['kind'], result),
                    modified=source['modified'], next_fire=fire, **options)

    def preview(self, window, id, frequency, weekday, time_hhmm, require_change):
        self._check()
        options = _options(frequency, weekday, time_hhmm, require_change)
        with self.desk._db() as db:
            row = self.desk._find(db, id)
        path = self.desk._choose(window)
        if not path:
            return dict(cancelled=True)
        self._check()
        return self._trial(row, bind_source(path), options)

    def confirm(self, token, reviewed, consent):
        self._check()
        if consent is not True or reviewed is not True:
            raise ValueError('請先核對試讀結果並明確同意持續讀取這個檔案。')
        trial = self.desk._preview(token, 'routine')
        binding, options, existing = trial['binding'], trial['options'], trial['existing']
        if load_source(binding)['digest'] != trial['digest']:
            raise ValueError('試讀後檔案內容有變動，請重新預覽。')
        dt = _clock()
        fire = _next(options, dt).isoformat()
        if fire != trial['fire']:
            raise ValueError('核對時間已過，請重新預覽並確認新的執行時間。')
        with self.desk._db() as db:
            db.execute('BEGIN IMMEDIATE')
            row = self.desk._find(db, trial['id'])
            if _hash(row) != trial['baseline_hash']:
                raise ValueError('基準報告已改變，請重新預覽。')
            self._check()
            if existing:
                rid, rev = existing
                old = self._row(db, rid, rev)
                if old['state']=='active' or old['baseline_id'] != row['id'] or old['binding'] != _encode(binding):
                    raise ValueError('例行設定已改變，請重新預覽。')
                db.execute("""UPDATE office_routines SET revision=revision+1, state='active',
                           next_fire=?,last_note='已重新授權，等待下次核對' WHERE id=?""", (fire, rid))
            else:
                key = _hash([binding['path'].casefold(), row['kind'], row['title']])
                if db.execute('SELECT 1 FROM office_routines WHERE source_key=?', (key,)).fetchone():
                    raise ValueError('同名流程已使用此來源，請先查看原設定。')
                rid = uuid4().hex
                db.execute("""INSERT INTO office_routines VALUES(?,1,?,?,?,?,?,?,'active',?,NULL,?,?)""",
                           (rid, row['title'], row['kind'], _encode(binding), key, _encode(options),
                            row['id'], fire, '已授權，等待第一次核對', dt.isoformat()))
        self._invalidate()
        return dict(id=rid, next_fire=fire)

    def change(self, id, revision, action):
        self._check()
        with self.desk._db() as db:
            if action == 'pause':
                db.execute('BEGIN IMMEDIATE')
            routine = self._row(db, id, revision)
            if action == 'remove_preview':
                data = dict(id=id, revision=revision, digest=_hash(routine))
                return dict(token=self.desk._token('remove_routine', data, 600), title=routine['title'],
                            label=json.loads(routine['binding'])['label'])
            if action == 'resume_preview' and routine['state'] != 'active':
                base = self.desk._find(db, routine['baseline_id'])
            elif action == 'pause' and routine['state'] == 'active':
                self._check()
                db.execute("""UPDATE office_routines SET state='paused', revision=revision+1,
                           next_fire=NULL,last_note='已暫停讀取' WHERE id=?""", (id,))
            else:
                raise ValueError('請重新確認例行核對狀態。')
        if action == 'resume_preview':
            return self._trial(base, json.loads(routine['binding']), json.loads(routine['options']), (id, revision))
        self._invalidate()
        return dict(paused=True)

    def remove(self, token):
        self._check()
        data = self.desk._preview(token, 'remove_routine')
        with self.desk._db() as db:
            db.execute('BEGIN IMMEDIATE')
            item = self._row(db, data['id'], data['revision'])
            if _hash(item) != data['digest']:
                raise ValueError('例行設定已改變，請重新預覽。')
            self._check()
            db.execute('DELETE FROM office_routines WHERE id=?', (data['id'],))
        self._invalidate()
        return dict(removed=True)

    def ack(self, id):
        self._check()
        with self.desk._db() as db:
            if not isinstance(id, str) or not db.execute(
                    'UPDATE office_events SET pending=0 WHERE id=? AND pending=1', (id,)).rowcount:
                raise ValueError('此提醒已確認或已移除。')
        self._invalidate()
        return dict(acknowledged=True)

    def tick(self):
        """Only inspect the latest due slot. Never synthesize past reports."""
        if not self.available or not self.desk.path.exists():
            return
        self._check()
        dt = _clock()
        if self._wakeup is not None and dt < self._wakeup:
            return
        with self.desk._db() as db:
            item = db.execute("""SELECT id,revision,next_fire FROM office_routines WHERE state='active'
                              ORDER BY next_fire,id LIMIT 1""").fetchone()
        if item is None or item['next_fire'] > dt.isoformat():
            # Recheck at least once a minute even if the local clock changes.
            upper = dt + timedelta(minutes=1)
            self._wakeup = min(upper, datetime.fromisoformat(item['next_fire'])) if item else upper
            return
        if self._running.acquire(blocking=False):
            try:
                self._execute(item['id'], item['revision'], dt, manual=False)
            finally:
                self._running.release()

    def run(self, id, revision):
        self._check()
        if not self._running.acquire(blocking=False):
            raise ValueError('另一次核對進行中，請稍後查看。')
        try:
            return self._execute(id, revision, _clock(), manual=True)
        finally:
            self._running.release()

    def _execute(self, rid, revision, dt, *, manual):
        with self.desk._db() as db:
            try:
                item = self._row(db, rid, revision)
            except ValueError:
                if manual:
                    raise
                return
            if item['state'] != 'active':
                raise ValueError('此例行核對未啟用，請先重新預覽及同意。')
            due = datetime.fromisoformat(item['next_fire'])
            if not manual and due > dt:
                return
            base = self.desk._find(db, item['baseline_id'])
        self._check()
        options = json.loads(item['options'])
        slots = _elapsed(options, due, dt)
        missed = max(0, slots - 1)
        payload = None
        try:
            source = load_source(json.loads(item['binding']))
            form, same = _prepare(json.loads(base['content']), source)
            if same:
                status = 'stale' if options['require_change'] and not (manual and not slots) else 'unchanged'
                note = '到期仍未更新，請確認來源' if status == 'stale' else '來源內容相同，未重複保存'
            else:
                result = self._compare(form, dt)
                flags = _flags(form['kind'], result)
                payload = form, result
                status = 'attention' if flags else 'saved'
                note = flags or '已保存新一期，未觸發提醒'
        except (SourceError, _NeedsReview) as exc:
            status, note = 'error', str(exc)
        except (KeyError, TypeError, ValueError, OverflowError):
            status, note = 'error', '資料格式無法核對，請檢查欄名與內容。'
        if missed:
            note = f'錯過 {missed} 期，只核對最近一期。' + note
        pending = status in ('attention', 'error', 'stale') or missed > 0
        state = 'error' if status == 'error' else 'active'
        fire = _next(options, dt).isoformat() if state == 'active' else None
        # No open transaction, engine lock or UI lock during file access.
        with self.desk._db() as db:
            db.execute('BEGIN IMMEDIATE')
            self._check()
            live = db.execute('SELECT * FROM office_routines WHERE id=?', (rid,)).fetchone()
            if live is None or dict(live) != item or _hash(self.desk._find(db, item['baseline_id'])) != _hash(base):
                return dict(status='superseded', note='已略過舊修訂，請查看目前設定。', report_id=None)
            report_id = self.desk._insert(db, *payload) if payload else None
            db.execute("""INSERT INTO office_events VALUES(?,?,?,?,?,?,?)""",
                       (uuid4().hex, rid, dt.isoformat(), status, note, report_id, int(pending)))
            db.execute("""UPDATE office_routines SET revision=revision+1,baseline_id=?,state=?,
                       next_fire=?,last_at=?,last_note=? WHERE id=?""",
                       (report_id or item['baseline_id'], state, fire, dt.isoformat(), note, rid))
            self._check()
        self._invalidate()
        return dict(status=status, note=note, report_id=report_id)
