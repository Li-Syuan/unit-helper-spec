"""Local management brief from selected, saved office snapshots only."""
from collections import Counter
from datetime import date, datetime, timedelta, timezone
import re


_KINDS = {'table': '報表', 'meeting': '會議', 'spec': '規格'}
_STATES = {'todo': '待辦', 'ongoing': '進行中', 'done': '已完成'}
_TAIPEI = timezone(timedelta(hours=8))


def _time(value):
    stamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if stamp.tzinfo is None:
        raise ValueError('紀錄時間缺少時區，請重新核對。')
    return stamp.astimezone(_TAIPEI).strftime('%Y-%m-%d %H:%M:%S')


def _one_line(text):
    return ' '.join(text.split())


def _heading(start, end):
    if start == end:
        return f'工作日報｜{start}'
    days = (date.fromisoformat(end) - date.fromisoformat(start)).days + 1
    title = '工作週報' if days == 7 else '工作彙整'
    return f'{title}｜{start} 至 {end}'


def _counts(kind, rows, previous):
    """Use saved classifications. Never sum amounts or count suggested tasks as real ones."""
    counts = Counter(row[0] for row in rows)
    if not rows:
        return '沒有明細列'
    if kind == 'meeting':
        parts = [f'{counts[k]} 項{k}' for k in ('決議', '風險', '待辦')]
        if counts['已完成']:
            parts.append(f'{counts["已完成"]} 項標示完成')
        if counts['前次待辦']:
            parts.append(f'前次 {counts["前次待辦"]} 項進度待查')
        return '、'.join(parts)
    if kind == 'spec':
        focus = sum(bool(row[1]) for row in rows)
        if not previous:
            return f'僅本版 {len(rows)} 行，{focus} 行涉及數字或期限'
        changed = sum(counts[k] for k in ('新增', '修改', '刪除'))
        return f'變動 {changed} 行，其中 {focus} 行涉及數字或期限'
    parts = []
    if previous:
        parts.extend(f'{k} {counts[k]} 筆' for k in ('新增', '移除', '變更') if counts[k])
        if not parts and counts['不變']:
            parts.append(f'不變 {counts["不變"]} 筆')
    else:
        parts.append(f'僅本期 {len(rows)} 筆')
    # The same row may have both flags. Show them independently.
    for flag in ('達門檻', '待確認'):
        count = sum(flag in row[5] for row in rows)
        if count:
            parts.append(f'{flag} {count} 筆')
    return '、'.join(parts) or '請核對欄位'


# The original summaries can contain verbatim specification paragraphs. Keep
# the saved management text and warnings, omitting the automatic line quotes.
_QUOTE = re.compile(r'^(?:新增|刪除|修改|本版)｜「.*」（(?:前版|本版)第 \d+ 行.*）$')
_INTRO = {
    'table': re.compile(r'以「.*」核對本期 \d+ 筆(?:、前期 \d+ 筆|，未提供前期)。'
                        r'|新增 \d+ 筆、移除 \d+ 筆、變更 \d+ 筆、不變 \d+ 筆。'
                        r'|數值欄「.*」。(?:同主鍵非零變動絕對值達 [\d.]+ 的有 \d+ 筆。)?'),
    'meeting': re.compile(r'截至 [\d-]+，本次記錄有 \d+ 項決議、\d+ 項風險、\d+ 項待辦、\d+ 項標示完成。'
                          r'|待辦中逾期 \d+ 項、缺負責人 \d+ 項、期限未填或待確認 \d+ 項。'),
    'spec': re.compile(r'前版 \d+ 行，本版 \d+ 行。新增 \d+ 行、刪除 \d+ 行、修改 \d+ 行、不變 \d+ 行。'
                       r'其中 \d+ 項變動涉及數字或期限，請優先確認。|本版 \d+ 行，標出 \d+ 行數字或期限。'),
}


def _report(report):
    form, result = report['form'], report['result']
    kind = report['kind']
    previous = bool(form.get('previous', '').strip())
    stats = _counts(kind, result['rows'], previous)
    notes = list(dict.fromkeys(_one_line(w) for w in result['warnings'] if w.strip()))
    lines = []
    for raw in result['summary'].splitlines():
        line = _one_line(raw)
        if line and line not in notes and not (kind == 'spec' and _QUOTE.fullmatch(line)):
            lines.append(line)
    if not previous and kind == 'table':
        notes.append('未提供前期，無法判定變動。')
    if not result['rows']:
        notes.append('沒有明細列，請核對來源。')
    if not result['summary'].strip():
        notes.append('未保存主管摘要，僅列明細統計。')

    # Keep totals, units and signs exactly as written in the saved summary.
    # Only the short brief skips repetitive introductory lines. The detail
    # sheet preserves edited text even if it starts like a default summary.
    focus = [s for s in lines if not _INTRO[kind].fullmatch(s)]
    if kind == 'meeting':
        focus.sort(key=lambda s: not s.startswith('風險｜'))
    if kind == 'table':
        metric = result.get('selection', {}).get('metric')
        if metric:
            stats = _one_line(metric) + '｜' + stats
        for note in notes:
            if note.startswith(('含多種單位', '沒有可計算', '未提供前期', '未辨識出共同數值欄')):
                focus.append(note)
    # Keep complete lines and allow extra room for high precision totals.
    lead = stats + '。'
    for line in focus:
        limit = 560 if line.startswith('有效數值') else 290
        if len(lead) + len(line) > limit:
            lead += '（節錄，詳見明細）'
            break
        lead += line + ' '
    return lead.rstrip(), ' '.join(lines) or stats, notes


