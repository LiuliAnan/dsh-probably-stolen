"""Named-test water production using original item, tool and counter callbacks."""
from decimal import Decimal
import re
import time

from .policy import WATER_PERKS, nonnegative
from .retail import RetailShift, buyer_budget
from .shift import Review, Shift, StaleActionBeforeDispatch, PROFILE
from .water_appearance import SKIP as VISUAL_WATER_SKIP, from_item_detail
from .water_memory import read_item_water_memory
from .water_customers import BUY_INTENTS, SELL_INTENTS, assessment, batch_matches
from . import water_staples as staples

WATER_PROFILE = PROFILE | {'scenario_id':'water_merchant', 'perk_ids':list(WATER_PERKS)}
BOTTLES = {'瓶装水（小）', '瓶装水（标准）', '瓶装水（大）'}
GRADES = ('沟渠水', '铁锈水', '幽灵水', '基础水', '优质水', '纯水')
KIT = '水质检测试剂盒'
STRIP = '水质检测试纸'
PURIFIER = '海德拉科技微型净水器'
LABELER = '标签打印机'
PRINTER = '水瓶打印机'
SMALL_BOTTLE = '瓶装水（小）'
SMALL_PRINT_COST = 4
VENDOR = '水贩'
TRIAL_BUY_CAP = 40
EXTRA_CASH_RESERVE = 45


def plain(text):
    return re.sub(r'<[^>]+>', '', text or '').strip()


def small_print_control(rows):
    # The Rev13 localized button differs from the older Wiki caption.
    matches = [r for r in rows if r.get('available') is True and r.get('disabled') is False
               and r.get('requires_hold') is False and plain(r.get('text')) in {'打印小号水瓶','开始打印流程'}
               and str(r.get('action_id','')).startswith('machine_button:')]
    return matches[0] if len(matches)==1 else None


def single_pattern(pattern, text):
    hits = re.findall(pattern, plain(text))
    if len(hits) != 1:
        raise Review('missing_or_ambiguous_native_water_reading')
    return hits[0]


def volume(text):
    amount, capacity = map(int, single_pattern(r'(\d+)\s*m[lL]\s*/\s*(\d+)\s*m[lL]', text))
    if not 0 <= amount <= capacity or capacity <= 0:
        raise Review('invalid_native_water_volume')
    return amount, capacity


def durability(text):
    now, maximum = map(int, single_pattern(r'耐久度[：:]\s*(\d+)\s*/\s*(\d+)', text))
    if not 0 <= now <= maximum or maximum <= 0:
        raise Review('invalid_native_water_durability')
    return now, maximum


def grade(text, *, labelled=False):
    text = plain(text)
    prefix = r'(?:\[\s*(?:已贴标|标签)\s*\]|(?:已贴标|标签)[：:])' if labelled else r'(?:\[\s*已检测\s*\]|已检测[：:])'
    m = re.fullmatch(r'(?:'+prefix+r'\s*)?('+'|'.join(GRADES)+r')', text)
    return m[1] if m else None


def verify_certified_bottle(text, batch):
    tags = [line for line in plain(text).splitlines() if re.match(r'^\s*\[标签\]', line)]
    if (volume(text)[0]!=batch['amount_ml'] or len(tags)!=1
            or grade(tags[0],labelled=True)!=batch['product']['grade']):
        raise Review('certified_water_volume_or_label_changed')


def strip_sample(row, tool, target):
    if (row.get('available') is not True or row.get('kind')!='water_strip' or row.get('tool_item_id')!=tool
            or row.get('item_id')!=target or row.get('sample_mode')!='single_use_strip_snapshot'
            or not nonnegative(row.get('scan_sequence'))):
        raise Review('strip_not_bound_to_this_fresh_water_sample')
    seen = grade(row.get('tested'))
    number = single_pattern(r'(?<![\d.,-])(\d+(?:[.,]\d+)?)\s*%', row.get('purity_display'))
    purity = Decimal(number.replace(',','.'))
    expected = next((g for lim,g in ((Decimal('99.9'),'纯水'),(99,'优质水'),(98,'基础水'),
                                   (96,'幽灵水'),(90,'铁锈水'),(0,'沟渠水')) if purity>=lim),None)
    if seen is None or seen!=expected or purity>100:
        raise Review('native_grade_and_purity_disagree')
    return {'grade':seen,'label':grade(row.get('labelled'),labelled=True), 'purity':str(purity),
            'item_id':target, 'strip_id':tool, 'scan_sequence':row['scan_sequence']}


def reusable_raw(detail, ident):
    memo = read_item_water_memory(detail, ident)
    if not memo['available'] or memo['evidence'].get('kind') != 'water_strip':
        return None
    saved = memo['evidence']
    try:
        sample = strip_sample(saved, saved.get('tool_item_id'), ident)
    except (Review, TypeError):
        return None
    actual = Decimal(sample['purity'])
    if memo['split_count'] and min(abs(actual-edge) for edge in
            (Decimal('35'), Decimal('90'), Decimal('96'), Decimal('98'), Decimal('99'), Decimal('99.9'))) <= (
                Decimal(str(memo['rounding_allowance_pp'])) + Decimal('0.01')):
        return None
    return sample | {'historical':True, 'current_measurement':False, 'split_count':memo['split_count']}


def label_option(quote, measured):
    def option_grade(text):
        return grade(re.sub(r'\s*[（(]价值[：:]\s*[+-]?\d+%[）)]$', '', plain(text)), labelled=True)
    choices = [(r['category'],i) for r in quote.get('rows', []) for i,o in enumerate(r.get('options', []))
               if quote.get('kind')=='condition_labels' and option_grade(o)==measured and
               sum(option_grade(x) is not None for x in r.get('options', []))>=3]
    if len(choices)!=1 or not quote.get('quote_id'):
        raise Review('no_unique_native_water_grade_label_option')
    return choices[0]


def sale_allowed(trade, goods, initial_budget):
    quote = goods.get('offer')
    budget = buyer_budget(trade['negotiation_texts'])
    return (goods.get('owned') is True and goods.get('count')==1 and not goods.get('refusal')
            and trade['primary']['available'] is True and nonnegative(quote)
            and nonnegative(initial_budget) and nonnegative(budget) and 0<quote<=min(initial_budget,budget))


def verify_lot(tx, *, mode, ident, customer, cash, quote):
    goods = tx.get('goods',[])
    direction = {'buy':-1,'sell':1}[mode]
    if (tx.get('verified') is not True or tx.get('status')!='completed' or tx.get('mode')!=mode
            or tx.get('customer_id')!=customer or not nonnegative(cash) or not nonnegative(quote) or not quote
            or tx.get('price')!=quote or tx.get('cash_before')!=cash or tx.get('cash_after')!=cash+direction*quote
            or len(goods)!=1 or goods[0].get('item_id')!=ident or goods[0].get('count')!=1):
        raise Review('water_trade_receipt_identity_or_cash_unverified')


