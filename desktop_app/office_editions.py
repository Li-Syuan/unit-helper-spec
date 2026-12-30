"""Opt-in local handover drafts. Consume completed checks, never read files or call a model."""
from datetime import datetime, timedelta
import json
import threading
from uuid import uuid4

from .core import TAIPEI, UTC
from .office import _encode, _hash, _text
from . import office_routines as clock
from .office_coverage import select_coverage

_CONFLICT = '定時備稿已更新或移除，請重新整理。'


def _validate(options):
    fields = {'title','frequency','weekday','time_hhmm','routine_ids','include_todos','query'}
    if not isinstance(options, dict) or set(options) != fields:
        raise ValueError('請核對備稿設定。')
    result = clock._options(options['frequency'], options['weekday'], options['time_hhmm'], False)
    del result['require_change']
    ids = options['routine_ids']
    if (type(ids) is not list or not 1 <= len(ids) <= 8
            or not all(isinstance(i, str) and i for i in ids) or len(ids) != len(set(ids))):
        raise ValueError('請選取 1 至 8 項不同的例行核對。')
    title = _text(options['title'], 72, single=True)
    query = _text(options['query'], 100, single=True)
    include = options['include_todos']
    if not title or type(include) is not bool or (query and not include):
        raise ValueError('請確認稿件名稱及待辦範圍。')
    result.update(title=title, routine_ids=list(ids), include_todos=include, query=query)
    return result


def _dates(options, dt):
    day = dt.astimezone(TAIPEI).date()
    start = day - timedelta(days=day.weekday()) if options['frequency'] == 'weekly' else day
    return start.isoformat(), day.isoformat()


def _stamp(row):
    return dict(id=row['id'], revision=row['revision'], title=row['title'],
                state=row['state'], next_fire=row['next_fire'], last_at=row['last_at'],
                last_note=row['last_note'], retry_at=row['retry_at'])


