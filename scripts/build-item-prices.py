"""Extract the offline Wiki's structured base-price table (never a live quote)."""
import argparse
import hashlib
import json
from pathlib import Path
import re


ROW = re.compile(r'^\| !\[\]\([^\n]+?\)\*\*([^*]+)\*\*\s*(.*?)\s*\|\s*([\d,]+)\s*\|\s*$')


def extract(path):
    data = path.read_bytes()
    rows = []
    for number, line in enumerate(data.decode('utf-8-sig').splitlines(), 1):
        match = ROW.fullmatch(line)
        if match:
            zh, en, value = match.groups()
            rows.append([zh, en.split(' [', 1)[0].strip(), int(value.replace(',', '')), number])
    if len(rows) != 270 or len({row[0] for row in rows}) != len(rows):
        raise ValueError('unexpected price table shape; check source version before replacing the catalog')
    return {'source': 'offline-wiki/zh-hans/wiki/items-prices.md', 'game_version': '1.0',
            'sha256': hashlib.sha256(data).hexdigest(), 'rows': rows}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('--output', type=Path, default=Path(__file__).resolve().parents[1] / 'pawnshop_skill_mcp' / 'reference' / 'item-prices.json')
    args = parser.parse_args()
    doc = extract(args.source)
    rows = doc.pop('rows')
    args.output.write_text(json.dumps(doc, ensure_ascii=False, indent=2)[:-2] + ',\n  "rows": [\n' +
                           ',\n'.join('    ' + json.dumps(row, ensure_ascii=False) for row in rows) + '\n  ]\n}\n', encoding='utf-8')
