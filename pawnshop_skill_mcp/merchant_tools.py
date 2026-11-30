"""Public magnifier and seller bargaining controls; the model chooses whether to use them."""
import re

from pawnshop_mcp.shift import Review

from .production_options import target_args


INSPECTION = {'inspect_merchandise', 'close_merchandise_inspection', 'mark_inspection_issue', 'confront_seller'}
BARGAIN = {'open_seller_bargain', 'close_seller_bargain', 'request_seller_discount'}
ACTIONS = INSPECTION | BARGAIN
VISIBLE_MAGNIFIER = 'active_native_magnifier_UI_artwork_and_text'
BARGAIN_SOURCE = 'active_native_bargain_panel_only_no_hidden_success_or_leave_rolls'
CIGARETTE_ISSUES = {'字母印刷问题': '字体印刷', '颜色问题': '包装颜色', '防伪标问题': '封条', '商标问题': '商标'}
CIGARETTE_LABELS = frozenset(CIGARETTE_ISSUES) | {'包装盒问题'}
CHECK = re.compile(r'(.+) \[(已勾选|未勾选)\]')
DISCOUNT = re.compile(r'-(10|25|50|75)%')


def magnifier_facts(row, target, tool):
    if (row.get('available') is not True or row.get('source') != VISIBLE_MAGNIFIER or
            row.get('hidden_answer_read') is not False or row.get('item_id') != target or
            row.get('tool_item_id') != tool or type(row.get('inspection_sequence')) is not int):
        return None
    return {k: row.get(k) for k in ('source', 'inspection_sequence', 'family', 'parts', 'assessment', 'text')}


def cigarette_toggles(actions):
    out = {}
    for row in actions:
        if not row['id'].startswith('toggle:') or not (m := CHECK.fullmatch(row['label'])):
            continue
        label, state = m.groups()
        if label in CIGARETTE_LABELS:
            if label in out:
                return {}
            out[label] = (row, state == '已勾选')
    return out if set(out) == CIGARETTE_LABELS else {}


def unique_button(clicks, label):
    rows = [r for r in clicks if r['id'].startswith('button:') and r['label'] == label]
    return rows[0] if len(rows) == 1 else None


def bargain_view(business):
    row = business.get('bargaining') or {}
    return row if row.get('source') == BARGAIN_SOURCE else {}


def single_seller_quote(trade):
    back = [g for g in trade.get('goods', []) if g.get('side') == 'back']
    if (trade.get('readiness', {}).get('negotiation_open') is True and
            trade.get('readiness', {}).get('counter_goods_complete') is True and len(back) == 1
            and back[0].get('owned') is False and back[0].get('count') == 1 and type(back[0].get('offer')) is int):
        return back[0]
    return None


