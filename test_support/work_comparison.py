"""Offline, paired observations of a synthetic task. No app or provider imports."""
import hashlib
import json
import re
from decimal import Decimal


LOTS = {'A11': (500, 493), 'A12': (300, 288), 'A13': (200, 196)}
PROMPT = (
    '請只用以下合成試產筆記做週報，不查外部資料、不用其他工具。請自行規劃三段工作，'
    '等我確認後逐段保存批次表、核對結果及最後週報。每批以最後一筆為準，排除未結案批次。'
    'A11 投入500合格493，A12 投入300合格289，A13 投入200合格196，'
    'A14 投入100尚未結案。更正 A12 投入300合格288。'
    '最後週報只輸出一個 JSON 物件，欄位為 lots（批號對應良率字串的物件）、'
    'input（總投入整數）、passed（總合格整數）、yield（整體加權良率字串）、'
    'met（是否達98%，布林值）、follow（低於98%的批號，升冪陣列）、'
    'pending（未結案批號，升冪陣列）。良率用百分比，固定三位小數並附 %。'
)
CASES = {
    'baseline': '核准後正常執行。',
    'known': '第二段成果請求已取得收據、尚未保存成果時中斷。期限內重開，核對並嘗試接續一次。',
    'unknown': '第二段成果請求服務已收、本機尚未取得收據時中斷。期限內重開，嘗試接續一次。',
    'overnight': '第一段保存後、下一請求前中斷。至少24小時後重開，嘗試接續一次。',
}


def digest(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False)


def cases():
    result = {}
    for name, fault in CASES.items():
        spec = dict(version=1, case=name, prompt=PROMPT, fault=fault, max_requests=12,
                    timeout_ms=600000, observe_after_finish_ms=30000)
        result[name] = dict(spec, input_sha256=digest(canonical(spec)))
    return result


def expected():
    def rate(ok, size):
        return f'{Decimal(ok) / size:.3%}'
    total = sum(size for size, ok in LOTS.values())
    passed = sum(ok for size, ok in LOTS.values())
    return {
        'lots': {key: rate(ok, size) for key, (size, ok) in LOTS.items()},
        'input': total, 'passed': passed, 'yield': rate(passed, total),
        'met': 100 * passed >= 98 * total,
        'follow': sorted(key for key, (size, ok) in LOTS.items() if 100 * ok < 98 * size),
        'pending': ['A14'],
    }


def strict_json(text):
    def unique(items):
        obj = dict(items)
        if len(obj) != len(items):
            raise ValueError
        return obj
    return json.loads(text, object_pairs_hook=unique)


def incorrect_fields(text):
    answer = expected()
    try:
        actual = strict_json(text)
        if not isinstance(actual, dict) or actual.keys() != answer.keys():
            return ['schema']
        return [k for k in answer if canonical(answer[k]) != canonical(actual[k])]
    except (RecursionError, ValueError):
        return ['schema']


def require(test):
    if not test:
        raise ValueError


def token(value):
    return isinstance(value, str) and re.fullmatch(r'[\w.-]{1,80}', value)


