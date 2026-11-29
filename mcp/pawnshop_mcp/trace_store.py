"""Read existing water-route audit evidence and opt-in MCP planning events."""
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from threading import RLock
from time import monotonic

STAMP = re.compile(r'\d{5,}-([a-z0-9_.-]+)\.json')
DAY = re.compile(r'day-([1-9]\d*)')
MAX_FILE = 2 * 1024 * 1024
MARKERS = {'00001-water-test-scope.json': 'water', '00001-mcp-trace-scope.json': 'mcp'}
OPS = {'shop.control': '店铺控制', 'trade.sell': '出售', 'trade.buy': '买入',
       'items.move': '移动物品', 'items.use': '使用物品', 'action.execute': '原版界面动作',
       'shop.ledger.start': '启动营业账本'}
SHOP_ACTIONS = {'open': '开店', 'close': '落闸', 'close_trade': '关闭谈判', 'open_trade': '打开谈判', 'dismiss': '送客'}
REASONS = {
    'counter_cleanup_requires_current_safe_empty_queue': '尚未满足空队列／柜台可操作条件',
    'water_counter_clear_effect_unverified': '回仓后未能核实两柜、钱包和展柜状态',
    'no_native_slot_for_full_requested_quantity': '没有可收纳整堆物品的仓位',
    'retail_move_has_no_native_slot_for_full_requested_quantity': '没有可收纳整堆物品的仓位',
    'incomplete_or_stale_projection': '现场快照不完整或已过期',
    'unverified_dispatch': '派发后的结果未核实',
    'effect_not_verified': '未观察到预期后态',
    'water_strip_kit_contents_not_fully_observed': '检测盒的在场内容不完整，不能判定试纸用光',
    'certified_water_volume_or_label_changed': '库存水的实测余量或标签与认证批次不同',
    'native_small_bottle_print_control_not_uniquely_available': '无法唯一确认小瓶打印按钮',
    'run_not_ready_or_identity_changed': '会话未就绪或存档身份发生变化',
}


def mapping(value):
    return value if isinstance(value, dict) else {}


def rows(value):
    return [x for x in value if isinstance(x, dict)] if isinstance(value, list) else []


def identity(value):
    fields = mapping(value)
    session, slot, run = (fields.get(k) for k in ('session_id', 'slot_id', 'run_id'))
    return (session, slot, run) if isinstance(session, str) and type(slot) is int and isinstance(run, str) and session and run else None


def key(value):
    return sha256(value.encode('utf-8')).hexdigest()[:24]


def stamp(nanoseconds):
    return datetime.fromtimestamp(nanoseconds / 1e9, timezone.utc).isoformat(timespec='milliseconds')


def operation(op, args):
    args = mapping(args)
    if op == 'shop.control' and args.get('action') in SHOP_ACTIONS:
        return SHOP_ACTIONS[args['action']]
    attr = args.get('action_id') if op == 'action.execute' else None
    return OPS.get(op, op or '原版动作') + (f' · {attr}' if attr else '')


def reason_text(raw):
    return (REASONS.get(str(raw).partition(':')[0], '未能通过检查') + f'：{raw}') if raw else '未提供原因'


