"""One local source in, new documents out. No Office runtime, code or link resolution."""
import csv
from io import BytesIO, StringIO
from pathlib import Path
import re
from unicodedata import east_asian_width
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile


class OfficeFileError(ValueError):
    """Only fixed, user-facing messages cross the file boundary."""


_LIMIT = 3 * 1024 * 1024
_INVALID = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]')
_X = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
_W = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
_R = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
_P = 'http://schemas.openxmlformats.org/package/2006/relationships'
_C = 'http://schemas.openxmlformats.org/package/2006/content-types'
_MIME = 'application/vnd.openxmlformats-officedocument.'
_BAD = 'Office 檔案格式不完整或不支援，請另存為一般 XLSX、DOCX 或 UTF-8 純文字。'
_LONG = '轉換後超過 100,000 字，請分批匯入。'
_ACTIVE = '不支援巨集、嵌入物件、加密或外部連結。請使用不含這些項目的副本。'
_HEADINGS = ('主管摘要', '回覆草稿', '核對提醒', '核對明細')


def _check(condition, message=_BAD):
    if not condition:
        raise OfficeFileError(message)


def _tsv(rows):
    out = StringIO(newline='')
    writer = csv.writer(out, delimiter='\t', lineterminator='\r\n')
    for row in rows:
        writer.writerow(row)
        _check(out.tell() <= 100002, _LONG)
    return out.getvalue()[:-2]


def _check_format(suffix):
    _check(suffix in ('.csv', '.tsv', '.txt', '.md', '.xlsx', '.docx'),
           '請選擇 CSV、TSV、TXT、MD、XLSX 或 DOCX。')


def read_source(path: Path) -> dict:
    try:
        suffix = path.suffix.lower()
        _check_format(suffix)
        _check(not path.drive.startswith('\\\\') and not path.is_reserved()
               and ':' not in str(path)[len(path.drive):] and not path.is_symlink()
               and path.is_file(), '請選擇本機一般檔案。')
        with path.open('rb') as source:
            raw = source.read(_LIMIT + 1)
        return read_bytes(suffix, raw)
    except OfficeFileError:
        raise
    except (OSError, ValueError):
        raise OfficeFileError('無法讀取檔案，請確認檔案位置與權限。') from None


def read_bytes(suffix: str, raw: bytes) -> dict:
    """Parse one bounded snapshot without reopening a path."""
    try:
        _check_format(suffix)
        _check(len(raw) <= _LIMIT, '檔案超過 3 MiB，請分批匯入。')
        warnings = []
        table = suffix in ('.csv', '.tsv', '.xlsx')
        if suffix in ('.xlsx', '.docx'):
            parts = _parts(raw, warnings, table)
            text = (_excel if table else _word)(parts, warnings)
        else:
            text = raw.decode('utf-8-sig')
            if table:
                reader = csv.reader(StringIO(text, newline=''), strict=True,
                                    delimiter=',' if suffix == '.csv' else '\t')
                text = _tsv(reader)
        _check(len(text) <= 100000, _LONG)
        _check(text.strip() and not _INVALID.search(text), '沒有可讀資料或含不支援的控制字元。')
        return dict(kind='table' if table else 'text', text=text, warnings=warnings)
    except OfficeFileError:
        raise
    except UnicodeDecodeError:
        raise OfficeFileError('無法解碼檔案，請使用 UTF-8 編碼。') from None
    except csv.Error:
        raise OfficeFileError('請核對 CSV 或 TSV 的引號、欄位長度及分隔符號。') from None
    except Exception:
        # ZIP, codecs, filesystem and XML parsers may expose paths or input bytes.
        raise OfficeFileError('無法讀取檔案。請檢查權限、檔案格式及內容是否完整。') from None


class _DocumentTree(ET.TreeBuilder):
    """Limit nesting and expanded XML names independently of ZIP sizes."""
    depth = 0
    remaining = 400000

    def start_ns(self, prefix, uri):
        _check(len(uri or '') <= 512)

    def start(self, tag, attrs):
        self.depth += 1
        self.remaining -= 1
        _check(self.depth <= 128 and self.remaining >= 0 and len(attrs) <= 256
               and len(tag) <= 768, '文件結構過大，請拆分或另存純文字。')
        return super().start(tag, attrs)

    def end(self, tag):
        self.depth -= 1
        return super().end(tag)