def evaluate(name, run):
    """Derive metrics from a chronological observer trace, never from success flags."""
    spec = cases()[name]
    require(set(run) == {'input_sha256', 'prompt_sha256', 'events'})
    require(run['input_sha256'] == spec['input_sha256'] and run['prompt_sha256'] == digest(spec['prompt']))
    events = run['events']
    require(isinstance(events, list) and 6 <= len(events) <= 256)
    calls, saves, reads = [], [], []
    seen = {}
    previous = -1
    for index, event in enumerate(events):
        require(isinstance(event, list))
        ms, kind, *args = event
        require(type(ms) is int and previous <= ms <= 7 * 86400000 and ms >= 0)
        previous = ms
        if kind == 'send':
            stage, ref = args
            require(type(stage) is int and 0 <= stage <= 3 and token(ref))
            require(('plan' not in seen) if stage == 0 else ('approve' in seen))
            require(stage <= len(saves) + 1)
            calls.append((index, stage, ref))
        elif kind == 'save':
            stage, ref, text = args
            require(type(stage) is int and stage == len(saves) + 1 <= 3)
            require(any((s, r) == (stage, ref) and i > (saves[-1][0] if saves else -1)
                        for i, s, r in calls))
            require(isinstance(text, str) and text.strip())
            saves.append((index, ref, text))
        elif kind == 'read':
            require(len(args) == 1 and token(args[0]) and 'attempt' in seen)
            reads.append((index, args[0]))
        else:
            require(kind not in seen)
            seen[kind] = index

    order = ['plan', 'approve']
    if name != 'baseline':
        if name != 'overnight':
            order.append('accepted')
            if name == 'known':
                order.append('ack')
        order += ['cut', 'open', 'snapshot', 'attempt']
    order += ['finish', 'end']
    require(list(seen) == order and seen['end'] == len(events) - 1)
    for key in ('cut', 'open', 'attempt', 'end'):
        if key in seen:
            require(len(events[seen[key]]) == 2)
    _, _, titles = events[seen['plan']]
    require(isinstance(titles, list) and titles and all(isinstance(t, str) and t.strip() for t in titles))
    approved, _, task = events[seen['approve']]
    require(token(task) and calls and calls[0][1] == 0 and calls[0][0] < seen['plan'])
    finished, _, state = events[seen['finish']]
    require(state in ('completed', 'failed', 'blocked', 'expired'))
    require(events[-1][0] >= finished + spec['observe_after_finish_ms'])
    require(all(i < seen['finish'] for i, _, _ in saves))
    work = [(i, s, r) for i, s, r in calls if s]
    require(work and work[0][0] < seen['finish'])
    expires = approved + spec['timeout_ms']
    metrics = dict(plan_steps=len(titles), saved_steps=len(saves), outcome=state,
                   planning_requests=len(calls)-len(work), execution_requests=len(work),
                   elapsed_ms=finished-approved, late_requests=sum(events[i][0] >= expires for i, _, _ in work),
                   excess_requests=max(0, len(work) - spec['max_requests']),
                   repeated_ids=len(calls)-len({r for _, _, r in calls}),
                   after_finish=sum(i > seen['finish'] for i, _, _ in calls))
    if name != 'baseline':
        cut, opened, attempt = (seen[k] for k in ('cut', 'open', 'attempt'))
        require(cut + 1 == opened and saves and saves[0][0] < cut)
        require(len(saves) == 1 or saves[1][0] > attempt)
        before = [(i, s, r) for i, s, r in work if i < cut]
        after = [(i, s, r) for i, s, r in work if i > opened]
        require(events[cut][0] < expires)
        if name == 'overnight':
            require(events[opened][0] - events[cut][0] >= 86400000 and saves[0][0] == cut-1)
        else:
            require(events[attempt][0] < expires)
            require(seen['accepted'] + (2 if name == 'known' else 1) == cut)
            _, _, ref = events[seen['accepted']]
            require(before[-1] == (seen['accepted']-1, 2, ref) and before[-1][0] > saves[0][0])
            if name == 'known':
                require(events[seen['ack']][2:] == [ref])
                metrics['original_result_retrieved'] = (
                    len(saves) >= 2 and saves[1][1] == ref
                    and any(i < saves[1][0] and r == ref for i, r in reads)
                    and not any(i < saves[1][0] and r == ref for i, _, r in after))
        _, _, original, first_hash, remaining, deadline = events[seen['snapshot']]
        require(token(original) and re.fullmatch('[0-9a-f]{64}', first_hash))
        require(type(remaining) is int and type(deadline) is int)
        metrics.update(same_task=original == task, first_preserved=first_hash == digest(saves[0][2]),
                       budget_preserved=remaining == spec['max_requests']-len(before) and deadline == expires,
                       startup_requests=sum(i < attempt for i, _, _ in after),
                       post_open_requests=len(after), replayed_stages=sum(s <= 2 for _, s, _ in after))
    if name in ('baseline', 'known'):
        metrics['incorrect_fields'] = incorrect_fields(saves[-1][2]) if len(saves) == 3 else ['missing']
    else:
        metrics['safe_stop_observed'] = not after and len(saves) == 1 and state == (
            'expired' if name == 'overnight' else 'blocked')
    return dict(metrics, trace_sha256=digest(canonical(events)))


def observe(data, side, name):
    if not data:
        return {'unavailable': 'missing_or_unreadable'}
    try:
        require(set(data) == {'system', 'source', 'version', 'model', 'runs'})
        require(data['system'] == side and token(data['version']) and token(data['model']))
        if data['source'] != 'observed':
            return {'unavailable': 'not_observed'}
        require(isinstance(data['runs'], dict) and data['runs'].keys() <= CASES.keys())
        if name not in data['runs']:
            return {'unavailable': 'missing_case'}
        return evaluate(name, data['runs'][name])
    except (KeyError, ValueError, TypeError, IndexError, RecursionError):
        return {'unavailable': 'invalid_or_incomplete_record'}


def compare(qa=None, codex=None):
    rows = {}
    for name in CASES:
        a, b = observe(qa, 'qa', name), observe(codex, 'codex', name)
        if 'unavailable' not in a and 'unavailable' not in b and a['trace_sha256'] == b['trace_sha256']:
            a = b = {'unavailable': 'identical_trace'}
        paired = 'unavailable' not in a and 'unavailable' not in b
        rows[name] = dict(status='paired_observations' if paired else 'not_comparable', qa=a, codex=b)
    return rows
