"""Conservative one-day executor, opt-in from the CLI; never registered with MCP."""
from collections import Counter
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import time
import unicodedata
import uuid

from .bridge import Game
from .policy import nonnegative
from .terminal import REV13, SHA, sha

# Exact safe, ordinary resale labels, selected after reading wiki/items-prices.md.
# These are baseline values, never an expected sale price. No equipment, sealed
# contents, documents, perishable processed mixtures, or authentication goods.
STAPLES = {'一卷厕纸': 25, '一支牙膏': 15, '代糖果汁': 14, '“泥炭”合成肉': 25,
           '猫咪巧克力棒': 15, '营养果': 12}
ORDINARY = {'BUY', 'SELL', 'SELLNBUY', 'BARTER', 'INFORMATION_DEALER'}
PROFILE = {'scenario_id': 'apprentice', 'difficulty_id': 'normal', 'perk_ids': [],
           'skip_intro': True, 'endless_mode': False}
CREDIT = re.compile(r'\s*(\d+)\s*<sprite\b[^>]*\bname="c"[^>]*>\s*')


def odin_intro_complete(trade):
    name = '奥丁·哈拉尔德森'
    final_line = '拿着这张卡片，有货了给我打电话。'
    if trade.get('intent') != 'DIALOGUE' or trade.get('customer_name') != name or trade.get('greeting_started') is not True:
        return False
    if final_line in (trade.get('observed_customer_speech') or []):
        return True
    # Native current speech is a bounded preview. Use only the last speaker line,
    # corroborated by the actual player-owned intro card on this counter.
    transcript = trade.get('dialogue_history') or []
    cards = [g for g in trade.get('goods',[]) if g.get('side')=='front' and g.get('owned') is True
             and g.get('count')==1 and g.get('label')=='名片（绿）']
    return bool(transcript and transcript[-1] == f'{name}: {final_line}' and len(cards)==1
                and trade.get('readiness',{}).get('counter_goods_complete') is True)


class Review(RuntimeError):
    """Stop for observation; do not invoke another mutation."""

class StaleActionBeforeDispatch(Review):
    """Original version guard rejected an action before calling the native callback."""


def nightly_total(night, cash, rent_reserve):
    if night.get('available') is not True or not nonnegative(cash) or not nonnegative(rent_reserve):
        raise Review('nightly_observation_unavailable')
    rows = night.get('rows', [])
    insurance = [r for r in rows if r.get('service_id') == 'INSURANCE_SERVICE']
    if len(insurance) != 1 or insurance[0].get('selected') is not True:
        raise Review('nightly_insurance_not_selected')
    texts = night.get('texts', [])
    if texts.count('你的资金') != 1 or texts.count('总计') != 1:
        raise Review('nightly_native_total_missing')

    def amount_after(label):
        nxt = texts[texts.index(label) + 1:][:1]
        number = CREDIT.fullmatch(nxt[0]) if nxt else None
        if not number:
            raise Review('unreadable_nightly_currency')
        return int(number[1])

    total = amount_after('总计')
    if amount_after('你的资金') != cash or total > cash - rent_reserve:
        raise Review('nightly_total_conflicts_or_would_consume_rent_reserve')
    return total


def rent_effect_verified(before, after, rent, price):
    """Game's due counter can remain zero until day 8; the reset notice is distinct."""
    rows = lambda ledger: [r for r in ledger.get('transactions', [])
                           if r.get('mode')=='rent_payment' and r.get('verified') is True]
    a,b = rows(before),rows(after)
    day, cash = before.get('current_day'),before.get('actual_cash')
    if (not nonnegative(day) or not nonnegative(cash) or not nonnegative(price) or not price or cash < price
            or before.get('available') is not True or after.get('available') is not True
            or before.get('ledger_id')!=after.get('ledger_id') or not before.get('ledger_id')
            or after.get('current_day')!=day or after.get('actual_cash')!=cash-price
            or after.get('unexplained_cash_delta')!=before.get('unexplained_cash_delta')
            or after.get('rent_cost')!=before.get('rent_cost',0)+price or b[:-1]!=a or len(b)!=len(a)+1):
        return False
    row = b[-1]
    return (row.get('day')==day and row.get('price')==price and row.get('cash_before')==cash
            and row.get('cash_after')==cash-price and rent.get('arrears')==0
            and rent.get('calendar_notice_counter')==7)


