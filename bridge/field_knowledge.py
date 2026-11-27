"""Curated page anchors and live-independent field rules; no game or model I/O."""
from functools import lru_cache
import json
from pathlib import Path
import re
import unicodedata


@lru_cache(maxsize=1)
def pack():
    return json.loads((Path(__file__).resolve().parents[1]/'reference'/'water-field.json').read_text(encoding='utf-8'))


def key(value):
    return re.sub(r'[^\w.:-]+','',unicodedata.normalize('NFKC',value).casefold())


def public(row):
    return {k:v for k,v in row.items() if k!='aliases'}


def field_lookup(kind, query, topic):
    data = pack()
    all_rows = [*data['cards'], *data['sources']]
    if kind=='section':
        return [public(r) for r in all_rows if r['id']==query.strip()]
    allowed = data['cards'] if kind=='rules' else all_rows
    query_key = key(query[:220])
    if not query_key:
        cards = [r for r in data['cards'] if r['topic']==topic]
        return [public(r) for r in cards[:4]]
    ranks=[]
    for index,row in enumerate(allowed):
        aliases=[key(a) for a in row['aliases']]
        score=max([0]+[len(a) for a in aliases if a==query_key or a in query_key or len(query_key)>=2 and query_key in a])
        if query_key==key(row['id']): score=100
        if score:
            ranks.append((score, row['kind']=='rule', row.get('topic')==topic, -index, row))
    return [public(t[-1]) for t in sorted(ranks,reverse=True)[:4]]
