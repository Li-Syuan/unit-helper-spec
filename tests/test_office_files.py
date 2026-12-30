"""Synthetic sources only. Check the ZIP and XML contracts separately from import."""
import csv
from io import BytesIO, StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile

from desktop_app.office_files import OfficeFileError, docx, read_source, xlsx


X = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
W = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
SHEET = 'xl/worksheets/sheet1.xml'
DETAIL = 'xl/worksheets/sheet2.xml'
BOOK = 'xl/workbook.xml'
HEADERS = ['編號', '內容']
ROWS = [['000035', '=1+1'], ['12345678901234567890', ' 甲\t乙\n"丙" <>& '],
        ['_x0020_', '@SUM(A1)'], ['+1', '-003']]


def _replace(payload, updates):
    with ZipFile(BytesIO(payload)) as archive:
        parts = {name: archive.read(name) for name in archive.namelist()}
    out = BytesIO()
    with ZipFile(out, 'w', ZIP_DEFLATED) as target:
        for name, value in {**parts, **updates}.items():
            target.writestr(name, value)
    return out.getvalue()


def _table(value):
    return list(csv.reader(StringIO(value, newline=''), delimiter='\t', strict=True))


def _worksheet(content):
    return f'<worksheet xmlns="{X}"><sheetData>{content}</sheetData></worksheet>'


class OfficeFilesTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.book = xlsx('測試 <&>', '主管摘要\n本期', HEADERS, ROWS)

    def load(self, suffix, data):
        path = self.folder / ('private-file-name' + suffix)
        path.write_bytes(data)
        result = read_source(path)
        self.assertEqual(path.read_bytes(), data)
        self.assertEqual(set(result), {'kind', 'text', 'warnings'})
        return result

    def test_delimited_round_trip_encoding_and_size(self):
        original = '編號,內容\r\n001,"甲,乙\t""丙""\r\n丁"\r\n'
        result = self.load('.CSV', original.encode('utf-8-sig'))
        self.assertEqual(result['kind'], 'table')
        self.assertEqual(_table(result['text']), [HEADERS, ['001', '甲,乙\t"丙"\r\n丁']])
        other = self.load('.tsv', result['text'].encode())
        self.assertEqual(other, result)
        self.assertEqual(self.load('.md', '## 說明'.encode('utf-8-sig'))['text'], '## 說明')
        self.assertEqual(len(self.load('.txt', b'a' * 100000)['text']), 100000)
        for suffix, raw in [('.csv', b'1,"bad'), ('.txt', b'a' * 100001), ('.md', b'\0'),
                            ('.txt', b'\xff'), ('.xlsm', self.book), ('.xlsx', b'a' * (3*1024**2 + 1))]:
            with self.subTest(suffix=suffix), self.assertRaises(OfficeFileError) as err:
                self.load(suffix, raw)
            self.assertNotIn('private-file-name', str(err.exception))

    def test_xlsx_precision_no_formula_and_first_visible_nonempty(self):
        with ZipFile(BytesIO(self.book)) as archive:
            self.assertIsNone(archive.testzip())
            sheet = ET.fromstring(archive.read(DETAIL))
            self.assertIsNone(sheet.find('.//{*}f'))
            self.assertTrue(all(cell.get('t') == 'inlineStr' for cell in sheet.iter(f'{{{X}}}c')))
            self.assertEqual(sheet.find('.//{*}pane').get('state'), 'frozen')
            self.assertEqual(sheet.find('{*}autoFilter').get('ref'), 'A1:B5')
            self.assertEqual(len(sheet.findall('{*}cols/{*}col')), 2)
            book = archive.read(BOOK).decode()
        for update in [{BOOK: book.replace('sheetId="1"', 'sheetId="1" state="veryHidden"')},
                       {SHEET: _worksheet('<row r="4"/>')}]:
            result = self.load('.xlsx', _replace(self.book, update))
            self.assertEqual(result['kind'], 'table')
            self.assertIn('第 2 張', ''.join(result['warnings']))
            self.assertEqual(_table(result['text']), [HEADERS, *ROWS])
        long = '中' * 45000
        summary = self.load('.xlsx', xlsx('測試', long, HEADERS, []))
        self.assertEqual(''.join(r[0] for r in _table(summary['text'])[1:]), long)
        with self.assertRaisesRegex(OfficeFileError, 'Markdown'):
            xlsx('測試', '內容', ['標題'], [['甲' * 32768]])

    def test_excel_sparse_shared_rich_text_and_formula_cache(self):
        sheet = _worksheet('<row r="2"><c r="A2" t="s"><v>0</v></c><c r="C2"><f>1+2</f>'
                           '<v>3.0000000000000001</v></c></row><row r="4"><c r="A4" t="b"><v>1</v></c></row>')
        shared = f'<sst xmlns="{X}"><si><r><t>零</t></r><r><t>件</t></r></si></sst>'
        result = self.load('.xlsx', _replace(self.book, {
            SHEET: sheet, 'xl/sharedStrings.xml': shared, 'xl/media/image1.png': b'image'}))
        self.assertEqual(_table(result['text']), [['零件', '', '3.0000000000000001'], ['TRUE', '', '']])
        for expected in ['快取', '圖片', '日期']:
            self.assertIn(expected, ''.join(result['warnings']))
        hidden = '<row hidden="1"><c><v>2</v></c></row>'
        for data in [hidden, '<row><c><f>1+1</f><v/></c></row>',
                     '<row><c t="s"><v>-1</v></c></row>', '<row><c r="A0"><v>1</v></c></row>',
                     '<row><c><v>5</v></c><c r="A1"><v>6</v></c></row>',
                     '<row><c t="e"><v>#DIV/0!</v></c></row>']:
            with self.subTest(data=data), self.assertRaises(OfficeFileError):
                self.load('.xlsx', _replace(self.book, {SHEET: _worksheet(data)}))
        with self.assertRaisesRegex(OfficeFileError, '隱藏'):
            self.load('.xlsx', _replace(self.book, {SHEET: sheet.replace(
                '<sheetData>', '<cols><col min="2" max="2" hidden="1"/></cols><sheetData>')}))

    def test_docx_body_in_order_repeated_header_and_page_number(self):
        payload = docx('規格 & 清單', '主管摘要\n第一段\n回覆草稿\n第二段', HEADERS, ROWS)
        with ZipFile(BytesIO(payload)) as archive:
            self.assertIsNone(archive.testzip())
            body = ET.fromstring(archive.read('word/document.xml'))
            self.assertIsNotNone(body.find('.//{*}trPr/{*}tblHeader'))
            footer = ET.fromstring(archive.read('word/footer1.xml'))
            self.assertEqual(footer.find('.//{*}fldSimple').get(f'{{{W}}}instr'), 'PAGE')
        result = self.load('.docx', payload)
        self.assertEqual(result['kind'], 'text')
        source, table = result['text'].split('核對明細\n')
        self.assertEqual(source, '規格 & 清單\n主管摘要\n第一段\n回覆草稿\n第二段\n')
        self.assertEqual(_table(table), [HEADERS, *ROWS])
        with self.assertRaisesRegex(OfficeFileError, 'Excel'):
            docx('試算', '明細', HEADERS, [['1', '2']] * 2001)

    def test_reject_unsafe_package_and_expansion(self):
        external = ('<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                    '<Relationship TargetMode="External" Target="https://private.invalid/"/></Relationships>')
        dtd = '<!DOCTYPE a [<!ENTITY x SYSTEM "file:///private">]><a>&x;</a>'
        for bad in [{'../private': b''}, {'xl/vbaProject.bin': b'bad'}, {'_rels/.rels': external},
                    {SHEET: dtd}, {SHEET: dtd.encode('utf-16')}, {'xl/other.xml': b' ' * (21*1024**2)},
                    {SHEET: _worksheet('<tag>' * 130 + '</tag>' * 130)},
                    {SHEET: _worksheet('<a xmlns="' + 'a' * 1024 + '"/>')},
                    {SHEET: _worksheet('<row><c t="s"><v>0</v></c></row>' * 10),
                     'xl/sharedStrings.xml': f'<sst xmlns="{X}"><si><t>{"x"*12000}</t></si></sst>'}]:
            with self.subTest(parts=list(bad)), self.assertRaises(OfficeFileError) as err:
                self.load('.xlsx', _replace(self.book, bad))
            self.assertNotIn('private', str(err.exception))

    def test_hidden_content_and_ambiguous_bindings(self):
        with ZipFile(BytesIO(self.book)) as archive:
            rels = archive.read('xl/_rels/workbook.xml.rels')
        for updates in [
            {SHEET: _worksheet('').replace('<sheetData>', '<sheetFormatPr zeroHeight="true"/><sheetData>')},
            {SHEET: _worksheet(''), 'xl/_rels/workbook.xml.rels': rels.replace(b'sheet2.xml', b'sheet1.xml')},
            {'xl/_rels/workbook.xml.rels': rels.replace(b'worksheets/sheet1.xml', b'../secret.xml')},
        ]:
            with self.subTest(parts=list(updates)), self.assertRaises(OfficeFileError):
                self.load('.xlsx', _replace(self.book, updates))
        payload = docx('標題', '主管摘要', HEADERS, [])
        with ZipFile(BytesIO(payload)) as archive:
            document = archive.read('word/document.xml')
        changed = document.replace(b'<w:rPr>', b'<w:rPr><w:vanish/>')
        with self.assertRaisesRegex(OfficeFileError, '隱藏'):
            self.load('.docx', _replace(payload, {'word/document.xml': changed}))