def buy_quote_allowed(row, cash, rent, stock_counts):
    label, quote = row.get('label'), row.get('offer')
    # Keep three nights' initial service allowance on top of rent; reuse only
    # inexpensive single units with conservative margin and turnover cap.
    return (label in STAPLES and not row.get('refusal') and row.get('owned') is False
            and row.get('side') == 'back' and row.get('count') == 1
            and nonnegative(quote) and 0 < quote <= STAPLES[label] * 3 // 5
            and nonnegative(cash) and nonnegative(rent) and cash - quote >= rent + 45
            and stock_counts.get(label, 0) < 2)


@dataclass
class Audit:
    path: Path
    sequence: int = 0

    def log(self, name, value):
        self.sequence += 1
        with (self.path / f'{self.sequence:05d}-{name}.json').open('x', encoding='utf-8') as out:
            json.dump(value, out, ensure_ascii=False, indent=2)
            out.flush()
            os.fsync(out.fileno())


class Shift:
    def __init__(self, client, scope, audit):
        self.b, self.scope, self.audit = client, scope, audit

    def guard(self):
        hb = self.b.heartbeat()
        if (Game.scope(hb) != self.scope or hb.get('mod_version') != '0.17.8' or not hb.get('ready')
                or hb.get('stopped') or hb.get('native_dev_mode')):
            raise Review('run_not_ready_or_identity_changed')

    def read(self, op, args=None):
        self.guard()
        out = self.b.call(op, args or {}, timeout=8)
        self.audit.log('read-'+op, out)
        self.guard()
        if out.get('status') != 'completed' or out.get('session_id') != self.scope['session_id']:
            raise Review(f'cannot_read:{op}')
        return out['data']

    def state(self, resource, light=False):
        args = {'capture': 'light'} if light else {'limit': 2048}
        view = self.read('state.query', {'resource': resource, **args})
        if (view.get('available') is not True or view.get('complete') is not True
                or view.get('session_id') != self.scope['session_id']
                or light and any(view.get(key) != value for key, value in self.scope.items())
                or not light and (not view.get('identity_scope') or type(view.get('state_version')) is not int)):
            raise Review(f'incomplete_or_stale_projection:{resource}')
        return view

    def trade(self):
        return self.read('trade.inspect')

    def change(self, op, args, proof=None):
        self.guard()
        rid = uuid.uuid4().hex
        self.audit.log('dispatch-intent', {'identity':self.scope, 'request_id':rid, 'operation':op, 'args':args})
        out = self.b.call(op, args, request_id=rid, timeout=12)
        self.audit.log('dispatch-receipt', out)
        if (out.get('request_id') != rid or out.get('session_id') != self.scope['session_id']
                or out.get('status') not in ('completed','invoked')):
            error = out.get('data',{}).get('error')
            exact_pre_rejection = (op == 'action.execute' and out.get('status') == 'rejected' and error == 'stale_state'
                                   and out.get('request_id') == rid and out.get('session_id') == self.scope['session_id']
                                   and out.get('operation') == op and out.get('request',{}).get('args') == args)
            exc = StaleActionBeforeDispatch if exact_pre_rejection else Review
            raise exc(f'unverified_dispatch:{op}:{rid}:{out.get("status")}:{error}')
        self.guard()
        if proof:
            self.wait(proof, f'effect_not_verified:{op}:{rid}')
        elif out['status'] != 'completed' or out.get('data',{}).get('verified') is not True:
            raise Review(f'operation_requires_verified_receipt:{op}:{rid}')
        self.audit.log('dispatch-effect', {'request_id':rid, 'operation':op, 'observed':True})
        return out['data']

    def wait(self, predicate, reason, seconds=12):
        deadline = time.monotonic() + seconds
        while True:
            val = predicate()
            if val:
                return val
            if time.monotonic() >= deadline:
                raise Review(reason)
            time.sleep(.35)

    def shop(self, action, proof, customer=None):
        args = {'action':action} | ({'customer_id':customer} if customer else {})
        return self.change('shop.control', args, proof)

    def click(self, view, action, proof):
        args = {'action_id':action['id'], 'expected_state_version':view['state_version']}
        return self.change('action.execute', args, proof)

    def stable_choice(self, predicate, reason):
        previous = None
        def current():
            nonlocal previous
            view = self.state('actions')
            matches = [a for a in view['data'] if a.get('input')=='click' and predicate(a,view['data'])]
            key = (view['state_version'],matches[0]['id']) if len(matches)==1 else None
            old,previous = previous,key
            return (view,matches[0]) if key is not None and key==old else None
        return self.wait(current,reason,seconds=5)

    def panel(self, customer, opened):
        t = self.trade()
        if t['customer_id'] != customer:
            raise Review('customer_changed_opening_trade')
        if t['readiness']['negotiation_open'] is opened:
            return t
        if t['readiness']['can_greet' if opened else 'can_close_trade'] is not True:
            raise Review('trade_panel_not_operable')
        def check():
            fresh = self.trade()
            return fresh if fresh['customer_id']==customer and fresh['readiness']['negotiation_open'] is opened else None
        self.shop('greet' if opened else 'close_trade', check, customer)
        return self.trade()

    def move(self, item, dest):
        if not dest:
            raise Review('native_container_not_exposed')
        self.change('items.move', {'item_id':item['item_id'], 'container_id':dest})
        return self.wait(lambda: next((row for row in self.state('items')['data']
                                       if row['item_id']==item['item_id'] and row.get('container_id')==dest),None),
                         'moved_item_identity_or_location_unverified')

    def goods_on_back(self, customer, item):
        t = self.trade()
        if t['customer_id'] != customer:
            raise Review('customer_changed_while_reading_quote')
        g = [row for row in t['goods'] if row['item_id'] == item and row['side'] == 'back']
        return (t,g[0]) if len(g)==1 else None

    def offer_sale(self, customer):
        t = self.panel(customer, False)
        stock = t['containers'].get('stock')
        back = t['containers'].get('back')
        if not stock or not back or t['goods']:
            return False
        candidates = [i for i in self.state('items')['data'] if i['container_id']==stock
                      and i['label'] in STAPLES and i['count']==1]
        tried = set()
        for row in candidates:
            if row['label'] in tried:
                continue
            tried.add(row['label'])
            row = self.move(row, back)
            self.panel(customer, True)
            t, goods = self.wait(lambda: self.goods_on_back(customer,row['item_id']), 'staged_sale_missing')
            quote = goods.get('offer')
            if goods.get('refusal') or not nonnegative(quote) or not quote or not t['primary']['available']:
                self.panel(customer, False)
                self.move(row, stock)
                continue
            self.change('trade.sell', {'customer_id':customer, 'item_id':row['item_id'],
                                       'item_token':goods['item_token'], 'expected_price':quote})
            return True
        return False

    def offer_purchase(self, customer):
        t = self.panel(customer, False)
        if not t['readiness']['counter_goods_complete'] or any(g['owned'] for g in t['goods']):
            return False
        g = [g for g in t['goods'] if not g['owned'] and g['label'] in STAPLES and g['count']==1]
        if not g or any(row['side']=='back' for row in t['goods']):
            return False
        stock = t['containers'].get('stock')
        if not stock or not t['containers'].get('back'):
            return False
        items = self.state('items')['data']
        counts = Counter(i['label'] for i in items if i['container_id']==stock)
        candidates = [row for row in g if counts[row['label']] < 2]
        if not candidates:
            return False
        rent = self.rent()
        if t['cash'] <= rent + 45:
            return False
        row = candidates[0]
        # Stage is a verified move, not a purchase. A native price is only
        # offered after staging into the sole payable slot.
        self.change('trade.stage', {'customer_id':customer, 'item_id':row['item_id'],
                                    'item_token':row['item_token']})
        self.panel(customer, True)
        t, q = self.wait(lambda: self.goods_on_back(customer,row['item_id']), 'staged_purchase_missing')
        if not buy_quote_allowed(q,t['cash'],rent,counts) or not t['primary']['available']:
            self.panel(customer, False)
            fresh = self.goods_on_back(customer,row['item_id'])
            if not fresh:
                raise Review('staged_purchase_not_observable_for_return')
            self.change('trade.stage', {'customer_id':customer, 'item_id':row['item_id'],
                                         'item_token':fresh[1]['item_token'], 'side':'front'})
            return False
        self.change('trade.buy', {'customer_id':customer, 'item_id':row['item_id'],
                                  'item_token':q['item_token'], 'expected_price':q['offer']})
        self.panel(customer, False)
        bought = next((i for i in self.state('items')['data'] if i['item_id']==row['item_id']),None)
        if bought is None:
            raise Review('purchased_inventory_not_visible')
        if bought['container_id'] != stock:
            self.move(bought,stock)
        return True

    def rent(self):
        o = self.read('business.inspect')['obligations']
        r = o.get('rent',{})
        if (o.get('property_paid') is not False or o.get('paying_mortgage') is not False
                or r.get('active') is not True or not nonnegative(r.get('current_total'))):
            raise Review('outside_rental_profile')
        return r['current_total']

    def obligation(self, t, actions, choices):
        if t.get('intent')=='RENT' and t.get('customer_name')=='房东':
            r = self.read('business.inspect')['obligations']['rent']
            if r.get('cycle_days_remaining')!=0:
                raise Review('native_rent_due_today_not_confirmed')
            price = r.get('current_total')
            before = self.read('shop.ledger')
            if not nonnegative(price) or not 0 < price <= t['cash'] or before.get('actual_cash')!=t['cash']:
                raise Review('rent_current_quote_or_funds_unverified')
            if any('买下店铺' in a['label'] for a in choices):
                raise Review('cash_buyout_choice_present_stop_before_rent')
            expected = f'[支付租金({price})]'
            same = self.trade()
            if any(same.get(k)!=t.get(k) for k in ('customer_id','customer_name','intent','cash')) or not same['arrived']:
                raise Review('rent_premise_changed_before_current_actions')
            # Price and ledger reads may outlive the earlier action projection.
            # Observe the actual choice again after those reads, then dispatch once.
            def payable(a, all_actions):
                return (a['id'].startswith('button:') and unicodedata.normalize('NFKC',a['label'])==expected
                        and not any(x['id'].startswith('button:') and x.get('input')=='click'
                                    and '买下店铺' in x['label'] for x in all_actions))
            actions,pay = self.stable_choice(payable,'rent_payment_choice_not_unique_stable_or_buyout_present')
            def paid():
                ledger = self.read('shop.ledger')
                rr = self.read('business.inspect')['obligations']['rent']
                return rent_effect_verified(before,ledger,rr,price)
            self.click(actions,pay,paid)
            return
        if t.get('customer_name')=='鉴定委员会成员':
            decline = [a for a in choices if a['label']=='[不加入]']
            if len(decline)==1:
                fresh = self.trade()
                if any(fresh.get(k)!=t.get(k) for k in ('customer_id','customer_name','intent','cash')) or not fresh['arrived']:
                    raise Review('committee_premise_changed_before_decline')
                original = decline[0]['id']
                actions,button = self.stable_choice(lambda a,_:a['id']==original and a['label']=='[不加入]',
                                                    'committee_decline_not_stably_exposed')
                self.click(actions,button,lambda:self.trade()['customer_id']!=t['customer_id'] or
                           not any(x['id']==original for x in self.state('actions')['data']))
                return
        raise Review('unhandled_native_choice:'+str(t.get('customer_name'))+':'+','.join(a['label'] for a in choices))

    purchase_intents = {'SELL'}
    multiple_verified_sales = False

    def prepare_day(self, day, *, purchases):
        """Hook for a declared preopening retail plan."""

    def morning_report(self):
        return self.read('shop.report').get('night_report_open') is True

    def clear_morning_report(self, day):
        # The day counter can advance before the original calendar opens. A
        # false value seen during that transition is not proof of a clear shop.
        if day > 1:
            self.wait(self.morning_report, 'native_morning_report_never_appeared')
        elif not self.morning_report():
            return

        def close_surface():
            actions = self.state('actions')
            matches = [row for row in actions['data'] if row['id'].startswith('button:')
                       and row['label']=='关闭窗口（原版按钮）' and row.get('input')=='click']
            if len(matches) > 1:
                raise Review('ambiguous_native_morning_report_close')
            return (actions, matches[0]) if matches else None

        # Check the report before publishing actionable state, not between
        # publishing and dispatch (the native state_version can change).
        actions, close = self.wait(close_surface, 'missing_native_morning_report_close')
        self.click(actions, close, lambda: not self.morning_report())

    def before_close(self, day):
        """Optional route-specific guard before the original shutter closes."""

    def customer_event(self, phase, trade, *, purchases, choices=()):
        """Optional audit hook; must not perform gameplay actions."""

    def service_customer_interlude(self, trade, *, purchases, has_advance, choices):
        """Opt-in route hook. True means refresh all native views before acting."""
        return False

    def may_finish_dialogue_visit(self, trade):
        """Routes may extend the explicitly understood native dialogue visits."""
        return odin_intro_complete(trade)

    def consider_sale(self, trade):
        return trade.get('intent') == 'BUY'

    def handle_customer(self, trade, *, purchases):
        customer = trade['customer_id']
        if self.consider_sale(trade):
            sold = self.offer_sale(customer)
            return sold and self.multiple_verified_sales
        if trade['intent'] in self.purchase_intents and purchases:
            self.offer_purchase(customer)
        return False

    def run(self, day, *, purchases):
        t = self.trade()
        if t['store_state'] != 2 or t.get('customer_id') is not None:
            raise Review('requires_untouched_preopening_shift')
        report = self.read('shop.ledger')
        if report.get('available') is not True:
            if day != 1 or t['cash'] != 550 or report.get('reason') != 'start_ledger_before_business_actions':
                raise Review('missing_initialized_operating_ledger')
            self.change('shop.ledger.start', {}, lambda: self.read('shop.ledger').get('available') is True)
        self.clear_morning_report(day)
        self.prepare_day(day,purchases=purchases)
        self.shop('open', lambda: self.trade()['store_state']==1)
        considered = set()
        wait_deadline = time.monotonic()+16
        for _ in range(140):
            t = self.trade()
            r = t['readiness']
            cust = t.get('customer_id')
            if (cust is None and t['queue_count']==0 and t['can_close'] and not r['bell_locked']
                    and not t['dialogue_active'] and not r['dialogue_flow_pending'] and not r['interaction_blocked']):
                self.before_close(day)
                self.shop('close',lambda:self.trade()['store_state']==0)
                return self.finish(day)
            actions = self.state('actions')
            advance = [a for a in actions['data'] if a['id'].startswith('advance:') and a.get('input')=='click']
            buttons = [a for a in actions['data'] if a['id'].startswith('button:') and a.get('input')=='click']
            choices = [a for a in buttons if a['label'].startswith('[')]
            if cust and self.service_customer_interlude(t,purchases=purchases,has_advance=bool(advance),choices=choices):
                wait_deadline = time.monotonic()+16
                continue
            if len(advance)==1 and cust and not choices:
                def advanced():
                    f = self.trade()
                    return any(f.get(k)!=t.get(k) for k in ('customer_id','dialogue_active','dialogue_history',
                                                              'observed_customer_speech','greeting_started')) or (
                        self.state('actions')['state_version'] != actions['state_version'])
                self.click(actions,advance[0],advanced)
            elif choices:
                self.customer_event('before_choice',t,purchases=purchases,choices=choices)
                self.obligation(t,actions,choices)
                self.customer_event('choice_verified',t,purchases=purchases,choices=choices)
            elif (cust and t.get('intent') in {'DIALOGUE','RENT'}
                  and t['arrived'] and not t['dialogue_active'] and r['dialogue_flow_pending']
                  and r['negotiation_open'] and r['can_close_trade']):
                # A prior trade tablet can cover the pending original choice bubbles.
                # Only close the tablet; do not infer or answer a hidden choice.
                self.panel(cust,False)
            elif not any((r['bell_locked'], r['interaction_blocked'], t['dialogue_active'], r['dialogue_flow_pending'])):
                if cust is None and t['can_call']:
                    self.shop('call',lambda: bool(self.trade()['customer_id']))
                elif cust and t['can_dismiss'] and (t.get('intent') in ORDINARY or self.may_finish_dialogue_visit(t)):
                    if cust not in considered:
                        considered.add(cust)
                        if self.handle_customer(t,purchases=purchases):
                            # Only a confirmed sale can ask to re-evaluate this visit.
                            considered.remove(cust)
                            wait_deadline = time.monotonic()+16
                            continue
                    f = self.trade()
                    if f['customer_id']==cust and f['can_dismiss'] and not f['dialogue_active'] and not f['readiness']['dialogue_flow_pending']:
                        self.customer_event('before_dismiss',f,purchases=purchases)
                        self.shop('dismiss',lambda:self.trade()['customer_id']!=cust,cust)
                        self.customer_event('dismiss_verified',f,purchases=purchases)
                elif time.monotonic() < wait_deadline:
                    time.sleep(.35)
                    continue
                else:
                    raise Review('unmapped_business_or_wait:'+str(t.get('customer_name'))+':'+str(t.get('intent')))
            elif time.monotonic() < wait_deadline:
                time.sleep(.35)
                continue
            else:
                raise Review('native_queue_or_dialogue_stalled')
            wait_deadline = time.monotonic()+16
        raise Review('shift_cycle_limit')

    def open_night_services(self, day, night):
        def bedroll_choice():
            return self.stable_choice(lambda a,_: a['id'].startswith('bedroll:'),
                                      'missing_or_unstable_nightly_bedroll')
        actions, bedroll = bedroll_choice()
        def opened():
            return night()['available'] is True
        try:
            self.click(actions,bedroll,opened)
        except StaleActionBeforeDispatch:
            closed = self.trade()
            current_day = self.state('run',True)['data']['day_counter']
            if current_day!=day or closed.get('store_state')!=0 or closed.get('customer_id') or opened():
                raise Review('bedroll_premise_changed_after_stale_pre_rejection')
            new_view, new_action = bedroll_choice()
            if new_view['state_version']==actions['state_version'] or new_action['id']!=bedroll['id']:
                raise Review('bedroll_not_same_in_fresh_state')
            self.audit.log('night-menu-replanned',{'day':day,'before_version':actions['state_version'],
                           'after_version':new_view['state_version'],'action_id':new_action['id']})
            self.click(new_view,new_action,opened)

    def finish(self, day):
        def click_unique(pred, proof):
            actions, match = self.stable_choice(lambda a,_:pred(a),'missing_or_unstable_nightly_button')
            self.click(actions,match,proof)
        def night():
            return self.read('business.inspect')['night_services']
        self.open_night_services(day,night)
        info = night()
        options = [r for r in info['rows'] if r.get('service_id')=='INSURANCE_SERVICE']
        if len(options)==1 and options[0]['selected'] is False and options[0]['can_toggle']:
            click_unique(lambda a:a['id']==options[0]['toggle_action_id'],
                         lambda:any(r['service_id']=='INSURANCE_SERVICE' and r['selected'] for r in night()['rows']))
        cash = self.state('finance',True)['data']['cash']
        budget = nightly_total(night(),cash,self.rent())
        click_unique(lambda a:a['id'].startswith('button:') and a['label']=='结束营业',
                     lambda:self.state('run',True)['data']['day_counter']==day+1)
        self.wait(self.morning_report, 'native_night_completed_but_morning_report_unverified')
        finance = self.state('finance',True)['data']
        ledger = self.read('shop.ledger')
        if ledger.get('available') is not True or ledger.get('actual_cash') != finance['cash']:
            raise Review('nightly_wallet_ledger_disagree')
        if ledger.get('unexplained_cash_delta') != 0:
            raise Review('nightly_or_trade_cash_gap')
        return {'status':'shift_verified', 'day_before':day, 'day_after':day+1, 'night_ui_total':budget,
                'cash_after':finance['cash'], 'ledger':ledger}


