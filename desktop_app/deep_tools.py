"""Explicit local previews for deep work. No model, task, or token creation."""
import copy
import re
from collections import Counter
from decimal import Decimal, localcontext

from .authentication import AuthorizedQueries
from .gateways import DemoQueries
from .query_schema import find_template, parameters as validate_parameters


def _profile(engine, profile_id):
    engine._ensure_open()
    profiles = engine._workflows.profiles
    binding = profiles.snapshot(profile_id)
    profiles.validate(binding)
    return binding


def _templates(engine, profile_id):
    """Use the application's own gateway, including its original login guard."""
    gateway = getattr(engine.query_runner, '__self__', None)
    if (gateway is None or engine.query_validator != gateway.validate
            or engine.query_catalog != gateway.catalog):
        return []
    authorized = isinstance(gateway, AuthorizedQueries)
    adapter = gateway.queries if authorized else gateway
    demo = profile_id == 'demo'
    if demo != isinstance(adapter, DemoQueries):
        return []
    if not demo and (not authorized or gateway.session.current().get('mode') != 'company'):
        return []
    templates = engine.query_catalog()
    result = []
    for item in templates:
        query_id = item['id']
        if (not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}', query_id)
                or query_id == 'unavailable' or demo != query_id.upper().startswith('DEMO')):
            continue
        result.append(find_template(templates, query_id))
    return result


def catalog(engine, profile_id):
    _profile(engine, profile_id)
    tools = [dict(id='numbers', name='本機數字合計與比較', enabled=True,
                  description='至少兩列，每列一或兩個十進位數字。不含標題、千分位或單位，最多 50,000 字。',
                  parameters={'values': {'label': '每行一筆，兩欄請用 Tab 或空格分開', 'type': 'textarea'}})]
    try:
        templates = _templates(engine, profile_id)
    except Exception:
        # Do not surface adapter errors, or present a partial or ambiguous catalog.
        templates = []
    if not templates:
        tools.append(dict(id='query:unavailable', name='公司查詢未啟用', enabled=False,
                          description='尚未接線、未以公司身分登入或沒有可用的核准查詢。', parameters={}))
    for item in templates:
        tools.append(dict(id='query:' + item['id'], name=item['name'], enabled=True,
                          description=('本機合成示範資料' if profile_id == 'demo' else '公司核准查詢')
                                      + '。只預覽筆數及數值合計，截斷時不產生摘要。',
                          parameters=copy.deepcopy(item['parameters'])))
    return tools


def _number(value):
    if type(value) not in (str, int):
        raise ValueError('只接受十進位數字。')
    text = str(value)
    if len(text) > 80 or not re.fullmatch(r'[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)', text):
        raise ValueError('每項請填 80 字以內的十進位數字，勿含千分位、單位或公式。')
    return Decimal(text)


def _preview(tool_id, source, count, totals, note=''):
    facts = {key: format(value, 'f') for key, value in totals.items()}
    lines = [f'共 {count} 筆。']
    lines.extend(f'{key} 合計 {value}' if key != '差額_B減A' else f'差額（B 合計減 A 合計）{value}'
                 for key, value in facts.items())
    if note:
        lines.append(note)
    return dict(tool_id=tool_id, source=source, summary='\n'.join(lines), numeric_totals=facts)


def _numbers(parameters):
    text = parameters.get('values')
    if set(parameters) != {'values'} or not isinstance(text, str) or len(text) > 50000:
        raise ValueError('請只提供 50,000 字以內的數字欄。')
    totals = {}
    count = 0
    for line in text.splitlines():
        if not line.strip() and '\t' not in line:
            continue
        cells = line.split('\t') if '\t' in line else line.split()
        if len(cells) not in (1, 2) or (count and len(cells) != len(totals)):
            raise ValueError('每列請填相同欄數，限一欄或兩欄。')
        for key, cell in zip('AB', cells):
            totals[key] = totals.get(key, Decimal(0)) + _number(cell.strip())
        count += 1
    if count < 2:
        raise ValueError('請至少提供兩列數字，避免以單筆明細當合計。')
    if 'B' in totals:
        totals['差額_B減A'] = totals['B'] - totals['A']
    return _preview('numbers', '本機輸入數字', count, totals)


def _aggregate(template, result, demo):
    """Only numeric columns declared by the trusted template may become facts."""
    query_id = template['id']
    rows = result['rows']
    if (result['query_ref']['id'] != query_id or not isinstance(rows, list)
            or type(result['row_count']) is not int or result['row_count'] != len(rows)
            or len(rows) > 1000 or result['truncated'] is not False):
        raise ValueError()
    columns = template.get('columns', [])
    names = [c['name'] for c in columns]
    if columns and (len(set(names)) != len(names) or
                    [(c['name'], c['type']) for c in columns] !=
                    [(c['name'], c['type']) for c in result['columns']]):
        raise ValueError()
    numeric = [c['name'] for c in columns if c['type'] in ('integer', 'decimal', 'number')]
    if len(numeric) > 12 or any(not re.fullmatch(r'\w{1,48}', key) for key in numeric):
        raise ValueError()
    totals = {}
    note = ''
    if not rows:
        note = '查無資料，無法計算合計。'
    elif len(rows) == 1 and not (demo and query_id == 'DEMO03'):
        note = '僅一筆，為避免顯示明細，省略合計。'
    elif not numeric:
        note = '目錄沒有宣告可加總的數值欄。'
    else:
        totals = dict.fromkeys(numeric, Decimal(0))
        for row in rows:
            if isinstance(row, list) and len(row) == len(names):
                row = dict(zip(names, row))
            if not isinstance(row, dict) or set(row) != set(names):
                raise ValueError()
            for key in numeric:
                totals[key] += _number(row[key])
    source = ('本機合成示範查詢 ' if demo else '公司核准查詢 ') + query_id
    return _preview('query:' + query_id, source, len(rows), totals, note)


