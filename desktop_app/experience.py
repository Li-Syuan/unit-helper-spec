"""Offline manual and license sections from bundled documents."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCUMENTS = [('使用手冊', 'USER-GUIDE.md'), ('資料使用與功能限制', 'DATA-USAGE.md'),
             ('第三方套件授權', 'THIRD-PARTY-NOTICES.md')]


def manual_sections():
    sections = []
    for label, filename in DOCUMENTS:
        try:
            content = (ROOT / 'docs' / filename).read_text(encoding='utf-8-sig')
        except OSError:
            sections.append((label, '文件無法讀取，請向維護者取得完整程式資料夾。'))
            continue
        current, lines = label, []
        for line in content.splitlines():
            if line.startswith('## '):
                if lines:
                    sections.append((current, '\n'.join(lines).strip()))
                current, lines = line[3:].strip(), []
            else:
                lines.append(line)
        if lines:
            sections.append((current, '\n'.join(lines).strip()))
    licenses = ROOT / 'docs' / 'licenses'
    if licenses.is_dir():
        for path in sorted(licenses.rglob('*')):
            if path.is_file() and path.suffix.lower() in ('.txt', '.md', ''):
                try:
                    body = path.read_text(encoding='utf-8-sig')
                except (OSError, UnicodeError):
                    continue
                sections.append(('授權 · ' + str(path.relative_to(licenses)), body))
    return sections
