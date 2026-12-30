"""Local, deterministic office reports. No model, file access or task creation."""
from bisect import bisect_left
from collections import Counter, defaultdict
import csv
from datetime import date
from decimal import Decimal, localcontext
from io import StringIO
import re

from .local_work import taipei_today


def _brief(value, limit=100):
    text = ' '.join(value.split())
    return text if len(text) <= limit else text[:limit - 1] + '…'


def _item(title, source, owner='', due_date=''):
    return dict(title=_brief(title, 120), source=source, owner=owner, due_date=due_date)


def _report(summary, headers, rows, items, warnings, reply):
    if len(rows) > 20000:
        raise ValueError('核對結果超過 20,000 列，請分批處理。未產生部分報告。')
    if sum(len(value) for row in rows for value in row) > 3000000:
        raise ValueError('欄名與明細合計超過 300 萬字，請縮短欄名或分批處理。未產生部分報告。')
    if len(items) > 100:
        warnings.append(f'共 {len(items)} 項建議待辦，只列前 100 項供勾選。其餘請見完整明細。')
    return dict(summary='\n'.join(summary + warnings), headers=headers, rows=rows,
                items=items[:100], warnings=warnings, reply='\n'.join(reply))


def analyze(kind, current, previous='', *, key='', metric='', threshold='', today=None):
    if not all(isinstance(v, str) for v in (current, previous, key, metric, threshold)):
        raise ValueError('請提供文字資料及欄名。')
    if not current.strip() or max(len(current), len(previous)) > 100000:
        raise ValueError('請提供本期內容，每份上限 100,000 字。')
    previous = previous if previous.strip() else ''
    if kind == 'table':
        with localcontext() as ctx:
            # Each value has at most 80 characters, including sign and point.
            ctx.prec = 180
            return _table(current, previous, key.strip(), metric.strip(), threshold.strip())
    if kind == 'meeting':
        day = taipei_today().isoformat() if today is None else today
        if not isinstance(day, str) or _date(day) != day or not day:
            raise ValueError('請提供有效的 YYYY-MM-DD 基準日。')
        return _meeting(current, previous, day)
    if kind == 'spec':
        return _spec(current, previous)
    raise ValueError('請選擇報表、會議或規格。')


def _read(text, label):
    if not text:
        return [], []
    header, rows = [], []
    lines = StringIO(text.lstrip('\ufeff'), newline='')
    first = next((line for line in lines if line.strip()), '')
    lines.seek(0)
    reader = csv.reader(lines, delimiter='\t' if '\t' in first else ',', strict=True)
    try:
        while True:
            number = reader.line_num + 1
            cells = next(reader, None)
            if cells is None:
                break
            if not cells or (len(cells) == 1 and not cells[0].strip()):
                continue
            if not header:
                header = [v.strip() for v in cells]
                if (len(header) < 2 or '' in header or len(header) != len(set(header))
                        or any(len(v) > 120 for v in header)):
                    raise ValueError(f'{label}首列請用 Tab 或逗號分隔至少兩個欄名，'
                                     '每欄限 120 字，不可空白或重複。')
            elif len(header) != len(cells):
                raise ValueError(f'{label}第 {number} 行有 {len(cells)} 欄，表頭為 {len(header)} 欄。'
                                 'CSV 中含逗號的值請用雙引號包住。')
            else:
                rows.append((f'{label}第 {number} 行', dict(zip(header, cells))))
    except csv.Error:
        raise ValueError(f'{label}第 {reader.line_num} 行附近的引號或分隔格式有誤。') from None
    if not header:
        raise ValueError(f'{label}找不到欄名。')
    return header, rows


_NUMBER = re.compile(r'([+-]?(?:(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]*)?|\.[0-9]+))'
                     r'\s*(%|％|元|件|公斤|公克|個|箱|台|片|kg|g|mm|cm|m|USD|TWD|NTD)?')


def _number(cell):
    match = _NUMBER.fullmatch(cell.strip()) if len(cell) <= 80 else None
    if match:
        return Decimal(match[1].replace(',', '')), (match[2] or '').replace('％', '%')
    return None


def _signed(value):
    return format(value, '+f') if value else '0'


