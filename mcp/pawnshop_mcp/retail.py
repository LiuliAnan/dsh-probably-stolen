"""Opt-in retail skills for the natural apprentice shift. Wiki rules are priors, native UI is proof."""
from collections import Counter
import re
import time

from .policy import nonnegative
from .shift import Review, Shift, STAPLES

# Offline wiki/items-prices.md, guides/display-case-and-customers.md. Scope is
# exact ordinary labels; no unauthenticated coupons, alcohol, raw meat or container lots.
PRICE = STAPLES | {'轻食能量棒':17, '速食拉面':20, '合成奶酪':20, '碳酸代乳':16, '汽水':15, '能量饮料':18}
DAILY = {'一卷厕纸', '一支牙膏'}
SIGN = {'daily':'日用品霓虹灯牌', 'food':'食品霓虹灯牌'}


def group(item):
    label = item.get('label')
    if label in PRICE and item.get('count') == 1:
        return 'daily' if label in DAILY else 'food'
    return None


def stock_plan(items, day):
    """Choose one category with saleable backing; display up to three units of it."""
    groups = {category:[i for i in items if group(i)==category] for category in SIGN}
    def score(category):
        rows = groups[category]
        # Several distinct offers are better than a display full of identical brands.
        return (min(3, len({i['label'] for i in rows})), category == ('food' if day % 2 else 'daily'),
                sum(sorted((PRICE[i['label']] for i in rows),reverse=True)[:3]))
    category = max(groups, key=score)
    rows = sorted(groups[category], key=lambda i: (-PRICE[i['label']], i['item_id']))
    if not rows:
        # Maintain a supply-side attempt when both legal classes are depleted.
        category, rows = ('food' if day % 2 else 'daily'), []
    return category, [i['item_id'] for i in rows[:3]]


def one_unit_trade(row):
    goods = row.get('goods', [])
    if (row.get('verified') is not True or not nonnegative(row.get('price')) or row['price']==0
            or len(goods)!=1 or goods[0].get('count')!=1 or group(goods[0]) is None):
        return None
    item = goods[0]
    return item['item_id'], item['label'], row['price']


def cash_chain(ledger):
    """Keep paid lots distinct from opening inventory; never count a restock as resale."""
    if not ledger.get('available'):
        return None
    paid, matched = {}, []
    starters = purchases = sales = attracted = 0
    for tx in ledger.get('transactions', []):
        lot = one_unit_trade(tx)
        if lot is None:
            continue
        ident,label,price = lot
        if tx.get('mode')=='buy':
            purchases += 1
            paid[ident] = (label,price,tx.get('day'))
        elif tx.get('mode')=='sell':
            sales += 1
            if (tx.get('customer_header') or '').startswith('吸引原因： 展示柜内的'):
                attracted += 1
            acquired = paid.pop(ident,None)
            if acquired and acquired[0]==label:
                matched.append({'item_id':ident,'label':label,'paid':acquired[1],'received':price,
                                'margin_before_overhead':price-acquired[1], 'buy_day':acquired[2], 'sell_day':tx.get('day')})
            elif acquired is None:
                starters += 1
    income = ledger['sales_income']
    buy = ledger['purchases_cost']
    night = -ledger['nightly_cycle_delta']
    rent = ledger['rent_cost']
    return {'counter_sales':sales, 'counter_purchases':purchases, 'unmatched_sales_count':starters,
            'sales_with_native_attraction_header':attracted, 'verified_paid_resales':matched,
            'unsold_paid_item_ids':list(paid), 'sales_cash':income, 'purchases_cash':buy,
            'inventory_cash_flow':income-buy, 'night_expense':night, 'rent_expense':rent,
            'cash_flow_after_recorded_rent_and_nights':income-buy-night-rent,
            'unexplained_cash_delta':ledger['unexplained_cash_delta'], 'wallet_cash':ledger['actual_cash']}