def describe(name, data):
    """Return (kind, title, detail, status); evidence stays separate."""
    if name == 'water-test-scope':
        selected = mapping(mapping(data.get('creation_receipt')).get('data'))
        return 'session', '绑定专用水商测试档', selected.get('name', '已记录原版建档回执'), 'info'
    if name == 'water-test-summary':
        passed = (data.get('shifts_reconciled') is True and
                  set(data.get('required_origins', [])) <= set(data.get('sold_origins', [])))
        cleared = data.get('counter_cleanup_verified')
        if cleared is None:
            shifts = rows(data.get('day_results'))
            cleared = bool(shifts) and all(mapping(x.get('counter_cleanup')).get('status') == 'verified' for x in shifts)
        rent = rows(data.get('verified_rent_payments'))
        ok = passed and cleared is True and (data.get('rent_required') is not True or len(rent)==1)
        rent_note = '首期租金已对账；' if len(rent)==1 else ''
        return 'session', '水商验收结束', ('销售、清柜及夜结均有记录；' + rent_note + '不代表持续盈利。' if ok else '部分验收项未通过，查看本日结果。'), 'verified' if ok else 'warning'
    if name == 'result':
        if data.get('status') != 'shift_verified':
            return 'result', '停在待复核', reason_text(data.get('reason')), 'warning'
        return 'result', f'第 {data.get("day_before", "?")} 天夜结已对账', f'夜费 {data.get("night_ui_total", "—")} · 次晨现金 {data.get("cash_after", "—")}', 'verified'
    if name == 'dispatch-intent':
        return 'action', f'准备 · {operation(data.get("operation"), data.get("args"))}', '已保存派发意图；不证明原版已接收。', 'pending'
    if name == 'dispatch-receipt':
        req, result = mapping(data.get('request')), mapping(data.get('data'))
        status = data.get('status')
        title = operation(data.get('operation', req.get('operation')), req.get('args'))
        return 'receipt', f'回执 · {title}', f'原版状态：{status or "未知"}' + (f' · {result["error"]}' if result.get('error') else ''), ('pending' if status in ('invoked', 'completed', 'accepted') else 'warning')
    if name == 'dispatch-effect':
        return 'effect', '原版效果已核实', str(data.get('operation') or '见同请求相关事件'), 'verified' if data.get('observed') is True else 'warning'
    if name in {'water-customer-visit','water-customer-assessment','water-customer-outcome','water-customer-exit'}:
        person = data.get('customer_name') or data.get('customer_id') or '未识别访客'
        if name=='water-customer-visit':
            return 'decision', f'来客 · {person}', '等待原版需求、报价或对话选项。', 'info'
        if name=='water-customer-exit':
            return 'result', f'来客已离场 · {person}', '不再是当前客人；离场本身不等于成交。', 'info'
        if name=='water-customer-outcome':
            outcome = data.get('outcome')
            note = {'dismiss_verified':'原版送客结果已核实。','choice_verified':'原版选项后态已核实。'}.get(outcome)
            return 'result', f'响应结果 · {person}', note or reason_text(data.get('reason')), 'verified' if note else 'warning'
        op = {'dismiss_without_trade':'不交易并送客','hold_customer_bottle':'暂不处理客瓶','verify_rent_choice':'核租金选项',
              'decline_committee':'拒绝入会','review_choice':'复核未知选项','stage_one_verified_bottle':'准备一瓶合格水',
              'submit_sale':'按当前报价提交出售','return_bottle_to_stock':'撤单回仓','inspect_vendor_offers':'核水贩库存/报价',
              'evaluate_water_order':'优先评估水单','no_sale':'不卖','no_purchase':'不收',
              'stage_one_staple':'摆一件杂货试报','submit_staple_sale':'提交杂货出售',
              'return_staple_to_stock':'撤下杂货回仓','inspect_staple_offers':'检查可试收的杂货',
              'submit_staple_purchase':'提交杂货买入','return_staple_to_customer':'把报价品退回前柜',
              'water_supply_acquired':'水货已购入','skip_discolored_water_without_strip':'颜色可疑，不买、不耗试纸'}
        why = {'no_verified_water_in_stock':'合格水库存为零','paid_water_probes_disabled':'本轮不启用付费采购',
               'suspected_overlabel':'原版液体颜色与标称不符的线索，并非实测',
               'discolored':'原版液体颜色偏深或泛红，并非实测',
               'no_current_water_request_evidence':'没有可确认的水需求','no_current_native_budget':'没有当前可用预算',
               'verified_stock_does_not_match_grade':'合格库存档位不匹配',
               'native_quote_and_grade_verified':'品相、报价与预算匹配',
               'direct_customer_owned_refill_unavailable':'原版不支持直接灌未拥有的瓶',
               'prioritize_current_water_demand':'本客有购水需求',
               'no_matching_safe_stock_within_budget':'没有匹配且预算可覆盖的安全库存',
               'no_whitelisted_single_unit':'台面没有白名单内的单件商品',
               'inventory_or_cash_caps_block_purchase':'库存、保租余额或周转上限不允许采购',
               'no_complete_operable_supplier_counter':'未看到可操作的完整供货台面',
               'customer_left_before_supply_inspection':'还没检查供货台面就已离场',
               'visible_stock_matches_or_unrestricted_quote_probe':'可见匹配库存或允许单件探价',
               'native_offer_covers_floor':'报价够预算且覆盖售价下限',
               'native_quote_budget_margin_or_match_failed':'现场报价、预算、毛利或品类未通过',
               'working_capital_candidate_requires_native_quote':'有候选，先核原版报价',
               'native_offer_within_working_capital_limits':'实际报价不超周转上限',
               'native_quote_or_limit_failed':'报价、拒收或周转约束未通过',
               'dialogue_completed_no_trade_required':'剧情对话已完成，无买卖要求',
               'information_purchase_not_in_working_capital_scope':'信息不在周转试收范围',
               'no_verified_barter_valuation_or_exchange_policy':'无法验证易货的估值和交换条件'}
        facts = [op.get(data.get('operation'), str(data.get('operation') or '暂不操作')),
                 why.get(data.get('reason'),str(data.get('reason') or ''))]
        side = {'customer_buys':'顾客买／店卖','customer_sells':'顾客卖／店买'}.get(data.get('direction'))
        if side:
            facts.insert(0,side)
        if data.get('label'):
            facts.append(str(data['label']))
        if rows(data.get('visible_offers')):
            facts.append('前柜 '+ '、'.join(f'{x.get("label")} ×{x.get("count")}' for x in rows(data['visible_offers'])))
        visual = mapping(data.get('water_appearance'))
        if visual.get('available') is True:
            facts.append(f'液体色 {visual.get("tint_rgb") or "—"}／标称 {visual.get("declared_label") or "未知"}')
        if data.get('minimum_grade'):
            facts.append('要求 '+data['minimum_grade'])
        if data.get('interests'):
            facts.append('兴趣 '+ '、'.join(data['interests']))
        if data.get('restrictions'):
            facts.append('限制 '+ '、'.join(data['restrictions']))
        for field, label in (('native_budget','预算'),('quote','报价'),('offer','报价'),('purchase_limit','采购上限'),
                             ('minimum_price','售价下限'),('reserved_cash','现金预留')):
            if type(data.get(field)) is int: facts.append(f'{label} {data[field]}')
        return 'decision', f'需求分析 · {person}', ' · '.join(f for f in facts if f), 'info'
    if name == 'water-customer-bottles':
        c = rows(data.get('candidates'))
        bottle = '、'.join(f'{x.get("measured_ml") if x.get("measured_ml") is not None else "?"}/{x.get("capacity_ml") or "?"} mL' for x in c)
        held = data.get('sale_path') == 'held_for_refill_review'
        path = '跳过本单，保留店里瓶和水。' if held else '进入整瓶报价检查；不是客瓶续装。'
        denied = any(mapping(x.get('native_target_observation')).get('native_can') is False for x in c)
        return 'decision', 'WATER-04 · 客瓶检查', f'{bottle} · {"原版判定不能直接倒入客瓶。" if denied else "未证明可给客瓶续装。"}{path}', 'warning' if held else 'info'
    if name == 'water-sale-decision':
        accepted = data.get('accepted') is True
        refusal = data.get('refusal')
        return 'decision', '检查本单报价', f'报价 {data.get("offer", "—")} · 预算 {data.get("budget", "—")} · {"允许尝试出售" if accepted else "不派发出售"}' + (f' · {refusal}' if refusal else ''), 'info' if accepted else 'warning'
    if name in {'water-staple-sell-verified','water-staple-buy-verified'}:
        tx = mapping(data.get('transaction'))
        buy = name=='water-staple-buy-verified'
        goods = rows(tx.get('goods'))
        label = goods[0].get('label','商品') if goods else '商品'
        margin = data.get('realized_resale_margin')
        details = f'{label} · {"−" if buy else "+"}{tx.get("price","—")} · 现金 {tx.get("cash_after","—")}'
        if type(margin) is int:
            details += f' · 同件毛利 {margin:+}'
        return 'result', ('杂货买入已核实' if buy else '杂货售出已核实'), details, 'verified' if tx.get('verified') is True else 'warning'
    if name == 'water-staple-day':
        return 'result', '杂货周转 · 夜结对账', (f'实收 {data.get("sales_income","—")} · 实付 {data.get("purchase_cost","—")}'
                f' · 在库本金 {data.get("open_cost","—")} · 累计同件毛利 {data.get("realized_resale_margin_to_date","—")}'), 'verified'
    if name == 'water-staple-display':
        return 'decision', '展柜加一件杂货', f'{data.get("label","商品")} · 保留原水货和水牌。', 'info'
    if name in ('water-sale-verified', 'water-vendor-purchase-verified'):
        trade = mapping(data.get('transaction'))
        sign = '+' if name == 'water-sale-verified' else '−'
        desc = '、'.join(str(x.get('label') or x.get('item_id')) for x in rows(trade.get('goods')))
        return 'result', '原版出售已核实' if sign == '+' else '原版采购已核实', f'{desc} · {sign}{trade.get("price", "—")} · 现金 {trade.get("cash_after", "—")}', 'verified' if trade.get('verified') is True else 'warning'
    if name == 'water-counter-clear-intent':
        items = rows(data.get('items'))
        desc = '、'.join(f'{x.get("label") or "物品"} ×{x.get("count", "?")}' for x in items) or '无待搬物品'
        return 'decision', 'WATER-05 · 落闸前清点', desc, 'info'
    if name == 'water-counter-clear-verified':
        return 'result', '前后柜台复核为空', f'移动 {len(data.get("moved_item_ids") or [])} 个物品实例 · 钱包 {data.get("cash", "—")} · 展柜未变', 'verified' if data.get('status') == 'verified' else 'warning'
    if name == 'water-morning-inventory':
        bottles = rows(data.get('bottles'))
        empty = sum(r.get('ml')==0 for r in bottles)
        certified = len(data.get('certified_unsold') or [])
        return 'observation', '开门前盘点', (f'现金 {data.get("cash", "—")} · 留租 {data.get("rent_reserve", "—")} · '
               f'可见瓶 {len(bottles)}（空瓶 {empty}；已验待售 {certified}） · '
               f'未用试纸 {data.get("fresh_strips", "—")} · 净水器耐久 {data.get("purifier_durability", "—")}'), 'info'
    if name == 'water-production-paused':
        why = {'not_enough_fresh_strips':'原水与成品无法各取一张新试纸',
               'purifier_durability_insufficient':'净水器耐久不够'}.get(data.get('reason'), '生产前置未满足')
        return 'decision', '暂停生产 · 保留租金', why, 'warning'
    if name == 'water-reuse-certified-stock':
        return 'decision', '优先陈列已验未售水', f'保留原批次 {len(data.get("bottles") or [])} 瓶，没有重复生产。', 'info'
    if name == 'water-printer-intent':
        return 'decision', '空小瓶不足 · 准备打印', f'输出已查为空 · 当前电池 {data.get("energy_kj", "—")} kJ', 'pending'
    if name == 'water-printer-verified':
        return 'result', '小瓶打印入库已复核', (f'电量 {data.get("energy_before", "—")} → {data.get("energy_after", "—")} kJ'
                f' · 新空瓶 {data.get("capacity_ml", "—")} mL · 钱包变化 {data.get("cash_delta", "—")}'), 'verified'
    if name == 'water-printer-blocked':
        return 'decision', '暂停打印 · 按钮未唯一确认', f'电池读数 {data.get("energy_kj", "—")} kJ · 未点击', 'warning'
    if name == 'water-sample-decision':
        reuse = data.get('assessment') == 'reuse_same_lot'
        sample = mapping(data.get('sample'))
        return 'decision', ('复用同批原水记录 · 未耗纸' if reuse else '新取原水样本 · 耗一张试纸'), (
            f'{sample.get("grade", "—")} · {sample.get("purity", "—")}% · ' + ('历史读数（非现测）' if reuse else '原版试纸')), 'info'
    if name == 'water-strip':
        return 'decision', '试纸实测', f'{data.get("grade", "未知水质")} · 纯度 {data.get("purity", "—")}% · 检测序号 {data.get("scan_sequence", "—")}', 'info'
    if name == 'water-faucet-fill':
        return 'result', '原版龙头出水已观察', f'{data.get("before_ml", "—")} → {data.get("after_ml", "—")} mL · 现金变化 {data.get("cash_delta", "—")}', 'verified'
    if name == 'water-opening-batch':
        raw, product = mapping(data.get('raw')), mapping(data.get('product'))
        return 'result', '净水批次已复测', f'{raw.get("grade", "—")} → {product.get("grade", "—")} · {data.get("amount_ml", "—")} mL', 'verified'
    if name == 'mcp-plan-start':
        return 'mcp', 'MCP 开始只读规划', f'路线：{data.get("route", "auto")} · 正在观察原版并读取攻略', 'pending'
    if name == 'mcp-plan-error':
        return 'mcp', 'MCP 规划未返回', str(data.get('error', '未知错误')), 'warning'
    if name == 'mcp-plan':
        status = data.get('status') or 'unknown'
        return 'mcp', 'MCP 方案与攻略依据', f'{status} · {len(rows(data.get("sources")))} 段 Wiki · {data.get("elapsed_ms", "—")} ms' + (f' · {data["reason"]}' if data.get('reason') else ''), ('info' if status == 'water_route_review' else 'warning')
    if name.startswith('read-'):
        req = mapping(data.get('request'))
        resource = mapping(req.get('args')).get('resource')
        return 'observation', name[5:] + (f' · {resource}' if resource else ''), f'只读原版状态：{data.get("status") or "见证据"}', 'info'
    return 'decision', {'water-sale-skipped': '跳过不匹配的顾客', 'water-preopening-showcase': '开门前复核展柜',
                       'water-vendor-visible-offers': '观察水贩商品', 'water-vendor-purchase-decision': '评估水贩报价'}.get(name, name), '查看原始证据', 'info'


