"""Structured Wiki prices, kept separate from native tooltip estimates and quotes."""
from functools import lru_cache
import json
from pathlib import Path
import re
import unicodedata


CAVEAT = '图鉴基础值，不是本次报价、买家预算、真伪判断或可回收金额；品相、内装和交易修正都会改变实价。'
ALIASES = {'香烟': '一包海明威香烟', '海明威香烟': '一包海明威香烟', 'hemingway cigarettes': '一包海明威香烟',
           '牙膏': '一支牙膏', '厕纸': '一卷厕纸'}
INDEX_ID = 'price:index'


def normalized(name):
    return ' '.join(unicodedata.normalize('NFKC', name).casefold().split())


@lru_cache(maxsize=1)
def catalog():
    doc = json.loads((Path(__file__).resolve().parents[1] / 'reference' / 'item-prices.json').read_text(encoding='utf-8'))
    rows = {}
    names = {}
    for zh, en, value, line in doc['rows']:
        key = f'price:items-prices:L{line}'
        row = {'id': key, 'kind': 'base_price', 'title': f'{zh} · {en}', 'name': zh, 'english_name': en,
               'base_value': value, 'currency': 'credits', 'authority': 'wiki_base_value_not_live_quote',
               'source': doc['source'], 'line_start': line, 'line_end': line, 'references': [INDEX_ID],
               'body': f'正式版 {doc["game_version"]} 图鉴基础值：{value} 信用点。{CAVEAT}' +
                       (' 品系解放后，不育种子参考值4，可育种子8。' if zh == '营养果种子' else '')}
        rows[key] = row
        for label in (zh, en):
            names.setdefault(normalized(label), []).append(key)
    for alias, zh in ALIASES.items():
        names.setdefault(normalized(alias), names[normalized(zh)])
    return rows, names, doc['source']


def match(label):
    if not isinstance(label, str):
        return None
    rows, names, _ = catalog()
    q = normalized(label)
    ids = names.get(q, [])
    # Known rendered suffixes only; never strip arbitrary variants or infer capacity.
    if not ids and re.fullmatch(r'食品券\(\d+信用点\)', q):
        ids = names['食品券']
    if not ids and re.fullmatch(r'一包海明威香烟\s*\((赝品|正品)\)', q):
        ids = names[normalized('一包海明威香烟')]
    return rows[ids[0]] if len(set(ids)) == 1 else None


def price_fact(label):
    row = match(label)
    return {k: row[k] for k in ('base_value', 'authority')} | {'source_id': row['id']} if row else None


def lookup_price(kind, query, scope):
    if kind not in ('search', 'section'):
        return []
    rows, _, source = catalog()
    q = query.strip()
    if q == INDEX_ID or kind == 'search' and normalized(q) in ('价目表', '物品图鉴', '基础价格', '基础价目表'):
        return [{'id': INDEX_ID, 'kind': 'base_price_catalog', 'title': '正式版物品图鉴与基础价目表',
                 'source': source, 'authority': 'wiki_base_value_not_live_quote',
                 'body': f'收录 {len(rows)} 件商品（0 也是有效基础值）。lookup(scope="prices",query="物品名称")；支持中英文。{CAVEAT}'}]
    if q in rows:
        return [rows[q]]
    if kind == 'section':
        return []
    if scope == 'prices':
        q = re.sub(r'^(?:查价[：:\s]*|基础价[：:\s]+)|(?:的?基础价(?:格)?|的?价目表)$', '', q).strip()
    found = match(q)
    if found:
        return [found]
    if scope != 'prices' or len(normalized(q)) < 2:
        return []
    n = normalized(q)
    return [r for r in rows.values() if n in normalized(r['title'])][:4]