def _table(current, previous, key, metric, threshold):
    columns, now = _read(current, '本期')
    old_columns, old = _read(previous, '前期')
    old_fields = set(old_columns)
    common = [c for c in columns if c in old_fields] if previous else columns
    if not common or (key and key not in common):
        raise ValueError('請填寫各期都有的主鍵欄名，並核對表頭。')
    key = key or common[0]
    if metric and (metric == key or metric not in common):
        raise ValueError('數值欄須為各期都有的欄名，且須與主鍵不同。')
    warnings, rows, items, followups = [], [], [], []
    data = now + old
    units = [c for c in dict.fromkeys(columns + old_columns)
             if c.casefold() in ('單位', '計量單位', '數量單位', '金額單位', '幣別', '幣種',
                                 '貨幣', 'unit', 'uom', 'currency', 'currency code')]
    if not metric:
        options = []
        unit_fields = set(units)
        for col in common:
            if col == key or col in unit_fields or re.search(r'編號|代碼|料號|序號|^id$', col, re.I):
                continue
            filled = [r[col] for _, r in data if r[col].strip()]
            if filled and sum(_number(v) is not None for v in filled) * 2 >= len(filled):
                options.append(col)
        if options:
            metric = options[0]
            if len(options) > 1:
                warnings.append(f'有 {len(options)} 個數值候選欄，自動採用「{metric}」。'
                                f'其他候選含「{_brief("、".join(options[1:]))}」，請確認。')
        else:
            warnings.append('未辨識出共同數值欄，僅逐欄核對文字。')
    cutoff = _number(threshold or '0')
    if not cutoff or cutoff[1] or cutoff[0] < 0 or (threshold and not metric):
        raise ValueError('請選擇數值欄，並填寫非負十進位門檻，不含單位。')
    limit = cutoff[0]
    summary = [f'以「{key}」核對本期 {len(now)} 筆' + (f'、前期 {len(old)} 筆。' if previous else '，未提供前期。')]
    added = sorted(set(columns) - old_fields) if previous else []
    removed = sorted(old_fields - set(columns))
    if previous:
        for name, fields in [('新增', added), ('移除', removed)]:
            if fields:
                warnings.append(f'{name} {len(fields)} 欄，含「{_brief("、".join(fields))}」。')
                rows.append([name + '欄位', '', '', '', '', '', '、'.join(fields), '表頭'])

    def index(records):
        result = defaultdict(list)
        for source, record in records:
            result[record[key].strip()].append((source, record))
        return result

    new_map, old_map = index(now), index(old)
    counts = Counter()
    sums = [defaultdict(list), defaultdict(list)]
    seen_units = set()
    largest = None

    def measure(record, period, notes):
        missing = [k for k, v in record.items() if not v.strip()]
        if missing:
            notes.append(period + '缺值「' + '、'.join(missing) + '」')
            counts['缺值'] += 1
        if not metric:
            return None
        parsed = _number(record[metric])
        if not parsed:
            if record[metric].strip():
                notes.append(period + '數值格式待確認')
                counts['無效'] += 1
            return None
        if any(not record.get(u, '').strip() for u in units):
            notes.append(period + '單位不明')
            counts['單位不明'] += 1
            return None
        value, suffix = parsed
        unit = (suffix,) + tuple(record[u].strip() for u in units)
        seen_units.add(unit)
        return value, unit

    for ident in dict.fromkeys(list(new_map) + list(old_map)):
        new_group, old_group = new_map.get(ident, []), old_map.get(ident, [])
        subtotal = bool(re.fullmatch(r'小計|合計|總計|總和|grand total|subtotal|total', ident, re.I))
        if not ident or subtotal or max(len(new_group), len(old_group)) > 1:
            reason = '疑似彙總列' if subtotal else ('重複主鍵' if ident else '缺主鍵')
            for group, i in [(old_group, 0), (new_group, 1)]:
                for source, record in group:
                    pair = ['', '']
                    pair[i] = record.get(metric, '')
                    notes = []
                    measure(record, source[:2], notes)
                    notes.extend(f'{c}「{v}」' for c, v in record.items() if c not in (key, metric))
                    rows.append([reason, ident, *pair, '', '待確認', '；'.join(notes), source])
                    counts[reason] += 1
            first_source = (new_group or old_group)[0][0]
            items.append(_item(f'核對{reason} {ident}', first_source))
            if len(followups) < 6:
                followups.append(f'• {reason} {_brief(ident)}（{first_source}）')
            continue
        source, a = old_group[0] if old_group else ('', {})
        location, b = new_group[0] if new_group else ('', {})
        source = '、'.join(filter(None, (source, location)))
        notes = []
        before = measure(a, '前期', notes) if a else None
        after = measure(b, '本期', notes) if b else None
        for i, parsed in enumerate((before, after)):
            if parsed:
                sums[i][parsed[1]].append(parsed[0])
        mark, delta = '', ''
        if before and after:
            if before[1] != after[1]:
                notes.append('單位不同，未相減')
            else:
                diff = after[0] - before[0]
                delta = _signed(diff)
                if diff and abs(diff) >= limit:
                    mark = '達門檻'
                    counts[mark] += 1
                    if largest is None or abs(diff) > largest[0]:
                        largest = (abs(diff), f'{_brief(ident)}（{source}）由 {a[metric]} 變為 {b[metric]}，差額 {delta}')
        needs_check = bool(notes)
        if needs_check:
            mark = '、'.join(filter(None, [mark, '待確認']))
        if a and b:
            changed = [c for c in common if a[c] != b[c]]
            status = '變更' if changed else '不變'
            notes.extend(f'{c}「{a[c]}」→「{b[c]}」' for c in changed if c != metric)
            notes.extend(f'新增欄 {c}「{b[c]}」' for c in added)
            notes.extend(f'移除欄 {c}「{a[c]}」' for c in removed)
        else:
            status = ('新增' if previous else '本期') if b else '移除'
            notes.extend(f'{c}「{v}」' for c, v in (a or b).items() if c not in (key, metric))
        counts[status] += 1
        if mark or status in ('新增', '移除'):
            if delta and '達門檻' in mark:
                action = f'{metric}差額 {delta}'
            elif status in ('新增', '移除'):
                action = f'{status}原因'
            else:
                action = '資料缺漏或格式'
            items.append(_item(f'核對 {ident} 的{action}', source))
            if len(followups) < 6:
                followups.append(f'• {_brief(ident)}｜{action}（{source}）')
        rows.append([status, ident, a.get(metric, ''), b.get(metric, ''), delta, mark, '；'.join(notes), source])

    if previous:
        summary.append('、'.join(f'{k} {counts[k]} 筆' for k in ('新增', '移除', '變更', '不變')) + '。')
    if counts['重複主鍵'] or counts['缺主鍵']:
        warnings.append(f'重複主鍵及其對應資料 {counts["重複主鍵"]} 筆，缺主鍵 {counts["缺主鍵"]} 筆，均排除配對及合計。')
    if counts['疑似彙總列']:
        warnings.append(f'已排除 {counts["疑似彙總列"]} 筆疑似彙總列，請核對原表。')
    if counts['單位不明']:
        warnings.append(f'有 {counts["單位不明"]} 筆缺少單位或幣別，已排除計算。')
    if counts['缺值'] or counts['無效']:
        warnings.append(f'含空欄 {counts["缺值"]} 筆，數值格式待確認 {counts["無效"]} 筆。缺漏或無效數值不補零。')
    if metric:
        rate = any('%' in u or '％' in u for u in seen_units) or bool(re.search(r'率|[%％]|單價|均價|占比|比例', metric))
        summary.append(f'數值欄「{metric}」。' + (f'同主鍵非零變動絕對值達 {limit:f} 的有 {counts["達門檻"]} 筆。' if previous else ''))
        if len(seen_units) > 1:
            warnings.append('含多種單位，僅逐筆比較同單位數字，不跨單位合計或排名。')
        elif seen_units:
            unit = next(iter(seen_units))
            if not rate:
                totals, parts = [], []
                for label, group in zip(('前期', '本期'), sums):
                    values = group.get(unit, [])
                    if values:
                        totals.append(sum(values))
                        parts.append(f'{label} {len(values)} 筆合計 {totals[-1]:f}')
                if len(totals) == 2:
                    parts.append(f'合計差額 {_signed(totals[1] - totals[0])}')
                if parts:
                    summary.append('有效數值' + ('（' + _brief('、'.join(filter(None, unit))) + '）' if any(unit) else '') +
                                   '，' + '，'.join(parts) + '。')
            if largest:
                summary.append(f'最大變動為 {largest[1]}。')
        elif data:
            warnings.append('沒有可計算的有效數值。')
        warnings.append('請確認數值的單位與口徑。' + ('比率或單價不加總。' if rate else '合計前請排除原表內的小計與總計。'))
    reply = ['各位好，', *summary, *warnings]
    if followups:
        reply.extend(['請協助核對以下項目' + ('（先列六項，其餘詳見明細）。' if len(items) > 6 else '。'),
                      *followups])
    reply.append('請回覆核對結果，如需更正請附上原始列號。謝謝。')
    report = _report(summary, ['狀態', key, '前期' + metric, '本期' + metric, '差額', '提醒', '欄位明細', '來源'],
                     rows, items, warnings, reply)
    # Machine-readable selection for later local comparisons. Never infer an
    # approved column from a translated header or the editable summary.
    report['selection'] = dict(key=key, metric=metric)
    return report


