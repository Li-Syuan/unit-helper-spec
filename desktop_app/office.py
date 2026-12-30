"""Local office reports. Native file choices, no provider, tool or scheduler dispatch."""
from concurrent.futures import Future
from contextlib import closing, contextmanager
from datetime import timedelta
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import threading
import time
from uuid import uuid4

from .local_work import now, taipei_today
from .office_analysis import analyze


# Explicit wire contract. No bridge-supplied paths, report bodies for detail rows,
# foreign todo identifiers or dynamic Python method names.
OFFICE_ACTIONS = {
    'office_list': (),
    'office_routine_preview': ('id', 'frequency', 'weekday', 'time_hhmm', 'require_change'),
    'office_routine_confirm': ('token', 'reviewed', 'consent'),
    'office_routine_change': ('id', 'revision', 'action'),
    'office_routine_run': ('id', 'revision'),
    'office_routine_remove': ('token',),
    'office_routine_ack': ('id',),
    'office_analyze': ('form',),
    'office_import': (),
    'office_save': ('token', 'summary', 'reply'),
    'office_get': ('id',),
    'office_export': ('token', 'summary', 'reply', 'format'),
    'office_todos': ('token', 'items'),
    'office_delete_preview': ('id',),
    'office_delete_confirm': ('token',),
    'office_brief_prepare': ('filters',),
    'office_brief_select': ('filters', 'version', 'ids'),
    'office_brief_check': ('token',),
    'office_brief_save': ('token', 'title', 'summary'),
    'office_brief_get': ('id',),
    'office_brief_list': (),
    'office_brief_export': ('token', 'title', 'summary', 'format'),
    'office_brief_delete_preview': ('id',),
    'office_brief_delete_confirm': ('token',),
    'office_edition_preview': ('options',),
    'office_edition_confirm': ('token', 'reviewed', 'consent'),
    'office_edition_change': ('id', 'revision', 'action'),
    'office_edition_remove': ('token',),
    'office_edition_ack': ('id',),
}
TITLES = {'table': '報表核對', 'meeting': '會議追蹤', 'spec': '規格比對'}


def _text(value, limit, *, single=False):
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError(f'文字格式不符或超過 {limit:,} 字，請調整後再試。')
    if re.search(r'[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]', value):
        raise ValueError('內容含有無法顯示的字元，請重新貼入純文字。')
    if single and len(value.splitlines(keepends=True)) > 1:
        raise ValueError('標題、欄名與負責人請使用單行文字。')
    return value.strip() if single else value


def _form(raw):
    fields = {'kind', 'title', 'current', 'previous', 'key', 'metric', 'threshold', 'source_warnings'}
    if not isinstance(raw, dict) or set(raw) - fields or raw.get('kind') not in tuple(TITLES):
        raise ValueError('請選擇辦公流程並核對輸入欄位。')
    kind = raw['kind']
    warnings = raw.get('source_warnings', [])
    if type(warnings) is not list or len(warnings) > 100:
        raise ValueError('匯入提醒格式有誤。請重新匯入來源。')
    result = dict(kind=kind, title=_text(raw.get('title', ''), 100, single=True) or TITLES[kind],
                  source_warnings=[_text(w, 1000) for w in warnings])
    for field in ('current', 'previous'):
        result[field] = _text(raw.get(field, ''), 100000)
    for field in ('key', 'metric', 'threshold'):
        result[field] = _text(raw.get(field, ''), 200, single=True) if kind == 'table' else ''
    return result


def examples():
    today = taipei_today()
    return {f['kind']: _form(f) for f in (
        dict(kind='table', title='試產週報 · 產出追蹤', key='料號', metric='合格數', threshold='20',
             previous='料號\t合格數\t狀態\nMT-101\t480\t量產\nMT-102\t320\t量產\nMT-103\t180\t待驗\nMT-104\t125\t試產',
             current='料號\t合格數\t狀態\nMT-101\t482\t量產\nMT-102\t265\t待複驗\nMT-103\t215\t量產\nMT-105\t80\t試產'),
        dict(kind='meeting', title='試產例會 · 交期追蹤',
             previous=f'待辦：補驗 MT-102｜林怡君｜{today - timedelta(days=2)}\n待辦：確認包材｜王大維｜{today}',
             current=f'決議：MT-105 小批試產，先送 80 件。\n待辦：補驗 MT-102｜林怡君｜{today - timedelta(days=1)}'
                     f'\n待辦：整理試產數據｜陳柏宇｜{today + timedelta(days=2)}\n風險：包材交期尚未確認。'),
        dict(kind='spec', title='客戶規格 · 試產送樣變更',
             previous='品項：MT-105\n送樣數量：50 件\n允收率：96%\n包材：一般紙箱',
             current='品項：MT-105\n送樣數量：80 件\n允收率：98%\n包材：防潮包裝\n出貨附件：檢驗報告'),
    )}