class OfficeEditions:
    def __init__(self, desk):
        self.desk = desk
        self._running = threading.Lock()
        self._wake = None

    @staticmethod
    def initialize(db):
        db.execute("""CREATE TABLE IF NOT EXISTS office_editions(
            id TEXT PRIMARY KEY, revision INTEGER NOT NULL, title TEXT NOT NULL UNIQUE,
            settings TEXT NOT NULL, state TEXT NOT NULL CHECK(state IN ('active','paused')),
            next_fire TEXT, retry_at TEXT, last_at TEXT, last_note TEXT NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS office_edition_runs(
            id TEXT PRIMARY KEY, edition_id TEXT NOT NULL REFERENCES office_editions(id) ON DELETE CASCADE,
            slot TEXT NOT NULL, checked_at TEXT NOT NULL, status TEXT NOT NULL,
            note TEXT NOT NULL, pending INTEGER NOT NULL, fingerprint TEXT,
            brief_id TEXT REFERENCES office_briefs(id) ON DELETE SET NULL, UNIQUE(edition_id,slot))""")
        db.execute('CREATE INDEX IF NOT EXISTS edition_pending ON office_edition_runs(pending,checked_at)')
        db.execute('CREATE INDEX IF NOT EXISTS edition_output ON office_edition_runs(brief_id)')

    def _invalidate(self):
        self._wake = None
        self.desk.routines._invalidate()

    def catalog(self, db):
        plans = []
        for r in db.execute('SELECT * FROM office_editions ORDER BY rowid DESC'):
            options = json.loads(r['settings'])
            latest = db.execute("""SELECT slot,status,brief_id FROM office_edition_runs
                                WHERE edition_id=? ORDER BY slot DESC LIMIT 1""", (r['id'],)).fetchone()
            plans.append({**_stamp(r), **options, 'latest': dict(latest) if latest else None})
        alerts = db.execute("""SELECT a.id,a.edition_id,a.slot,a.checked_at,a.status,a.note,
                           a.brief_id,e.title FROM office_edition_runs a
                           JOIN office_editions e ON e.id=a.edition_id
                           WHERE a.pending=1 ORDER BY a.checked_at DESC""")
        return dict(editions=plans, edition_alerts=[dict(a) for a in alerts])

    @staticmethod
    def _row(db, rid, revision):
        if not isinstance(rid, str) or type(revision) is not int:
            raise ValueError(_CONFLICT)
        r = db.execute('SELECT * FROM office_editions WHERE id=? AND revision=?',(rid, revision)).fetchone()
        if r is None:
            raise ValueError(_CONFLICT)
        return dict(r)

    def _gather(self, db, opt, dt, *, trial=False):
        start, end = _dates(opt, dt)
        entries, sources = [], []
        if trial:
            # A trial explicitly identifies the existing baselines. None count as fresh by default.
            seen = set()
            for rid in opt['routine_ids']:
                r = db.execute("""SELECT r.id,r.kind,r.title,r.state,r.revision,r.baseline_id,
                                r.next_fire,p.created_at FROM office_routines r
                                JOIN reports p ON p.id=r.baseline_id WHERE r.id=?""", (rid,)).fetchone()
                if not r or r['state'] != 'active':
                    raise ValueError('請先啟用所選的例行核對，再重新試排。')
                sources.append(dict(r))
                if r['baseline_id'] not in seen:
                    entries.append(dict(id=r['baseline_id'],title=r['title'],kind=r['kind'],created_at=r['created_at']))
                    seen.add(r['baseline_id'])
            entries.sort(key=lambda r:r['created_at'])
            version = _hash(sources)
        else:
            coverage = select_coverage(db, opt['routine_ids'], start=start, end=end, as_of=dt)
            if not coverage['ready']:
                notes = [f"{s['title'] or '已移除的例行核對'} · {s['reason']}" for s in coverage['sources'] if s['reason']]
                return dict(issue='\n'.join(notes), waiting=coverage['waiting'], version=coverage['version'])
            entries, version = coverage['entries'], coverage['version']
        groups = [kind for kind in ('table','meeting','spec') if any(e['kind']==kind for e in entries)]
        if opt['include_todos']:
            todos = self.desk.briefs._sources(db, dict(start=start,end=end,groups=['open','done'],
                                                      query=opt['query']), today=end)
            entries.extend(todos['sources'])
            groups += ['open','done']
        f = dict(start=start, end=end, groups=groups, query='')
        return dict(filters=f, today=end, sources=entries, issue='', waiting=False, version=_hash([version, f, entries]))

    def _trial(self, opt, existing=None):
        self.desk.routines._check()
        dt = clock._clock()
        with self.desk._db() as db:
            db.execute('BEGIN')
            if existing:
                self._row(db, *existing)
            source = self._gather(db,opt,dt,trial=True)
            data = self.desk.briefs.compose(db,source,source['sources'])
        fire = clock._next(opt,dt).isoformat()
        proof = dict(options=opt, existing=existing, version=source['version'], fire=fire,
                     snapshots=data['snapshots'])
        token = self.desk._token('edition',proof,600)
        return dict(token=token,options=opt,next_fire=fire,result=data['result'],sources=source['sources'])

    def preview(self, options):
        return self._trial(_validate(options))

    def confirm(self, token, reviewed, consent):
        self.desk.routines._check()
        if reviewed is not True or consent is not True:
            raise ValueError('請確認試排內容，並同意持續在本機備稿。')
        trial = self.desk._preview(token,'edition')
        opt, existing = trial['options'], trial['existing']
        with self.desk._db() as db:
            db.execute('BEGIN IMMEDIATE')
            dt = clock._clock()
            fire = clock._next(opt,dt).isoformat()
            fresh = self._gather(db,opt,dt,trial=True)
            if (fire != trial['fire'] or fresh['version'] != trial['version']
                    or any(_hash(self.desk._find(db,i))!=h for i,h in trial['snapshots'].items())):
                raise ValueError('試排後資料或時間已變動，請重新核對。')
            if existing:
                r = self._row(db,*existing)
                if r['state'] != 'paused' or json.loads(r['settings']) != opt:
                    raise ValueError(_CONFLICT)
                rid = r['id']
                db.execute("""UPDATE office_editions SET state='active', revision=revision+1, next_fire=?,
                           retry_at=NULL,last_note='已重新啟用' WHERE id=?""", (fire,rid))
            else:
                if db.execute('SELECT 1 FROM office_editions WHERE title=?',(opt['title'],)).fetchone():
                    raise ValueError('已有同名備稿，請先查看原設定。')
                rid = uuid4().hex
                db.execute("""INSERT INTO office_editions VALUES(?,1,?,?,'active',?,NULL,NULL,'等待第一次備稿')""",
                           (rid,opt['title'],_encode(opt),fire))
            self.desk.routines._check()
        self._invalidate()
        return dict(id=rid,next_fire=fire)

    def change(self, id, revision, action):
        self.desk.routines._check()
        with self.desk._db() as db:
            if action=='pause':
                db.execute('BEGIN IMMEDIATE')
            row = self._row(db,id,revision)
            if action=='remove_preview':
                token = self.desk._token('edition_delete',dict(id=id,revision=revision,digest=_hash(row)),600)
                return dict(token=token,title=row['title'])
            if action=='pause' and row['state']=='active':
                db.execute("""UPDATE office_editions SET state='paused', revision=revision+1,next_fire=NULL,
                           retry_at=NULL,last_note='已暫停備稿' WHERE id=?""",(id,))
                self.desk.routines._check()
            elif action=='resume_preview' and row['state']=='paused':
                return self._trial(json.loads(row['settings']),(id,revision))
            elif action!='recheck' or row['state']!='active':
                raise ValueError('請重新確認備稿狀態。')
        if action=='recheck':
            return self._run(row,clock._clock(),manual=True)
        self._invalidate()
        return dict(paused=True)

    def remove(self, token):
        self.desk.routines._check()
        trial = self.desk._preview(token,'edition_delete')
        with self.desk._db() as db:
            db.execute('BEGIN IMMEDIATE')
            row = self._row(db,trial['id'],trial['revision'])
            if _hash(row)!=trial['digest']:
                raise ValueError(_CONFLICT)
            db.execute('DELETE FROM office_editions WHERE id=?',(row['id'],))
            self.desk.routines._check()
        self._invalidate()
        return dict(removed=True)

    def ack(self, id):
        self.desk.routines._check()
        with self.desk._db() as db:
            if not isinstance(id,str) or not db.execute("""UPDATE office_edition_runs SET pending=0
                    WHERE id=? AND pending=1""",(id,)).rowcount:
                raise ValueError('這則備稿提醒已變更，請查看最新紀錄。')
            self.desk.routines._check()
        self._invalidate()
        return dict(acknowledged=True)

    def tick(self):
        if not self.desk.routines.available or not self.desk.path.exists():
            return
        self.desk.routines._check()
        dt = clock._clock()
        if self._wake and self._wake > dt:
            return
        with self.desk._db() as db:
            row = db.execute("""SELECT * FROM office_editions WHERE state='active'
                              ORDER BY coalesce(retry_at,next_fire),id LIMIT 1""").fetchone()
        due = datetime.fromisoformat(row['retry_at'] or row['next_fire']) if row else None
        if not due or due>dt:
            bound = dt+timedelta(minutes=1)
            self._wake = min(bound,due) if due else bound
            return
        self._run(dict(row),dt,manual=False)

    def _run(self, row, dt, *, manual):
        if not self._running.acquire(blocking=False):
            if manual:
                raise ValueError('另一次備稿尚在進行，請稍後重查。')
            return
        try:
            self.desk.routines._check()
            try:
                return self._execute(row,dt,manual)
            except _Changed:
                if manual:
                    raise ValueError('備稿過程中資料有更新，請重查。') from None
                return None
        finally:
            self._running.release()

    def _execute(self, row, dt, manual):
        opt = _validate(json.loads(row['settings']))
        target = datetime.fromisoformat(row['next_fire'])
        day = dt.astimezone(TAIPEI).date()
        if target>dt:
            if not manual:
                return
            with self.desk._db() as db:
                last = db.execute("""SELECT slot FROM office_edition_runs WHERE edition_id=?
                                  AND status='ready' ORDER BY slot DESC LIMIT 1""",(row['id'],)).fetchone()
            if last is None or datetime.fromisoformat(last['slot']).astimezone(TAIPEI).date()!=day:
                raise ValueError('今天還沒有到期的備稿。')
            target = datetime.fromisoformat(last['slot'])
            if target>dt:
                raise ValueError('尚未到備稿時間。')
        slot = target.isoformat()
        previous = target.astimezone(TAIPEI).date()
        retry, source, data, fingerprint = None, None, None, None
        successor = clock._next(opt, dt)
        if previous < day:
            # No late reconstruction from a later day's files or changed todo states.
            midnight = dt.astimezone(TAIPEI).replace(hour=0,minute=0,second=0,microsecond=0)
            successor = clock._next(opt,midnight-timedelta(seconds=1))
            skipped = clock._elapsed(opt,target,midnight.astimezone(UTC)-timedelta(seconds=1))
            status, note = 'missed', f'錯過 {skipped} 期備稿，未補造舊稿。請按原日期手動彙整。'
        else:
            with self.desk._db() as db:
                source = self._gather(db,opt,dt)
                if not source['issue']:
                    try:
                        data = self.desk.briefs.compose(db,source,source['sources'])
                    except ValueError:
                        self.desk.routines._check()
                        source['issue'] = '資料格式有誤或超出一次彙整容量，請檢查來源並分批手動彙整。'
            if source['issue']:
                status, note = 'missing', source['issue']
                delay = 4 if source['waiting'] else 60
                midnight = dt.astimezone(TAIPEI).replace(hour=0,minute=0,second=0,microsecond=0)+timedelta(days=1)
                retry = min(dt+timedelta(seconds=delay),midnight.astimezone(UTC)).isoformat()
                successor = target
            else:
                data['timed'] = True
                fingerprint = _hash([data['snapshots'],source['sources']])
                reports = len(data['snapshots'])
                todos = len(data['links'])-reports
                status = 'ready'
                note = f'已備妥 {reports} 份報告' + (f'、{todos} 筆待辦' if opt['include_todos'] else '') + '，請核對後使用。'

        # No UI preview, model call or source-file read in the scheduler. Re-validate
        # the exact draft inputs after acquiring the write lock, then commit as a unit.
        with self.desk._db() as db:
            db.execute('BEGIN IMMEDIATE')
            self.desk.routines._check()
            current = db.execute('SELECT * FROM office_editions WHERE id=?',(row['id'],)).fetchone()
            if not current or dict(current)!=row or clock._clock().astimezone(TAIPEI).date()!=day:
                raise _Changed()
            if source is not None:
                fresh = self._gather(db,opt,dt)
                if fresh['version'] != source['version']:
                    raise _Changed()
            old = db.execute('SELECT * FROM office_edition_runs WHERE edition_id=? AND slot=?',
                             (row['id'],slot)).fetchone()
            if old and old['status']=='ready':
                if not manual or status!='ready' or old['fingerprint']==fingerprint:
                    if manual and status!='ready':
                        raise ValueError('未另存新版，原稿保留。\n'+note)
                    if not manual:
                        db.execute("""UPDATE office_editions SET next_fire=?,retry_at=NULL,revision=revision+1
                                   WHERE id=?""",(clock._next(opt,dt).isoformat(),row['id']))
                    return dict(status='unchanged',note='資料相同，未另存新版。',brief_id=old['brief_id'])
            brief_id = None
            if data:
                if any(_hash(self.desk._find(db,i))!=h for i,h in data['snapshots'].items()):
                    raise _Changed()
                title = f"{row['title']} · {day.isoformat()}"
                saved = self.desk.briefs.insert(db,data,title,data['result'],dt.isoformat())
                brief_id = saved['id']
            same = old and status=='missing' and old['status']==status and old['note']==note
            if not same:
                # A changed receipt gets a new ID. An old acknowledge action cannot
                # clear a newer draft produced by a later recheck.
                db.execute("""INSERT INTO office_edition_runs VALUES(?,?,?,?,?,?,1,?,?)
                           ON CONFLICT(edition_id,slot) DO UPDATE SET id=excluded.id,
                           checked_at=excluded.checked_at,status=excluded.status,note=excluded.note,
                           pending=1,fingerprint=excluded.fingerprint,brief_id=excluded.brief_id""",
                           (uuid4().hex,row['id'],slot,dt.isoformat(),status,note,fingerprint,brief_id))
            db.execute("""UPDATE office_editions SET next_fire=?,retry_at=?,last_at=?,last_note=?,
                        revision=revision+? WHERE id=?""",
                       (successor.isoformat(),retry,dt.isoformat(),note,0 if same else 1,row['id']))
            self.desk.routines._check()
        self._invalidate()
        return dict(status=status,note=note,brief_id=brief_id)


class _Changed(Exception):
    """A schedule, the session date or its source snapshot moved during assembly."""