def _date(value):
    match = re.fullmatch(r'(\d{4})[-/年](\d{1,2})[-/月](\d{1,2})日?', value)
    if match:
        try:
            return date(*map(int, match.groups())).isoformat()
        except ValueError:
            pass
    return ''


_CATEGORIES = {
    '決議': ('決議', '決定', '結論', '共識', 'Decision'),
    '風險': ('風險', '阻礙', '阻塞', '問題', 'Risk'),
    '待辦': ('待辦事項', '待辦', '交辦事項', '交辦', '行動項目', '追蹤事項', '追蹤', '待處理', '進行中',
           'Action item', 'Action', 'TODO', '[ ]', '☐'),
    '已完成': ('已完成', '完成', '已結案', '結案', 'Done', '[x]', '☑'),
}
_LABELS = {name.casefold(): category for category, names in _CATEGORIES.items() for name in names}
_PREFIX = re.compile(r'^(?:【|\[)?(' + '|'.join(map(re.escape, _LABELS)) +
                     r')(?:】|\]|\s*[:：]|\s+|$)', re.I)
_FIELD = re.compile(r'(負責人|負責|承辦人|承辦|窗口|owner|期限|截止日|截止|到期日|交期|due)\s*[:：]', re.I)
_PIPE = re.compile(r'[｜|\t]')
_UNKNOWN = {'待確認', '未提供', '待定', '未定', '未指派', '無', '-', '？', '?', 'tbd', 'n/a'}