def _xml(data):
    # Decode first so a UTF-16 declaration cannot bypass the DTD check. Parsing
    # Unicode also avoids handing the decoder choice back to the XML declaration.
    text = data.decode('utf-8-sig')
    _check('\x00' not in text and '<!DOCTYPE' not in text and '<!ENTITY' not in text
           and 'http://www.w3.org/2001/XInclude' not in text, _ACTIVE)
    _check(text.count('<') <= 650000, '文件結構過大，請拆分或另存純文字。')
    return ET.fromstring(text, parser=ET.XMLParser(target=_DocumentTree()))


def _parts(raw, warnings, table):
    parts = {}
    names = set()
    with ZipFile(BytesIO(raw)) as archive:
        files = archive.infolist()
        _check(len(files) <= 512 and sum(f.compress_size for f in files) <= len(raw)
               and sum(f.file_size for f in files) <= 20 * 1024**2,
               'Office 文件解壓後過大或項目過多，請先拆分。')
        for f in files:
            name = f.filename
            key = name.casefold()
            _check(name == f.orig_filename and key not in names
                   and not any(p in ('', '.', '..') for p in name.removesuffix('/').split('/'))
                   and not re.search(r'[\\:%\x00-\x1f]', name)
                   and (f.external_attr >> 16) & 0o170000 != 0o120000)
            names.add(key)
            _check(not f.flag_bits & 1 and f.compress_type in (ZIP_STORED, ZIP_DEFLATED)
                   and not key.endswith(('.bin', '.exe', '.dll', '.vba'))
                   and not any(s in key for s in ('vbaproject', '/activex/', '/embeddings/',
                                                  '/externallinks/', '/macrosheets/')), _ACTIVE)
            if f.is_dir():
                continue
            with archive.open(f) as member:
                data = member.read(f.file_size + 1)
            _check(len(data) == f.file_size)
            if key.endswith('.rels'):
                root = _xml(data)
                _check(root.tag == f'{{{_P}}}Relationships')
                for rel in root:
                    target = rel.get('Target', '')
                    _check(rel.get('TargetMode', 'Internal') == 'Internal'
                           and target and not target.startswith('//')
                           and not re.search(r'[:\\%]', target)
                           and not re.search('vba|oleobject|activex|externalLink|attachedTemplate',
                                             rel.get('Type', ''), re.I), _ACTIVE)
            parts[name] = data
    types = _xml(parts['[Content_Types].xml'])
    _check(types.tag == f'{{{_C}}}Types')
    main = 'xl/workbook.xml' if table else 'word/document.xml'
    mime = 'spreadsheetml.sheet.main' if table else 'wordprocessingml.document.main'
    for entry in types:
        _check(not re.search('macro|vba|activex|oleobject|encrypted', entry.get('ContentType', ''), re.I),
               _ACTIVE)
    _check([e.get('ContentType') for e in types if e.get('PartName') == '/' + main]
           == [_MIME + mime + '+xml'])
    _check([r.get('Target', '').removeprefix('/') for r in _xml(parts['_rels/.rels'])
            if r.get('Type') == _R + '/officeDocument'] == [main])
    if any('/media/' in key or '/drawings/' in key or '/charts/' in key for key in names):
        warnings.append('圖片、圖表與繪圖物件未轉成文字。')
    return parts


def _rich(node):
    value = ''.join(t.text or '' for t in node.findall(f'{{{_X}}}t')
                    + node.findall(f'{{{_X}}}r/{{{_X}}}t'))
    return re.sub(r'_x([0-9a-fA-F]{4})_', lambda m: chr(int(m[1], 16)), value)


def _cell(cell, strings, warnings):
    kind = cell.get('t', 'n')
    value = cell.findtext(f'{{{_X}}}v', '')
    if cell.find(f'{{{_X}}}f') is not None:
        _check(value, '有公式缺少快取值，請先在 Excel 核對結果，再貼成純值匯入。')
        note = '公式僅讀取檔案上次保存的快取值，可能過期，未重新計算。'
        if note not in warnings:
            warnings.append(note)
    if kind == 's':
        _check(re.fullmatch(r'[0-9]{1,7}', value) and int(value) < len(strings))
        return strings[int(value)]
    if kind == 'inlineStr':
        node = cell.find(f'{{{_X}}}is')
        return _rich(node) if node is not None else ''
    if kind == 'b':
        _check(value in ('0', '1'))
        return 'TRUE' if value == '1' else 'FALSE'
    _check(kind in ('n', 'str', 'd'), '工作表含錯誤值或不支援的儲存格，請先核對。')
    return value