class MerchantTools:
    merchant_tools_enabled = False
    magnifier_binding = None
    inspections_seen = ()

    def read_magnifier(self, target):
        return self.read('inspection.read', {'item_id': target})

    def inspection_options(self, public, add, click, clicks, trade, ref, *, can_start):
        cash, cust = trade['cash'], trade['customer_id']
        if self.magnifier_binding:
            target, tool, owner_visit, item_ref = self.magnifier_binding
            read = self.read_magnifier(target)
            facts = magnifier_facts(read, target, tool)
            if read.get('available') is False:
                return False
            public['inspection'] = {'item_ref': item_ref, 'live': True, 'facts': facts}
            if facts is None:
                raise Review('magnifier_live_target_not_verified')
            extra = {'item_ref': item_ref, 'inspection_sequence': facts['inspection_sequence']}
            def closed():
                if self.read_magnifier(target).get('available') is False and self.trade()['cash'] == cash:
                    return {'magnifier_closed': True, 'cash': cash}
            add('close_merchandise_inspection', '关闭放大镜面板（不付款）', 'inspection.close', {}, closed, extra)
            same_unowned = next((g for g in trade['goods'] if g.get('item_id') == target and g.get('owned') is False), None)
            toggles = cigarette_toggles(clicks)
            submit = unique_button(clicks, '对质')
            if not (cust == owner_visit and same_unowned and facts['family'] == 'cigarette' and toggles and submit):
                return True
            issues = {row['part'] for row in facts['parts'] if row.get('visible_issue') is True}
            selected = [label for label, (_, on) in toggles.items() if on]
            supported = {label for label, part in CIGARETTE_ISSUES.items() if part in issues}
            public['inspection'].update(supported_reasons=sorted(supported), selected_reasons=selected)
            for label, (row, on) in toggles.items():
                if not on and (selected or label not in supported):
                    continue
                def marked(label=label, expected=not on, aid=row['id']):
                    now = self.read_magnifier(target)
                    current = self.trade()
                    if (magnifier_facts(now, target, tool) == facts and current['customer_id'] == cust and current['cash'] == cash):
                        found = [r for r in self.state('actions')['data'] if r['id'] == aid]
                        wanted = label + (' [已勾选]' if expected else ' [未勾选]')
                        if len(found) == 1 and found[0]['label'] == wanted:
                            return {'item_ref': item_ref, 'issue': label, 'selected': expected, 'cash': cash}
                click('mark_inspection_issue', ('取消勾选：' if on else '勾选可见异常：') + label, row, marked,
                      extra | {'issue': label, 'select': not on}, rebind=True)
            if len(selected) == 1 and selected[0] in supported:
                old_speech = list(trade.get('observed_customer_speech') or [])
                old_history = list(trade.get('dialogue_history') or [])
                def responded():
                    now = self.trade()
                    if now['cash'] != cash:
                        return None
                    if (now['customer_id'] != cust or now.get('dialogue_active') and not trade.get('dialogue_active') or
                            (now.get('observed_customer_speech') or []) != old_speech or
                            (now.get('dialogue_history') or []) != old_history):
                        # The conversation is confirmed, not its success or a new price.
                        return {'response_observed': True, 'same_customer': now['customer_id'] == cust, 'cash': cash,
                                'speech': (now.get('observed_customer_speech') or [])[-4:] if now['customer_id'] == cust else [],
                                'price_state': 'requote_after_response'}
                click('confront_seller', '用这一处实测异常对质：' + selected[0], submit, responded,
                      extra | {'issue': selected[0]}, rebind=True)
            return True
        if not can_start or self.preflight_kind not in (None, 'inspect_merchandise'):
            return False
        stock = trade.get('containers', {}).get('stock')
        cases = {g['item_id']: g for g in trade['goods'] if g.get('item_id') and g.get('owned') is False
                 and g.get('count') == 1 and g.get('side') in ('front', 'back')
                 and (not self.preflight_item_ref or self.preflight_item_ref == ref(g))}
        if not stock or not cases:
            return False
        items = self.state('items')['data']
        tools = [row for row in items if row.get('container_id') == stock and row.get('label') in ('放大镜', 'Magnifying Glass')
                 and row.get('count') == 1 and row.get('observation', {}).get('token')]
        if not tools:
            return False
        public['merchant_inspection_tool'] = {'available': True, 'tool': 'magnifier', 'consumes_test_strip': False}
        tool = sorted(tools, key=lambda row: row['item_id'])[0]
        tid = tool['item_id']
        for item in items:
            iid = item['item_id']
            if iid not in cases or not item.get('observation', {}).get('token'):
                continue
            args = target_args(tool, item)
            try:
                eligible = self.read('items.targets', args)
            except Review as error:
                if str(error) != 'cannot_read:items.targets':
                    raise
                continue
            if (eligible.get('source_item_id') != tid or eligible.get('target_item_id') != iid or
                    not any(eligible.get(f'{k}_may') is True and eligible.get(f'{k}_can') is True for k in ('native', 'behaviour'))):
                continue
            def inspected(iid=iid):
                reading = magnifier_facts(self.read_magnifier(iid), iid, tid)
                current = self.trade()
                if reading and current['cash'] == cash and current['customer_id'] == cust:
                    return {'inspection': reading, 'cash': cash}
            add('inspect_merchandise', '付款前用放大镜检查：' + item['label'], 'items.use', args, inspected,
                {'item': item['label'], 'item_ref': ref(item), 'tool_ref': ref(tool), 'already_checked_this_visit':
                 (public['customer']['visit_ref'], ref(item)) in self.inspections_seen, 'strip_used': False}, inspection_visit=cust)
        return False

    def seller_bargaining(self, public, click, clicks, trade, business, ref, *, can_start):
        panel = bargain_view(business)
        if not panel:
            return False
        opened = panel.get('available') is True
        icon = unique_button(clicks, '打开/关闭议价')
        cash, cust = trade['cash'], trade['customer_id']
        quote = single_seller_quote(trade)
        allowed = can_start and trade.get('intent') == 'SELL' and quote is not None
        if icon and (opened or allowed):
            def toggled():
                state = bargain_view(self.read('business.inspect')).get('available')
                current = self.trade()
                if state is (not opened) and current['cash'] == cash and current['customer_id'] == cust:
                    return {'bargain_panel_open': state, 'cash': cash}
            click('close_seller_bargain' if opened else 'open_seller_bargain',
                  '关闭价格协商' if opened else '查看卖家折扣协商按钮（不报价、不成交）', icon, toggled, rebind=True)
        if not opened:
            return False
        texts = panel.get('texts') or []
        public['seller_bargaining'] = {'texts': texts[:24], 'source': BARGAIN_SOURCE}
        if not allowed or '购买：要求折扣' not in texts:
            return True
        iid, old_price = quote['item_id'], quote['offer']
        old_speech = list(trade.get('observed_customer_speech') or [])
        for text in dict.fromkeys(texts):
            match = DISCOUNT.fullmatch(text)
            if not match or not (button := unique_button(clicks, text)):
                continue
            def negotiated():
                current = self.trade()
                if current['cash'] != cash:
                    return None
                same = current['customer_id'] == cust
                new_quote = single_seller_quote(current) if same else None
                speech = current.get('observed_customer_speech') or []
                new_price = new_quote['offer'] if new_quote and new_quote['item_id'] == iid else None
                if (not same or new_price is not None and new_price != old_price or speech != old_speech or
                        current.get('dialogue_active') and not trade.get('dialogue_active')):
                    return {'cash': cash, 'same_customer': same, 'speech': speech[-4:] if same else [],
                            'before_native_price': old_price, 'after_native_price': new_price,
                            'price_state': 'observe_fresh_quote_before_buy'}
            click('request_seller_discount', '向卖家提出折扣 ' + text + '（可能拒绝或离开；不成交）', button, negotiated,
                  {'item_ref': ref(quote), 'price': old_price, 'discount_percent': int(match[1])}, rebind=True)
        return True