def _assignment(body):
    """Parse only explicit fields. Leave relative dates and ambiguous names to the reader."""
    title, owner, due = body, '', ''
    labels = list(_FIELD.finditer(body))
    if labels:
        title = body[:labels[0].start()].strip(' ，,；;｜|\t（(')
        for i, field in enumerate(labels):
            end = labels[i + 1].start() if i + 1 < len(labels) else len(body)
            value = body[field.end():end].strip(' ，,；;｜|\t）)（(')
            if field[1].casefold() in ('負責人', '負責', '承辦人', '承辦', '窗口', 'owner'):
                owner = value
            else:
                due = value
    elif _PIPE.search(body):
        parts = [v.strip() for v in _PIPE.split(body)]
        if len(parts) in (2, 3, 4):
            title = parts[0]
            if len(parts) == 2 and _date(parts[1]):
                due = parts[1]
            else:
                owner = parts[1]
                due = parts[2] if len(parts) > 2 else ''
    else:
        mention = re.search(r'(?:^|\s)@([^\s，,、]+)', body)
        deadline = re.search(r'(?:^|\s)(\d{4}[-/年]\d{1,2}[-/月]\d{1,2}日?)\s*$', body)
        if deadline:
            due = deadline[1]
            title = body[:deadline.start()].strip()
        if mention:
            owner = mention[1]
            title = title.replace('@' + owner, '', 1).strip()
    if owner.casefold() in _UNKNOWN or len(owner) > 100:
        owner = ''
    return title, owner, _date(due), due


def _entries(text, prefix):
    section = ''
    for index, raw in enumerate(text.splitlines(), 1):
        if not raw.strip():
            section = ''
            continue
        line = re.sub(r'^(?:[-*•●]|\d+[.、)）])\s*', '', raw.strip())
        match = _PREFIX.match(line)
        category = '備註'
        if match:
            category = _LABELS[match[1].casefold()]
            line = line[match.end():].lstrip(' ：:\t')
            section = category if not line else ''
            if not line:
                category = '標題'
        elif line.replace(' ', '').startswith(('事項｜負責人', '事項|負責人', '事項\t負責人',
                                                '工作｜負責人', '工作|負責人', '工作\t負責人')):
            category = '標題'
        elif section:
            category = section
        elif len(_PIPE.split(line)) in (3, 4) and '負責人' not in line:
            category = '待辦'
        elif _FIELD.search(line) and re.search(r'負責|承辦|owner', line, re.I):
            category = '待辦'
        if category == '待辦' and _PIPE.split(line)[-1].strip() in ('已完成', '完成', '結案', '已結案'):
            category = '已完成'
        if category in ('待辦', '已完成'):
            title, owner, due, original = _assignment(line)
        else:
            title, owner, due, original = line, '', '', ''
        yield category, title, owner, due, original, f'{prefix}第 {index} 行', raw