def counter_items(trade, containers):
    t = trade
    r = t['readiness']
    if (t.get('customer_id') is not None or t.get('queue_count')!=0 or t.get('store_state')!=1
            or t.get('can_close') is not True or t.get('dialogue_active') or r.get('dialogue_flow_pending')
            or r.get('negotiation_open') or r.get('interaction_blocked') or r.get('bell_locked')
            or r.get('can_arrange') is not True):
        raise Review('counter_cleanup_requires_current_safe_empty_queue')
    ids = t['containers']
    if any(not ids.get(side) for side in ('front','back','stock')) or len({ids[s] for s in ('front','back','stock')})!=3:
        raise Review('counter_or_stock_not_exposed')
    by_id = {row['container_id']:row for row in containers}
    result = []
    for side in ('front','back'):
        area = by_id.get(ids[side],{})
        members = area.get('members')
        goods = [g for g in t['goods'] if g.get('side')==side]
        if (area.get('content_complete') is not True or not isinstance(members,list)
                or len(set(members))!=len(members) or sorted(members)!=sorted(g['item_id'] for g in goods)):
            raise Review('counter_visibility_incomplete:'+side)
        for g in goods:
            if g.get('owned') is not True or not nonnegative(g.get('count')) or g['count']==0:
                raise Review('counter_item_not_known_owned:'+g['item_id'])
            result.append(g | {'container_id':ids[side]})
    return ids['stock'], result


