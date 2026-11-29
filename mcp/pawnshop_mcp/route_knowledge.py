"""Select reviewed Wiki sections for the dry-run route; retrieval cannot authorize a move."""
import re
from sqlite3 import Error as SQLiteError

# Pinned section IDs from the indexed mirror, with a content check to catch a
# stale line range after rebuilding against an edited mirror. No fuzzy substitution.
WATER_EVIDENCE = {
    'WATER-01': (('zh-hans/wiki/starting-traits:81-85', '管道畅通'),
                 ('zh-hans/wiki/water-merchant:36-51', '装在随附盒内')),
    'WATER-02': (('zh-hans/guides/water-purification:176-178', '提升到基础水纯度'),
                 ('zh-hans/guides/display-case-and-customers:31-45', '展示商品所吸引的预期买家'),
                 ('zh-hans/guides/water-purification:73-78', '下一份水样改用新试纸'),
                 ('zh-hans/wiki/bottles-and-containers:133-153', '开始打印流程')),
    'WATER-03': (('zh-hans/guides/water-purification:233-239', '准备处理一批水'),),
    'WATER-04': (('zh-hans/wiki/bottles-and-containers:15-27', '两件物品都要属于你'),),
    'WATER-05': (('zh-hans/guides/janitorial-service:50-63', '基础吸引力'),),
    'WATER-06': (('zh-hans/guides/customer-requests:18-20', '顾客的行为'),
                 ('zh-hans/guides/customer-requests:48-61', '实际付款最多到剩余预算'),
                 ('zh-hans/wiki/items-prices:71-98', '一卷厕纸'),
                 ('zh-hans/wiki/items-prices:224-261', '电子元件（普通）')),

}


def route_knowledge(index, card_ids):
    excerpts, missing = [], []
    for card_id in card_ids:
        for chunk_id, anchor in WATER_EVIDENCE.get(card_id,()):
            try:
                row = index.get(chunk_id)
            except (ValueError, SQLiteError):
                return {'status':'unavailable','reason':'wiki_index_missing_or_unreadable', 'excerpts':[]}
            if (not row or row.get('id') != chunk_id
                    or anchor not in (row.get('body') or '') or not row.get('source')
                    or not re.fullmatch(r'[0-9a-f]{64}', row.get('sha256') or '', re.I)):
                missing.append({'card_id':card_id,'chunk_id':chunk_id})
                continue
            excerpts.append({'card_id':card_id, **row})
    return {'status':'partial' if missing else 'retrieved', 'authority':'community_wiki_not_live_state',
            'excerpts':excerpts,'missing_sections':missing}