def _meeting(current, previous, today):
    rows, items, warnings, prompts = [], [], [], []
    counts = Counter()
    opened = defaultdict(list)
    for kind, title, owner, due, _, source, raw in _entries(previous, '前次'):
        if kind == '待辦':
            opened[title].append((source, owner, due, raw))
    entries = list(_entries(current, '本次'))
    occurrences = Counter(e[1] for e in entries if e[0] in ('待辦', '已完成'))
    highlights = []
    for kind, title, owner, due, original, source, raw in entries:
        counts[kind] += 1
        flags = []
        if kind in ('決議', '風險') and len(highlights) < 6:
            highlights.append(f'{kind}｜{_brief(title)}（{source}）')
        if kind in ('待辦', '已完成') and title and title in opened:
            if occurrences[title] == len(opened[title]) == 1:
                old_source, old_owner, old_due, _ = opened.pop(title)[0]
                flags.append(f'前次同名（{old_source}）')
                if owner != old_owner:
                    flags.append('原負責人 ' + (old_owner or '未提供'))
                if due != old_due:
                    flags.append('原期限 ' + (old_due or '未提供'))
            else:
                flags.append('同名多筆，請人工對照')
        if kind == '待辦':
            if not title:
                flags.append('缺事項')
            if not owner:
                flags.append('缺負責人')
                counts['缺負責人'] += 1
            if not due:
                flags.append('期限待確認' if original else '缺期限')
                counts['缺期限'] += 1
            elif due < today:
                flags.append('逾期')
                counts['逾期'] += 1
            elif due == today:
                flags.append('今日到期')
            if title:
                items.append(_item(title, source, owner, due))
            prompts.append(f'• {owner or "負責人待確認"}｜{_brief(title) or "事項待補"}｜'
                           f'{due or "期限待確認"}' + ('（逾期，請回覆新時程）' if due and due < today else ''))
        rows.append([kind, title, owner, due, '、'.join(flags), source, raw])
    for title, group in opened.items():
        for source, owner, due, raw in group:
            rows.append(['前次待辦', title, owner, due, '未能配對，進度待查', source, raw])
            counts['未配對'] += 1
            if title:
                items.append(_item(f'確認進度：{title}', source, owner))
            prompts.append(f'• 請確認前次「{_brief(title)}」的進度（{source}）。')
    summary = [f'截至 {today}，本次記錄有 {counts["決議"]} 項決議、{counts["風險"]} 項風險、'
               f'{counts["待辦"]} 項待辦、{counts["已完成"]} 項標示完成。',
               f'待辦中逾期 {counts["逾期"]} 項、缺負責人 {counts["缺負責人"]} 項、'
               f'期限未填或待確認 {counts["缺期限"]} 項。', *highlights]
    if previous:
        warnings.append(f'僅按唯一且相同的事項名稱比對。前次待辦有 {counts["未配對"]} 項未能配對，進度待確認。')
    if counts['備註']:
        warnings.append(f'另有 {counts["備註"]} 行未分類，請查閱明細確認是否含交辦。')
    if counts['決議'] + counts['風險'] > len(highlights):
        warnings.append('摘要僅列前六項決議與風險，其他請見明細。')
    if len(prompts) > 40:
        warnings.append('催辦草稿僅列前 40 項，其他請見明細。')
    reply = ['各位好，', f'請更新以下事項截至 {today} 的進度，並補充負責人、期限與需要的協助。'
             if prompts else '請協助核對本次會議紀錄，如有遺漏的交辦，請補充負責人及期限。',
             *prompts[:40], '謝謝。']
    return _report(summary, ['分類', '事項', '負責人', '期限', '追蹤', '來源', '原文'], rows, items, warnings, reply)


