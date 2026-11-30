"""Bundled rules and local Wiki fallback; never accesses APIbridge."""
import sqlite3

from pawnshop_mcp.knowledge import Knowledge
from .field_knowledge import field_lookup

TOPICS = {
    'shift': ('日初盘点与生产', '水商 盘点 试纸 净水器 展柜 水瓶 容量', 'WATER-01 WATER-02'),
    'restock': ('补货与成本', '水贩 原水 批发 滤材 水瓶打印机 补给', 'WATER-02 WATER-03'),
    'trade': ('逐客成交与续装', '顾客 购买 出售 预算 原瓶 真空瓶 报价', 'WATER-03 WATER-04 WATER-06'),
    'night': ('清柜夜结与房租', '柜台 清洁 夜间服务 账单 房租 账本', 'WATER-05 BUY-04'),
    'buyout': ('营业许可与现金买断', '营业许可 现金买断 房东 房契 产权 结局', 'BUY-03 BUY-06'),
}


def view(row, size=1150):
    return {k:row.get(k) for k in ('id','card_id','title','heading','source','sha256','line_start','line_end')} | {
        'excerpt':row.get('body','')[:size], 'excerpt_truncated':len(row.get('body',''))>size,
        'authority':'community_wiki_not_live_state'}


def lookup_sources(settings, kind, query, topic):
    kb = Knowledge(settings.index)
    _, default_query, _ = TOPICS[topic]
    local = field_lookup(kind, query, topic)
    if kind == 'rules' or kind == 'section' and local:
        return {'sources':local}
    try:
        if kind == 'section':
            row = kb.get(query)
            return {'sources':[view(row,3500)] if row else []}
        return {'sources':(local+[view(r) for r in kb.search(query.strip() or default_query,5)])[:8]}
    except (ValueError,OSError,sqlite3.Error):
        return {'sources':local, 'knowledge_status':'field_pack_only' if local else 'unavailable'}