def run_shift(settings, receipt_file, game_dir, expected_bridge_sha, *, purchases=False, day=1, retail=False):
    game = Path(game_dir)
    if (not SHA.fullmatch(expected_bridge_sha.lower())
            or sha(game/'Probably Stolen_Data'/'Managed'/'Assembly-CSharp.dll') != REV13
            or sha(game/'Mods'/'APIbridge'/'APIbridge.dll') != expected_bridge_sha.lower()):
        raise Review('installed_binaries_do_not_match_reviewed_build')
    receipt = json.loads(Path(receipt_file).read_text(encoding='utf-8-sig'))
    new = receipt.get('data',{})
    if (receipt.get('operation')!='saves.new_test' or receipt.get('status')!='completed' or new.get('verified') is not True
            or not str(new.get('name','')).startswith('APIbridge-test-') or type(new.get('slot_id')) is not int
            or new.get('selection') != PROFILE):
        raise Review('requires_native_fresh_named_normal_apprentice_receipt')
    b = Game(settings).client()
    h = b.heartbeat()
    scope = Game.scope(h)
    if receipt.get('session_id')!=scope['session_id'] or new['slot_id']!=scope['slot_id'] or not scope['run_id']:
        raise Review('fresh_named_run_must_remain_in_original_session')
    # Untouched receipt + scope; per-slot attempt lock also prevents concurrent shifts.
    parent = settings.index.parent/'shift-probes'/str(new['slot_id'])
    parent.mkdir(parents=True,exist_ok=True)
    if type(day) is not int or not 1 <= day <= 7:
        raise Review('shift_probe_limited_to_first_seven_days')
    path = parent/f'day-{day}'
    path.mkdir(exist_ok=False)
    audit = Audit(path)
    if retail:
        from .retail import RetailShift
        shift = RetailShift(b,scope,audit)
    else:
        shift = Shift(b,scope,audit)
    policy_digests = ({'shift':sha(Path(__file__)),'retail':sha(Path(__file__).with_name('retail.py'))} if retail else None)
    audit.log('test-scope',{'scope':scope, 'build_sha256':expected_bridge_sha.lower(), 'new_game':receipt,
                           'purchases':purchases, 'retail':retail, 'policy_sha256':policy_digests})
    try:
        start = shift.state('run',True)['data']
        f = shift.state('finance',True)['data']
        if (start.get('day_counter')!=day or start.get('start_scenario_id')!='apprentice'
                or start.get('difficulty_id')!='normal' or start.get('starting_perk_ids')!=[]
                or start.get('skip_intro') is not True or start.get('endless_mode') is not False
                or not nonnegative(f.get('cash'))
                or f.get('property_paid') is not False or f.get('mortgage_active') is not False):
            raise Review('wrong_native_day_or_profile')
        if day==1:
            if start.get('last_save_time_recorded') is not None or f.get('cash')!=550 or shift.rent()!=200:
                raise Review('not_untouched_native_day_one')
        else:
            prev = parent/f'day-{day-1}'
            prior_scope = json.loads((prev/'00001-test-scope.json').read_text(encoding='utf-8'))
            prior_result, = prev.glob('*-result.json')
            prior = json.loads(prior_result.read_text(encoding='utf-8'))
            wallet = shift.read('shop.ledger')
            if (prior_scope.get('scope')!=scope or bool(prior_scope.get('retail'))!=retail
                    or retail and (prior_scope.get('policy_sha256')!=policy_digests or prior_scope.get('purchases') is not purchases)
                    or prior.get('status')!='shift_verified'
                    or prior.get('day_after')!=day or prior.get('cash_after')!=f['cash']
                    or any(wallet.get(k)!=prior['ledger'].get(k) for k in
                           ('ledger_id','current_day','actual_cash','purchases_cost','sales_income','rent_cost','unexplained_cash_delta'))):
                raise Review('previous_shift_not_verified_or_ledger_changed')
        result = shift.run(day,purchases=purchases)
    except (Review, TimeoutError, OSError, ValueError) as ex:
        result = {'status':'needs_review','reason':str(ex)}
    result['audit'] = str(path)
    audit.log('result',result)
    return result