def _anchors(old, new):
    """Longest ordered subsequence of matching (line, occurrence) in O(n log n)."""
    locations = defaultdict(list)
    for i, line in enumerate(old):
        locations[line].append(i)
    occurrence = Counter()
    tails, endpoints, links = [], [], []
    for j, line in enumerate(new):
        rank = occurrence[line]
        occurrence[line] += 1
        if rank >= len(locations[line]):
            continue
        i = locations[line][rank]
        k = bisect_left(tails, i)
        links.append((i, j, endpoints[k - 1] if k else -1))
        if k == len(tails):
            tails.append(i)
            endpoints.append(len(links) - 1)
        else:
            tails[k] = i
            endpoints[k] = len(links) - 1
    result = [(len(old), len(new))]
    cursor = endpoints[-1] if endpoints else -1
    while cursor >= 0:
        i, j, cursor = links[cursor]
        result.append((i, j))
    return reversed(result)


def _aligned(old, new):
    a, b = 0, 0
    for end_a, end_b in _anchors(old, new):
        while a < end_a or b < end_b:
            left, right = a < end_a, b < end_b
            if left and right:
                first = re.match(r'([^:：]{1,80})[:：]', old[a])
                second = re.match(r'([^:：]{1,80})[:：]', new[b])
                if first and second and first[1].strip() != second[1].strip():
                    yield a, None
                    left = False
                    a += 1
            yield a if left else None, b if right else None
            a += int(left)
            b += int(right)
        if end_a < len(old):
            yield end_a, end_b
        a, b = end_a + 1, end_b + 1


_VALUES = re.compile(r'[+\-−]?\d+(?:[.,/:\-]\d+)*(?:[%％年月日天週時分秒])?')
_TIMING = re.compile(r'期限|交期|交付|生效|到期|截止|時程|工作日|\d{4}[-/年]\d{1,2}[-/月]\d{1,2}')


def _spec(current, previous):
    old, new = previous.splitlines(), current.splitlines()
    rows, items, warnings, highlights = [], [], [], []
    counts = Counter()
    for i, j in _aligned(old, new):
        a = old[i] if i is not None else ''
        b = new[j] if j is not None else ''
        if not previous:
            status = '本版'
        elif i is None:
            status = '新增'
        elif j is None:
            status = '刪除'
        else:
            status = '不變' if a == b else '修改'
        counts[status] += 1
        flags = []
        if status != '不變':
            if _VALUES.findall(a) != _VALUES.findall(b):
                flags.append('數字')
            if _TIMING.search(a) or _TIMING.search(b):
                flags.append('期限')
        source = '、'.join(v for v in (f'前版第 {i+1} 行' if i is not None else '',
                                      f'本版第 {j+1} 行' if j is not None else '') if v)
        if flags:
            counts['重點'] += 1
        if status != '不變' and (previous or flags) and (a.strip() or b.strip()):
            items.append(_item('確認規格' + status + '「' + (b or a) + '」', source))
            detail = f'「{_brief(a)}」改為「{_brief(b)}」' if status == '修改' else f'「{_brief(b or a)}」'
            highlights.append((not flags, f'{status}｜{detail}（{source}）'))
        rows.append([status, '、'.join(flags), a, b, source])
    focus = [line for _, line in sorted(highlights, key=lambda h: h[0])[:6]]
    if previous:
        summary = [f'前版 {len(old)} 行，本版 {len(new)} 行。' +
                   '、'.join(f'{k} {counts[k]} 行' for k in ('新增', '刪除', '修改', '不變')) +
                   f'。其中 {counts["重點"]} 項變動涉及數字或期限，請優先確認。']
        warnings.append('按相同行定位，區間內依序對照。移位、拆行或合併可能列為刪增或修改，需核對原文。')
    else:
        summary = [f'本版 {len(new)} 行，標出 {counts["重點"]} 行數字或期限。']
        warnings.append('未提供前版，僅盤點本版內容，無法判定變更。')
    if len(highlights) > len(focus):
        warnings.append('摘要與回覆僅列六項重點，其餘請見完整明細。')
    summary.extend(focus)
    reply = ['您好，', *summary, *warnings, '請確認上述內容及適用版本，並說明對驗收標準與交付時程的影響。謝謝。']
    return _report(summary, ['狀態', '關注項目', '前版原文', '本版原文', '來源'], rows, items, warnings, reply)