def _encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def _hash(value):
    return hashlib.sha256(_encode(value).encode('utf-8')).hexdigest()


class OfficeDesk:
    def __init__(self, session):
        self.session = session
        self.path = session.directory / 'office-reports.sqlite3'
        self._lock = threading.Lock()
        self._tokens = {}
        from .office_routines import OfficeRoutines
        from .office_briefs import OfficeBriefs
        from .office_editions import OfficeEditions
        self.routines = OfficeRoutines(self)
        self.briefs = OfficeBriefs(self)
        self.editions = OfficeEditions(self)

    def _check(self):
        if self.session.closed:
            raise ValueError('工作區已關閉。')
        self.session.engine._ensure_open()

    def call(self, action, payload, window):
        if action not in OFFICE_ACTIONS or set(payload) != set(OFFICE_ACTIONS[action]):
            raise ValueError('辦公操作欄位不符。')
        # A long file read must not hold up pause or removal. Its commit still
        # requires the original enabled schedule and the exact same revision.
        running = (action == 'office_routine_run' or
                   (action == 'office_edition_change' and payload.get('action') == 'recheck'))
        lock = None if running else self._lock
        if lock and not lock.acquire(blocking=False):
            raise ValueError('辦公流程正忙，請先完成目前操作。')
        engine, worker = self.session.engine, Future()
        try:
            with engine._lock:
                self._check()
                worker.set_running_or_notify_cancel()
                engine._futures.add(worker)
                worker.add_done_callback(engine._future_done)
            handlers = {
                'office_list': self._list, 'office_analyze': self._analyze,
                'office_routine_preview': lambda **kw: self.routines.preview(window, **kw),
                'office_routine_confirm': self.routines.confirm,
                'office_routine_change': self.routines.change,
                'office_routine_run': self.routines.run,
                'office_routine_remove': self.routines.remove,
                'office_routine_ack': self.routines.ack,
                'office_save': self._save, 'office_get': self._get,
                'office_todos': self._todos, 'office_import': lambda: self._read(window),
                'office_export': lambda **kw: self._export(window, **kw),
                'office_delete_preview': self._delete_preview,
                'office_delete_confirm': self._delete_confirm,
                'office_brief_prepare': self.briefs.prepare,
                'office_brief_select': self.briefs.select,
                'office_brief_check': self.briefs.check,
                'office_brief_save': self.briefs.save,
                'office_brief_get': self.briefs.get,
                'office_brief_list': self.briefs.history,
                'office_brief_export': lambda **kw: self.briefs.export(window, **kw),
                'office_brief_delete_preview': self.briefs.delete_preview,
                'office_brief_delete_confirm': self.briefs.delete_confirm,
                'office_edition_preview': self.editions.preview,
                'office_edition_confirm': self.editions.confirm,
                'office_edition_change': self.editions.change,
                'office_edition_remove': self.editions.remove,
                'office_edition_ack': self.editions.ack,
            }
            result = handlers[action](**payload)
            self._check()
            return result
        except sqlite3.Error:
            raise ValueError('無法讀寫本機紀錄。請確認磁碟空間與工作區權限後重試。') from None
        finally:
            worker.set_result(None)
            if lock:
                lock.release()

    @contextmanager
    def _db(self):
        # Reports are immutable, user-owned snapshots, separate from job state.
        with closing(sqlite3.connect(self.path, timeout=3)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute('PRAGMA foreign_keys=ON')
            db.execute("""CREATE TABLE IF NOT EXISTS reports(
                id TEXT PRIMARY KEY, created_at TEXT NOT NULL, title TEXT NOT NULL,
                kind TEXT NOT NULL, has_previous INTEGER NOT NULL, summary TEXT NOT NULL,
                content TEXT NOT NULL)""")
            self.routines.initialize(db)
            self.briefs.initialize(db)
            self.editions.initialize(db)
            yield db

    def _list(self):
        with self._db() as db:
            db.execute('BEGIN')
            routines = self.routines.catalog(db)
            editions = self.editions.catalog(db)
            history = [dict(row) for row in db.execute(
                'SELECT id,created_at,title,kind,has_previous,summary FROM reports ORDER BY created_at DESC,rowid DESC')]
        for row in history:
            row['has_previous'] = bool(row['has_previous'])
        with self.session.store.connection() as db:
            rows = db.execute("""SELECT id,title,state,due_date,substr(description,1,120) AS note
                FROM todos WHERE request_id GLOB 'office:*' AND state!='done'
                ORDER BY due_date IS NULL,due_date,updated_at DESC""").fetchall()
        today = taipei_today().isoformat()
        followups = []
        for r in rows:
            owner = r['note'].split('\n')[0]
            followups.append(dict(id=r['id'], title=r['title'], state=r['state'],
                                  owner=owner[4:] if owner.startswith('負責人：') else '',
                                  due_date=r['due_date'] or '', overdue=bool(r['due_date'] and r['due_date'] < today)))
        return dict(history=history, followups=followups, examples=examples(), **routines, **editions)

    def _token(self, mode, data, seconds=7200):
        stamp = time.monotonic()
        self._tokens = {k: v for k, v in self._tokens.items() if v[0] > stamp}
        while len(self._tokens) >= 8:
            oldest = next((k for k, v in self._tokens.items() if v[1] == mode), next(iter(self._tokens)))
            self._tokens.pop(oldest)
        key = uuid4().hex
        self._tokens[key] = (stamp + seconds, mode, data)
        return key

    def _preview(self, token, mode='report'):
        entry = self._tokens.get(token) if isinstance(token, str) else None
        if not entry or entry[1] != mode or entry[0] <= time.monotonic():
            raise ValueError('預覽已失效。請重新開啟或再次核對。')
        if mode not in ('report', 'brief'):
            del self._tokens[token]
        return entry[2]

    @staticmethod
    def _result(form, day):
        result = analyze(**{k: form[k] for k in ('kind', 'current', 'previous', 'key', 'metric', 'threshold')},
                         today=day)
        result['warnings'] = list(dict.fromkeys(form['source_warnings'] + result['warnings']))
        if len(_encode(result)) > 4000000:
            raise ValueError('明細超過本機預覽容量，請減少欄位或分批核對。未保存部分結果。')
        return result

    def _analyze(self, form):
        form = _form(form)
        result = self._result(form, taipei_today().isoformat())
        token = self._token('report', dict(id=None, form=form, result=result))
        return dict(token=token, result=result)

    def _edited(self, token, summary, reply):
        data = self._preview(token)
        return data, dict(data['result'], summary=_text(summary, 20000), reply=_text(reply, 20000))

    def _save(self, token, summary, reply):
        data, result = self._edited(token, summary, reply)
        if data['id']:
            if data['result'] != result:
                raise ValueError('本期已保存。請重新核對後，將編輯內容另存為新紀錄。')
            return dict(id=data['id'])
        with self._db() as db:
            self._check()
            rid = self._insert(db, data['form'], result)
        data.update(id=rid, result=result)
        return dict(id=rid)

    @staticmethod
    def _insert(db, form, result):
        rid = uuid4().hex
        db.execute('INSERT INTO reports VALUES (?,?,?,?,?,?,?)',
                   (rid, now(), form['title'], form['kind'], bool(form['previous'].strip()),
                    result['summary'][:120], _encode(dict(form=form, result=result))))
        return rid

    @staticmethod
    def _find(db, rid):
        row = db.execute('SELECT * FROM reports WHERE id=?', (rid,)).fetchone() if isinstance(rid, str) else None
        if row is None:
            raise ValueError('找不到這筆本機紀錄。')
        return dict(row)

    def _get(self, id):
        with self._db() as db:
            row = self._find(db, id)
        try:
            content = json.loads(row['content'])
            data = dict(id=id, form=_form(content['form']), result=content['result'], created_at=row['created_at'])
            if not isinstance(data['result'], dict) or not isinstance(data['result'].get('rows'), list):
                raise ValueError()
        except (TypeError, KeyError, ValueError):
            raise ValueError('本期資料無法讀取。請保留原資料並檢查備份。') from None
        return dict(data, token=self._token('report', data))

    def _delete_preview(self, id):
        with self._db() as db:
            row = self._find(db, id)
            self.routines.check_deletable(db, id)
        return dict(token=self._token('delete', dict(id=id, digest=_hash(row)), 600), title=row['title'])

    def _delete_confirm(self, token):
        data = self._preview(token, 'delete')
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            if _hash(self._find(db, data['id'])) != data['digest']:
                raise ValueError('紀錄已改變，請重新預覽。')
            self._check()
            self.routines.check_deletable(db, data['id'])
            db.execute('DELETE FROM reports WHERE id=?', (data['id'],))
        self._tokens = {k: v for k, v in self._tokens.items()
                        if v[1] in ('brief', 'brief_delete') or v[2].get('id') != data['id']}
        self.routines._invalidate()
        return dict(deleted=True)

    def _todos(self, token, items):
        data = self._preview(token)
        options = data['result']['items']
        if not isinstance(items, list) or not 1 <= len(items) <= min(100, len(options)):
            raise ValueError('請勾選要加入的待辦。')
        entries, seen, form = [], set(), data['form']
        batch = _hash([form[k] for k in ('kind', 'title', 'current', 'previous')])
        for item in items:
            if not isinstance(item, dict) or set(item) != {'index', 'title', 'owner', 'due_date'}:
                raise ValueError('請核對待辦內容。')
            i = item['index']
            if type(i) is not int or i in seen or not 0 <= i < len(options):
                raise ValueError('待辦來源已改變，請重新核對。')
            seen.add(i)
            origin = options[i]
            owner = _text(item['owner'], 100, single=True)
            description = f"負責人：{owner}\n辦公流程：{form['title']}\n來源：{origin['source']}"
            request = 'office:' + _hash([batch, origin['source'], origin['title'], i])
            entries.append((_text(item['title'], 120, single=True), description,
                            _text(item['due_date'], 10, single=True), request))
        self._check()
        return self.session.store.create_office_todos(entries)

    @staticmethod
    def _choose(window, fmt=None):
        import webview
        if not window:
            raise ValueError('請從桌面工作區選擇檔案。')
        try:
            if fmt is None:
                paths = window.create_file_dialog(webview.FileDialog.OPEN, allow_multiple=False,
                    file_types=('辦公資料 (*.xlsx;*.csv;*.tsv;*.docx;*.txt;*.md)',))
            else:
                label = {'md': 'Markdown', 'xlsx': 'Excel', 'docx': 'Word'}[fmt]
                paths = window.create_file_dialog(webview.FileDialog.SAVE,
                    save_filename=f'QA-{taipei_today()}-{uuid4().hex[:6]}.{fmt}',
                    file_types=(f'{label} (*.{fmt})',))
        except Exception:
            raise ValueError('無法開啟選檔視窗，請重新操作。') from None
        if not paths:
            return None
        if not isinstance(paths, str):
            if len(paths) != 1:
                raise ValueError('一次請只選一個檔案。')
            paths = paths[0]
        path = Path(paths)
        if (not path.is_absolute() or path.is_reserved() or path.drive.startswith('\\\\')
                or ':' in str(path)[len(path.drive):]):
            raise ValueError('請選擇一般檔案。')
        return path

    def _read(self, window):
        from .office_files import OfficeFileError, read_source
        path = self._choose(window)
        if not path:
            return dict(cancelled=True)
        self._check()
        try:
            return read_source(path)
        except OfficeFileError:
            raise
        except (OSError, ValueError):
            raise ValueError('資料無法讀取，請關閉使用中的檔案並檢查格式。') from None

    def _export(self, window, token, summary, reply, format):
        data, result = self._edited(token, summary, reply)
        title, headers, rows = data['form']['title'], result['headers'], result['rows']
        notes = ['主管摘要', summary, '', '回覆草稿', reply]
        # Import caveats must survive export, including after editing a draft.
        extra = [line for line in result['warnings'] if line not in summary.splitlines()]
        if extra:
            notes.extend(['', '核對提醒', *extra])
        report = '\n'.join(notes)
        return self._export_file(window, format, title, report, headers, rows)

    def _export_file(self, window, format, title, report, headers, rows, recheck=None):
        from .office_files import docx, xlsx, OfficeFileError
        if format not in ('xlsx', 'docx', 'md'):
            raise ValueError('請選擇 Excel、Word 或 Markdown。')
        if format == 'md':
            # Untrusted text stays inside indented Markdown code blocks.
            def literal(value):
                return '\n'.join('    ' + line for line in value.splitlines())
            text = ['# 辦公流程', '', literal(title), '', literal(report), '', '## 核對明細', '']
            text.extend(literal(' ｜ '.join(row)) for row in [headers, *rows])
            payload = ('\n'.join(text) + '\n').encode('utf-8-sig')
        else:
            try:
                payload = (docx if format == 'docx' else xlsx)(title, report, headers, rows)
            except OfficeFileError:
                raise
            except (OSError, ValueError):
                raise ValueError('無法產生此格式，請檢查內容或改用 Markdown。') from None
        path = self._choose(window, format)
        if not path:
            return dict(saved=False)
        if path.suffix.lower() != '.' + format:
            raise ValueError(f'請保留 .{format} 副檔名。')
        if recheck is not None:
            recheck()
        self._check()
        try:
            with path.open('xb') as fh:
                fh.write(payload)
        except FileExistsError:
            raise ValueError('此檔已存在。為保留原檔，請改用新檔名。') from None
        except OSError:
            raise ValueError('新檔未完整寫入。請檢查空間及權限，改用新檔名重試。') from None
        return dict(saved=True)