class WaterShift(RetailShift):
    """Conservative proof runner, one separately tracked production batch per day."""
    multiple_verified_sales = False

    def __init__(self, client, scope, audit, *, pending=(), allow_bottled_fallback=False, faucet_source=None, starter_source=None, allow_staple_trading=False):
        super().__init__(client,scope,audit)
        self.used_strips = set()
        self.batch = None
        self.sale = None
        self.pending = list(pending)
        self.sold_batch = None
        self.purchase = None
        self.counter_cleanup = None
        self.production_pause = None
        self.customer_plans = set()
        self.last_customer = None
        self.allow_bottled_fallback = allow_bottled_fallback
        self.faucet_source = faucet_source
        self.starter_source = starter_source
        self.allow_staple_trading = allow_staple_trading
        self.staple_transactions = []

    def trade(self):
        view = super().trade()
        current, previous = view.get('customer_id'),self.last_customer
        last = previous.get('customer_id') if previous else None
        if last and current!=last:
            self.audit.log('water-customer-exit',assessment(previous) | {'day':self.day,
                           'outcome':'no_longer_current','next_customer_id':current,'cash':view.get('cash')})
        if current and current!=last:
            self.audit.log('water-customer-visit',assessment(view) | {'day':self.day,'cash':view.get('cash')})
        if current and current==last:
            keep = {key:previous.get(key) for key in ('customer_name','intent','header') if not view.get(key)}
            speech = list(dict.fromkeys((previous.get('observed_customer_speech') or []) +
                                        (view.get('observed_customer_speech') or [])))
            self.last_customer = view | keep | {'observed_customer_speech':speech}
        else:
            self.last_customer = view if current else None
        return view

    def run(self, day, *, purchases):
        self.day = day
        try:
            return super().run(day,purchases=purchases)
        except Review as error:
            if self.last_customer:
                self.audit.log('water-customer-outcome', assessment(self.last_customer) |
                               {'day':day,'outcome':'needs_review','reason':str(error)})
            raise

    def customer_plan(self, t, operation, reason, **extra):
        need = assessment(t)
        if not need['customer_id']:
            return
        self.customer_plans.add(need['customer_id'])
        pending = [{'item_id':b['final_id'],'grade':b['product']['grade'],'amount_ml':b['amount_ml']} for b in self.pending]
        self.audit.log('water-customer-assessment',need | {'day':self.day,'operation':operation,'reason':reason,
                       'cash':t.get('cash'),'native_budget':buyer_budget(t.get('negotiation_texts') or []),
                       'qualified_stock':pending,**extra})

    def customer_event(self, phase, t, *, purchases, choices=()):
        ident = t.get('customer_id')
        if not ident:
            return
        need = assessment(t)
        if phase=='before_choice':
            options = [a['label'] for a in choices]
            if need['kind']=='rent':
                plan, why = 'verify_rent_choice','requires_current_warden_quote_and_funds'
            elif need['customer_name']=='鉴定委员会成员' and options.count('[不加入]')==1:
                plan, why = 'decline_committee','not_a_water_route_commitment'
            else:
                plan, why = 'review_choice','no_mapped_safe_choice'
            self.customer_plan(t,plan,why,options=options)
        elif phase=='before_dismiss' and ident not in self.customer_plans:
            kind = need['kind']
            if kind=='water_buyer':
                why = 'no_verified_water_in_stock' if not self.pending else 'no_verified_water_offer'
            elif kind=='water_supply_lead':
                why = 'paid_water_probes_disabled' if not purchases else 'no_supported_verified_supply_offer'
            elif kind=='business_dialogue':
                why = 'dialogue_completed_no_trade_required'
            elif kind=='information_offer':
                why = 'information_purchase_not_in_working_capital_scope'
            elif kind=='barter':
                why = 'no_verified_barter_valuation_or_exchange_policy'
            elif kind=='unclassified':
                why = 'demand_not_visible_do_not_guess'
            else:
                why = 'not_a_verified_water_order'
            self.customer_plan(t,'dismiss_without_trade',why)
        elif phase in {'dismiss_verified','choice_verified'}:
            self.audit.log('water-customer-outcome',need | {'day':self.day,'outcome':phase})

    def named(self, label):
        return self.wait(lambda:self.find_named(label), 'missing_visible_water_item:'+label)

    def find_named(self, label):
        rows = [r for r in self.state('items')['data'] if r['label']==label and r['count']==1]
        return rows[0] if len(rows)==1 else None

    def visible(self, ident):
        return next((r for r in self.state('items')['data'] if r['item_id']==ident and r['count']==1),None)

    def info(self, ident):
        row = self.read('items.detail',{'item_id':ident})
        if not row.get('text') or row.get('item_id')!=ident:
            raise Review('missing_visible_item_tooltip')
        return row['text']

    @staticmethod
    def args_for(source, target):
        return {'item_id':source['item_id'],'target_item_id':target['item_id'],
                'item_token':source['observation']['token'],'target_item_token':target['observation']['token']}

    def apply(self, tool, item, proof):
        def operands():
            by_id = {r['item_id']:r for r in self.state('items')['data'] if r['count']==1}
            return (by_id[tool],by_id[item]) if tool in by_id and item in by_id else None
        args = self.args_for(*self.wait(operands,'water_operands_not_visible'))
        pre = self.read('items.targets',args)
        if not any(pre.get(x+'_may') is True and pre.get(x+'_can') is True for x in ('native','behaviour')):
            raise Review('water_original_target_not_usable')
        return self.change('items.use', args, proof)

    def use_box(self, box, opened):
        ident = box['item_id']
        def box_windows():
            return [r for r in self.state('windows')['data']['entries']
                    if ident in r.get('owner_item_ids',[]) and r.get('open') is True]
        current = box_windows()
        if bool(current)==opened:
            return
        if not opened:
            if len(current) != 1 or not current[0].get('id'):
                raise Review('ambiguous_water_storage_window')
            window = current[0]['id']

            def close_choice(windows):
                if len(windows) != 1 or windows[0]['id'] != window or windows[0].get('can_close') is not True:
                    raise Review('water_storage_window_changed_or_not_closable')
                choices = {k for k in windows[0].get('actions',[]) if k.startswith('window_close:')}
                if len(choices) != 1:
                    raise Review('water_storage_window_close_not_unique')
                return self.stable_choice(lambda a,_: a['id'] in choices,
                                          'water_storage_window_close_not_stable')

            view, action = close_choice(current)
            try:
                self.click(view,action,lambda:not box_windows())
            except StaleActionBeforeDispatch:
                # Only an exact original pre-dispatch rejection may trigger this path.
                # Re-plan a reversible close for the same window once; unknown results still stop.
                fresh = box_windows()
                if not fresh:
                    return
                new_view, new_action = close_choice(fresh)
                if new_view['state_version'] == view['state_version'] or new_action['id'] != action['id']:
                    raise Review('water_storage_window_close_was_not_refreshed')
                self.audit.log('water-storage-close-replanned', {'window_id':window, 'item_id':ident,
                               'old_version':view['state_version'], 'new_version':new_view['state_version']})
                self.click(new_view,new_action,lambda:not box_windows())
            return
        box = self.wait(lambda:self.visible(ident),'strip_box_not_visible')
        self.change('storage.open',{'item_id':ident,'item_token':box['observation']['token'],'open':True},box_windows)

    def count_fresh_strips(self, box, stock):
        if box['container_id'] != stock:
            raise Review('water_strip_kit_not_in_player_stock')
        self.use_box(box,True)
        windows = [r for r in self.state('windows')['data']['entries'] if r.get('open') is True
                   and r.get('owner_item_ids')==[box['item_id']]]
        if len(windows)!=1 or len(windows[0].get('container_ids') or [])!=1:
            raise Review('water_strip_kit_container_not_uniquely_exposed')
        window = windows[0]
        container = window['container_ids'][0]
        area = next((r for r in self.state('containers')['data'] if r.get('container_id')==container), {})
        items = [r for r in self.state('items')['data'] if r.get('container_id')==container
                 and r.get('window_id')==window['id']]
        members = area.get('members')
        if (area.get('content_complete') is not True or not isinstance(members,list)
                or sorted(members)!=sorted(r['item_id'] for r in items)
                or any(r['count']!=1 for r in items if r['label']==STRIP)):
            raise Review('water_strip_kit_contents_not_fully_observed')
        count = sum(r['label']==STRIP and r['item_id'] not in self.used_strips for r in items)
        self.use_box(box,False)
        return count

    def scan(self, ident, box):
        self.use_box(box,True)
        contents = lambda: next((r for r in self.state('items')['data'] if r['label']==STRIP and r['count']==1
                                 and r['item_id'] not in self.used_strips),None)
        strip = self.wait(contents,'no_exposed_unused_water_strip')['item_id']
        args = {'tool_item_id':strip,'item_id':ident}
        get = lambda: self.read('tools.read',args)
        self.apply(strip,ident,lambda:get().get('available') is True)
        row = get()
        sample = strip_sample(row,strip,ident)
        self.used_strips.add(strip)
        self.audit.log('water-strip',sample)
        self.change('tools.close',{'kind':'water_strip'},lambda:get().get('available') is False)
        # The binding can clear one frame before the panel's native close animation settles.
        time.sleep(.55)
        self.use_box(box,False)
        return sample

    def pour(self, source, dest):
        sv, sc = volume(self.info(source)); dv, dc = volume(self.info(dest))
        if sv<=0 or dv!=0:
            raise Review('water_requires_nonempty_source_and_empty_bottle')
        amount = min(sv,dc)
        self.apply(source,dest,lambda:volume(self.info(source))==(sv-amount,sc) and volume(self.info(dest))==(amount,dc))
        return amount

    def label_bottle(self, profile, labeler, box):
        ident = profile['item_id']
        args = {'item_id':ident}
        def quote():
            q = self.read('labels.inspect',args)
            return q if q.get('item_id')==ident and q.get('quote_id') else None
        # items.use returns invoked; the active binding is the business effect.
        self.apply(labeler,ident,quote)
        q = quote()
        category,index = label_option(q,profile['grade'])
        old_text = self.info(ident)
        self.change('labels.set',args|{'quote_id':q['quote_id'],'category':category,'index':index},
                    lambda:self.info(ident)!=old_text)
        closed = self.change('labels.close',{},lambda:self.visible(ident) is not None)
        if closed.get('open') is not False:
            raise Review('labeler_close_receipt_not_closed')
        # The original sample must remain bound to the same liquid, and ordinary
        # UI must show the new label. A changed dropdown alone proves neither.
        detail = self.read('items.detail',args)
        try:
            verify_certified_bottle(detail.get('text'), {'amount_ml':volume(old_text)[0], 'product':profile})
        except Review:
            return self.scan(ident,box)
        remembered = reusable_raw(detail,ident)
        if (remembered and remembered['split_count']==0 and all(remembered[k]==profile[k]
                for k in ('strip_id','scan_sequence','grade','purity'))):
            self.audit.log('water-label-verified-without-rescan',{'item_id':ident,'grade':profile['grade'],
                           'strip_id':profile['strip_id'],'liquid_unchanged':True})
            return profile | {'label':profile['grade'],'label_verification':'ordinary_tooltip_after_label_action'}
        return self.scan(ident,box)

    def print_small_bottle(self, stock, cash):
        machine = self.named(PRINTER)
        ident = machine['item_id']
        if machine.get('container_id') != stock:
            raise Review('bottle_printer_not_in_main_stock')
        def inspect():
            m = self.read('machines.inspect', {'item_id':ident})
            if m.get('item_id') != ident:
                raise Review('bottle_printer_identity_unverified')
            return m

        def output(m):
            slots = [slot for slot in m.get('containers',[]) if slot.get('native_role')=='output'
                     and slot.get('content_complete') is True and slot.get('action_exposed') is True
                     and slot.get('container_id') and isinstance(slot.get('members'),list)]
            return slots[0] if len(slots)==1 else None

        self.use_box(machine,True)
        def ready():
            m = inspect()
            return m if m.get('window_open') is True and output(m) else None
        m = self.wait(ready,'bottle_printer_output_not_exposed',seconds=6)
        original = output(m)
        power = m.get('power_source') or {}
        battery,energy = power.get('item_id'),power.get('energy_kj')
        if not battery or not nonnegative(energy) or energy<SMALL_PRINT_COST:
            raise Review('bottle_printer_requires_known_loaded_battery_with_4kj')
        if original['members']:
            raise Review('bottle_printer_output_not_empty_review_before_printing')
        control = small_print_control(m.get('controls',[]))
        if control is None:
            self.audit.log('water-printer-blocked',{'item_id':ident,'controls':m.get('controls',[]),'energy_kj':energy})
            raise Review('native_small_bottle_print_control_not_uniquely_available')
        aid = control['action_id']
        self.audit.log('water-printer-intent',{'item_id':ident,'output_id':original['container_id'],
                                             'battery_id':battery,'energy_kj':energy,'cash':cash,'action_id':aid})

        def printed():
            fresh=inspect(); new=output(fresh); p=fresh.get('power_source') or {}
            if (not new or new['container_id']!=original['container_id'] or len(new['members'])!=1
                    or p.get('item_id')!=battery or p.get('energy_kj')!=energy-SMALL_PRINT_COST):
                return None
            return {'item_id':new['members'][0],'energy_after':p['energy_kj']}
        def button_choice():
            return self.stable_choice(lambda a,_:a['id']==aid,'native_small_bottle_print_action_not_stable')

        actions, button = button_choice()
        try:
            self.click(actions,button,printed)
        except StaleActionBeforeDispatch:
            # This receipt proves no print callback ran. Take a fresh full machine
            # observation before arranging a second attempt; do not replay a request.
            live = ready()
            p = (live.get('power_source') or {}) if live else {}
            next_control = small_print_control(live.get('controls',[])) if live else None
            if (not live or output(live)['container_id']!=original['container_id'] or output(live)['members'] or p.get('item_id')!=battery or p.get('energy_kj')!=energy
                    or next_control is None or next_control['action_id']!=aid or self.trade()['cash']!=cash):
                raise Review('bottle_print_premise_changed_after_stale_pre_rejection')
            next_actions,next_button = button_choice()
            if next_actions['state_version']==actions['state_version']:
                raise Review('bottle_print_observation_not_refreshed')
            self.audit.log('water-printer-replanned',{'item_id':ident,'action_id':aid,
                           'before_version':actions['state_version'],'after_version':next_actions['state_version']})
            self.click(next_actions,next_button,printed)
        verified = printed()
        if not verified or self.trade()['cash']!=cash:
            raise Review('bottle_printer_wallet_or_material_delta_unverified')
        bottle = self.wait(lambda:self.visible(verified['item_id']),'printed_bottle_not_exposed')
        if (bottle['container_id']!=original['container_id'] or bottle['label']!=SMALL_BOTTLE
                or volume(self.info(bottle['item_id']))!=(0,450)):
            raise Review('native_print_output_is_not_same_empty_450ml_bottle')
        self.selected_move(bottle,stock)
        self.use_box(machine,False)
        self.audit.log('water-printer-verified',{'printer_id':ident,'bottle_id':bottle['item_id'],
                     'battery_id':battery,'energy_before':energy,'energy_after':verified['energy_after'],
                     'cash_delta':0,'volume_ml':0,'capacity_ml':450,'destination':stock})
        return bottle['item_id']

    def prepare_day(self, day, *, purchases):
        self.prepare_water(day)
        if self.allow_staple_trading:
            self.display_staple(day)

    def prepare_water(self, day):
        t = self.wait(lambda: (r if (r:=self.trade())['store_state']==2 and r['containers'].get('stock')
                              and r['readiness']['can_arrange'] and not r['customer_id'] else None),
                      'water_morning_stock_not_exposed')
        stock = t['containers']['stock']
        self.production_pause = None
        box = self.named(KIT)
        strips = self.count_fresh_strips(box,stock)
        purifier_now,_ = durability(self.info(self.named(PURIFIER)['item_id']))
        empty, sources, inventory = {}, [], []
        for r in self.state('items')['data']:
            if r['container_id']==stock and r['count']==1 and r['label'] in BOTTLES:
                n,c = volume(self.info(r['item_id']))
                inventory.append({'item_id':r['item_id'],'label':r['label'],'ml':n,'capacity_ml':c})
                if n==0 and r['label'] not in empty:
                    empty[r['label']] = r['item_id']
                elif n and r['label']=='瓶装水（大）':
                    sources.append(r['item_id'])
        rent = self.rent()
        self.audit.log('water-morning-inventory',{'day':day,'cash':t['cash'],'rent_reserve':rent,
                       'bottles':inventory,'certified_unsold':[b['final_id'] for b in self.pending],
                       'fresh_strips':strips,'purifier_durability':purifier_now})
        if t['cash']<rent:
            raise Review('water_morning_cash_below_rent_reserve')
        if day>=3 and self.pending:
            shelf=self.shelf()['container_id']
            old=[self.visible(b['final_id']) for b in self.pending]
            if any(not row or row['container_id'] not in (stock,shelf) for row in old):
                raise Review('water_carryover_bottle_not_exposed')
            for batch in self.pending:
                verify_certified_bottle(self.info(batch['final_id']),batch)
            if not any(row['container_id']==shelf for row in old):
                self.selected_move(old[-1],shelf,shelf_action='stock')
            self.audit.log('water-reuse-certified-stock',{'day':day,'bottles':[b['final_id'] for b in self.pending]})
            return
        def supplies(required):
            if strips >= required and purifier_now >= (8 if day==1 else 5):
                return True
            if day<6:
                raise Review('opening_water_production_supplies_insufficient')
            self.production_pause = 'not_enough_fresh_strips' if strips < required else 'purifier_durability_insufficient'
            self.audit.log('water-production-paused',{'day':day,'reason':self.production_pause,
                           'fresh_strips':strips,'required_strips':required,'cash':t['cash'],'rent_reserve':rent})
            return False

        if not supplies(2 if day<=2 else 1):
            return
        final = None
        if day==1 and len(sources)==1 and '瓶装水（标准）' in empty:
            source, final, origin = sources[0],empty['瓶装水（标准）'],'starter'
        elif day==2 and '瓶装水（大）' in empty and '瓶装水（小）' in empty:
            source, final, origin = empty['瓶装水（大）'],empty['瓶装水（小）'],'native_faucet'
            faucet = self.named('水龙头')['item_id']
            if '工业排放管' not in plain(self.info(faucet)):
                raise Review('original_faucet_not_connected_to_industrial_pipe')
            before,capacity = volume(self.info(source))
            if before:
                raise Review('native_faucet_requires_empty_vessel')
            # Check the original item-target affordance directly. A network purchase
            # is not needed merely to exercise a faucet granted by the starting perk.
            cash = self.trade()['cash']
            self.apply(source,faucet,lambda:volume(self.info(source))==(capacity,capacity))
            if self.trade()['cash']!=cash:
                raise Review('starting_perk_faucet_unexpected_cash_delta')
            self.audit.log('water-faucet-fill',{'faucet_id':faucet,'item_id':source,'before_ml':before,
                                                 'after_ml':capacity,'cash_delta':0})
        elif day>=3:
            candidates = [(self.faucet_source,'native_faucet_leftover')]
            if day >= 6:
                candidates.append((self.starter_source,'starter_leftover'))
            source = None
            for ident, candidate in candidates:
                row = self.visible(ident) if ident else None
                if (row and row['container_id']==stock and row['label']=='瓶装水（大）'
                        and volume(self.info(ident))[0]>=450):
                    source,origin = ident,candidate
                    break
            if source is None:
                self.production_pause = 'no_tracked_source_for_450ml_batch'
                self.audit.log('water-production-paused',{'day':day,'reason':self.production_pause,
                               'fresh_strips':strips,'cash':t['cash'],'rent_reserve':rent})
                return
        else:
            raise Review('missing_expected_separate_starter_or_faucet_vessels')
        remembered = reusable_raw(self.read('items.detail',{'item_id':source}),source)
        if not supplies(1 if remembered else 2):
            return
        raw = remembered or self.scan(source,box)
        self.audit.log('water-sample-decision',{'day':day,'item_id':source,'origin':origin,
                       'assessment':'reuse_same_lot' if remembered else 'use_new_strip','sample':raw})
        expected_grade = '幽灵水' if origin in ('starter','starter_leftover') else '铁锈水'
        if raw['grade']!=expected_grade:
            raise Review('water_raw_grade_differs_from_natural_fixture')
        if final is None:
            final = empty.get(SMALL_BOTTLE) or self.print_small_bottle(stock,t['cash'])
        source_before_ml = volume(self.info(source))[0]
        amount = self.pour(source, final)
        purifier = self.named(PURIFIER)['item_id']
        left,total = durability(self.info(purifier)); use = (amount+99)//100
        if left<use:
            raise Review('native_purifier_durability_insufficient')
        self.apply(purifier, final, lambda:durability(self.info(purifier))==(left-use,total))
        product = self.scan(final,box)
        if GRADES.index(product['grade'])<GRADES.index('基础水') or Decimal(product['purity'])<=Decimal(raw['purity']):
            raise Review('bottled_water_not_improved_to_sale_grade')
        if product['label']!=product['grade']:
            product = self.label_bottle(product,self.named(LABELER)['item_id'],box)
        if product['label']!=product['grade'] or volume(self.info(final))[0]!=amount:
            raise Review('water_final_volume_or_label_unverified')
        shelf = self.shelf()['container_id']
        item = self.wait(lambda:self.visible(final),'verified_bottle_no_longer_visible')
        self.selected_move(item,shelf,shelf_action='stock')
        self.batch = {'day':day,'origin':origin,'source_id':source,'final_id':final, 'amount_ml':amount,
                      'raw':raw, 'product':product,'purifier_id':purifier,'durability_before':left,
                      'durability_after':left-use,'strip_ids':sorted(self.used_strips),
                      'source_before_ml':source_before_ml,'source_remaining_ml':source_before_ml-amount}
        self.pending.append(self.batch)
        self.audit.log('water-opening-batch',self.batch)
        if day==1:
            sign = self.named('水霓虹灯牌')
            if sign['container_id']!=shelf:
                self.selected_move(sign,shelf,shelf_action='stock')
        observed = self.shelf()
        self.audit.log('water-preopening-showcase',{'goods':observed['goods'],
                       'forecast_if_visible':observed['customer_information']})

    def display_staple(self, day):
        """Add a lure, never withdraw or replace water or the supplier sign."""
        t, shelf = self.trade(), self.shelf()
        stock, dest = t['containers']['stock'], shelf['container_id']
        if t['store_state']!=2 or t['customer_id'] or t['queue_count']:
            raise Review('staple_display_outside_preopening')
        occupied = [g for g in shelf['goods'] if staples.staple(g)]
        if occupied:
            return
        for item in self.state('items')['data']:
            if item['container_id']!=stock or not staples.staple(item):
                continue
            preview = self.read('items.move.preview',{'item_id':item['item_id'],'container_id':dest,'count':1})
            if (preview.get('available') is not True or preview.get('stack_target_id') is not None
                    or preview.get('container_id')!=dest):
                continue
            self.selected_move(item,dest,shelf_action='stock')
            self.audit.log('water-staple-display',{'day':day,'item_id':item['item_id'],'label':item['label']})
            return

    def handle_customer(self, t, *, purchases):
        if not self.allow_staple_trading:
            return super().handle_customer(t,purchases=purchases)
        customer, intent = t['customer_id'],t['intent']
        if intent in BUY_INTENTS:
            initial = self.panel(customer,True)
            # Native open is reported before all visible TMP budget/interest nodes settle.
            deadline = time.monotonic()+3
            while buyer_budget(initial.get('negotiation_texts') or []) is None and time.monotonic()<deadline:
                time.sleep(.35)
                fresh = self.trade()
                if fresh['customer_id']!=customer:
                    break
                initial = fresh
            need = assessment(initial)
            if need['kind'] in {'water_buyer','water_requirements_unclear'}:
                if need['kind']=='water_buyer':
                    self.customer_plan(initial,'evaluate_water_order','prioritize_current_water_demand',
                                       direction='customer_buys')
                    self.offer_sale(customer)
                else:
                    self.customer_plan(initial,'no_sale',need['evidence'],direction='customer_buys')
            else:
                self.sell_staple(customer,initial)
        if intent in SELL_INTENTS:
            live = self.trade()
            if live['customer_id']!=customer:
                self.customer_plan(t,'no_purchase','customer_left_before_supply_inspection',direction='customer_sells')
            elif purchases and self.offer_purchase(customer):
                self.customer_plan(live,'water_supply_acquired','one_verified_purchase_per_visit',direction='customer_sells')
            else:
                self.buy_staple(customer,live)
        return False

    def sell_staple(self, customer, initial):
        direction = 'customer_buys'
        budget = buyer_budget(initial.get('negotiation_texts') or [])
        # For a dual-direction seller the tablet initially may show only our funds.
        # Probe only explicit matching speech, and still require native buyer budget
        # and a sale button after staging. Never commit an unpriced trade.
        wants, _ = staples.spoken_tags(initial)
        probe = initial['intent']=='SELLNBUY' and budget is None and bool(wants)
        if not budget and not probe:
            self.customer_plan(initial,'no_sale','no_current_native_budget',direction=direction)
            return False
        t = self.panel(customer,False)
        stock, back = (t['containers'].get(k) for k in ('stock','back'))
        if not stock or not back or any(g['side']=='back' for g in t['goods']):
            self.customer_plan(initial,'no_sale','counter_not_clear_for_one_lot',direction=direction)
            return False
        shelf = self.shelf()['container_id']
        ledger = self.read('shop.ledger')
        if ledger['actual_cash']!=t['cash']:
            raise Review('staple_sale_wallet_out_of_sync')
        paid = staples.book(ledger)[0]
        inventory = [i for i in self.state('items')['data'] if i['container_id'] in (stock,shelf) and staples.staple(i)]
        candidates = [(i,floor) for i in inventory if staples.matches(initial,i)
                      and (floor:=staples.sale_floor(i,ledger)) is not None and (probe or floor<=budget)]
        if not candidates:
            self.customer_plan(initial,'no_sale','no_matching_safe_stock_within_budget',direction=direction,
                               inventory=[{'item_id':i['item_id'],'label':i['label']} for i in inventory])
            return False
        # A single probe for an unrestricted buyer, or a single matched offer.
        item,floor = min(candidates,key=lambda x:(x[0]['item_id'] not in paid,x[1],x[0]['item_id']))
        ident = item['item_id']
        self.customer_plan(initial,'stage_one_staple','visible_stock_matches_or_unrestricted_quote_probe',
                           direction=direction,item_id=ident,label=item['label'],minimum_price=floor)
        staged = self.selected_move(item,back)
        self.panel(customer,True)
        final,q = self.wait(lambda:self.goods_on_back(customer,ident),'staple_sale_quote_not_seen')
        quote,remaining = q.get('offer'),buyer_budget(final.get('negotiation_texts') or [])
        ok = (q.get('label')==item['label'] and staples.matches(final,q)
              and assessment(final)['kind'] not in {'water_buyer','water_requirements_unclear'}
              and sale_allowed(final,q,remaining if probe else budget) and quote>=floor and final['cash']==t['cash']
              and (final['primary'].get('label') or '').startswith('出售'))
        self.customer_plan(final,'submit_staple_sale' if ok else 'return_staple_to_stock',
                           'native_offer_covers_floor' if ok else 'native_quote_budget_margin_or_match_failed',
                           direction=direction,item_id=ident,label=item['label'],offer=quote,minimum_price=floor,
                           remaining_budget=remaining,refusal=q.get('refusal'))
        if not ok:
            self.panel(customer,False)
            self.selected_move(staged,stock)
            return False
        self.settle_staple('sell',customer,final,q,item['label'],purchase_cost=paid[ident][1] if ident in paid else None)
        return True

    def buy_staple(self, customer, observed):
        direction = 'customer_sells'
        t = self.purchase_surface(customer)
        if t is None:
            self.customer_plan(observed,'no_purchase','no_complete_operable_supplier_counter',direction=direction)
            return False
        stock,back = (t['containers'].get(k) for k in ('stock','back'))
        if not stock or not back or any(g['side']=='back' for g in t['goods']):
            self.customer_plan(t,'no_purchase','counter_not_clear_for_one_lot',direction=direction)
            return False
        rows = [g for g in t['goods'] if g['owned'] is False and g['side']=='front']
        offers = [{'item_id':g['item_id'],'label':g['label'],'count':g['count']} for g in rows]
        ledger, reserve = self.read('shop.ledger'), self.rent()+EXTRA_CASH_RESERVE
        if t['cash']!=ledger['actual_cash']:
            raise Review('staple_purchase_wallet_out_of_sync')
        shelf = self.shelf()['container_id']
        inventory = [i for i in self.state('items')['data'] if i['container_id'] in (stock,shelf)]
        limits = {g['label']:staples.buy_limit(g['label'],inventory,ledger,day=self.day,cash=t['cash'],reserve=reserve)
                  for g in rows if staples.staple(g)}
        candidates = [g for g in rows if staples.staple(g) and limits[g['label']]>0]
        if not candidates:
            why = 'no_whitelisted_single_unit' if not limits else 'inventory_or_cash_caps_block_purchase'
            self.customer_plan(t,'no_purchase',why,direction=direction,visible_offers=offers,reserved_cash=reserve,
                               purchase_limits=limits)
            return False
        self.customer_plan(t,'inspect_staple_offers','working_capital_candidate_requires_native_quote',
                           direction=direction,visible_offers=offers,reserved_cash=reserve,purchase_limits=limits)
        realized = staples.book(ledger)[2]
        tried = set()
        for candidate in sorted(candidates,key=lambda g:(g['label'] not in realized,staples.PRICE[g['label']],g['item_id'])):
            label,ident = candidate['label'],candidate['item_id']
            if label in tried:
                continue
            tried.add(label)
            if len(tried)>3:
                break
            fresh = self.trade()
            g = next((r for r in fresh['goods'] if r['item_id']==ident and r['label']==label
                      and staples.staple(r) and r['owned'] is False and r['side']=='front'),None)
            if not g or fresh['customer_id']!=customer or fresh['cash']!=t['cash']:
                raise Review('staple_supplier_changed_before_stage')
            self.change('trade.stage',{'customer_id':customer,'item_id':ident,'item_token':g['item_token']})
            self.panel(customer,True)
            final,q = self.wait(lambda:self.goods_on_back(customer,ident),'staple_purchase_quote_not_seen')
            quote,limit = q.get('offer'),limits[label]
            ok = (q.get('owned') is False and q.get('label')==label and staples.staple(q)
                  and nonnegative(quote) and 0<quote<=limit and not q.get('refusal')
                  and final['primary']['available'] is True and final['cash']==t['cash']
                  and (final['primary'].get('label') or '').startswith('购买'))
            self.customer_plan(final,'submit_staple_purchase' if ok else 'return_staple_to_customer',
                               'native_offer_within_working_capital_limits' if ok else 'native_quote_or_limit_failed',
                               direction=direction,item_id=ident,label=label,offer=quote,purchase_limit=limit,
                               refusal=q.get('refusal'),reserved_cash=reserve)
            if ok:
                self.settle_staple('buy',customer,final,q,label)
                self.panel(customer,False)
                owned = self.wait(lambda:self.visible(ident),'purchased_staple_not_visible')
                if owned['container_id']!=stock:
                    self.selected_move(owned,stock)
                return True
            self.panel(customer,False)
            _,back_row = self.wait(lambda:self.goods_on_back(customer,ident),'refused_staple_not_seen')
            self.change('trade.stage',{'customer_id':customer,'item_id':ident,
                                      'item_token':back_row['item_token'],'side':'front'})
        return False

    def settle_staple(self, mode, customer, view, item, label, *, purchase_cost=None):
        ident, quote = item['item_id'], item['offer']
        tx = self.change('trade.'+mode,{'customer_id':customer,'item_id':ident,
                                       'item_token':item['item_token'],'expected_price':quote})
        verify_lot(tx,mode=mode,ident=ident,customer=customer,cash=view['cash'],quote=quote)
        if (tx.get('day')!=self.day or tx['goods'][0].get('label')!=label
                or self.trade()['cash']!=tx['cash_after']):
            raise Review('staple_receipt_day_label_or_native_wallet_mismatch')
        self.staple_transactions.append(tx)
        self.audit.log('water-staple-'+mode+'-verified',{'transaction':tx,'customer_id':customer,
                       'tracked_unit_cost':purchase_cost,
                       'realized_resale_margin':None if purchase_cost is None else quote-purchase_cost})

    def consider_sale(self, trade):
        return trade.get('intent') in {'BUY','SELLNBUY'}

    def check_customer_bottles(self, view, source=None):
        candidates = []
        for row in view['goods']:
            if not (row['side']=='front' and row['owned'] is False and row['label'] in BOTTLES):
                continue
            detail = self.read('items.detail',{'item_id':row['item_id']})
            text = detail.get('text') if detail.get('item_id')==row['item_id'] else None
            try:
                fill,capacity = volume(text)
            except Review:
                fill,capacity = None,None
            candidates.append({'item_id':row['item_id'],'label':row['label'],'count':row['count'],
                               'measured_ml':fill,'capacity_ml':capacity})
        if not candidates:
            return True
        if source:
            first_empty = next((p for p in candidates if p['measured_ml']==0 and p['count']==1),None)
            if first_empty:
                rows = {r['item_id']:r for r in self.state('items')['data'] if r['count']==1}
                have, want = rows.get(source['item_id']), rows.get(first_empty['item_id'])
                if have and want:
                    native = self.read('items.targets',self.args_for(have,want))
                    first_empty['native_target_observation'] = {
                        k:native.get(k) for k in ('native_may','native_can','behaviour_may','behaviour_can')}
        could_be_refill = any(row['measured_ml'] in (0,None) for row in candidates)
        proceed = not could_be_refill or self.allow_bottled_fallback
        self.audit.log('water-customer-bottles',{'customer_id':view['customer_id'],'candidates':candidates,
                         'refill':'direct_customer_owned_target_unsupported',
                         'sale_path':'own_bottle_only' if proceed else 'held_for_refill_review',
                         'bottled_fallback_enabled':self.allow_bottled_fallback})
        return proceed

    def offer_sale(self, customer):
        current = self.trade()
        if current.get('customer_id') != customer:
            raise Review('water_customer_changed_before_assessment')
        def plan(view, operation, reason, **extra):
            self.customer_plan(view,operation,reason,direction='customer_buys',**extra)

        need = assessment(current)
        if self.sale or not self.pending:
            if need['kind']=='water_buyer':
                plan(current,'no_sale','no_verified_water_in_stock' if not self.pending
                                   else 'daily_sale_limit_reached')
            return False
        # Opening the current buyer's panel is reversible and may expose the
        # attraction reason, budget and any additional *current* customer speech.
        initial = self.panel(customer,True)
        need = assessment(initial)
        if need['kind']!='water_buyer':
            plan(initial,'no_sale',need['evidence'])
            return False
        compatible = [b for b in self.pending if batch_matches(need,b)]
        if not compatible:
            plan(initial,'no_sale','verified_stock_does_not_match_grade')
            return False
        budget = buyer_budget(initial['negotiation_texts'])
        if not budget:
            plan(initial,'no_sale','no_current_native_budget')
            return False
        view = self.panel(customer,False)
        back,stock = (view['containers'].get(k) for k in ('back','stock'))
        if not back or not stock or any(g['side']=='back' for g in view['goods']):
            plan(initial,'no_sale','counter_not_clear_for_one_lot')
            return False
        shelf = self.shelf()['container_id']
        choices = [(batch,item) for batch in reversed(compatible)
                   if (item:=self.visible(batch['final_id'])) and item['container_id'] in (stock,shelf)]
        if not choices:
            raise Review('water_certified_inventory_not_exposed')
        batch,item = choices[0]
        if not self.check_customer_bottles(view,item):
            plan(initial,'hold_customer_bottle','direct_customer_owned_refill_unavailable')
            return False
        ident = batch['final_id']
        verify_certified_bottle(self.info(ident),batch)
        plan(initial,'stage_one_verified_bottle','matching_grade_and_current_budget',
                           item_id=ident,grade=batch['product']['grade'],amount_ml=batch['amount_ml'])
        self.selected_move(item,back)
        self.panel(customer,True)
        t,g = self.wait(lambda:self.goods_on_back(customer,ident),'water_single_bottle_quote_not_seen')
        quote = g.get('offer'); remaining = buyer_budget(t['negotiation_texts'])
        permitted = batch_matches(assessment(t),batch) and sale_allowed(t,g,budget)
        plan(t,'submit_sale' if permitted else 'return_bottle_to_stock',
                           'native_quote_and_grade_verified' if permitted else 'native_quote_or_grade_not_acceptable',
                           item_id=ident,quote=quote,refusal=g.get('refusal'),remaining_budget=remaining)
        self.audit.log('water-sale-decision',{'item_id':ident,'customer_id':customer,'header':t['header'],'offer':quote,'budget':remaining,
                                             'refusal':g.get('refusal'),'accepted':permitted})
        if not permitted:
            self.panel(customer,False)
            self.selected_move(self.wait(lambda:self.visible(ident),'refused_bottle_missing'),stock)
            return False
        self.sale = self.change('trade.sell',{'item_id':ident,'customer_id':customer,
                                              'item_token':g['item_token'],'expected_price':quote})
        verify_lot(self.sale,mode='sell',ident=ident,customer=customer,cash=t['cash'],quote=quote)
        self.sold_batch = batch
        self.pending.remove(batch)
        self.audit.log('water-sale-verified',{'transaction':self.sale,'batch':batch})
        return True

    def offer_purchase(self, customer):
        if self.production_pause or self.purchase or self.trade().get('customer_name')!=VENDOR:
            return False
        t = self.purchase_surface(customer)
        if not t or any(g['side']=='back' for g in t['goods']):
            return False
        stock = t['containers'].get('stock')
        cash = t['cash']
        if not stock or cash!=self.read('shop.ledger')['actual_cash']:
            return False
        limit = min(TRIAL_BUY_CAP,cash-self.rent()-EXTRA_CASH_RESERVE)
        if limit<=0:
            return False
        rows = sorted((g for g in t['goods'] if g['owned'] is False and g['side']=='front'
                       and g['label'] in BOTTLES and g['count']==1),
                      key=lambda g:({'瓶装水（小）':0,'瓶装水（标准）':1,'瓶装水（大）':2}[g['label']],g['item_id']))
        self.customer_plan(t,'inspect_vendor_offers','manual_probe_enabled_quote_and_quality_required',
                           visible_lots=len(rows),purchase_limit=limit)
        self.audit.log('water-vendor-visible-offers',{'customer_id':customer,'items':rows,'limit':limit})
        for row in rows[:2]:
            ident = row['item_id']
            # Naked-eye screening comes before touching the strip kit. A dark or
            # red bottle is not worth a trial buy; it is not a measured grade.
            detail = self.read('items.detail',{'item_id':ident})
            if detail.get('item_id')!=ident or not detail.get('text'):
                raise Review('missing_visible_item_tooltip')
            visual = from_item_detail(detail,ident)
            if visual.get('assessment') in VISUAL_WATER_SKIP:
                self.customer_plan(t,'skip_discolored_water_without_strip',visual['assessment'],
                                   offered_item_id=ident,water_appearance=visual)
                continue
            if visual.get('reason')=='empty_container' or volume(detail['text'])[0]==0:
                continue
            prior = reusable_raw(detail,ident)
            if prior and prior['split_count']==0:
                sample = prior
            else:
                sample = self.scan(ident,self.named(KIT))
            if GRADES.index(sample['grade'])>=GRADES.index('基础水'):
                continue
            fresh = self.trade()
            current = next((g for g in fresh['goods'] if g['item_id']==ident and g['owned'] is False and g['side']=='front'),None)
            if not current or fresh['customer_id']!=customer or fresh['cash']!=cash:
                raise Review('native_vendor_changed_after_water_scan')
            self.change('trade.stage',{'customer_id':customer,'item_id':ident,'item_token':current['item_token']})
            self.panel(customer,True)
            t,q = self.wait(lambda:self.goods_on_back(customer,ident),'native_water_vendor_quote_missing')
            offer = q.get('offer')
            ok = (q.get('owned') is False and q.get('count')==1 and nonnegative(offer) and 0<offer<=limit
                  and not q.get('refusal') and t['primary']['available'] is True and t['cash']==cash)
            self.audit.log('water-vendor-purchase-decision',{'item_id':ident,'sample':sample,'offer':offer,
                                                            'limit':limit,'accepted':ok})
            if not ok:
                self.panel(customer,False)
                _,fresh = self.wait(lambda:self.goods_on_back(customer,ident),'vendor_quote_item_disappeared')
                self.change('trade.stage',{'customer_id':customer,'item_id':ident,
                                          'item_token':fresh['item_token'],'side':'front'})
                continue
            tx = self.change('trade.buy', {'customer_id':customer,'item_id':ident,
                                            'item_token':q['item_token'],'expected_price':offer})
            verify_lot(tx,mode='buy',ident=ident,customer=customer,cash=cash,quote=offer)
            self.panel(customer,False)
            owned = self.wait(lambda:self.visible(ident),'purchased_water_item_not_visible')
            if owned['container_id']!=stock:
                self.selected_move(owned,stock)
            self.purchase = {'origin':'paid_vendor','transaction':tx,'raw':sample,'stock_id':stock}
            self.audit.log('water-vendor-purchase-verified',self.purchase)
            return True
        return False

    def before_close(self, day):
        trade = self.trade()
        ready = trade['readiness']
        if (ready.get('negotiation_open') is True and ready.get('can_close_trade') is True
                and trade.get('customer_id') is None and trade.get('queue_count')==0 and trade.get('can_close') is True
                and not trade.get('dialogue_active') and not ready.get('dialogue_flow_pending')):
            # REV13 can leave the last customer's empty tablet open after departure.
            # Only close that observed native UI; do not fabricate a customer ID.
            def settled():
                fresh = self.trade()
                return (fresh if fresh.get('customer_id') is None and fresh.get('queue_count')==0
                        and fresh['readiness'].get('negotiation_open') is False else None)
            self.shop('close_trade',settled)
            trade = self.trade()
        stock, items = counter_items(trade,self.state('containers')['data'])
        before_shelf = self.shelf()
        cash = trade['cash']
        self.audit.log('water-counter-clear-intent',{'day':day,'stock_id':stock,'cash':cash,'items':items})
        for item in items:
            self.selected_move(item,stock,whole_stack=True)
        fresh = self.trade()
        actual_stock, remaining = counter_items(fresh,self.state('containers')['data'])
        after_shelf = self.shelf()
        def shelf_lots(s):
            return sorted((r['item_id'],r['count']) for r in s['goods'])
        if (actual_stock!=stock or remaining or fresh['cash']!=cash
                or before_shelf['container_id']!=after_shelf['container_id']
                or shelf_lots(before_shelf)!=shelf_lots(after_shelf)):
            raise Review('water_counter_clear_effect_unverified')
        self.counter_cleanup = {'status':'verified','day':day,'stock_id':stock,'cash':cash,
                                'moved_item_ids':[r['item_id'] for r in items], 'remaining_items':[],
                                'showcase_unchanged':True}
        self.audit.log('water-counter-clear-verified',self.counter_cleanup)

    def finish(self, day):
        result = Shift.finish(self,day)
        result['counter_cleanup'] = self.counter_cleanup
        result['water_batch'] = self.batch
        result['water_sale'] = self.sale
        result['sold_batch'] = self.sold_batch
        result['pending_batches'] = self.pending
        result['vendor_purchase'] = self.purchase
        result['production_pause'] = self.production_pause
        if self.purchase and self.purchase['transaction'] not in result['ledger'].get('transactions',[]):
            raise Review('vendor_purchase_missing_from_reconciled_nightly_ledger')
        if self.sale and self.sale not in result['ledger'].get('transactions',[]):
            raise Review('water_sale_missing_from_reconciled_nightly_ledger')
        if self.allow_staple_trading:
            if any(tx not in result['ledger'].get('transactions',[]) for tx in self.staple_transactions):
                raise Review('staple_transaction_missing_from_reconciled_nightly_ledger')
            result['staples'] = staples.summary(result['ledger'],day)
            self.audit.log('water-staple-day',result['staples'])
        return result
