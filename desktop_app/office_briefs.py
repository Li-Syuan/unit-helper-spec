"""On-demand local briefings. Snapshots contain only selected manager-facing material."""
from datetime import date, datetime
import json
import re
from uuid import uuid4

from .local_work import now, taipei_today
from .office import _encode, _hash, _text


_GROUPS = ('table', 'meeting', 'spec', 'open', 'done')
_CHANGED = '資料或日期已變更，請先複製改稿，再按「重新彙整」核對最新內容。'
_LIMIT = '一次最多 60 份報告及 200 筆待辦。請縮小範圍或取消部分勾選。'


def _day(stamp):
    return taipei_today(datetime.fromisoformat(stamp)).isoformat()


def _filters(raw, today):
    if not isinstance(raw, dict) or set(raw) != {'start', 'end', 'query', 'groups'}:
        raise ValueError('請核對彙整條件。')
    try:
        start, end = (date.fromisoformat(raw[k]) for k in ('start', 'end'))
        if (start.isoformat() != raw['start'] or end.isoformat() != raw['end']
                or not 0 <= (end - start).days < 366 or end.isoformat() > today):
            raise ValueError()
    except (ValueError, TypeError):
        raise ValueError('請選擇截至今天、起訖順序正確且不超過 366 天的期間。') from None
    groups = raw['groups']
    if (type(groups) is not list or not 1 <= len(groups) <= len(_GROUPS)
            or any(g not in _GROUPS for g in groups) or len(set(groups)) != len(groups)):
        raise ValueError('請至少選一種有效來源。')
    return dict(start=raw['start'], end=raw['end'], query=_text(raw['query'], 100, single=True),
                groups=[g for g in _GROUPS if g in groups])


def _limits(entries):
    reports = sum(e['kind'] in _GROUPS[:3] for e in entries)
    return reports <= 60 and len(entries) - reports <= 200