def _sheet(root, strings, warnings):
    _check(root.tag == f'{{{_X}}}worksheet')

    def hidden(node, size):
        return (node.get('hidden', '0') not in ('0', 'false')
                or re.fullmatch(r'0+(?:\.0+)?', node.get(size, '')))

    _check(not any(hidden(col, 'width') for col in root.findall(f'{{{_X}}}cols/{{{_X}}}col'))
           and not any(hidden(row, 'ht') for row in root.findall(f'{{{_X}}}sheetData/{{{_X}}}row'))
           and not any(fmt.get('zeroHeight', '0') not in ('0', 'false')
                       for fmt in root.findall(f'{{{_X}}}sheetFormatPr')),
           '工作表含隱藏或篩掉的欄列。請將要核對的可見資料複製到新工作表再匯入。')
    rows, width, budget = [], 0, 100000
    previous = 0
    for row in root.findall(f'{{{_X}}}sheetData/{{{_X}}}row'):
        reference = row.get('r', str(previous + 1))
        _check(re.fullmatch('[1-9][0-9]{0,6}', reference))
        number = int(reference)
        _check(previous < number <= 1048576)
        previous = number
        values, col = [], 0
        for cell in row.findall(f'{{{_X}}}c'):
            if 'r' in cell.attrib:
                ref = re.fullmatch(r'([A-Z]{1,3})([1-9][0-9]{0,6})', cell.get('r'))
                _check(ref and int(ref[2]) == number)
                index = 0
                for letter in ref[1]:
                    index = index * 26 + ord(letter) - 64
                _check(index > col)
                col = index
            else:
                col += 1
            _check(col <= 16384)
            value = _cell(cell, strings, warnings)
            if value:
                # Bound shared-string expansion and sparse-to-dense conversion
                # before allocating missing cells, even with distant references.
                width = max(width, col)
                budget -= len(value)
                _check(budget >= (len(rows) + 1) * width - 1, _LONG)
                values.extend([''] * (col - len(values) - 1))
                values.append(value)
        if values:
            rows.append(values)
    if root.find(f'{{{_X}}}mergeCells') is not None:
        warnings.append('合併儲存格只保留實際有值的位置，請核對欄位。')
    return _tsv(row + [''] * (width - len(row)) for row in rows)


def _excel(parts, warnings):
    book = _xml(parts['xl/workbook.xml'])
    sheets = book.findall(f'{{{_X}}}sheets/{{{_X}}}sheet')
    rels = {}
    for rel in _xml(parts['xl/_rels/workbook.xml.rels']):
        _check(rel.get('Id') not in rels)
        rels[rel.get('Id')] = rel
    strings = []
    if 'xl/sharedStrings.xml' in parts:
        strings = [_rich(si) for si in _xml(parts['xl/sharedStrings.xml']).findall(f'{{{_X}}}si')]
    warnings.append('讀取原始儲存值，略過空白列。日期可能是序號，百分比、幣別、前導零與自訂格式可能與畫面不同。')
    visited = set()
    _check(len(sheets) <= len(parts))
    for i, sheet in enumerate(sheets, 1):
        if sheet.get('state', 'visible') != 'visible':
            continue
        rel = rels[sheet.get(f'{{{_R}}}id')]
        target = rel.get('Target')
        _check(rel.get('Type') == _R + '/worksheet'
               and re.fullmatch(r'(?:/xl/)?worksheets/[^/]+\.xml', target))
        name = target[1:] if target.startswith('/') else 'xl/' + target
        _check(name not in visited)
        visited.add(name)
        value = _sheet(_xml(parts[name]), strings, warnings)
        if value.strip():
            warnings.append(f'共 {len(sheets)} 張工作表，只讀取第 {i} 張（首張有資料的可見工作表），略過隱藏工作表。')
            return value
    raise OfficeFileError('找不到有資料的可見工作表。')


