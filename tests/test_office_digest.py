"""Selected office snapshots, with no database, desktop or model access."""
from copy import deepcopy
from decimal import localcontext
from unittest import TestCase

from desktop_app.office_analysis import analyze
from desktop_app.office_digest import build_digest
from desktop_app.office_files import docx, xlsx


def digest(reports=(), todos=()):
    return build_digest(reports, todos, start='2026-12-21', end='2026-12-27', today='2026-12-29')


def report(kind, current, previous='', *, title='試產', stamp='2026-12-20T16:01:02+00:00', **params):
    result = analyze(kind, current, previous, today='2026-12-21', **params)
    result['reply'] = '私密信件'
    form = dict(kind=kind, title=title, current=current, previous=previous, **params)
    return dict(id='內部代號', title=title, kind=kind, created_at=stamp, form=form, result=result,
                path=r'C:\公司文件\資料.xlsx')


def todo(title, due='', owner='', state='todo'):
    return dict(id='內部代號', state=state, title=title, owner=owner, due_date=due,
                completed_at='2026-12-26T16:00:01Z' if state == 'done' else '',
                description='未選取的說明')


class OfficeDigestTests(TestCase):
    def test_heading_matches_selected_inclusive_dates(self):
        for end, expected in [('2026-12-01', '工作日報｜2026-12-01'),
                              ('2026-12-07', '工作週報｜2026-12-01 至 2026-12-07'),
                              ('2026-12-31', '工作彙整｜2026-12-01 至 2026-12-31')]:
            data = build_digest([], [todo('核對')], start='2026-12-01', end=end, today='2026-12-29')
            self.assertEqual(data['summary'].splitlines()[0], expected)

    def test_quantity_units_and_rates_keep_their_saved_meaning(self):
        quantity = report('table', 'ID,重量,單位\nA,10.001,公斤', 'ID,重量,單位\nA,10,公斤')
        rate = report('table', 'ID,良率\nA,98%', 'ID,良率\nA,96%')
        text = digest([quantity, rate])['summary']
        self.assertIn('重量', text)
        self.assertIn('有效數值（公斤）', text)
        self.assertIn('合計差額 +0.001', text)
        self.assertIn('良率', text)
        self.assertIn('由 96% 變為 98%', text)
        self.assertEqual(text.count('合計差額'), 1)

    def test_single_report_uses_saved_exact_numbers_never_raw_data_or_drafts(self):
        item = report('table', '料號,合格數,附註\n甲,265,私密內文\n乙,777,其他',
                      '料號,合格數,附註\n甲,320,私密內文\n乙,785,其他', threshold='20')
        before = deepcopy(item)
        data = digest([item])
        self.assertEqual(item, before)
        self.assertEqual(set(data), {'summary', 'headers', 'rows', 'warnings'})
        self.assertEqual(len(data['headers']), 6)
        self.assertEqual(len(data['rows']), 1)
        self.assertIn('2026-12-21 00:01:02', data['rows'][0][2])
        self.assertIn('達門檻 1 筆', data['summary'])
        for part in ('合計 1105', '合計 1042', '合計差額 -63', '差額 -55'):
            self.assertEqual(data['summary'].count(part), 1)
        for secret in ('私密內文', '公司文件', '內部代號', '私密信件', '未完成'):
            self.assertNotIn(secret, str(data))

    def test_same_title_has_unique_source_and_does_not_merge_units_or_periods(self):
        with localcontext() as ctx:
            ctx.prec = 4
            first = report('table', 'ID,成本\nA,1.000000000000000000000000000001USD',
                           'ID,成本\nA,1USD')
            later = report('table', 'ID,成本\nA,22TWD\nB,33USD', 'ID,成本\nA,10TWD\nB,11USD',
                           stamp='2026-12-20T16:01:03Z')
            data = digest([first, later])
        self.assertIn('合計差額 +0.000000000000000000000000000001', data['summary'])
        self.assertIn('含多種單位', data['summary'])
        self.assertEqual(data['summary'].count('合計差額'), 1)
        self.assertNotIn('合計 55', str(data))
        self.assertNotEqual(data['rows'][0][0], data['rows'][1][0])
        self.assertNotEqual(data['rows'][0][2], data['rows'][1][2])
        self.assertLess(data['summary'].index('報表 2'), data['summary'].index('報表 1'))

    def test_edited_summary_and_import_warning_are_independent_of_classifications(self):
        item = report('table', 'ID,件數,狀態\nA,100,\nB,200,好', 'ID,件數,狀態\nA,90,好\nB,200,好')
        item['result']['warnings'].append('公式快取可能過期，請先核對。')
        item['result']['summary'] = '新增 1 條產線，需核准人力。'
        data = digest([item])
        for part in ('達門檻 1 筆', '待確認 1 筆', '新增 1 條產線，需核准人力。'):
            self.assertIn(part, data['summary'])
        self.assertIn(item['result']['summary'], data['rows'][0][4])
        self.assertIn('公式快取可能過期', data['rows'][0][5])
        self.assertIn('公式快取可能過期', ' '.join(data['warnings']))
        self.assertNotIn('合計 300', data['summary'])

    def test_limited_sources_and_unmatched_meeting_are_not_proof_of_completion(self):
        meeting = report('meeting', '風險：包材交期未定\n備註內文\n已完成：不複製完成原文',
                         '待辦：前次私密事項｜甲｜2026-12-20')
        spec = report('spec', '規格原文：50 件')
        table = report('table', '代號,數量\n甲,20')
        data = digest([meeting, spec, table])
        for part in ('包材交期未定', '前次 1 項進度待查', '1 項標示完成', '僅本版 1 行', '未提供前期'):
            self.assertIn(part, data['summary'])
        self.assertIn('未提供前版', data['rows'][1][5])
        self.assertIn('未提供前期', data['rows'][2][5])
        for secret in ('前次私密事項', '備註內文', '不複製完成原文', '規格原文', '私密信件', '本期完成'):
            self.assertNotIn(secret, str(data))

    def test_current_open_and_period_done_are_distinct_and_taipei_local(self):
        tasks = [todo('補件', '2026-12-27', '林', 'ongoing'), todo('送樣', '2026-12-29', '唐'),
                 todo('補確認'), todo('已送審', '2026-12-23', '程', 'done')]
        data = digest(todos=tasks)
        for part in ('本期完成 1 項', '截至 2026-12-29', '3 項未完成', '逾期 1 項', '今日到期 1 項',
                     '1 項缺期限', '1 項缺負責人', '補件｜林', '送樣｜唐', '已送審'):
            self.assertIn(part, data['summary'])
        self.assertEqual(data['rows'][0][4], '進行中')
        self.assertIn('完成 2026-12-27 00:00:01', data['rows'][-1][2])
        self.assertEqual(data['rows'][-1][5], '')
        for secret in ('內部代號', '未選取的說明', '本期保存'):
            self.assertNotIn(secret, str(data))

    def test_combined_at_limits_and_long_summary_preserves_detail_and_exports(self):
        spec = report('spec', '規格原文：80 件', '規格原文：50 件')
        spec['result']['summary'] = '請核准' * 200 + '尾註'
        tasks = [todo(f'進度{i}', '2026-12-29', '周') for i in range(190)]
        tasks.extend(todo(f'送件{i}', state='done') for i in range(10))
        data = digest([spec] * 60, tasks)
        self.assertEqual(len(data['rows']), 260)
        self.assertEqual(len({row[0] for row in data['rows']}), 260)
        self.assertTrue(all(len(row) == len(data['headers']) for row in data['rows']))
        for part in ('最近 5 份', '節錄，詳見明細', '其餘 185 項', '另 7 項', '變動 1 行'):
            self.assertIn(part, data['summary'])
        self.assertNotIn('規格原文', str(data))
        self.assertTrue(data['rows'][59][4].endswith('尾註'))
        self.assertEqual(data['rows'][-1][1], '送件9')
        for export in (xlsx, docx):
            self.assertTrue(export('週報', data['summary'], data['headers'], data['rows']).startswith(b'PK'))

    def test_blank_summary_and_excel_capacity_never_silently_drop_data(self):
        item = report('table', 'ID,件數')
        item['result']['summary'] = ''
        data = digest([item])
        self.assertIn('未保存主管摘要', data['rows'][0][5])
        self.assertIn('沒有明細列', data['summary'])
        item['result']['summary'] = '📎' * 18000
        with self.assertRaisesRegex(ValueError, 'Excel'):
            digest([item])
