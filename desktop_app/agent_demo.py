"""Deterministic exercise restricted to the disposable demo session."""
from decimal import Decimal
from .demo_login import DemoLoginSession

GOAL='整理 A 線試產週報，核對兩批良率、判斷是否達 98% 目標，列出待追蹤項目。'


def enable(session):
    if type(session.demo_session) is not DemoLoginSession or session.activation.status()['available']:
        raise ValueError('長任務示範只允許在隔離展示工作區執行。')
    session.workflows.exercise_goal=GOAL
    session.skills.wrapper.exercise_goal=GOAL


def report(role):
    batches=[('A01',500,493),('A02',300,288)]
    if role=='rag':
        return '【合成巡檢表】'+ '；'.join(f'{name} 投入 {total} 件，合格 {ok} 件' for name,total,ok in batches)
    total=sum(row[1] for row in batches)
    passed=sum(row[2] for row in batches)
    return (f'【離線示範】A 線試產週報\n合格 {passed} / {total} 件，加權良率 {Decimal(passed)/total:.3%}，未達 98% 目標。\n'
            + '、'.join(f'{name} 良率 {Decimal(ok)/size:.2%}' for name,size,ok in batches)
            + '。\n優先追蹤 A02 的 12 件不良品，補登不良類型後再判斷原因。\n來源為內建合成巡檢表，並未查詢公司資料。')
