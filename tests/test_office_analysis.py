"""Synthetic documents for the local office workflow."""
from decimal import localcontext
from unittest import TestCase

from desktop_app.local_work import validate_todo
from desktop_app.office_analysis import analyze


class OfficeAnalysisTests(TestCase):
    def test_table_precision_header_order_and_multiline_csv(self):
        old = '編號,金額,說明\n01,"1,234.111111111111111111111111111111",待驗\n02,10,移除'
        new = ('\ufeff金額,說明,編號\n1234.111111111111111111111111111112,"待驗,\n再驗",01\n'
               '20,新增,03')
        with localcontext() as ctx:
            ctx.prec = 4
            report = analyze('table', new, old, key='編號', metric='金額',
                             threshold='0.000000000000000000000000000001')
        changed, added, removed = report['rows']
        self.assertEqual(changed[:2], ['變更', '01'])
        self.assertEqual(changed[4:6], ['+0.000000000000000000000000000001', '達門檻'])
        self.assertIn('待驗,\n再驗', changed[6])
        self.assertEqual(added[0], '新增')
        self.assertIn('第 4 行', added[-1])
        self.assertEqual(removed[0], '移除')
        self.assertIn('合計差額 +10.000000000000000000000000000001', report['summary'])

    def test_table_exclusions_cannot_create_false_changes_or_zeroes(self):
        report = analyze('table', '品號\t數量\nA\t1\nA\t1\n\t8\nB\t\nC\t=1+1\nD\t4\n總計\t14',
                         '品號,數量\nA,10\nD,6', metric='數量', threshold='3')
        summary = report['summary']
        self.assertIn('重複主鍵及其對應資料 3 筆', summary)
        self.assertIn('缺主鍵 1 筆', summary)
        self.assertIn('疑似彙總列', summary)
        self.assertIn('數值格式待確認 1 筆', summary)
        self.assertIn('前期 1 筆合計 6，本期 1 筆合計 4，合計差額 -2', summary)
        self.assertFalse(any('達門檻' in row[5] for row in report['rows']))
        self.assertEqual([r[0] for r in report['rows'] if r[1] == 'A'], ['重複主鍵'] * 3)

    def test_units_rates_and_mixed_currency(self):
        report = analyze('table', 'ID,成本,幣別\na,12,USD\nb,22,TWD\nc,10,',
                         'ID,成本,幣別\na,12,TWD\nb,15,TWD\nc,10,USD')
        self.assertEqual([row[4] for row in report['rows']], ['', '+7', ''])
        self.assertIn('單位不同', report['rows'][0][6])
        self.assertIn('單位不明', report['rows'][2][6])
        self.assertNotIn('合計 34', report['summary'])
        rates = analyze('table', '名稱,良率\n甲,85%\n乙,99％', '名稱,良率\n甲,95%\n乙,99%')
        self.assertEqual(rates['rows'][0][4], '-10')
        self.assertIn('不加總', rates['summary'])

    def test_auto_choices_and_text_table_without_metric(self):
        single = analyze('table', '料號,數量,金額\nA,8,20\nB,4,10')
        self.assertIn('自動採用「數量」', single['summary'])
        self.assertIn('本期 2 筆合計 12', single['summary'])
        self.assertNotIn('差額', single['summary'])
        text = analyze('table', '編號,狀態,備註\na,通過,可出貨', '編號,狀態,階段\na,送驗,初審')
        self.assertIn('僅逐欄核對文字', text['summary'])
        self.assertEqual([row[0] for row in text['rows']], ['新增欄位', '移除欄位', '變更'])
        for value in ('送驗', '通過', '可出貨', '初審'):
            self.assertIn(value, text['rows'][2][6])

    def test_invalid_input_is_rejected_without_document_echo(self):
        for text, params in [('ID,ID\na,私人內容', {}), ('ID,值\na,私人內容,3', {}),
                             ('ID,值\na,"私人內容', {}), ('ID,值\na,私人內容', {'metric': '錯'}),
                             ('ID,值\na,私人內容', {'key': '錯'}), ('ID,值\na,2', {'threshold': '-1'}),
                             ('ID,值\na,2', {'threshold': '1e100000'}), ('\ufeff', {})]:
            with self.subTest(params=params), self.assertRaises(ValueError) as error:
                analyze('table', text, **params)
            self.assertNotIn('私人內容', str(error.exception))
        for text in (' ', '長' * 100001, 'a\n' * 20001):
            with self.assertRaises(ValueError):
                analyze('spec', text)

    def test_meeting_uses_explicit_dates_and_keeps_unclassified_lines(self):
        text = ('決議：如期出貨\n風險：備料延後\n待辦：確認庫存｜甲｜2027/1/2\n'
                '1. 交辦：安排驗收，負責人：小林，截止：2027-01-03\n'
                '- [ ] 補件 @小王 2027-01-04\n待辦：報告｜待定｜2027-02-29\n'
                '已完成：簽核｜小陳｜2026-01-01\n原文待整理')
        result = analyze('meeting', text, today='2027-01-03')
        self.assertEqual([i['due_date'] for i in result['items']],
                         ['2027-01-02', '2027-01-03', '2027-01-04', ''])
        self.assertEqual([i['owner'] for i in result['items']], ['甲', '小林', '小王', ''])
        self.assertIn('逾期 1 項', result['summary'])
        self.assertIn('缺負責人 1 項', result['summary'])
        self.assertIn('今日到期', result['rows'][3][4])
        self.assertNotIn('簽核', result['reply'])
        self.assertIn('期限待確認', result['reply'])
        self.assertEqual([row[-1] for row in result['rows']], text.splitlines())
        with self.assertRaises(ValueError):
            analyze('meeting', text, today='2027-02-29')

    def test_prior_meeting_needs_unique_match_never_closes_an_absent_item(self):
        previous = '待辦：試產｜甲｜2026-11-05\n待辦：出貨｜甲｜2027-01-01\n待辦：簽核｜甲｜2026-12-01'
        current = '已完成：試產\n待辦：出貨｜乙｜2027-01-08'
        result = analyze('meeting', current, previous, today='2026-12-29')
        self.assertIn('原負責人 甲', result['rows'][1][4])
        self.assertIn('原期限 2027-01-01', result['rows'][1][4])
        self.assertIn('進度待查', result['rows'][2][4])
        self.assertEqual([i['title'] for i in result['items']], ['出貨', '確認進度：簽核'])

    def test_spec_reports_modified_added_and_deleted_unmarked_text(self):
        old = '原始條款\n交期：2027-01-05\n刪除段\n附錄'
        new = '原始條款\n交期：2027-02-05\n附錄\n新段落'
        result = analyze('spec', new, old)
        self.assertEqual([r[0] for r in result['rows']], ['不變', '修改', '刪除', '不變', '新增'])
        self.assertIn('期限', result['rows'][1][1])
        self.assertIn('2027-01-05', result['reply'])
        self.assertIn('本版第 2 行', result['reply'])
        self.assertIn('未提供前版', analyze('spec', new)['summary'])

    def test_repeated_lines_preserve_both_versions_and_bound_suggestions(self):
        old = ('相同\n舊規格\n' * 4200) + '尾'
        new = ('相同\n新規格\n' * 4200) + ('長句' * 80)
        result = analyze('spec', new, old)
        self.assertEqual([r[2] for r in result['rows']], old.splitlines())
        self.assertEqual([r[3] for r in result['rows']], new.splitlines())
        self.assertEqual(len(result['items']), 100)
        self.assertIn('4201 項', result['warnings'][-1])
        for item in analyze('meeting', '待辦：' + '長句' * 80 + '｜甲｜2027-01-01')['items']:
            validate_todo(item['title'], item['source'], item['due_date'], 'todo')
