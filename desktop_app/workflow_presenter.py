"""Read-only, compact presentation of a WorkflowService snapshot."""
import json


STEP_STATES = {
    'unapproved': ('○', '待批准'), 'queued': ('○', '等待執行'),
    'running': ('●', '處理中'), 'succeeded': ('✓', '已完成'),
    'failed': ('!', '需要處理'), 'blocked': ('—', '前置未完成'),
    'cancelled': ('—', '已取消'), 'interrupted': ('!', '執行已中斷'),
    'unknown': ('?', '尚無狀態紀錄'),
}


def step_rows(record, target):
    """Join declared steps and actual observations; never infer successful steps."""
    record = record or {}
    states = {row['step_id']: row for row in record.get('steps_status', [])}
    rows = []
    steps=record.get('steps', [])
    if (record.get('task') or {}).get('payload',{}).get('workflow',{}).get('agent',{}).get('version') in (2,3):
        steps=[dict(r['input']['definition'],title=r['input']['definition'].get('title') or '決定下一步')
               for r in record.get('steps_status',[]) if (r.get('input') or {}).get('definition')]
    for number, step in enumerate(steps, 1):
        observed = states.get(step['id'], {})
        fallback = 'unknown' if record.get('task') else 'cancelled' if record.get('state') == 'cancelled' else 'unapproved'
        state = observed.get('state', fallback)
        mark, label = STEP_STATES.get(state, ('?', str(state)))
        if step['kind'] == 'query':
            actor = '查詢工具 · ' + step.get('query_id', '')
        else:
            actor = target(step.get('binding'))
        rows.append(dict(id=step['id'], number=number, title=step['title'], actor=actor,
                         state=state, label=mark + ' ' + label, step=step, observed=observed))
    return rows


def detail_text(row, record):
    """Full, selectable original content; only list cells use compact summaries."""
    step, observed = row['step'], row['observed']
    titles = {s['id']: s['title'] for s in record.get('steps', [])}
    sources = [source + ' · ' + titles.get(source, source) for source in step.get('inputs', [])]
    lines = [f'{row["number"]:02d}  {row["title"]}', row['label'], '', '負責：' + row['actor'],
             '指定來源：' + ('、'.join(sources) or '本次需求'), '', '工作指示',
             step.get('instruction') or '依核准查詢模板取得資料。']
    if step['kind'] == 'query':
        lines += ['', '查詢條件', json.dumps(step.get('parameters', {}), ensure_ascii=False, indent=2),
                  '每次使用前一日' if step.get('date_mode') == 'previous_day' else '固定日期範圍']
    for heading, key in [('實際輸入', 'input'), ('完整輸出', 'output')]:
        value = observed.get(key)
        text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=2) if value is not None else '尚無紀錄'
        lines += ['', heading, text]
    if observed.get('error'):
        lines += ['', '需要處理', str(observed['error'])]
    return '\n'.join(lines)