@dataclass(frozen=True)
class Record:
    path: Path
    fingerprint: tuple[int, int]
    event: dict
    meta: dict


@dataclass(frozen=True)
class Run:
    id: str
    path: Path
    kind: str
    name: str
    scope: tuple | None
    time: str

    def summary(self):
        return {'id': self.id, 'kind': self.kind, 'name': self.name, 'slot': self.scope[1] if self.scope else None, 'time': self.time}


class TraceStore:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.lock = RLock()
        self._catalog_at = -10.0
        self._runs = {}
        self._cache = {}

    @staticmethod
    def plain(path):
        return not path.is_symlink() and not getattr(path, 'is_junction', lambda: False)() and path.resolve() == path

    def load(self, path, info=None):
        try:
            if not self.plain(path) or not path.is_relative_to(self.root) or not path.is_file():
                return None
            info = info or path.stat()
            if not 0 < info.st_size <= MAX_FILE:
                return None
            with path.open('rb') as f:
                payload = f.read(MAX_FILE + 1)
            return mapping(json.loads(payload)) if len(payload) <= MAX_FILE else None
        except (OSError, ValueError, RecursionError):
            # Existing audit files are created before their JSON is complete; retry next poll.
            return None

    def catalog(self):
        with self.lock:
            if monotonic() - self._catalog_at < 2 and self._runs:
                return self._runs
            found = {}
            for i, (pth, children, files) in enumerate(os.walk(self.root, followlinks=False)):
                parent = Path(pth)
                if i > 1500:
                    break
                depth = len(parent.relative_to(self.root).parts)
                children[:] = sorted(c for c in children if depth < 5 and not c.startswith('.')
                                     and c not in {'wheel', 'wheel-test', 'original-install', '__pycache__'}
                                     and self.plain(parent / c))
                for file in sorted(set(files) & MARKERS.keys()):
                    path = parent / file
                    data = self.load(path)
                    if not data:
                        continue
                    try:
                        time = stamp(path.stat().st_mtime_ns)
                    except OSError:
                        continue
                    kind = MARKERS[file]
                    creation = mapping(mapping(data.get('creation_receipt')).get('data'))
                    name = creation.get('name') or data.get('name') or parent.name
                    ident = key(kind + ':' + parent.relative_to(self.root).as_posix())
                    found[ident] = Run(ident, parent, kind, str(name), identity(data.get('scope')), time)
                if set(files) & MARKERS.keys():
                    children.clear()
            self._runs = found
            self._catalog_at = monotonic()
            self._cache = {i: cache for i, cache in self._cache.items() if i in found}
            return found

    def runs(self):
        catalog = sorted(self.catalog().values(), key=lambda x: (x.kind == 'water', x.time), reverse=True)
        return [run.summary() for run in catalog[:250]]

    def _record(self, path, old, run, day):
        match = STAMP.fullmatch(path.name)
        if not match or not self.plain(path):
            return None
        name = match[1]
        if run.kind == 'mcp' and name not in ('mcp-plan', 'mcp-plan-start', 'mcp-plan-error'):
            return None
        if (run.kind == 'water' and name not in {'result', 'dispatch-intent', 'dispatch-receipt', 'dispatch-effect'}
                and not name.startswith(('water-', 'read-'))):
            return None
        try:
            info = path.stat()
        except OSError:
            return None
        version = (info.st_mtime_ns, info.st_size)
        if old and old.fingerprint == version:
            return old
        data = self.load(path, info)
        if not data:
            return None
        kind, title, detail, state = describe(name, data)
        req = data.get('request_id') or mapping(data.get('request')).get('request_id')
        trade_view = mapping(data.get('data')) if name=='read-trade.inspect' else {}
        customer = (data.get('customer_id') or trade_view.get('customer_id')
                    or mapping(mapping(data.get('request')).get('args')).get('customer_id')
                    or mapping(data.get('args')).get('customer_id') or mapping(data.get('transaction')).get('customer_id'))
        customer_name = data.get('customer_name') or trade_view.get('customer_name')
        event = {'id': key(run.id + ':' + path.relative_to(run.path).as_posix()), 'at': stamp(info.st_mtime_ns),
                 'customer_id':customer if isinstance(customer,str) else None,
                 'customer_name':customer_name if isinstance(customer_name,str) else None,
                 'day': day or (data.get('day') if type(data.get('day')) is int else None),
                 'source': 'mcp' if run.kind == 'mcp' else ('bridge' if kind in ('receipt', 'effect', 'observation') else 'runner'),
                 'kind': kind, 'name': name, 'title': title, 'detail': str(detail or '')[:750], 'status': state,
                 'request_id': req if isinstance(req, str) else None, 'decision_id': data.get('decision_id'),
                 'evidence': path.relative_to(self.root).as_posix()}
        meta = {'identity': identity(data.get('identity')), 'day_after': data.get('day_after'),
                'cash_after': data.get('cash_after') if name == 'result' else mapping(data.get('transaction')).get('cash_after'),
                'summary': data.get('status') if name == 'result' else None}
        return Record(path, version, event, meta)

    def _scan(self, run):
        if not self.plain(run.path):
            return []
        cached = self._cache.get(run.id, {})
        fresh = {}
        dirs = [(run.path, None)]
        try:
            if run.kind == 'water':
                dirs.extend((p, int(m[1])) for p in run.path.iterdir() if (m := DAY.fullmatch(p.name)) and self.plain(p) and p.is_dir())
            for folder, day in dirs:
                for path in folder.iterdir():
                    try:
                        record = self._record(path, cached.get(path), run, day)
                    except (TypeError, ValueError, KeyError, OverflowError, OSError):
                        # A malformed or externally modified audit record is not display evidence.
                        continue
                    if record:
                        fresh[path] = record
        except OSError:
            return []
        self._cache[run.id] = fresh
        return list(fresh.values())

    def _timeline(self, ident):
        catalog = self.catalog()
        run = catalog.get(ident)
        if not run:
            return None, []
        local = self._scan(run)
        if run.kind == 'water' and run.scope:
            for mcp in catalog.values():
                if mcp.kind != 'mcp':
                    continue
                candidates = self._scan(mcp)
                matching = {r.event['decision_id'] for r in candidates if r.meta['identity'] == run.scope and isinstance(r.event['decision_id'], str)}
                local.extend(r for r in candidates if isinstance(r.event['decision_id'], str) and r.event['decision_id'] in matching)
        return run, sorted(local, key=lambda r: (r.fingerprint[0], str(r.path)))

    def timeline(self, ident):
        with self.lock:
            run, records = self._timeline(ident)
            if not run:
                return None
            outcomes = {}
            verified_cash, current_day, terminal, stopped = None, None, None, False
            counts = Counter()
            for row in records:
                e = row.event
                req = (e['day'], e['request_id']) if e['request_id'] else None
                if req and e['kind'] in ('action', 'receipt', 'effect'):
                    outcome = outcomes.setdefault(req, 'pending')
                    if e['kind'] == 'effect' and e['status'] == 'verified':
                        outcomes[req] = 'verified'
                    elif outcome != 'verified' and e['status'] == 'warning':
                        outcomes[req] = 'warning'
                if e['name'] == 'water-test-summary':
                    terminal = 'verified' if e['status'] == 'verified' else 'review'
                if row.meta['summary'] == 'needs_review':
                    stopped = True
                if e['source'] != 'mcp' and e['day']:
                    current_day = max(current_day or 0, row.meta['day_after'] or e['day'])
                if e['status'] == 'verified' and type(row.meta['cash_after']) is int:
                    verified_cash = row.meta['cash_after']
                if e['status'] == 'verified':
                    counts[e['name']] += 1
            if stopped:
                terminal = 'review'
            events = []
            for row in records:
                e = row.event
                req = (e['day'], e['request_id']) if e['request_id'] else None
                outcome = outcomes.get(req) if e['kind'] in ('action', 'receipt', 'effect') else None
                if outcome == 'pending' and terminal:
                    outcome = 'unverified'
                events.append(e | {'outcome': outcome})
            return {'run': run.summary(), 'events': events, 'stats': {'day': current_day, 'cash': verified_cash,
                'sales': counts['water-sale-verified'], 'cleanups': counts['water-counter-clear-verified'],
                'status': terminal or 'open', 'last_at': events[-1]['at'] if events else None}}

    def detail(self, ident, event_id):
        with self.lock:
            _, records = self._timeline(ident)
            for row in records:
                if row.event['id'] == event_id:
                    data = self.load(row.path)
                    return {'event': row.event, 'data': data} if data else None
        return None