class OfficeBriefs:
    def __init__(self, desk):
        self.desk = desk

    @staticmethod
    def initialize(db):
        db.execute("""CREATE TABLE IF NOT EXISTS office_briefs(
            id TEXT PRIMARY KEY, created_at TEXT NOT NULL, title TEXT NOT NULL,
            start_on TEXT NOT NULL, end_on TEXT NOT NULL, content TEXT NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS office_timed_briefs(
            brief_id TEXT PRIMARY KEY REFERENCES office_briefs(id) ON DELETE CASCADE)""")

    def _sources(self, db, filters, *, today=None):
        today = today or taipei_today().isoformat()
        f = _filters(filters, today)
        start, end, query = f['start'], f['end'], f['query'].casefold()
        result = []
        if any(g in f['groups'] for g in _GROUPS[:3]):
            for r in db.execute("""SELECT id,title,created_at,kind FROM reports
                    ORDER BY created_at,rowid"""):
                if (r['kind'] in f['groups'] and start <= _day(r['created_at']) <= end
                        and query in r['title'].casefold()):
                    result.append(dict(r))
        if 'done' in f['groups'] or 'open' in f['groups']:
            # Never include general personal todos, descriptions or private conversation links.
            with self.desk.session.store.connection() as work:
                rows = work.execute("""SELECT id,title,state,due_date,created_at,completed_at,
                        substr(description,1,260) AS note,request_id FROM todos
                        WHERE request_id GLOB 'office:*' AND source_conversation_id IS NULL
                        ORDER BY state='done',due_date IS NULL,due_date,title,id""")
                for r in rows:
                    if not re.fullmatch(r'office:[0-9a-f]{64}', r['request_id']):
                        continue
                    kind = 'done' if r['state'] == 'done' else 'open'
                    if kind not in f['groups'] or _day(r['created_at']) > end:
                        continue
                    if kind == 'done' and not (r['completed_at'] and start <= _day(r['completed_at']) <= end):
                        continue
                    lines = r['note'].splitlines()
                    owner = lines[0][4:].strip() if lines and lines[0].startswith('負責人：') else ''
                    flow = lines[1][5:].strip() if len(lines) > 1 and lines[1].startswith('辦公流程：') else ''
                    if not any(query in v.casefold() for v in (r['title'], owner, flow)):
                        continue
                    result.append(dict(id=r['id'], title=r['title'], state=r['state'], owner=owner[:100],
                                       flow=flow[:100], due_date=r['due_date'] or '', kind=kind,
                                       completed_at=r['completed_at'] or ''))
        version = _hash([today, f, result])
        return dict(filters=f, today=today, sources=result, version=version)

    def prepare(self, filters):
        with self.desk._db() as db:
            db.execute('BEGIN')
            source = self._sources(db, filters)
            entries = source['sources']
            preview, message = None, ''
            if entries:
                if _limits(entries):
                    try:
                        preview = self._make(db, source, entries)
                    except ValueError as exc:
                        # Allow the user to deselect an unreadable or oversized source.
                        message = str(exc)
                else:
                    message = _LIMIT
            return dict(**source, preview=preview, message=message)

    def select(self, filters, version, ids):
        if (not isinstance(ids, list) or not 1 <= len(ids) <= 260
                or not all(isinstance(i, str) for i in ids) or len(set(ids)) != len(ids)):
            raise ValueError('請勾選不重複的報告或待辦。')
        with self.desk._db() as db:
            db.execute('BEGIN')
            source = self._sources(db, filters)
            if version != source['version']:
                raise ValueError(_CHANGED)
            wanted = set(ids)
            entries = [e for e in source['sources'] if e['id'] in wanted]
            if len(entries) != len(wanted):
                raise ValueError('勾選的來源不在這次彙整範圍。')
            if not _limits(entries):
                raise ValueError(_LIMIT)
            return self._make(db, source, entries)

    def _make(self, db, source, entries):
        return self._offer(self.compose(db, source, entries))

    def compose(self, db, source, entries):
        """Shared calculation. A background edition must not allocate interactive preview tokens."""
        from .office_digest import build_digest
        if not _limits(entries):
            raise ValueError(_LIMIT)
        reports, todos, links, snapshots = [], [], [], {}
        total = 0
        for entry in entries:
            is_report = entry['kind'] in _GROUPS[:3]
            links.append(dict(id=entry['id'], kind=entry['kind']))
            if not is_report:
                todos.append(entry)
                continue
            record = self.desk._find(db, entry['id'])
            snapshots[entry['id']] = _hash(record)
            total += len(record['content'].encode('utf-8'))
            if total > 24 * 1024**2:
                raise ValueError('這批報告明細超過 24 MiB，請減少勾選份數或縮短期間。')
            try:
                obj = json.loads(record['content'])
                if (not isinstance(obj['result']['summary'], str) or not isinstance(obj['result']['rows'], list)
                        or obj['form']['kind'] != entry['kind'] or obj['form']['title'] != entry['title']):
                    raise ValueError()
                reports.append(dict(**entry, form=obj['form'], result=obj['result']))
            except (AttributeError, KeyError, TypeError, ValueError):
                raise ValueError('有報告無法讀取，請核對本機紀錄。') from None
        f = source['filters']
        try:
            result = build_digest(reports, todos, start=f['start'], end=f['end'], today=source['today'])
        except (KeyError, TypeError, AttributeError, IndexError):
            raise ValueError('部份資料無法彙整，請核對來源。') from None
        self.desk._check()
        data = dict(id=None, filters=f, version=source['version'], as_of=source['today'], snapshots=snapshots,
                    links=links, result=result, title='工作彙整', created_at=None)
        return data

    def _offer(self, data):
        return dict(**{k: data[k] for k in ('id', 'title', 'created_at', 'filters', 'as_of', 'links', 'result')},
                    timed=data.get('timed', False), token=self.desk._token('brief', data))

    @staticmethod
    def _find(db, rid):
        r = db.execute('SELECT * FROM office_briefs WHERE id=?', (rid,)).fetchone() if isinstance(rid, str) else None
        if not r:
            raise ValueError('找不到這份彙整稿，請重新整理。')
        return dict(r)

    def _check(self, db, data):
        if data['id']:
            # The saved snapshot remains independent of later edits or deletions.
            row = self._find(db, data['id'])
            if _hash(row) != data['version']:
                raise ValueError('彙整紀錄已變更，請重新開啟。')
        elif (self._sources(db, data['filters'])['version'] != data['version']
              or any(_hash(self.desk._find(db, rid)) != digest
                     for rid, digest in data['snapshots'].items())):
            raise ValueError(_CHANGED)
        self.desk._check()

    def check(self, token):
        data = self.desk._preview(token, 'brief')
        with self.desk._db() as db:
            db.execute('BEGIN')
            self._check(db, data)
        return dict(valid=True)

    def history(self):
        with self.desk._db() as db:
            rows = db.execute("""SELECT id,title,created_at,start_on,end_on,
                EXISTS(SELECT 1 FROM office_timed_briefs e WHERE e.brief_id=office_briefs.id) AS timed FROM office_briefs
                ORDER BY created_at DESC,rowid DESC""")
            return [dict(r) for r in rows]

    def get(self, id):
        with self.desk._db() as db:
            row = self._find(db, id)
            try:
                obj = json.loads(row['content'])
                if not all(k in obj for k in ('filters', 'as_of', 'links', 'result')):
                    raise ValueError()
                data = dict(id=id, title=row['title'], created_at=row['created_at'], version=_hash(row), **obj)
            except (ValueError, TypeError, KeyError):
                raise ValueError('無法開啟這份彙整稿，請保留原資料並檢查備份。') from None
            return self._offer(data)

    @staticmethod
    def _edit(data, title, summary):
        title = _text(title, 100, single=True)
        if not title or not _text(summary, 20000).strip():
            raise ValueError('請填寫標題與主管稿。')
        return title, dict(data['result'], summary=summary)

    def save(self, token, title, summary):
        data = self.desk._preview(token, 'brief')
        title, result = self._edit(data, title, summary)
        with self.desk._db() as db:
            db.execute('BEGIN IMMEDIATE')
            self._check(db, data)
            if data['id'] and data['title'] == title and result == data['result']:
                return dict(id=data['id'], created_at=data['created_at'])
            row = self.insert(db, data, title, result, now())
            self.desk._check()
        data.update(id=row['id'], title=title, result=result, created_at=row['created_at'], version=_hash(row))
        return dict(id=row['id'], created_at=row['created_at'])

    @staticmethod
    def insert(db, data, title, result, created_at):
        payload = dict(filters=data['filters'], as_of=data['as_of'], links=data['links'], result=result)
        if data.get('timed'):
            payload['timed'] = True
        row = dict(id=uuid4().hex, created_at=created_at, title=title, start_on=data['filters']['start'],
                   end_on=data['filters']['end'], content=_encode(payload))
        db.execute("""INSERT INTO office_briefs(id,created_at,title,start_on,end_on,content)
                    VALUES(:id,:created_at,:title,:start_on,:end_on,:content)""", row)
        if data.get('timed'):
            db.execute('INSERT INTO office_timed_briefs VALUES(?)',(row['id'],))
        return row

    def export(self, window, token, title, summary, format):
        data = self.desk._preview(token, 'brief')
        title, result = self._edit(data, title, summary)
        self.check(token)
        f = data['filters']
        report = [f"{f['start']} 至 {f['end']}　待辦狀態截至 {data['as_of']}", '', '主管摘要', summary]
        if result['warnings']:
            report.extend(['', '核對提醒', *result['warnings']])
        return self.desk._export_file(window, format, title, '\n'.join(report), result['headers'],
                                      result['rows'], recheck=lambda: self.check(token))

    def delete_preview(self, id):
        with self.desk._db() as db:
            row = self._find(db, id)
        token = self.desk._token('brief_delete', dict(id=id, digest=_hash(row)), 600)
        return dict(token=token, title=row['title'], created_at=row['created_at'])

    def delete_confirm(self, token):
        item = self.desk._preview(token, 'brief_delete')
        with self.desk._db() as db:
            db.execute('BEGIN IMMEDIATE')
            if _hash(self._find(db, item['id'])) != item['digest']:
                raise ValueError('彙整稿已變更，請重新預覽。')
            self.desk._check()
            db.execute('DELETE FROM office_briefs WHERE id=?', (item['id'],))
        self.desk.routines._invalidate()
        return dict(deleted=True)