def _todo(todo, today):
    state, due = todo['state'], todo['due_date']
    timing = '期限 ' + due if due else '未訂期限'
    notes = []
    if state == 'done':
        timing += '，完成 ' + _time(todo['completed_at'])
    else:
        if not due:
            notes.append('請補期限')
        elif due < today:
            notes.append('逾期，請回報新時程')
        elif due == today:
            notes.append('今日到期，請確認進度')
        if not todo['owner']:
            notes.append('請指定負責人')
    return timing, _STATES[state], '。'.join(notes)


def _actions(todos, today):
    done = [t for t in todos if t['state'] == 'done']
    opened = [t for t in todos if t['state'] != 'done']
    overdue = sum(bool(t['due_date']) and t['due_date'] < today for t in opened)
    due = sum(t['due_date'] == today for t in opened)
    missing = sum(not t['due_date'] for t in opened)
    unassigned = sum(not t['owner'] for t in opened)
    lines = [f'所選待辦本期完成 {len(done)} 項。截至 {today} 尚有 {len(opened)} 項未完成'
             + (f'，其中逾期 {overdue} 項、今日到期 {due} 項。' if opened else '。')]
    if missing or unassigned:
        lines.append(f'未完成項目中有 {missing} 項缺期限、{unassigned} 項缺負責人，請補齊。')
    if done:
        text = '、'.join(t['title'] for t in done[:3])
        lines.append('已完成｜' + text + (f'（另 {len(done)-3} 項見明細）' if len(done) > 3 else ''))
    if opened:
        lines.extend(['', '接下來要追蹤'])
        for t in opened[:5]:
            deadline = t['due_date']
            when = '期限待訂' if not deadline else ('今日到期' if deadline == today else deadline + ' 到期')
            if deadline and deadline < today:
                when = '已逾期，原訂 ' + deadline + '，請回報新時程'
            lines.append(f'• {t["title"]}｜{t["owner"] or "負責人待定"}｜{when}')
        if len(opened) > 5:
            lines.append(f'其餘 {len(opened)-5} 項未完成工作見明細。')
    return lines


def build_digest(reports, todos, *, start, end, today):
    """Inputs are already selected and ordered. No lookup, clock or dispatch."""
    headers = ['來源', '名稱或事項', '時間（台北）', '負責人', '摘要或進度', '核對提醒']
    rows, highlights, warnings = [], [], []
    lines = [_heading(start, end)]
    if todos:
        lines.extend(_actions(todos, today))
    for n, report in enumerate(reports, 1):
        source = f'{_KINDS[report["kind"]]} {n}'
        stamp = _time(report['created_at'])
        lead, text, notes = _report(report)
        title = report['title']
        rows.append([source, title, '保存 ' + stamp, '', text, ' '.join(notes)])
        highlights.append(f'• {title}（{source}，{stamp[5:16]}）\n  {lead}')
        if notes:
            warnings.append(f'{source}｜' + ' '.join(notes))
    if reports:
        lines.extend(['', f'本期保存 {len(reports)} 份報告' +
                      ('，以下列出最近 5 份，其餘見明細。' if len(reports) > 5 else '')])
        lines.extend(reversed(highlights[-5:]))
        if warnings:
            lines.append(f'有 {len(warnings)} 份報告附核對提醒，請依明細確認後再採用。')
    for n, todo in enumerate(todos, 1):
        timing, state, note = _todo(todo, today)
        rows.append([f'待辦 {n}', todo['title'], timing, todo['owner'] or '未指定', state, note])
    if any(len(cell.encode('utf-16-le')) > 65534 for row in rows for cell in row):
        raise ValueError('單份摘要或提醒超過 Excel 儲存格限制，請縮短後另存報告再彙整。')
    if sum(len(cell) for row in rows for cell in row) + sum(map(len, warnings)) > 3200000:
        raise ValueError('彙整內容超過文件容量，請分批選取。')
    return dict(summary='\n'.join(lines), headers=headers, rows=rows, warnings=warnings)