def supply_ceiling(label, ledger):
    realized = [lot[2] for tx in ledger.get('transactions', []) if tx.get('mode')=='sell'
                and (lot:=one_unit_trade(tx)) and lot[1]==label]
    # A first small trial unit may buy at the offline base value; the base is
    # not treated as resale revenue. Subsequent offers require proven margin.
    if not realized:
        return min(25,PRICE[label])
    low = min(realized)
    return min(PRICE[label], low-max(2,low//8))


class RetailShift(Shift):
    purchase_intents = {'SELL', 'SELLNBUY'}
    multiple_verified_sales = True

    def __init__(self, client, scope, audit):
        super().__init__(client,scope,audit)
        self.sale_progress = {}

    def shelf(self):
        shelf = self.read('showcase.inspect')
        if (not shelf.get('container_id') or (shelf.get('container') or {}).get('content_complete') is not True
                or shelf.get('open') is not True):
            raise Review('retail_showcase_not_completely_observed_and_open')
        return shelf

    def selected_move(self, item, destination, *, shelf_action=None, whole_stack=False):
        count = item.get('count')
        if not destination or not nonnegative(count) or not count or (count!=1 and not whole_stack):
            raise Review('retail_move_requires_exposed_single_unit')
        args = {'item_id':item['item_id'], 'container_id':destination, 'count':count}
        preview = self.read('items.move.preview', args)
        if (preview.get('available') is not True or preview.get('stack_target_id') is not None
                or preview.get('container_id')!=destination):
            raise Review('retail_native_preflight_requires_non_merging_slot')
        fresh = self.state('items')['data']
        original = next((i for i in fresh if i['item_id']==item['item_id'] and i['count']==count
                         and i['container_id']==item.get('container_id') and i['label']==item['label']),None)
        token = (original or {}).get('observation',{}).get('token')
        if not token:
            raise Review('retail_item_left_observed_source')
        args['item_token'] = token
        if shelf_action:
            args['action'] = shelf_action
        result = self.change('showcase.move' if shelf_action else 'items.move',args)
        if result.get('result_item_id')!=item['item_id'] or result.get('destination_container_id')!=destination:
            raise Review('retail_move_changed_item_identity')
        return self.wait(lambda: next((row for row in self.state('items')['data']
                                       if row['item_id']==item['item_id'] and row['container_id']==destination
                                       and row['label']==item['label'] and row['count']==count),None),
                         'retail_item_not_observed_at_destination')

    def prepare_day(self, day, *, purchases):
        def inventory_ready():
            t = self.trade()
            if t['store_state']!=2 or t['customer_id'] or t['queue_count']:
                raise Review('retail_preopen_window_lost')
            return t if t['containers'].get('stock') and t['readiness']['can_arrange'] else None
        t = self.wait(inventory_ready, 'retail_missing_preopening_inventory')
        stock = t['containers']['stock']
        shelf = self.shelf()
        dest = shelf['container_id']
        source = [i for i in self.state('items')['data'] if i['container_id'] in (stock,dest)]
        if {i['item_id'] for i in source if i['container_id']==dest}!={i['item_id'] for i in shelf['goods']}:
            raise Review('retail_incomplete_visible_showcase')
        category, goods = stock_plan(source,day)
        # The sign addresses shortages (incoming supply), independently of what
        # we choose to sell. Food is the trial supply lane with multiple safe SKUs.
        supply = 'food' if sum(group(i)=='food' for i in source)<6 else 'daily'
        sign = [i['item_id'] for i in source if i['label']==SIGN[supply] and i['count']==1]
        use_sign = purchases and len(sign)==1 and sum(group(i)==supply for i in source)<6 and t['cash']>=self.rent()+60
        wanted = set(goods) | (set(sign) if use_sign else set())
        by_id = {i['item_id']:i for i in source}
        self.audit.log('retail-display-plan',{'day':day,'category':category,'display_item_ids':goods,
                                             'supply_category':supply if use_sign else None,'supply_sign_item_ids':sign if use_sign else [], 'cash_before':t['cash']})
        for i in source:
            if i['container_id']==dest and i['item_id'] not in wanted:
                if group(i) is None and i['label'] not in SIGN.values():
                    raise Review('retail_unexpected_showcase_item')
                self.selected_move(i,stock,shelf_action='withdraw')
        for ident in sorted(wanted):
            i = by_id[ident]
            if i['container_id']==stock:
                self.selected_move(i,dest,shelf_action='stock')
        prepared = self.shelf()
        if {i['item_id'] for i in prepared['goods']}!=wanted:
            raise Review('retail_display_differs_from_plan')
        self.audit.log('retail-opening-display',{'day':day,'category':category,'stock':prepared['goods'],
                                                'forecast_if_visible':prepared['customer_information']})

    def offer_sale(self, customer):
        ledger = self.read('shop.ledger')
        paid = {lot[0]:lot[2] for tx in ledger['transactions'] if tx.get('mode')=='buy'
                and (lot:=one_unit_trade(tx))}
        progress = self.sale_progress.setdefault(customer,{'taken':0,'initial_budget':None,'n':0,'rejected':set()})
        taken, original_budget = progress['taken'],progress['initial_budget']
        rejected_ids = progress['rejected']
        sold = False
        for _ in range(1 if progress['n']<5 else 0):
            t = self.trade()
            if t['customer_id']!=customer or t['dialogue_active'] or t['readiness']['dialogue_flow_pending']:
                return sold
            panel = self.panel(customer,True)
            display_group = {'吸引原因： 展示柜内的日用品':'daily','吸引原因： 展示柜内的食物':'food',
                             '吸引原因： 展示柜内的食品':'food'}.get(panel.get('header'))
            first_budget = buyer_budget(panel['negotiation_texts'])
            if first_budget is None or first_budget == 0:
                return sold
            if original_budget is None:
                original_budget = progress['initial_budget'] = first_budget
            if taken >= original_budget:
                return sold
            t = self.panel(customer,False)
            stock,back = (t['containers'].get(k) for k in ('stock','back'))
            if not stock or not back or any(g['side']=='back' for g in t['goods']):
                return sold
            shelf = self.shelf()['container_id']
            # Prefer a known paid lot, independently of whether it was the visible lure.
            rows = sorted((i for i in self.state('items')['data'] if group(i) and i['container_id'] in (stock,shelf)
                           and (display_group is None or group(i)==display_group) and i['item_id'] not in rejected_ids),
                          key=lambda i:(i['item_id'] not in paid,-PRICE[i['label']],i['item_id']))
            if not rows:
                break
            settled = False
            tried_labels = set()
            for row in rows:
                logical_key = (row['label'], paid.get(row['item_id']))
                if logical_key in tried_labels:
                    continue
                tried_labels.add(logical_key)
                staged = self.selected_move(row,back)
                self.panel(customer,True)
                t,g = self.wait(lambda:self.goods_on_back(customer,staged['item_id']),'retail_staged_sale_missing')
                offer = g.get('offer')
                ok = (g.get('owned') is True and nonnegative(offer) and offer>paid.get(row['item_id'],0)
                      and not g.get('refusal') and t['primary']['available'] is True)
                budget = buyer_budget(t['negotiation_texts'])
                ok = ok and budget is not None and offer<=min(budget,original_budget-taken)
                self.audit.log('retail-sale-decision',{'customer_id':customer,'header':t['header'],
                               'item_id':row['item_id'],'offer':offer,'cost':paid.get(row['item_id']),'visible_budget':budget,'customer_received':taken,
                               'refusal':g.get('refusal'),'eligible':ok})
                if not ok:
                    rejected_ids.add(row['item_id'])
                    self.panel(customer,False)
                    # A return to the shelf during business can summon the native "tomorrow" notice.
                    # Return to main stock instead; the next morning recomputes the plan.
                    self.selected_move(staged,stock)
                    continue
                self.change('trade.sell', {'customer_id':customer,'item_id':row['item_id'],
                                           'item_token':g['item_token'],'expected_price':offer})
                progress['taken'] += offer
                progress['n'] += 1
                sold = settled = True
                break
            if not settled:
                break
        return sold

    def purchase_surface(self, customer):
        # At arrival the queue flags can settle before merchandise actually reaches
        # the counter. An empty list is not evidence that the vendor has no goods.
        view = self.panel(customer,False)
        deadline, reclosed = time.monotonic()+4, False
        while True:
            if view.get('customer_id')!=customer:
                return None
            ready = view['readiness']
            if ready['negotiation_open'] and ready['can_close_trade'] and not reclosed:
                # This is a newly observed native reopen after the previous close was verified.
                self.panel(customer,False)
                reclosed = True
            elif (not ready['negotiation_open'] and ready['counter_goods_complete'] and ready['can_arrange']
                  and not view['dialogue_active'] and not ready['dialogue_flow_pending']
                  and any(g['owned'] is False and g['side']=='front' for g in view['goods'])):
                return view
            if time.monotonic()>=deadline:
                return None
            time.sleep(.35)
            view = self.trade()

    def offer_purchase(self, customer):
        t = self.purchase_surface(customer)
        if t is None:
            return False
        stock,back = (t['containers'].get(key) for key in ('stock','back'))
        if (not stock or not back or not t['containers'].get('front')
                or any(g['side']=='back' for g in t['goods'])):
            return False
        shelf = self.shelf()['container_id']
        observed = self.state('items')['data']
        counts = Counter(i['label'] for i in observed if group(i) and i['container_id'] in (stock,shelf))
        if sum(counts.values())>=10:
            return False
        ledger = self.read('shop.ledger')
        rent = self.rent()
        if t['cash']!=ledger['actual_cash'] or t['cash']<=rent+45:
            return False
        proven_labels = {lot[1] for tx in ledger['transactions'] if tx.get('mode')=='sell'
                         and (lot:=one_unit_trade(tx))}
        offers = sorted((g for g in t['goods'] if g['owned'] is False and g['side']=='front'
                         and group(g) and counts[g['label']]<(3 if g['label'] in proven_labels else 1)),
                        key=lambda g:(counts[g['label']],-PRICE[g['label']],g['item_id']))
        for want in offers[:3]:
            t = self.trade()
            row = next((g for g in t['goods'] if g['item_id']==want['item_id'] and g['owned'] is False and g['side']=='front'),None)
            if not row or t['customer_id']!=customer:
                raise Review('retail_vendor_offer_changed_before_stage')
            self.change('trade.stage',{'customer_id':customer,'item_id':row['item_id'],'item_token':row['item_token']})
            self.panel(customer,True)
            t,q = self.wait(lambda:self.goods_on_back(customer,row['item_id']),'retail_purchase_quote_missing')
            offer, limit = q.get('offer'), supply_ceiling(row['label'],ledger)
            ok = (q.get('owned') is False and nonnegative(offer) and 0<offer<=limit and t['primary']['available'] is True
                  and ledger['actual_cash']==t['cash'] and t['cash']-offer>=rent+45)
            self.audit.log('retail-purchase-decision',{'customer_id':customer,'label':row['label'],'id':row['item_id'],
                                                     'offer':offer,'ceiling':limit,'selected':ok})
            if ok:
                self.change('trade.buy', {'customer_id':customer,'item_id':row['item_id'],
                                         'item_token':q['item_token'],'expected_price':offer})
                self.panel(customer,False)
                owned = next((i for i in self.state('items')['data'] if i['item_id']==row['item_id']),None)
                if not owned:
                    raise Review('retail_acquired_item_not_visible')
                if owned['container_id']!=stock:
                    self.selected_move(owned,stock)
                return True
            self.panel(customer,False)
            fresh = self.goods_on_back(customer,row['item_id'])
            if not fresh:
                raise Review('retail_staged_vendor_item_not_visible')
            self.change('trade.stage',{'customer_id':customer,'item_id':row['item_id'],
                                      'item_token':fresh[1]['item_token'],'side':'front'})
        return False

    def finish(self, day):
        result = super().finish(day)
        result['retail'] = cash_chain(result['ledger'])
        return result


# In REV13 Simplified Chinese the budget heading and rendered credit token are
# separate native TMP nodes. More/less than one exact heading is ambiguous.
BUDGET_HEAD = {'顾客预算', '剩余预算'}
CURRENCY = re.compile(r'\s*(\d+)\s*(?:<sprite\b[^>]*\bname="c"[^>]*>|\ue000|信用点)\s*')


def buyer_budget(texts):
    heads = [i for i,text in enumerate(texts) if text.strip() in BUDGET_HEAD]
    if len(heads)!=1 or heads[0]+1>=len(texts):
        return None
    number = CURRENCY.fullmatch(texts[heads[0]+1])
    return int(number[1]) if number else None