def run_tool(engine, profile_id, tool_id, parameters):
    binding = _profile(engine, profile_id)
    if not isinstance(tool_id, str) or not isinstance(parameters, dict):
        raise ValueError('請選取工具並填寫條件。')
    # 80 whole + 80 fractional places, with room for all rows and a difference.
    with localcontext() as context:
        context.prec = 170
        if tool_id == 'numbers':
            return _numbers(parameters)
        if not tool_id.startswith('query:'):
            raise ValueError('不支援此工具。')
        query_id = tool_id[len('query:'):]
        try:
            template = find_template(_templates(engine, profile_id), query_id)
            values = validate_parameters(template, parameters, from_ui=True)
            engine._validate('query', {'query_id': query_id, 'parameters': values})
        except Exception:
            raise ValueError('查詢未接線、未獲核准或條件不符，請核對目錄與輸入。') from None
        engine._ensure_open()
        engine.binding_validator(binding)
        try:
            result = engine.query_runner(query_id, values)
            truncated = result.get('truncated') is True
            if not truncated:
                preview = _aggregate(template, result, profile_id == 'demo')
        except Exception:
            raise ValueError('核准查詢未完成或結果格式不符，未產生摘要。') from None
        if truncated:
            raise ValueError('查詢結果已截斷，請縮小範圍後重新執行。')
        engine._ensure_open()
        engine.binding_validator(binding)
        return preview


_ADVICE = {
    'needs_input': '先核對必要條件與可引用來源，缺少時列出具體待補事項。',
    'limit': '先交付最重要的結論與依據，縮短中間成果並預留覆核額度。',
    'no_progress': '逐輪指出新增依據或修正內容，沒有新資訊時停止重複動作。',
    'revision': '過去有工作多次退修。先列出驗收條件，再逐項核對初稿與證據。',
    'interrupted': '先分段整理可獨立核對的成果，保留已完成與尚缺項目。',
    'failed': '先用較小範圍核對輸入與輸出格式，再整合各段成果。',
}


def _category(prefix):
    code = re.split('[：:]', prefix or '', maxsplit=1)[0]
    if code == 'AGENT_NEEDS_INPUT':
        return 'needs_input'
    if code in {'AGENT_SUPPLEMENT_LIMIT', 'AGENT_ACTION_LIMIT', 'AGENT_REQUEST_LIMIT',
                'AGENT_TIME_LIMIT', 'AGENT_CONTEXT_LIMIT', 'AGENT_ROUND_LIMIT'}:
        return 'limit'
    if code == 'AGENT_NO_PROGRESS':
        return 'no_progress'
    if code == 'WORKFLOW_RECOVERY_REQUIRED':
        return 'interrupted'
    return None


def lessons(store, binding):
    """Count distinct jobs, never copy user text, errors or model replies."""
    pid, revision = binding.get('profile_id'), binding.get('revision')
    if not isinstance(pid, str) or not pid or type(revision) is not int or revision < 1:
        return []
    with store.connection() as db:
        rows = db.execute("""
            WITH recent AS (
                SELECT id, state, substr(error,1,40) AS prefix,
                       json_extract(payload,'$.workflow.agent.version') AS version FROM tasks
                WHERE kind='workflow' AND state IN ('succeeded','failed')
                  AND CASE WHEN json_valid(payload) THEN
                    json_extract(payload,'$.workflow.planner.profile_id')=?
                    AND json_type(payload,'$.workflow.planner.revision')='integer'
                    AND json_extract(payload,'$.workflow.planner.revision')=?
                    AND json_type(payload,'$.workflow.agent.version')='integer'
                    AND json_extract(payload,'$.workflow.agent.version') IN (1,2,3)
                  END
                ORDER BY rowid DESC LIMIT 100
            )
            SELECT r.id,r.state,r.prefix,s.state AS step_state,
                   CASE WHEN s.state='failed' THEN substr(s.error,1,40) END AS step_prefix,
                   CASE WHEN r.version=3 AND s.state='succeeded'
                       AND json_valid(s.input) AND json_valid(s.output) THEN
                       CASE WHEN json_extract(s.input,'$.definition.action')='assess'
                         AND json_extract(s.output,'$.decision.decision')='revise'
                         AND json_type(s.input,'$.definition.round')='integer'
                         THEN json_extract(s.input,'$.definition.round') END END AS revision_round
            FROM recent r LEFT JOIN workflow_steps s ON s.task_id=r.id
        """, (pid, revision)).fetchall()
    # Parallel step failures can have different causes. Count each category
    # once per job, even if the same error also appears on the parent task.
    jobs = {}
    for row in rows:
        failed, codes, rounds = jobs.setdefault(row['id'], (row['state'] == 'failed', set(), set()))
        if row['revision_round'] and row['revision_round'] > 0:
            rounds.add(row['revision_round'])
        if failed:
            for prefix in (row['prefix'], row['step_prefix']):
                code = _category(prefix)
                if code:
                    codes.add(code)
            if row['step_state'] == 'interrupted':
                codes.add('interrupted')
    counts = Counter()
    for failed, codes, rounds in jobs.values():
        if failed and not codes:
            codes.add('failed')
        if len(rounds) >= 2:
            codes.add('revision')
        counts.update(codes)
    return [dict(code=code, count=counts[code], advice=advice)
            for code, advice in _ADVICE.items() if counts[code]]
