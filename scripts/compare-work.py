"""Generate paired synthetic cases or compare existing observer records offline."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_support.work_comparison import cases, compare, strict_json


def load(path):
    if not path:
        return None
    try:
        with path.open('rb') as stream:
            data = stream.read(1024 * 1024 + 1)
        if len(data) <= 1024 * 1024:
            return strict_json(data.decode('utf-8-sig'))
    except (OSError, ValueError, RecursionError):
        return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('cases').add_argument('--output', type=Path)
    score = commands.add_parser('compare')
    score.add_argument('--qa', type=Path)
    score.add_argument('--codex', type=Path)
    options = parser.parse_args()
    if options.command == 'cases':
        report = cases()
        if options.output:
            try:
                with options.output.open('x', encoding='utf-8') as out:
                    json.dump(report, out, ensure_ascii=False, indent=2)
            except OSError:
                parser.error('Cannot create a new case file here.')
            return 0
    else:
        report = compare(load(options.qa), load(options.codex))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 2 if any(row.get('status') == 'not_comparable' for row in report.values()) else 0


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    sys.exit(main())