def _paragraph_text(node):
    pieces = []
    for part in node.iter():
        if part.tag == f'{{{_W}}}t':
            pieces.append(part.text or '')
        elif part.tag == f'{{{_W}}}tab':
            pieces.append('\t')
        elif part.tag in (f'{{{_W}}}br', f'{{{_W}}}cr'):
            pieces.append('\n')
    return ''.join(pieces)


def _word(parts, warnings):
    body = _xml(parts['word/document.xml']).find(f'{{{_W}}}body')
    _check(body is not None)
    warnings.append('只讀取 Word 正文與表格。頁首頁尾、註解、清單自動編號、分頁及版面未匯入。')
    blocked = {f'{{{_W}}}{name}' for name in ('del', 'ins', 'moveFrom', 'moveTo', 'altChunk',
               'vanish', 'txbxContent', 'sdt', 'instrText', 'fldSimple', 'object')}
    _check(not any(node.tag in blocked for node in body.iter()),
           '正文含追蹤修訂、隱藏文字、欄位或特殊物件，請核對後另存純文字。')
    lines = []
    for node in body:
        if node.tag == f'{{{_W}}}p':
            lines.append(_paragraph_text(node))
        elif node.tag == f'{{{_W}}}tbl':
            _check(node.find(f'.//{{{_W}}}tbl') is None, '不支援巢狀表格，請先拆開表格。')
            rows = []
            for row in node.findall(f'{{{_W}}}tr'):
                rows.append(['\n'.join(_paragraph_text(p) for p in cell.findall(f'{{{_W}}}p'))
                             for cell in row.findall(f'{{{_W}}}tc')])
            lines.append(_tsv(rows))
        else:
            _check(node.tag == f'{{{_W}}}sectPr')
    return '\n'.join(lines)


def _package(main, files):
    """Only static part names, content types and relationships from this module."""
    folder, filename = main.split('/')

    def relationships(entries):
        rels = ''.join(f'<Relationship Id="rId{i}" Type="{_R}/{kind}" Target="{target}"/>'
                       for i, (kind, target) in enumerate(entries, 1))
        return f'<Relationships xmlns="{_P}">{rels}</Relationships>'

    overrides = ''.join(f'<Override PartName="/{folder}/{path}" ContentType="{_MIME}{mime}+xml"/>'
                        for path, (_, mime, _) in files.items())
    types = (f'<Types xmlns="{_C}"><Default Extension="rels" '
             'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
             f'<Default Extension="xml" ContentType="application/xml"/>{overrides}</Types>')
    out = BytesIO()
    with ZipFile(out, 'w', ZIP_DEFLATED) as archive:
        archive.writestr('[Content_Types].xml', types)
        archive.writestr('_rels/.rels', relationships([('officeDocument', main)]))
        links = []
        for path, (kind, _, content) in files.items():
            archive.writestr(folder + '/' + path, content)
            if kind:
                links.append((kind, path))
        archive.writestr(f'{folder}/_rels/{filename}.rels', relationships(links))
    return out.getvalue()


def _validate(title, report, headers, rows):
    error = '明細格式有誤或資料過多，請分批處理或改用 Markdown。'
    _check(1 <= len(headers) <= 64 and len(rows) <= 20000
           and len(headers) * len(rows) <= 250000, error)
    budget = 3300000
    for row in [[title, report], headers, *rows]:
        for value in row:
            _check(isinstance(value, str) and not _INVALID.search(value), error)
            budget -= len(value)
        _check(budget >= 0, error)
    _check(all(len(row) == len(headers) for row in rows), error)


def _width(value):
    return sum(2 if east_asian_width(c) in ('W', 'F') else 1 for c in value)


def _column(number):
    result = ''
    while number:
        number, offset = divmod(number - 1, 26)
        result = chr(65 + offset) + result
    return result


