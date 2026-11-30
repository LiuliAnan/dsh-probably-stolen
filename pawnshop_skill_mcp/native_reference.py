"""Static, non-authorizing help for the Skill MCP's public action kinds; never reads the game."""
from functools import lru_cache
import json
from pathlib import Path


@lru_cache(maxsize=1)
def contracts():
    file = Path(__file__).resolve().parent / 'reference' / 'native-actions.json'
    return json.loads(file.read_text(encoding='utf-8'))


REFERENCE = {
    'api:tools': {
        'title': '玩法工具：查资料、观察、进行单步',
        'body': 'lookup 只查资料，可在游戏未运行时用。observe 用本次测试档的一次性授权码领取租约，或用租约读取当前原版现场及单次票据；领取授权不改存档。act 仅执行最新观察列出的一项。若已有 next_observation 就直接用它；未知派发回执必须停，不重做。lookup 中的动作名和 API 映射都是说明，不是可派发票据。',
        'references': ['api:scope', 'api:evidence'],
    },
    'api:evidence': {
        'title': '原版接口证据：能观察不等于能执行',
        'body': 'items.detail 投影的是原版提示；外观（可疑变色等）、标签、估值和历史样本不是实测/原价。water_memory.available=true 表示同批历史仍可用；同一瓶只是移库或跨日且仍为 true 就复用，不重测。混合、续装和净化后不直接继承；仅原版仍认可的源瓶余量可保留历史并考虑舍入，分装接收瓶不继承。可见库存/槽位与 action_exposed 不是一回事。当前顾客单件实价：quote_state == native_single_quote 时读取数字 offer；等价证据为 price_evidence.state == current，金额字段是 price_evidence.current_native_price。预算、前柜估值、批发价及本访次旧价不是当前单件实价。APIbridge 的轻查询和心跳不是动作版本，底层 invoked 本身也不能证明业务完成。',
        'references': ['api:stage_for_quote', 'api:test_water_strip', 'api:scan_water', 'api:tools'],
    },
    'api:merchant-inspection': {
        'title': '进货估值、验真对质与普通还价',
        'body': 'lookup(scope=prices) 查图鉴基础值，现场 catalog_base_price 与单件现价分开。海明威香烟用真实放大镜验字母印刷、颜色、封条和商标；破损或缺失的封条对应防伪标问题。只选一处有可见证据的原因，别用包装盒问题替代颜色/封条；看似符合标准只代表已见特征。成功对质后标签可能变成赝品；无证据不得对质，仍可考虑普通议价。用当前折扣动作或对质后读原版反馈和同件新报价；顾客可能拒绝或离开，低价的赝品也可能卖不掉。',
        'references': ['price:index', 'api:inspect_merchandise', 'api:confront_seller', 'api:request_seller_discount'],
    },
    'api:scope': {
        'title': 'APIbridge 能力与本 Skill 暴露范围',
        'body': '本 Skill 的可操作范围是当前观察里的 option_id；action_help 解释同种动作的效果，可用 lookup 按 kind 查详情。原始 APIbridge 文档覆盖得更广：原版交易/抽屉/界面、生产/模组、定量工具、自动转运、特殊业务、文书与宿主/调试接口不是都可从本 Skill 写入。香烟只按已实测的可见异常开放原版对质；普通卖家折扣只接入已识别的买方压价百分比按钮（不含买家售价谈判、双方买卖面板或威胁勒索）。没有独立的任意改价、其他货类对质、精确定量投加、其它净水工具配方、化学或水培链、模组配置/自动转运、售水机升级按钮或按揭链路时，只能用可见替代或报告未接入，不得把接口名当作按钮，不调原始命令绕过。已投影的动作今天缺席也可能只是尚未就绪、没解锁或不在有效授权期。',
        'references': ['api:tools', 'api:evidence', 'guide-v1.2:index'],
    },
}


def action_help(kinds):
    """One short effect per currently visible kind, never a suggestion or new option."""
    table = contracts()
    return {kind: table[kind]['effect'] for kind in dict.fromkeys(kinds) if kind in table}


def lookup_native(kind, query):
    """Exact actions, exact documentation IDs, and documented lower-level names."""
    if kind not in ('section', 'search'):
        return []
    q = query.strip().casefold()
    if q in REFERENCE:
        return [{'id': q, 'kind': 'api_contract', **REFERENCE[q]}]
    table = contracts()
    action = q.removeprefix('api:')
    if action in table:
        found = [action]
    elif kind == 'search' and '.' in action:
        found = [name for name, row in table.items()
                 if action in row['bridge'].replace(' + ', ' / ').split(' / ')][:4]
    else:
        return []
    return [{'id': 'api:'+name, 'title': '原生动作 · '+name, 'kind': 'api_contract',
             'body': table[name]['effect'], 'conditions': [table[name]['limit']],
             'verification': table[name]['verification'], 'bridge_operation': table[name]['bridge'],
             'references': ['api:tools', 'api:evidence']}
            for name in found]
