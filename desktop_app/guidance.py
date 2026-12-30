"""Read-only, contextual page hints; never dispatches work or edits drafts."""
from .core import stamp

CHAPTERS = {
    'team':'設定 AI 助理',
    'activity': '我的排程與通知', 'todo': '我的待辦', 'chat': '對話與鍵盤', 'query': '查資料與匯出', 'work': 'Plan 與選項確認',
    'result': '將資料交給助理', 'schedule': '我的排程與通知',
    'notice': '我的排程與通知', 'settings': '設定 AI 助理', 'issue': '問題回報',
}


def work_hint(kind, record):
    if not record:
        return None
    state = record['state']
    if kind == 'plan':
        if state == 'ready' and record.get('expires_at', '9999') <= stamp():
            state = 'expired'
        return {
            'ready': '計畫尚未執行。\n到「計畫與任務」核對內容，再自行批准。',
            'expired': '計畫已過期，不能批准。\n請重新建立計畫並核對內容。',
            'executing': '計畫已批准，正在處理。\n可查看工作紀錄，不必重複送出。',
            'cancelled': '計畫已取消。\n如仍有需要，請重新建立計畫。',
            'succeeded': '此計畫已執行完成，不需再次批准。\n選取對應的工作紀錄查看結果。',
            'failed': '此計畫執行失敗。\n請查看對應工作紀錄的失敗原因。',
        }.get(state)
    return {
        'queued': '工作正在排隊，不必重複送出。\n可查看詳情，或按「取消工作」。',
        'running': '工作正在執行，不必重複送出。\n取消不保證遠端請求停止。',
        'succeeded': '工作已完成。\n查看結果並核對內容，再決定如何使用。',
        'failed': '工作未完成，請查看失敗原因。\n可前往「問題回報」保存紀錄。',
        'cancelled': '工作已取消。\n已送出的遠端請求仍可能繼續處理。',
    }.get(state)