def _styles():
    fonts = ''.join(f'<font>{bold}<sz val="{size}"/><color rgb="FF{color}"/>'
                    '<name val="Microsoft JhengHei"/></font>'
                    for bold, size, color in [('', 11, '18364A'), ('<b/>', 11, 'FFFFFF'),
                                              ('<b/>', 16, 'FFFFFF')])
    fills = ''.join(f'<fill><patternFill patternType="solid"><fgColor rgb="FF{color}"/>'
                    '<bgColor indexed="64"/></patternFill></fill>'
                    for color in ('12334A', '08766F', 'EDF6F7'))
    styles = ''.join(f'<xf numFmtId="49" fontId="{font}" fillId="{fill}" borderId="0" xfId="0" '
                     'applyFont="1" applyFill="1" applyNumberFormat="1" applyAlignment="1">'
                     '<alignment vertical="center" wrapText="1" indent="1"/></xf>'
                     for font, fill in [(0, 0), (2, 2), (1, 3), (0, 4)])
    return (f'<styleSheet xmlns="{_X}"><fonts count="3">{fonts}</fonts><fills count="5">'
            '<fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/>'
            f'</fill>{fills}</fills><borders count="1"><border/></borders>'
            '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/>'
            f'</cellStyleXfs><cellXfs count="4">{styles}</cellXfs><cellStyles count="1">'
            '<cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>')


