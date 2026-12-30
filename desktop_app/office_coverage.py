"""Read-only coverage of explicitly selected office routines, in Taipei calendar days."""
from datetime import date, datetime
import json

from .core import TAIPEI
from .office import TITLES, _hash, _text


# A single statement also gives preview callers a consistent snapshot outside
# an explicit transaction. Never fetch binding, event notes or report content.
# OfficeRoutines records skipped slots as a fixed prefix, independently of pending.
_QUERY = """
    SELECT r.id, r.title, r.kind, r.revision, r.state, r.next_fire, r.options,
           r.last_at, r.baseline_id, e.rowid AS sequence, e.id AS event_id,
           e.occurred_at, e.status, e.note LIKE '錯過%' AS missed, e.report_id,
           p.id AS saved_id, p.kind AS saved_kind, p.title AS saved_title,
           p.created_at, p.rowid AS saved_order,
           (SELECT count(*) FROM office_events x WHERE x.report_id=e.report_id) AS links
    FROM office_routines r
    LEFT JOIN office_events e ON e.routine_id=r.id
    LEFT JOIN reports p ON p.id=e.report_id
    WHERE r.id IN ({})
"""


def _stamp(value):
    if not isinstance(value, str):
        raise ValueError()
    dt = datetime.fromisoformat(value[:-1] + '+00:00' if value.endswith('Z') else value)
    if dt.tzinfo is None:
        raise ValueError()
    return dt.astimezone(TAIPEI)


def _period(rows, start, end, as_of):
    checks = []
    for row in rows:
        if row['sequence'] is None:  # No event for this routine yet.
            continue
        stamp = _stamp(row['occurred_at'])
        if stamp <= as_of and start <= stamp.date() <= end:
            if (not isinstance(row['event_id'], str) or not row['event_id'].strip()
                    or not isinstance(row['status'], str)
                    or (row['report_id'] is not None and not isinstance(row['report_id'], str))):
                raise ValueError()
            checks.append((stamp, row['sequence'], row))
    checks.sort()
    return checks


def _collect(routine, checks, require_change, reports):
    if not checks:
        return '本期沒有核對紀錄。'
    latest = checks[-1][2]
    if any(row['missed'] for _, _, row in checks):
        return '本期曾錯過核對，請確認缺少的期數。'
    for _, _, row in checks:
        if row['status'] in ('unchanged', 'error', 'stale') and row['report_id'] is None:
            continue
        if row['status'] not in ('attention', 'saved'):
            return '核對狀態與報告紀錄不符。'
        if not row['saved_id'] or not row['saved_id'].strip() or row['saved_id'] != row['report_id']:
            return '本期的核對報告已刪除或遺失。'
        if row['links'] != 1:
            return '同一份報告連結到多次核對。'
        if row['saved_title'] != routine['title'] or row['saved_kind'] != routine['kind']:
            return '報告名稱或類別與例行核對不符。'
        entry = dict(id=row['saved_id'], kind=row['saved_kind'], title=row['saved_title'],
                     created_at=row['created_at'])
        reports.append((_stamp(entry['created_at']), row['saved_order'], entry))

    if latest['status'] == 'error':
        return '最近一次核對失敗，請先檢查來源。'
    if latest['status'] == 'stale' or (latest['status'] == 'unchanged' and require_change):
        return '最近一次核對時來源未更新。'
    if not reports:
        return '本期沒有新報告。'
    return ''


def _inspect(rid, rows, start, end, as_of):
    source = dict(id=rid, title='', kind='')
    reports, evidence = [], [rid]

    def result(reason, waiting=False):
        return dict(source, reason=reason, count=len(reports)), reports, evidence, waiting

    if not rows:
        return result('例行核對已移除或找不到。')
    routine = rows[0]
    try:
        title = _text(routine['title'], 100, single=True)
        if not title or title != routine['title'] or routine['kind'] not in TITLES:
            return result('例行核對的名稱或類別有誤。')
        source.update(title=title, kind=routine['kind'])
        if type(routine['revision']) is not int or routine['revision'] < 1:
            return result('例行核對的修訂編號有誤。')
        checks = _period(rows, start, end, as_of)
        evidence.extend([routine['revision'], routine['state']])
        evidence.append([(r['event_id'], r['occurred_at'], r['status'], r['report_id'], r['missed'])
                         for _, _, r in checks])
        if routine['state'] == 'paused':
            return result('例行核對已暫停。')
        if routine['state'] != 'active':
            return result('例行核對失敗或未啟用。')
        due = _stamp(routine['next_fire'])
        evidence.append(due.isoformat())
        if due <= as_of:
            return result('等待到期的例行核對完成。', waiting=True)
        require_change = json.loads(routine['options'])['require_change']
        if type(require_change) is not bool:
            return result('例行核對的更新條件有誤。')
        reason = _collect(routine, checks, require_change, reports)
        if reason:
            return result(reason)
        # The current baseline must be the last newly saved report if the latest
        # check falls in this period. A later check may have advanced it already.
        last = _stamp(routine['last_at'])
        if last <= as_of and last.date() <= end:
            if last != checks[-1][0] or routine['baseline_id'] != reports[-1][2]['id']:
                return result('最近核對紀錄或基準報告不符。')
        return result('')
    except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
        return result('核對設定或紀錄格式有誤，請先檢查。')


def select_coverage(db, ids, *, start, end, as_of):
    """Return all selected reports or none. Never substitute older or manual reports."""
    if (not isinstance(ids, list) or not 1 <= len(ids) <= 8
            or not all(isinstance(i, str) and i.strip() for i in ids) or len(set(ids)) != len(ids)):
        raise ValueError('請選擇 1 至 8 個不重複的例行核對。')
    try:
        first, last = date.fromisoformat(start), date.fromisoformat(end)
        if (first.isoformat() != start or last.isoformat() != end or first > last
                or not isinstance(as_of, datetime) or as_of.utcoffset() is None):
            raise ValueError()
    except (TypeError, ValueError):
        raise ValueError('請確認彙整日期及核對時間。') from None

    grouped = {rid: [] for rid in ids}
    for row in db.execute(_QUERY.format(','.join('?' for _ in ids)), ids):
        grouped[row['id']].append(row)
    sources, reports, evidence = [], [], []
    waiting = False
    for rid, rows in grouped.items():
        source, selected, facts, due = _inspect(rid, rows, first, last, as_of)
        waiting = waiting or due
        sources.append(source)
        evidence.append(facts)
        reports.extend(selected)
    ready = all(not s['reason'] for s in sources)
    entries = [entry for _, _, entry in sorted(reports)] if ready else []
    return dict(entries=entries, sources=sources, ready=ready, waiting=waiting,
                version=_hash([start, end, evidence, sources, entries]))