def _worksheet(data, widths, detail):
    cols = ''.join(f'<col min="{n}" max="{n}" width="{w}" customWidth="1"/>'
                   for n, w in enumerate(widths, 1))
    out = StringIO()
    out.write(f'<worksheet xmlns="{_X}"><sheetViews><sheetView showGridLines="0" workbookViewId="0">'
              '<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/>'
              f'</sheetView></sheetViews><cols>{cols}</cols><sheetData>')
    for i, row in enumerate(data, 1):
        if detail:
            style = 2 if i == 1 else (3 if i % 2 else 0)
        else:
            style = 1 if i == 1 else (2 if row[0] in _HEADINGS else 0)
        lines = max(sum(1 + _width(s) // (w - 4) for s in v.split('\n')) for v, w in zip(row, widths))
        height = min(405, max(44 if style == 1 else 28, lines * 17 + 9))
        out.write(f'<row r="{i}" ht="{height}" customHeight="1">')
        for j, value in enumerate(row, 1):
            _check(len(value.encode('utf-16-le')) <= 65534 and value.count('\n') <= 253,
                   '單格超過 Excel 長度或換行限制，請改用 Word 或 Markdown。')
            # Excel decodes literal _xHHHH_ sequences. Escape their leading
            # underscores. Inline strings are never formula or number elements.
            literal = re.sub(r'_(?=x[0-9a-fA-F]{4}_)', '_x005F_', value)
            text = escape(literal).replace('\r', '&#13;')
            out.write(f'<c r="{_column(j)}{i}" s="{style}" t="inlineStr">'
                      f'<is><t xml:space="preserve">{text}</t></is></c>')
        out.write('</row>')
    out.write('</sheetData>')
    if detail:
        out.write(f'<autoFilter ref="A1:{_column(len(widths))}{len(data)}"/>')
    out.write('</worksheet>')
    return out.getvalue()


def xlsx(title: str, report: str, headers: list[str], rows: list[list[str]]) -> bytes:
    _validate(title, report, headers, rows)
    summary = [[title]]
    for line in report.replace('\r\n', '\n').replace('\r', '\n').split('\n'):
        summary.extend([line[i:i + 700]] for i in range(0, max(1, len(line)), 700))
    _check(len(summary) <= 50000, '摘要行數過多，請改用 Markdown。')
    details = [headers, *rows]
    widths = [min(52, max(16, max(_width(v) for v in column) + 6))
              for column in zip(*details[:201])]
    book = (f'<workbook xmlns="{_X}" xmlns:r="{_R}"><sheets>'
            '<sheet name="摘要" sheetId="1" r:id="rId1"/>'
            '<sheet name="明細" sheetId="2" r:id="rId2"/></sheets></workbook>')
    return _package('xl/workbook.xml', {
        'workbook.xml': ('', 'spreadsheetml.sheet.main', book),
        'worksheets/sheet1.xml': ('worksheet', 'spreadsheetml.worksheet', _worksheet(summary, [100], False)),
        'worksheets/sheet2.xml': ('worksheet', 'spreadsheetml.worksheet', _worksheet(details, widths, True)),
        'styles.xml': ('styles', 'spreadsheetml.styles', _styles()),
    })


def _p(text, *, size=22, color='18364A', bold=False, before=0, after=100, keep=False):
    runs = escape(text).replace('\r\n', '\n').replace('\r', '\n')
    for token, tag in [('\n', 'br'), ('\t', 'tab')]:
        runs = runs.replace(token, f'</w:t><w:{tag}/><w:t xml:space="preserve">')
    together = '<w:keepNext/>' if keep else ''
    weight = '<w:b/>' if bold else ''
    return (f'<w:p><w:pPr>{together}<w:spacing w:before="{before}" w:after="{after}" '
            'w:line="310" w:lineRule="auto"/></w:pPr><w:r><w:rPr><w:rFonts w:ascii="Calibri" '
            f'w:hAnsi="Calibri" w:eastAsia="微軟正黑體"/>{weight}<w:color w:val="{color}"/>'
            f'<w:sz w:val="{size}"/><w:lang w:val="en-US" w:eastAsia="zh-TW"/></w:rPr>'
            f'<w:t xml:space="preserve">{runs}</w:t></w:r></w:p>')


def _word_table(headers, rows, width):
    weights = [min(38, max(10, max(_width(v) for v in column)))
               for column in zip(headers, *rows[:100])]
    widths = [int(width * n / sum(weights)) for n in weights]
    grid = ''.join(f'<w:gridCol w:w="{w}"/>' for w in widths)
    out = StringIO()
    out.write(f'<w:tbl><w:tblPr><w:tblW w:w="{width}" w:type="dxa"/>'
              '<w:tblLayout w:type="fixed"/><w:tblCellMar><w:top w:w="60" w:type="dxa"/>'
              '<w:bottom w:w="60" w:type="dxa"/></w:tblCellMar></w:tblPr>'
              f'<w:tblGrid>{grid}</w:tblGrid>')
    for i, row in enumerate([headers, *rows]):
        out.write('<w:tr>')
        if not i:
            out.write('<w:trPr><w:tblHeader/></w:trPr>')
        fill = '12334A' if not i else ('EBF5F5' if i % 2 else 'FAFCFD')
        for w, value in zip(widths, row):
            out.write(f'<w:tc><w:tcPr><w:tcW w:w="{w}" w:type="dxa"/>'
                      f'<w:shd w:val="clear" w:fill="{fill}"/></w:tcPr>')
            out.write(_p(value, size=20, color='18364A' if i else 'FFFFFF', bold=not i, after=0))
            out.write('</w:tc>')
        out.write('</w:tr>')
    out.write('</w:tbl>')
    return out.getvalue()


def docx(title: str, report: str, headers: list[str], rows: list[list[str]]) -> bytes:
    _validate(title, report, headers, rows)
    _check(len(headers) <= 12 and len(rows) <= 2000 and len(headers) * len(rows) <= 12000
           and report.count('\n') <= 5000, '表格或段落過多，請改用 Excel 或 Markdown。')
    landscape = len(headers) > 5
    width, height = (16838, 11906) if landscape else (11906, 16838)
    orientation = 'landscape' if landscape else 'portrait'
    body = [_p(title, size=36, bold=True, after=240, keep=True)]
    for line in report.replace('\r\n', '\n').replace('\r', '\n').split('\n'):
        if line in _HEADINGS:
            body.append(_p(line, size=26, color='08766F', bold=True, before=150, keep=True))
        else:
            body.append(_p(line))
    body.append(_p('核對明細', size=26, color='08766F', bold=True, before=220, keep=True))
    body.append(_word_table(headers, rows, width - 2160))
    document = (f'<w:document xmlns:w="{_W}" xmlns:r="{_R}"><w:body>{"".join(body)}'
                '<w:sectPr><w:footerReference w:type="default" r:id="rId1"/>'
                f'<w:pgSz w:w="{width}" w:h="{height}" w:orient="{orientation}"/>'
                '<w:pgMar w:top="1080" w:right="1080" w:bottom="1080" w:left="1080" '
                'w:header="540" w:footer="540" w:gutter="0"/></w:sectPr></w:body></w:document>')
    footer = (f'<w:ftr xmlns:w="{_W}"><w:p><w:pPr><w:jc w:val="right"/></w:pPr>'
              '<w:r><w:t>第 </w:t></w:r><w:fldSimple w:instr="PAGE"><w:r><w:t>1</w:t></w:r>'
              '</w:fldSimple><w:r><w:t> 頁</w:t></w:r></w:p></w:ftr>')
    return _package('word/document.xml', {
        'document.xml': ('', 'wordprocessingml.document.main', document),
        'footer1.xml': ('footer', 'wordprocessingml.footer', footer),
    })
