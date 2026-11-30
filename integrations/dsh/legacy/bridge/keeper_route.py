"""Bounded shopkeeper policy on top of the reviewed native WaterShift callbacks."""
from decimal import Decimal
import re
import time

import field_policy as field
import operating_policy as economy
from guest_flow import GuestFlow
from late_water_commerce import LateWaterCommerce, PURIFY_KJ, POWER_CELLS
from water_diagnostics import SCANNER, aqua_sample, same_lot, same_result

from pawnshop_mcp.retail import buyer_budget
from pawnshop_mcp.water_appearance import from_item_detail
from pawnshop_mcp.shift import Review
from pawnshop_mcp import water_staples as staples
from pawnshop_mcp.water_customers import BUY_INTENTS, SELL_INTENTS, panel_requirements
from pawnshop_mcp.water_route import (
    BOTTLES, EXTRA_CASH_RESERVE, KIT, LABELER, PRINTER, PURIFIER, STRIP, WATER_PROFILE, WaterShift,
    assessment, batch_matches, durability, label_option, plain, reusable_raw, sale_allowed, verify_certified_bottle,
    strip_sample, verify_lot, volume,
)

class NoLabelRetestStrip(Exception):
    """A label changed but final proof could not be rebound with existing supplies."""


MACHINE = '净水器'
SELLER = '退休水商'
PROGRAMS = (field.PROGRAM, 'mixed', 'source', 'upgrade')


def profile(row):
    return {k: row.get(v) for k, v in {'scenario_id':'start_scenario_id',
        'difficulty_id':'difficulty_id', 'perk_ids':'starting_perk_ids',
        'skip_intro':'skip_intro', 'endless_mode':'endless_mode'}.items()}


def accepted_price(price, ml, floor):
    return type(price) is int and price > 0 and type(ml) is int and ml > 0 and price*100 >= floor*ml


def realized(batch, tx):
    if not batch or not tx:
        return None
    price, ml = tx['price'], batch['amount_ml']
    return {'day':tx['day'], 'item_id':batch['final_id'], 'origin':batch['origin'],
            'grade':batch['product']['grade'], 'purity_pct':batch['product']['purity'],
            'amount_ml':ml, 'native_receipt_price':price,
            'credits_per_100ml':round(price*100/ml, 2)}


def compare_sales(history):
    basic = [r for r in history if r['grade']=='基础水']
    advanced = next((r for r in reversed(history) if r['origin']=='overnight' and r['grade'] in ('优质水','纯水')), None)
    if not basic or advanced is None:
        return None
    # A named realized benchmark, not a controlled price experiment or a profit claim.
    previous = next((r for r in reversed(basic) if r['day'] <= advanced['day']), None)
    if previous is None:
        return None
    delta = (Decimal(advanced['native_receipt_price'])*100/advanced['amount_ml']
             - Decimal(previous['native_receipt_price'])*100/previous['amount_ml'])
    return {'basis':'different_native_sales_not_controlled', 'basic':previous,'upgraded':advanced,
            'realized_price_difference_per_100ml':float(round(delta,2)), 'premium_observed':delta>0}


class ShopkeeperShift(GuestFlow, LateWaterCommerce, WaterShift):
    def __init__(self, *args, plan, stop, overnight=None, raw_purchases=(), kit_history=(), strip_use_history=(), vending_job=None, journey_days=(), power_results=(), last_declined_cell_quote=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.plan, self.stop, self.overnight = plan, stop, overnight
        self.policy = plan.get('operating_policy', economy.DEFAULT)
        self.raw_purchases = list(raw_purchases)
        self.raw_spent = 0
        self.raw_samples = 0
        self.aquascan_reads = 0
        self.sale_evidence = {}
        self.upgrade = []
        self.equipment = None
        self.renewed_faucet = None
        self.water_sales = []
        self.guest_reviews = {}
        self.archived = []
        self.special_trades = []
        self.package_buys = []
        self.strip_kit_buys = []
        self.kit_history = list(kit_history)
        self.strip_use_history = list(strip_use_history)
        self.vending_job = vending_job
        self.vending_events = []
        self.afterhours_result = None
        self.journey_days = list(journey_days)
        self.power_results = list(power_results)
        self.last_declined_cell_quote = last_declined_cell_quote
        self._final_paid_close = False
        self.field_issues = []
        self._label_retest_stock = None

    def guard(self):
        if self.stop():
            raise Review('operator_stopped_check_last_native_receipt')
        super().guard()

    def stage(self, code, **evidence):
        row = {'event':code, **evidence}
        self.upgrade.append(row)
        self.audit.log('keeper-upgrade', row)

    def prepare_day(self, day, *, purchases):
        self.settle_fountain_morning(day)
        # A machine-loaded lot survives changes in strategy; never forget it.
        if self.overnight:
            self.collect_overnight(day)
        if self.plan['program']=='source' and day>=3:
            self.try_refill()
        if self.plan['program']!=field.PROGRAM:
            return super().prepare_day(day,purchases=purchases)
        if self.pending:
            t=self.trade()
            shelf=self.shelf()['container_id']
            stock=t['containers'].get('stock')
            if t['store_state']!=2 or not stock:
                raise Review('field_morning_shelf_unavailable')
            for batch in list(self.pending):
                row=self.visible(batch['final_id'])
                if not row or row.get('container_id') not in (shelf,stock):
                    raise Review('field_certified_stock_missing')
                detail=self.read('items.detail',{'item_id':row['item_id']})
                field.verify_bottle(detail.get('text',''),batch)
                # A batch processed this morning still has its verified action
                # chain in memory; older assets need the bridge's same-lot proof.
                if batch['day']<day:
                    if not field.carryover_matches(detail,batch):
                        self.pending.remove(batch)
                        if row['container_id']==shelf:
                            self.selected_move(row,stock,shelf_action='withdraw')
                        self.field_issue('stored_lot_needs_recheck',item_id=row['item_id'])
                        continue
                    self.stage('field_reused_verified_same_lot',item_id=row['item_id'],
                               prior_day=batch['day'],scan_sequence=batch['product']['scan_sequence'],strips_used=0)
                if row['container_id']!=shelf and self.preview(row,shelf):
                    self.selected_move(row,shelf,shelf_action='stock')
            if self.pending and not any((r:=self.visible(b['final_id'])) and r.get('container_id')==shelf for b in self.pending):
                self.field_issue('no_display_space_for_existing_batch')
        if not self.pending:
            if day==1:
                self.field_day_one(day)
            else:
                self.field_bottle_topup(day)
        self.display_staple(day)

    def field_day_one(self, day):
        t=self.trade()
        stock=t['containers'].get('stock')
        if t['store_state']!=2 or not stock or t['cash']<self.rent():
            raise Review('field_opening_stock_or_reserve_unavailable')
        tool,labeler=(self.find_named(n) for n in (PURIFIER,LABELER))
        if not all((tool,labeler)):
            raise Review('field_opening_tools_missing')
        sources=[]
        for r in self.state('items')['data']:
            if r['container_id']==stock and r['count']==1 and r['label']=='瓶装水（大）':
                ident=r['item_id']
                d=self.read('items.detail',{'item_id':ident})
                if volume(d['text'])==(2000,2000) and field.water_label(d['text'])=='幽灵水':
                    sources.append((ident,d))
        final=next((r for c,r in self.empty_packages_in(stock) if c==750),None)
        if len(sources)!=1 or not final:
            raise Review('field_opening_original_water_fixture_unverified')
        ident,detail=sources[0]
        self.starter_source=ident
        raw=field.source_evidence(detail,ident,'starter_bottle','幽灵水')
        self.stage('field_raw_evidence_no_strip',item_id=ident,provenance=raw)
        if self.field_finish_bottle(day,ident,final['item_id'],750,'starter',raw,stock,tool,labeler):
            shelf=self.shelf()['container_id']
            sign=self.named('水霓虹灯牌')
            if sign['container_id']!=shelf:
                self.selected_move(sign,shelf,shelf_action='stock')
            remainder=self.read('items.detail',{'item_id':ident})
            if volume(remainder['text'])!=(1250,2000):
                raise Review('field_opening_remainder_volume_changed')
            raw=field.source_evidence(remainder,ident,'starter_bottle_remainder','幽灵水')
            self.field_finish_bottle(day,ident,ident,1250,'starter_reserve',raw,stock,tool,labeler)

    def field_bottle_topup(self, day):
        # Working-pipes is available on this profile from the start. Use it
        # for reliable retail before funding a higher-capital nightly cycle.
        trade=self.wait(lambda:(r if (r:=self.trade())['store_state']==2 and r['containers'].get('stock')
                                and r['readiness']['can_arrange'] and not r['customer_id'] else None),
                        'field_preopening_stock_not_exposed')
        stock=trade['containers']['stock']
        _,diagnostic_ready=self.field_retail_test_supply(stock)
        tool,labeler=(self.find_named(n) for n in (PURIFIER,LABELER))
        if not all((tool,labeler)) or not diagnostic_ready:
            self.production_pause='not_enough_fresh_strips'
            self.field_issue('need_final_test')
            return
        if trade['cash']<self.rent():
            raise Review('water_morning_cash_below_rent_reserve')
        left,_=durability(self.info(tool['item_id']))
        empties=self.empty_packages_in(stock)
        outputs=[(c,r) for c,r in empties if c<=750 and c<=left*100]
        if not outputs:
            self.production_pause='micro_purifier_durability_insufficient' if left<5 else 'no_verified_empty_retail_packaging'
            self.field_issue('micro_purifier_durability_insufficient' if left<5 else 'missing_reusable_empty_containers')
            return
        goal,final=outputs[0]
        source=None
        for ident,label in ((self.faucet_source,'铁锈水'),(self.starter_source,'幽灵水')):
            row=self.visible(ident) if ident else None
            if (row and row.get('container_id')==stock and row.get('label')=='瓶装水（大）'
                    and volume(self.info(ident))[0]>=min(goal,450) and field.water_label(self.info(ident))==label):
                source=(ident,label)
                break
        reservoir=self.find_named(field.PROCESS_BUCKET)
        if source is None and reservoir and reservoir.get('container_id')==stock:
            ident=reservoir['item_id']
            text=self.info(ident)
            if volume(text)[0]>=450 and field.water_label(text)=='铁锈水':
                source=(ident,'铁锈水')
        if source is None:
            faucet=self.find_named('水龙头')
            if goal!=750 or not faucet or '工业排放管' not in plain(self.info(faucet['item_id'])):
                self.production_pause='no_traceable_stock_or_working_pipe'
                self.field_issue('native_source_unavailable')
                return
            ident=final['item_id']
            if not self.preview(final,self.shelf()['container_id']):
                self.field_issue('no_display_space_for_existing_batch')
                return
            filled=self.fill_night_measure(stock,ident,None,faucet,False)
            if filled is None:
                return
            if self.trade()['cash']!=trade['cash'] or filled!='铁锈水':
                raise Review('field_working_pipe_filled_unexpected_water_or_cost')
            source=(ident,'铁锈水')
            self.stage('field_working_pipe_fill_verified',item_id=ident,amount_ml=750,cash_delta=0)
        ident,label=source
        amount=min(goal,volume(self.info(ident))[0])
        raw=field.source_evidence(self.read('items.detail',{'item_id':ident}),ident,
                                  'verified_warehouse_or_faucet',label)
        self.stage('field_raw_evidence_no_strip',item_id=ident,provenance=raw)
        self.field_finish_bottle(day,ident,final['item_id'],amount,
                                 'starter_bucket' if reservoir and ident==reservoir['item_id'] else
                                 'native_faucet' if label=='铁锈水' else 'starter_leftover',
                                 raw,stock,tool,labeler)

    def field_finish_bottle(self,day,source,final,ml,origin,raw,stock,tool,labeler):
        kit,diagnostic_ready=self.field_retail_test_supply(stock)
        old_scans=len(self.used_strips)
        purifier=tool['item_id']
        left,total=durability(self.info(purifier))
        use=(ml+99)//100
        if not diagnostic_ready or left<use:
            self.field_issue('need_final_test' if not diagnostic_ready else 'micro_purifier_durability_insufficient')
            return False
        shelf=self.shelf()['container_id']
        item=self.visible(final)
        if not item or item.get('container_id')!=stock or not self.preview(item,shelf):
            self.field_issue('no_display_space_for_existing_batch')
            return
        if source!=final and self.pour(source,final)!=ml:
            raise Review('field_morning_pour_changed')
        self.apply(purifier,final,lambda:durability(self.info(purifier))==(left-use,total))
        product=self.field_measure(final,kit,stock)
        if product['grade'] not in ('基础水','优质水','纯水'):
            self.field_issue('manual_water_below_retail_grade',item_id=final,sample=product)
            return
        product=self.field_label_product(product,labeler,kit,stock)
        if not product:
            return False
        batch={'day':day,'origin':origin,'source_id':source,'final_id':final,'amount_ml':ml,
               'raw':raw,'product':product,'purifier_id':purifier,'durability_before':left,'durability_after':left-use,
               'batch_policy':'water-field:2','strips_used':len(self.used_strips)-old_scans}
        field.verify_bottle(self.info(final),batch)
        self.pending.append(batch)
        if self.batch is None:
            self.batch=batch
        self.selected_move(self.visible(final),shelf,shelf_action='stock')
        self.stage('field_morning_bottle_verified',batch=batch)
        return True

    @staticmethod
    def complete_members(area, items):
        members=area.get('members')
        ids=[r.get('item_id') for r in items]
        return (area.get('content_complete') is True and isinstance(members,list)
                and all(isinstance(i,str) and i for i in [*members,*ids])
                and len(set(ids))==len(ids) and sorted(members)==sorted(ids))

    def fresh_strips(self, items):
        if any(type(r.get('count')) is not int or r['count']!=1 for r in items if r.get('label')==STRIP):
            raise Review('field_strip_stack_not_supported')
        return [r for r in items if r.get('label')==STRIP and r['item_id'] not in self.used_strips]

    def exposed_kit_strips(self, box):
        owner=[box['item_id']]
        windows=[w for w in self.state('windows')['data']['entries'] if w.get('open') is True
                 and w.get('owner_item_ids')==owner]
        if len(windows)!=1 or not windows[0].get('id') or len(windows[0].get('container_ids') or [])!=1:
            raise Review('field_strip_box_window_unverified')
        window=windows[0]
        container=window['container_ids'][0]
        areas=[r for r in self.state('containers')['data'] if r.get('container_id')==container]
        items=[r for r in self.state('items')['data'] if r.get('container_id')==container
               and r.get('window_id')==window['id']]
        if len(areas)!=1 or not self.complete_members(areas[0],items):
            raise Review('field_strip_box_contents_unverified')
        return self.fresh_strips(items)

    def field_kit_inventory(self, stock, *, open_incomplete=True):
        if not stock:
            raise Review('field_strip_stock_missing')
        layout=self.read('storage.layout')
        areas=layout.get('containers') or []
        roots=[r for r in areas if r.get('container_id')==stock]
        if (layout.get('source')!='live_owned_storage_graph_native_shapes_forward_transform'
                or len(roots)!=1 or not self.complete_members(roots[0],roots[0].get('items') or [])):
            if not open_incomplete:
                return None
            raise Review('field_strip_stock_not_fully_observed')
        inventory=[]
        for item in roots[0]['items']:
            if item.get('label')!=KIT or item.get('count')!=1:
                continue
            box=item | {'container_id':stock}
            children=[r for r in areas if item['item_id'] in r.get('owner_item_ids',[])]
            if (len(children)==1 and children[0].get('owner_item_ids')==[item['item_id']]
                    and self.complete_members(children[0],children[0].get('items') or [])):
                strips=self.fresh_strips(children[0]['items'])
            else:
                if not open_incomplete:
                    return None  # never treat incomplete visibility as empty
                # Only an already-proven owned box is eligible for an explicit open.
                self.use_box(box,True)
                strips=self.exposed_kit_strips(box)
                self.use_box(box,False)
            inventory.append((box,len(strips)))
        return inventory

    def field_strip_inventory(self, stock):
        inventory=self.field_kit_inventory(stock)
        usable=sorted(((-n,box['item_id'],box) for box,n in inventory if n), key=lambda v:v[:2])
        return (usable[0][2] if usable else None), sum(n for _,n in inventory)

    def scan(self, ident, box):
        if self.plan['program']!=field.PROGRAM:
            return super().scan(ident,box)
        stock=self._label_retest_stock or (box or {}).get('container_id')
        if self._label_retest_stock is not None:
            # A second box may have the only remaining paper after the first pass.
            box,_=self.field_strip_inventory(stock)
            if box is None:
                raise NoLabelRetestStrip
        visible=self.visible(box['item_id']) if box else None
        if (not stock or not visible or visible.get('container_id')!=stock or visible.get('label')!=KIT
                or self.trade()['containers'].get('stock')!=stock):
            raise Review('field_strip_kit_not_in_player_stock')
        self.use_box(visible,True)
        strips=self.exposed_kit_strips(visible)
        if not strips:
            raise Review('field_no_exposed_unused_strip_in_selected_box')
        strip=min(r['item_id'] for r in strips)
        args={'tool_item_id':strip,'item_id':ident}
        get=lambda:self.read('tools.read',args)
        self.apply(strip,ident,lambda:get().get('available') is True)
        sample=strip_sample(get(),strip,ident)
        self.used_strips.add(strip)
        self.audit.log('water-strip',sample)
        self.change('tools.close',{'kind':'water_strip'},lambda:get().get('available') is False)
        time.sleep(.55)  # Binding clears before the native panel close settles.
        self.use_box(visible,False)
        return sample

    def field_scanner(self, stock):
        rows=[r for r in self.state('items')['data'] if r['label']==SCANNER and r['container_id']==stock
              and type(r['count']) is int and r['count']==1]
        return min(rows,key=lambda r:r['item_id'],default=None)

    def field_retail_test_supply(self, stock):
        if self.field_scanner(stock):
            return None,True
        kit,strips=self.field_strip_inventory(stock)
        return kit,strips>=field.MIN_TEST_STOCK

    def field_measure(self, ident, kit, stock):
        scanner=self.field_scanner(stock)
        if not scanner:
            if not kit:
                raise Review('field_measurement_tool_no_longer_exposed')
            return self.scan(ident,kit)
        tool=scanner['item_id']
        args={'item_id':ident}
        get=lambda:self.read('water.inspect',args)
        def bound():
            row=get()
            return row.get('available') is True and row.get('item_id')==ident and row.get('tool_item_id')==tool
        self.apply(tool,ident,bound)
        sample=aqua_sample(get(),tool,ident)
        self.aquascan_reads+=1
        self.audit.log('water-aquascan',sample)
        self.change('water.close',{},lambda:get().get('available') is False)
        time.sleep(.55)
        return sample | {'current_measurement':False}

    def label_aquascan_product(self, measured, labeler, stock):
        ident=measured['item_id']
        args={'item_id':ident}
        def opened():
            q=self.read('labels.inspect',args)
            return q if q.get('item_id')==ident and q.get('quote_id') else None
        old=self.info(ident)
        self.apply(labeler['item_id'],ident,opened)
        q=opened()
        category,index=label_option(q,measured['grade'])
        self.change('labels.set',args | {'quote_id':q['quote_id'],'category':category,'index':index},lambda:self.info(ident)!=old)
        result=self.change('labels.close',{},lambda:self.visible(ident) is not None)
        if result.get('open') is not False:
            raise Review('labeler_close_receipt_not_closed')
        detail=self.read('items.detail',args)
        if (field.water_label(detail.get('text',''))==measured['grade'] and volume(detail['text'])==volume(old)
                and same_result(measured,same_lot(detail,ident))):
            return measured | {'label':measured['grade'],'label_verification':'ordinary_tooltip_and_same_lot_aquascan'}
        return self.field_measure(ident,None,stock)

    def field_label_product(self, sample, labeler, kit, stock):
        if sample['label']==sample['grade']:
            return sample
        if sample.get('method')=='aquascan':
            return self.label_aquascan_product(sample,labeler,stock)
        self._label_retest_stock=stock
        try:
            return self.label_bottle(sample,labeler['item_id'],kit)
        except NoLabelRetestStrip:
            self.field_issue('need_final_test',item_id=sample['item_id'],held_in_warehouse=True,reason_detail='label_proof_lost')
            return None
        finally:
            self._label_retest_stock=None

    def try_refill(self):
        t = self.trade()
        stock = t['containers'].get('stock')
        row = self.visible(self.faucet_source) if self.faucet_source else None
        if not row or row.get('container_id')!=stock or row.get('label')!='瓶装水（大）':
            return
        ml, capacity = volume(self.info(row['item_id']))
        # Only refill the same water-source vessel when empty. Do not mix lots,
        # drain remaining water, or take from a vendor without verified economics.
        if ml!=0:
            self.stage('faucet_refill_not_empty', amount_ml=ml)
            return
        if self.pending or self.count_fresh_strips(self.named(KIT), stock)<2:
            self.stage('faucet_refill_deferred_stock_or_strips')
            return
        faucet = self.find_named('水龙头')
        if not faucet:
            self.stage('faucet_not_available')
            return
        args = self.args_for(row,faucet)
        if not self.usable(args):
            self.stage('faucet_not_currently_usable')
            return
        cash = t['cash']
        self.apply(row['item_id'],faucet['item_id'],lambda:volume(self.info(row['item_id']))==(capacity,capacity))
        if self.trade()['cash']!=cash:
            raise Review('refill_wallet_changed')
        self.renewed_faucet = {'item_id':row['item_id'],'volume_ml':capacity,'wallet_delta':0}
        self.stage('faucet_refill_verified', **self.renewed_faucet)

    def usable(self,args):
        pre = self.read('items.targets',args)
        return any(pre.get(x+'_may') is True and pre.get(x+'_can') is True for x in ('native','behaviour'))

    def offer_sale(self, customer):
        if self.plan['program']==field.PROGRAM:
            return self.sell_field_water(customer)
        # Sell at most one qualifying bottle per visit (the enclosing shift handles visits), up to three daily.
        floor = self.plan['minimum_price_per_100ml']
        t = self.trade()
        if t.get('customer_id')!=customer:
            raise Review('water_customer_changed_before_assessment')
        if len(self.water_sales)>=3 or not self.pending:
            self.customer_plan(t,'no_sale','no_verified_water_or_day_limit')
            return False
        initial = self.panel(customer,True)
        need, budget = assessment(initial), buyer_budget(initial['negotiation_texts'])
        suitable = [batch for batch in self.pending if batch_matches(need,batch)]
        if need['kind']!='water_buyer' or not budget or not suitable:
            self.customer_plan(initial,'no_sale','native_demand_budget_or_grade_not_matched')
            return False
        v = self.panel(customer,False)
        stock,back = (v['containers'].get(k) for k in ('stock','back'))
        if (not stock or not back or not v['readiness']['counter_goods_complete']
                    or not v['readiness']['can_arrange'] or any(g['side']=='back' for g in v['goods'])):
            self.customer_plan(v,'no_sale','counter_not_clear_for_one_lot')
            return False
        shelf = self.shelf()['container_id']
        pairs = [(b,i) for b in reversed(suitable) if (i:=self.visible(b['final_id'])) and i['container_id'] in (stock,shelf)]
        if not pairs:
            raise Review('water_certified_inventory_not_exposed')
        batch,item = pairs[0]
        owns_bottles = self.check_customer_bottles(v,item)
        if not owns_bottles:
            self.customer_plan(initial,'hold_customer_bottle','direct_customer_owned_refill_unavailable')
            return False
        ident = item['item_id']
        verify_certified_bottle(self.info(ident),batch)
        self.selected_move(item,back)
        self.panel(customer,True)
        t,g = self.wait(lambda:self.goods_on_back(customer,ident),'water_single_bottle_quote_not_seen')
        quote, ml = g.get('offer'), batch['amount_ml']
        allowed = (batch_matches(assessment(t),batch) and sale_allowed(t,g,budget)
                   and t['cash']==v['cash'] and accepted_price(quote,ml,floor))
        self.customer_plan(t,'submit_sale' if allowed else 'return_bottle_to_stock',
                           'native_offer_meets_grade_and_price_floor' if allowed else 'native_offer_did_not_meet_grade_budget_or_price_floor',
                           item_id=ident, grade=batch['product']['grade'], quote=quote, amount_ml=ml,
                           minimum_credits_per_100ml=floor)
        if not allowed:
            self.panel(customer,False)
            self.selected_move(self.wait(lambda:self.visible(ident),'refused_bottle_missing'),stock)
            return False
        self.sale = self.change('trade.sell',{'item_id':ident,'customer_id':customer,
                'item_token':g['item_token'],'expected_price':quote})
        verify_lot(self.sale,mode='sell',ident=ident,customer=customer,cash=t['cash'],quote=quote)
        self.sold_batch = batch
        self.pending.remove(batch)
        self.water_sales.append((batch,self.sale))
        self.audit.log('water-sale-verified',{'transaction':self.sale,'batch':batch})
        return True

    def diagnostic_liquidity_need(self, current):
        remaining=self.plan.get('day_limit',14)-self.day
        if self.day<=7 or remaining<2 or self.strip_kit_buys or any(
                e.get('floor_mode')=='premium_diagnostic_liquidity' for e in self.sale_evidence.values()):
            return None
        if not any(b['origin']=='overnight' and b['amount_ml']==750 and b['product']['grade']=='优质水' for b in self.pending):
            return None
        stock=current['containers'].get('stock')
        if not stock:
            return None
        reserve=self.purchase_reserve(EXTRA_CASH_RESERVE)
        free=current['cash']-reserve
        if free>=40 or self.field_scanner(stock):
            return None
        boxes=self.field_kit_inventory(stock,open_incomplete=False)
        if boxes is None or any(n for _,n in boxes):
            return None
        # Derive the value ceiling absent a cash constraint. This is not a
        # wallet projection or a guessed amount inside any unopened seller box.
        target=economy.strip_restock_budget(self.policy,cash=reserve+40,reserve=reserve,
             strips=0,days_left=remaining,outcomes=self.kit_history,
             daily_usage=[*self.strip_use_history,len(self.used_strips)])['cap']
        return (free,target) if 0<target and free<target else None

    def sell_field_water(self, customer):
        quoted, sold = set(), 0
        while (len(quoted)<field.MAX_QUOTES_PER_VISIT and sold<field.MAX_SALES_PER_VISIT
               and len(self.water_sales)<field.MAX_SALES_PER_DAY):
            current = self.trade()
            if current.get('customer_id')!=customer:
                break
            liquidity=self.diagnostic_liquidity_need(current)
            initial = self.panel(customer,True)
            need, budget = field.assess(initial), buyer_budget(initial['negotiation_texts'])
            if need['kind']!='water_buyer' or not budget:
                self.customer_plan(initial,'no_sale','no_current_verified_water_budget')
                break
            matching = field.sale_candidates(self.pending,lambda b: b['final_id'] not in quoted and batch_matches(need,b),
                                             preferred=need.get('preferred_grade'))
            choices=[]
            impossible=[]
            for batch in matching:
                lower=economy.lowest_affordable_quote(self.policy,batch)
                if liquidity and batch['origin']=='overnight' and batch['amount_ml']==750 and batch['product']['grade']=='优质水':
                    lower=min(lower, max(economy.per_volume(750,self.policy['basic_surplus_per_100ml']),liquidity[1]-liquidity[0])) if lower is not None else None
                if lower is not None and lower>budget:
                    impossible.append({'item_id':batch['final_id'],'amount_ml':batch['amount_ml'],'minimum_optimistic_quote':lower})
                else:
                    choices.append(batch)
            if impossible:
                self.customer_plan(initial,'skip_unaffordable_sizes','water_budget_below_even_optimistic_floor',
                                   direction='customer_buys',budget=budget,excluded_lots=impossible)
            if not choices:
                held=[b['final_id'] for b in self.pending if b['final_id'] in quoted and batch_matches(need,b)]
                self.customer_plan(initial,'no_sale','matching_water_held_after_native_quote' if held else
                                   'no_affordable_matching_water_size' if impossible else 'no_verified_matching_water_left',
                                   direction='customer_buys',held_lots=held)
                break
            v = self.panel(customer,False)
            stock,back = (v['containers'].get(k) for k in ('stock','back'))
            if not stock or not back or any(g['side']=='back' for g in v['goods']):
                self.customer_plan(v,'no_sale','counter_not_clear_for_one_lot')
                break
            shelf = self.shelf()['container_id']
            batch = choices[0]
            ident = batch['final_id']
            item = self.visible(ident)
            if not item or item.get('container_id') not in (stock,shelf) or item.get('label') not in field.PACKAGE:
                raise Review('certified_sale_bottle_not_exposed_or_not_packaging')
            field.verify_bottle(self.info(ident),batch)
            # Front-counter empties do not block an ordinary bottled sale.
            # No attempt is made to fill them while another person owns them.
            self.selected_move(item,back)
            self.panel(customer,True)
            fresh,g = self.wait(lambda:self.goods_on_back(customer,ident),'water_field_quote_not_seen')
            quote, ml = g.get('offer'), batch['amount_ml']
            rent=self.rent()
            equipment_hold=0 if self.equipment or self.owned_machines(stock) else self.plan['equipment_cap']
            aged=economy.can_rotate_aged_basic(batch,self.day,any(row.get('floor_mode')=='basic_aged_rotation'
                                                                for row in self.sale_evidence.values()))
            econ=economy.sale_economics(self.policy,batch,field.PACKAGE[item['label']][1],quote,
                                        unreserved_cash=fresh['cash']-rent-EXTRA_CASH_RESERVE-equipment_hold,aged_rotation=aged)
            native_ok=(batch_matches(field.assess(fresh),batch) and sale_allowed(fresh,g,budget)
                 and fresh['cash']==v['cash'] and fresh['readiness']['negotiation_open']
                 and sum(row['side']=='back' for row in fresh['goods'])==1
                 and str(fresh['primary'].get('label','')).startswith('出售'))
            if native_ok and liquidity and fresh['cash']==current['cash']:
                econ=economy.diagnostic_liquidity_quote(self.policy,batch,econ,quote,
                                                       free_cash=liquidity[0],refill_budget=liquidity[1])
            yes=native_ok and econ['allowed']
            quoted.add(ident)
            if native_ok and not yes:
                economy.remember_profitable_hold(self.policy,batch,quote,econ,self.day)
            self.customer_plan(fresh,'submit_sale' if yes else 'try_different_bottle',
                               econ['reason'] if native_ok else 'native_demand_budget_or_offer_unverified',
                               direction='customer_buys',item_id=ident,amount_ml=ml,quote=quote,budget=budget,
                               grade=batch['product']['grade'],economics=econ,
                               profitable_basic_hold_days=batch.get('profitable_basic_hold_days',[]))
            if not yes:
                self.panel(customer,False)
                returned = self.wait(lambda:self.visible(ident),'refused_field_bottle_missing')
                # The native move preview checks geometry, not side effects.
                # During business, stocking the showcase can open a modal that
                # hides all item projections. Prepare the showcase next morning.
                self.selected_move(returned,stock)
                self.audit.log('water-quote-return-verified',{'day':self.day,'customer_id':customer,
                               'item_id':ident,'destination':'stock','originally_displayed':item['container_id']==shelf})
                continue
            tx = self.change('trade.sell',{'item_id':ident,'customer_id':customer,
                    'item_token':g['item_token'],'expected_price':quote})
            verify_lot(tx,mode='sell',ident=ident,customer=customer,cash=fresh['cash'],quote=quote)
            if tx.get('day')!=self.day or self.trade()['cash']!=tx['cash_after']:
                raise Review('field_sale_native_day_or_wallet_mismatch')
            self.sale, self.sold_batch = tx,batch
            self.pending.remove(batch)
            self.water_sales.append((batch,tx))
            self.sale_evidence[ident]=econ
            self.customer_plan(fresh,'sale_verified','native_water_receipt_verified',
                               direction='customer_buys',item_id=ident,quote=quote,economics=econ)
            self.audit.log('water-sale-verified',{'transaction':tx,'batch':batch,'economics':econ})
            sold+=1
        return bool(sold)

    def buy_packaging(self, customer, observed, *, surface=None):
        if not any(g.get('owned') is False and g.get('label') in field.PACKAGE for g in observed['goods']):
            # The exposed front may be covered by the trade window; the native
            # purchase surface waits briefly for the same customer and goods.
            if observed.get('intent') not in ('SELLNBUY','SELL'):
                return False
        t = surface if surface is not None else self.purchase_surface(customer)
        if not t or not t['containers'].get('stock') or any(g['side']=='back' for g in t['goods']):
            return False
        stock = t['containers']['stock']
        reserve = self.purchase_reserve(EXTRA_CASH_RESERVE)
        can_spend = field.spendable(t['cash'],reserve,0)
        if can_spend<=0 or len(self.package_buys)>=3:
            return False
        empties = []
        for i in self.state('items')['data']:
            if i.get('container_id')==stock and i.get('label') in field.PACKAGE and i.get('count')==1:
                fill, capacity = volume(self.info(i['item_id']))
                if fill==0:
                    empties.append(capacity)
        rows = sorted((g for g in t['goods'] if g.get('side')=='front' and g.get('owned') is False
                       and g.get('count')==1 and g.get('label') in field.PACKAGE),
                      key=lambda row:(row['label']!='瓶装水（标准）',-field.PACKAGE[row['label']][0]))
        for row in rows[:4]:
            ident = row['item_id']
            fill, capacity = volume(self.info(ident))
            cap=field.package_candidate(row['label'],fill,capacity,empty_capacities=empties,available=can_spend)
            if not cap:
                continue
            self.change('trade.stage',{'customer_id':customer,'item_id':ident,'item_token':row['item_token']})
            self.panel(customer,True)
            fresh,g = self.wait(lambda:self.goods_on_back(customer,ident),'packaging_native_quote_not_seen')
            price = g.get('offer')
            yes=(type(price) is int and 0<price<=cap and fresh['cash']==t['cash'] and g.get('owned') is False
                 and g.get('label')==row['label'] and fresh['readiness']['negotiation_open']
                 and sum(item['side']=='back' for item in fresh['goods'])==1 and g.get('count')==1 and not g.get('refusal') and fresh['primary']['available'] is True
                 and str(fresh['primary'].get('label','')).startswith('购买'))
            self.customer_plan(fresh,'buy_empty_packaging' if yes else 'skip_packaging_quote',
                               'verified_empty_bottle_native_quote',item_id=ident,capacity_ml=capacity,quote=price,cap=cap)
            if not yes:
                self.panel(customer,False)
                _, latest=self.wait(lambda:self.goods_on_back(customer,ident),'refused_packaging_no_longer_staged')
                self.change('trade.stage',{'customer_id':customer,'item_id':ident,'item_token':latest['item_token'],'side':'front'})
                # Remaining rows belong to an old counter observation. No repeat.
                return False
            tx=self.change('trade.buy',{'item_id':ident,'customer_id':customer,'item_token':g['item_token'],'expected_price':price})
            verify_lot(tx,mode='buy',ident=ident,customer=customer,cash=fresh['cash'],quote=price)
            self.special_trades.append(tx)
            self.package_buys.append({'receipt':tx,'capacity_ml':capacity,'label':row['label']})
            after=self.trade()
            if tx.get('day')!=self.day or after['cash']!=tx['cash_after']:
                raise Review('field_packaging_native_day_or_wallet_mismatch')
            if after.get('customer_id')==customer:
                self.panel(customer,False)
            owned=self.wait(lambda:self.visible(ident),'bought_empty_bottle_not_visible')
            if volume(self.info(ident))!=(0,capacity) or owned.get('label')!=row['label']:
                raise Review('bought_empty_bottle_changed')
            if owned['container_id']!=stock:
                self.selected_move(owned,stock)
            return True
        return False

    def guest(self, t):
        ident=t.get('customer_id')
        if not ident:
            return None
        row=self.guest_reviews.setdefault(ident,{'customer_id':ident,'name':None,'intent':None,
                            'dialogue':[],'needs':{},'visible_supply':{},'decisions':[],'outcome':'seen'})
        for src,dst in (('customer_name','name'),('intent','intent')):
            if t.get(src): row[dst]=t[src]
        row['dialogue']=list(dict.fromkeys(row['dialogue']+list(t.get('observed_customer_speech') or [])))[-24:]
        for g in t.get('goods',[]):
            if g.get('owned') is False and g.get('item_id'):
                inventory=row['visible_supply'].setdefault(g['item_id'],{'label':g.get('label'),'count':g.get('count')})
                if type(g.get('offer')) is int: inventory['native_quote']=g['offer']
        if t.get('negotiation_texts') or not row['needs']:
            row['needs']=panel_requirements(t.get('negotiation_texts')) | {
                'visible_water_demand':(field.assess(t) if self.plan['program']==field.PROGRAM else assessment(t)).get('kind'), 'native_budget':buyer_budget(t.get('negotiation_texts') or [])}
        return row

    def trade(self):
        t=super().trade()
        self.guest(t)
        return t

    def customer_plan(self, t, operation, reason, **extra):
        if self.plan['program']!=field.PROGRAM:
            super().customer_plan(t,operation,reason,**extra)
        elif t.get('customer_id'):
            need=field.assess(t)
            self.customer_plans.add(need['customer_id'])
            self.audit.log('water-customer-assessment',need | {'day':self.day,'operation':operation,'reason':reason,
                           'cash':t.get('cash'),'native_budget':buyer_budget(t.get('negotiation_texts') or []),
                           'qualified_stock':[{'item_id':b['final_id'],'grade':b['product']['grade'],'amount_ml':b['amount_ml']}
                                              for b in self.pending],**extra})
        row=self.guest(t)
        if row is not None:
            event={'decision':operation,'reason':reason,**extra}
            if event not in row['decisions']:
                row['decisions'].append(event)
                self.audit.log('keeper-guest-decision',{'customer_id':row['customer_id'],'name':row['name'],**event})

    def handle_customer(self, t, *, purchases):
        self.customer_plan(t,'assess_dialogue_and_counter','only_current_guest_words_prices_and_visible_constraints',
                           intent=t.get('intent'), cash=t.get('cash'))
        if t.get('intent')=='BARTER':
            if self.plan['program']!=field.PROGRAM:
                self.consider_barter(t)
            return False
        if self.plan['program']!=field.PROGRAM:
            return super().handle_customer(t,purchases=purchases)
        customer,intent=t['customer_id'],t['intent']
        if intent in BUY_INTENTS:
            initial=self.panel(customer,True)
            deadline=time.monotonic()+3
            while (initial.get('customer_id')==customer and time.monotonic()<deadline
                    and buyer_budget(initial.get('negotiation_texts') or []) is None):
                time.sleep(.35)
                initial=self.trade()
            if initial.get('customer_id')!=customer:
                return False
            need=field.assess(initial)
            if need['kind']=='water_buyer':
                self.sell_field_water(customer)
            elif need['kind']=='water_requirements_unclear':
                self.customer_plan(initial,'no_sale',need['evidence'],direction='customer_buys')
            else:
                self.sell_staple(customer,initial)
        if intent in SELL_INTENTS:
            live=self.trade()
            if live.get('customer_id')==customer:
                self.buy_staple(customer,live)
        return False

    def obligation(self, t, actions, choices):
        if self.plan['program']==field.PROGRAM and self.cooperate_inspection(t,choices):
            return
        # On Rev13 the waste offer exposes only quantities, not a decline
        # button. Its ordinary native dismiss affordance is still available.
        # This is a narrowly verified refusal, never an acceptance path.
        if (self.plan['program']==field.PROGRAM and
                field.can_decline_waste(t,{a.get('label') for a in choices})):
            current=self.trade()
            if (not field.can_decline_waste(current,{a.get('label') for a in choices})
                    or current['customer_id']!=t['customer_id'] or current['cash']!=t['cash']):
                raise Review('waste_offer_changed_before_native_decline')
            ident=t['customer_id']
            forbidden={g['item_id'] for g in current['goods'] if g['label']=='放射性废料'}
            self.customer_plan(current,'decline_waste_offer','native_dismiss_no_hazardous_inventory_received')
            def declined():
                new=self.trade()
                if new.get('customer_id')==ident:
                    return False
                if new['cash']!=t['cash'] or any(g['item_id'] in forbidden and g.get('owned') is True for g in new['goods']):
                    raise Review('waste_decline_wallet_or_ownership_unverified')
                stock=new['containers'].get('stock')
                if not stock or any(r['item_id'] in forbidden and r.get('container_id')==stock
                                    for r in self.state('items')['data']):
                    raise Review('waste_decline_inventory_unverified')
                return True
            self.shop('dismiss',declined,ident)
            self.stage('field_declined_native_waste_offer',customer_id=ident,cash_unchanged=t['cash'])
            return
        return super().obligation(t,actions,choices)

    def customer_event(self, phase, t, *, purchases, choices=()):
        if self.plan['program']!=field.PROGRAM or phase=='before_choice':
            super().customer_event(phase,t,purchases=purchases,choices=choices)
        elif phase in ('dismiss_verified','choice_verified') and t.get('customer_id'):
            self.audit.log('water-customer-outcome',field.assess(t) | {'day':self.day,'outcome':phase})
        row=self.guest(t)
        if row is None: return
        if phase=='before_dismiss':
            self.archive_cards(t)
            if not any(d['decision']!='assess_dialogue_and_counter' for d in row['decisions']):
                self.customer_plan(t,'no_deal','no_supported_trade_path_for_visible_offer')
            row['outcome']='evaluated_before_native_dismiss'
            self.audit.log('keeper-guest-review',row)
            if self.watch_guest('before_dismiss',t,row):
                fresh=self.trade()
                r=fresh.get('readiness',{})
                if (fresh.get('customer_id')!=t['customer_id'] or fresh.get('cash')!=t.get('cash')
                        or fresh.get('can_dismiss') is not True or fresh.get('dialogue_active')
                        or r.get('bell_locked') or r.get('interaction_blocked') or r.get('dialogue_flow_pending')):
                    raise Review('guest_changed_during_watch_check_last_native_receipt')
        elif phase=='dismiss_verified':
            row['outcome']='native_dismiss_verified'
        elif phase=='choice_verified':
            row['outcome']='native_dialogue_choice_verified'

    def archive_cards(self,t):
        if not t.get('readiness',{}).get('can_arrange') or t.get('dialogue_active') or not t['readiness'].get('counter_goods_complete'):
            return
        stock=t.get('containers',{}).get('stock')
        candidates=[g for g in t.get('goods',[]) if g.get('owned') is True and g.get('count')==1
                    and g.get('side') in ('front','back') and re.search(r'名片|明信片',g.get('label',''))]
        if not candidates or not stock:
            return
        # Never take a gift still owned by the guest. Use original storage panel,
        # a unique accepted slot, and the verified same native instance.
        archive=self.find_named('档案箱')
        if not archive:
            self.audit.log('keeper-archive-deferred',{'reason':'native_dossier_missing','visible_cards':candidates})
            return
        self.use_box(archive,True)
        wins=[w for w in self.state('windows')['data']['entries'] if w.get('open') is True
              and w.get('owner_item_ids')==[archive['item_id']]]
        if len(wins)!=1:
            raise Review('native_dossier_window_not_unique')
        for g in candidates:
            item=self.visible(g['item_id'])
            if not item or item['container_id'] not in (t['containers'].get('front'),t['containers'].get('back')):
                continue
            accepted=[c for c in wins[0]['container_ids'] if self.preview(item,c)]
            if len(accepted)==1:
                self.selected_move(item,accepted[0])
                event={'item_id':item['item_id'],'label':item['label'],'archive_container':accepted[0],'customer_id':t.get('customer_id')}
                self.archived.append(event)
                self.audit.log('keeper-archive-verified',event)
            else:
                self.audit.log('keeper-archive-deferred',{'item_id':item['item_id'],'reason':'no_unique_native_archive_slot_keep_in_inventory'})
        self.use_box(archive,False)

    def consider_barter(self,t):
        customer=t['customer_id']
        shown=self.panel(customer,True)
        b=self.read('trade.barter.inspect')
        premise=b.get('premise') or {}
        terms=premise.get('displayed_terms') or []
        self.customer_plan(shown,'compare_barter','read_native_terms_and_protect_working_inventory', terms=terms)
        if b.get('available') is not True or premise.get('customer_id')!=customer or not terms:
            self.customer_plan(shown,'decline_barter','terms_not_exposed_for_this_guest')
            return False
        close=self.panel(customer,False)
        stock,back=(close['containers'].get(k) for k in ('stock','back'))
        front=[g for g in close['goods'] if g.get('side')=='front']
        # Pilot path: accept only one native test kit when the current kit has
        # fewer than two fresh strips. Never consume tooling or certified water.
        if (not stock or not back or not close['readiness']['counter_goods_complete'] or any(g.get('side')=='back' for g in close['goods'])
                or len(front)!=1 or front[0].get('owned') is not False or front[0].get('label')!=KIT or front[0].get('count')!=1):
            self.customer_plan(shown,'decline_barter','reward_not_verified_as_one_needed_water_supply_or_counter_ambiguous')
            return False
        kit = next((r for r in self.state('items')['data'] if r['container_id']==stock and r['label']==KIT and r['count']==1),None)
        if kit is None or self.count_fresh_strips(kit,stock)>=2:
            self.customer_plan(shown,'decline_barter','keep_cash_generating_stock_no_current_test_kit_shortage')
            return False
        stock_items=[r for r in self.state('items')['data'] if r['container_id']==stock and staples.staple(r)]
        ledger=self.read('shop.ledger')
        # Require explicit wording for the exact SKU, a duplicate and a low
        # observed or offline conservative opportunity cost. No hidden matching.
        options=[r for r in stock_items if sum(i['label']==r['label'] for i in stock_items)>=2
                 and any(re.search(r'(?:交换|需要|需求|求换|换取).{0,18}'+re.escape(r['label']),text) for text in terms)
                 and (cost:=staples.sale_floor(r,ledger)) is not None and cost<=12]
        if not options:
            self.customer_plan(shown,'decline_barter','no_explicit_low_value_surplus_item_matches_native_terms')
            return False
        give=min(options,key=lambda r:staples.sale_floor(r,ledger))
        want=front[0]['item_id']
        self.selected_move(give,back)
        self.panel(customer,True)
        check=self.read('trade.barter.inspect').get('premise') or {}
        goods=check.get('goods') or []
        if (check.get('customer_id')!=customer or check.get('cash')!=close['cash'] or check.get('displayed_terms')!=terms
                or check.get('primary',{}).get('available') is not True
                or {(g.get('item_id'),g.get('side'),g.get('owned'),g.get('count')) for g in goods}
                    !={(want,'front',False,1),(give['item_id'],'back',True,1)}):
            self.panel(customer,False)
            self.selected_move(self.visible(give['item_id']),stock)
            self.customer_plan(shown,'decline_barter','native_terms_changed_or_accept_disabled_return_goods')
            return False
        args={'customer_id':customer}
        quote=self.change('trade.barter.quote',args,lambda:bool(self.read('trade.barter.inspect').get('quote_id')))
        if quote.get('premise')!=check or not quote.get('quote_id'):
            raise Review('barter_quote_changed_hold')
        tx=self.change('trade.barter.submit',args|{'quote_id':quote['quote_id']})
        if (tx.get('given_item_ids')!=[give['item_id']] or tx.get('received_item_ids')!=[want]
                or tx.get('cash_after')!=close['cash'] or tx.get('cash_before')!=close['cash'] or tx.get('day')!=self.day):
            raise Review('barter_same_item_or_wallet_unverified')
        self.special_trades.append(tx)
        self.customer_plan(shown,'barter_verified','exchanged_low_value_duplicate_for_needed_water_testing_supply',
                           gave=give['item_id'],received=want)
        return True

    def wholesale(self,customer,t):
        stock,back=(t['containers'].get(k) for k in ('stock','back'))
        if not stock or not back or any(g['side']=='back' for g in t['goods']):
            return False
        lots=[g for g in t['goods'] if g.get('owned') is False]
        if len(lots)!=2 or any(not staples.staple(g) or g.get('side')!='front' for g in lots) or lots[0]['label']!=lots[1]['label']:
            self.customer_plan(t,'wholesale_not_selected','whole_offer_not_two_known_safe_single_units_of_same_sku',
                               visible_goods=[{'label':g.get('label'),'count':g.get('count')} for g in lots])
            return False
        label=lots[0]['label']
        ledger=self.read('shop.ledger')
        _,_,actual,_,_=staples.book(ledger)
        inventory=[r for r in self.state('items')['data'] if r['container_id'] in (stock,self.shelf()['container_id']) and staples.staple(r)]
        if (not actual.get(label) or any(r['label']==label for r in inventory) or len(inventory)>staples.STOCK_CAP-2
                or ledger.get('actual_cash')!=t['cash'] or any(tx.get('mode')=='wholesale' for tx in self.special_trades)):
            self.customer_plan(t,'wholesale_not_selected','no_realized_demand_or_excess_stock_or_day_limit',label=label)
            return False
        reserve=self.purchase_reserve(EXTRA_CASH_RESERVE)
        unit=min(staples.PRICE[label]-staples.minimum_margin(label),min(actual[label])-staples.minimum_margin(label),
                 staples.buy_limit(label,inventory,ledger,day=self.day,cash=t['cash'],reserve=reserve))
        cap=min(unit*2,12,t['cash']-reserve)
        if cap<=0:
            self.customer_plan(t,'wholesale_not_selected','no_positive_margin_with_rent_reserve',label=label)
            return False
        ids={g['item_id'] for g in lots}
        for lot in lots:
            fresh=self.trade()
            g=next((g for g in fresh['goods'] if g['item_id']==lot['item_id'] and g['owned'] is False and g['side']=='front'),None)
            if fresh['customer_id']!=customer or fresh['cash']!=t['cash'] or not g:
                raise Review('wholesale_staging_scope_or_item_changed')
            self.change('trade.stage',{'customer_id':customer,'item_id':g['item_id'],'item_token':g['item_token']})
        q=self.panel(customer,True)
        price=q.get('wholesale_total')
        staged=[g for g in q['goods'] if g['side']=='back' and g['owned'] is False]
        individual=[g.get('offer') for g in staged]
        ok=(q['customer_id']==customer and q['cash']==t['cash'] and q['wholesale']['available'] is True
            and ids=={g['item_id'] for g in staged} and all(staples.staple(g) and g['label']==label for g in staged)
            and len(individual)==2 and all(type(v) is int and v>0 for v in individual)
            and type(price) is int and 0<price<=cap and price<sum(individual))
        self.customer_plan(q,'take_wholesale' if ok else 'decline_wholesale','native_discount_and_proven_turnover' if ok
                           else 'missing_native_discount_quote_or_cost_above_turnover_floor',lot_price=price,individual_quotes=individual,
                           capital_cap=cap,label=label)
        if ok:
            tx=self.change('trade.wholesale',{'customer_id':customer,'expected_price':price})
            if (tx.get('mode')!='wholesale' or tx.get('day')!=self.day or tx.get('cash_before')!=t['cash']
                    or tx.get('cash_after')!=t['cash']-price or tx.get('price')!=price
                    or {g['item_id'] for g in tx['goods']}!=ids):
                raise Review('wholesale_same_lots_or_cash_unverified')
            self.special_trades.append(tx)
            self.panel(customer,False)
            for ident in sorted(ids):
                item=self.wait(lambda:self.visible(ident),'wholesale_owned_stock_missing')
                if item['container_id']!=stock:
                    self.selected_move(item,stock)
            return True
        self.panel(customer,False)
        for ident in sorted(ids):
            _,g=self.wait(lambda:self.goods_on_back(customer,ident),'declined_wholesale_good_missing')
            self.change('trade.stage',{'customer_id':customer,'item_id':ident,'item_token':g['item_token'],'side':'front'})
        return False

    def buy_staple(self, customer, observed):
        if self.plan['program']!=field.PROGRAM:
            if (self.plan['program']=='upgrade' and not self.equipment
                    and observed.get('customer_name')==SELLER and self.plan['equipment_cap']>0
                    and self.offer_equipment(customer)):
                return True
            return super().buy_staple(customer,observed)
        surface=self.purchase_surface(customer)
        if not surface:
            self.customer_plan(observed,'no_purchase','no_ready_native_supplier_counter',direction='customer_sells')
            return False
        supplied=[g for g in surface['goods'] if g.get('owned') is False and g.get('side')=='front' and g.get('count')==1]
        kinds={g['label'] for g in supplied}
        def closed_current():
            t=self.trade()
            if t.get('customer_id')!=customer:
                return None
            ready=t['readiness']
            if (not ready['negotiation_open'] and ready['counter_goods_complete'] and ready['can_arrange']
                    and not t.get('dialogue_active') and not ready.get('dialogue_flow_pending')):
                return t
            return self.purchase_surface(customer)
        if kinds.intersection(POWER_CELLS):
            bought_power=self.buy_daytime_cell(self.day,surface)
            # Native suppliers can also cover the consumable bottleneck. Only
            # where a fresh surface belongs to the same guest; never reuse the
            # previous offer, cash, or tokens after any successful buy.
            if bought_power:
                if KIT in kinds and (fresh:=closed_current()):
                    self.buy_strip_kit(customer,fresh)
                return True
            if not (surface:=closed_current()):
                return False
        equipment_bought=False
        if (not self.equipment and surface.get('customer_name')==SELLER and MACHINE in kinds
                and self.plan['equipment_cap']>0):
            equipment_bought=self.offer_equipment(customer,surface=surface)
            if equipment_bought and KIT not in kinds:
                return True
            if not (surface:=closed_current()):
                return equipment_bought
        if KIT in kinds:
            if self.buy_strip_kit(customer,surface):
                return True
            if equipment_bought:
                return True
            if not (surface:=closed_current()):
                return False
        if kinds.intersection(field.PACKAGE):
            if self.buy_field_water(customer,surface=surface):
                return True
            fresh=self.trade()
            if fresh.get('customer_id')!=customer:
                return False
            if not (surface:=closed_current()):
                return False
            if self.buy_packaging(customer,fresh,surface=surface):
                return True
            if not (surface:=closed_current()):
                return False
        return self.buy_field_staple(customer,surface=surface)

    @staticmethod
    def offered_strip_kit(g):
        return (g.get('label')==KIT and g.get('owned') is False and type(g.get('count')) is int
                and g['count']==1 and bool(g.get('item_id')) and bool(g.get('item_token')))

    def move_strip_kit_on_counter(self, customer, good, *, source, destination, front=False):
        ident=good['item_id']
        args={'customer_id':customer,'item_id':ident,'item_token':good['item_token']}
        receipt=self.change('trade.stage',args | ({'side':'front'} if front else {}))
        if (receipt.get('source_container_id')!=source or receipt.get('destination_container_id')!=destination
                or receipt.get('item_id')!=ident or receipt.get('result_item_id')!=ident or receipt.get('moved')!=1
                or receipt.get('source_after',{}).get(ident,0)!=0 or receipt.get('destination_after',{}).get(ident)!=1):
            raise Review('strip_kit_counter_move_identity_not_verified')

    def buy_strip_kit(self, customer, surface):
        stock,front,back=(surface['containers'].get(k) for k in ('stock','front','back'))
        cash=surface['cash']
        candidates=[g['item_id'] for g in surface['goods'] if g.get('side')=='front' and self.offered_strip_kit(g)]
        if (surface.get('customer_id')!=customer or not all((stock,front,back)) or len({stock,front,back})!=3
                or not candidates or len(set(candidates))!=len(candidates)
                or any(g['side']=='back' for g in surface['goods'])):
            return False
        _,strips=self.field_strip_inventory(stock)
        reserve=self.purchase_reserve(EXTRA_CASH_RESERVE)
        if not (self.equipment or self.owned_machines(stock)):
            reserve+=self.plan['equipment_cap']
        appraisal=economy.strip_restock_budget(self.policy,cash=cash,reserve=reserve,strips=strips,
                 days_left=self.plan.get('day_limit',14)-self.day,outcomes=self.kit_history,
                 daily_usage=[*self.strip_use_history,len(self.used_strips)],scanner=bool(self.field_scanner(stock)))
        cap=appraisal['cap']
        evidence={'direction':'customer_sells','available_strips':strips,'cap':cap,'protected_cash':reserve,
                  'restock_evidence':appraisal}
        reason='strip_kit_daily_limit' if self.strip_kit_buys else appraisal['reason']
        if reason:
            self.customer_plan(surface,'skip_strip_restock',reason,**evidence)
            return False
        if self.read('shop.ledger').get('actual_cash')!=cash:
            raise Review('strip_kit_wallet_out_of_sync')
        for i,ident in enumerate(sorted(candidates)[:2]):
            current=self.trade() if i==0 else self.purchase_surface(customer)
            if not current or current.get('customer_id')!=customer:
                return False  # No new write was sent for this candidate.
            r=current['readiness']
            fresh=[g for g in current['goods'] if g.get('item_id')==ident and g.get('side')=='front'
                   and self.offered_strip_kit(g)]
            if (current['cash']!=cash or current['containers']!=surface['containers'] or len(fresh)!=1
                    or r['negotiation_open'] or not r['counter_goods_complete'] or not r['can_arrange']
                    or current.get('dialogue_active') or r.get('dialogue_flow_pending')
                    or any(g['side']=='back' for g in current['goods'])):
                raise Review('strip_kit_supplier_surface_changed_before_stage')
            self.move_strip_kit_on_counter(customer,fresh[0],source=front,destination=back)
            self.panel(customer,True)
            quote,good=self.wait(lambda:self.goods_on_back(customer,ident),'strip_kit_native_quote_missing')
            price=good.get('offer')
            # The negotiation overlay can hide unrelated front goods. The verified move and
            # original buy preflight are exact to the back lot, not the full vendor projection.
            if (quote.get('customer_id')!=customer or quote['cash']!=cash or not self.offered_strip_kit(good)
                    or quote['containers']!=surface['containers'] or quote['readiness']['negotiation_open'] is not True
                    or quote.get('dialogue_active') or quote['readiness'].get('dialogue_flow_pending')
                    or [g for g in quote['goods'] if g['side']=='back']!=[good]):
                raise Review('strip_kit_staged_quote_identity_or_context_changed')
            accepted=(not good.get('refusal')
                      and type(price) is int and 0<price<=cap and quote['primary']['available'] is True
                      and str(quote['primary'].get('label','')).startswith('购买'))
            self.customer_plan(quote,'submit_strip_kit_buy' if accepted else 'return_strip_kit_to_supplier',
                               'quoted_price_within_normal_player_risk_budget' if accepted else
                               'strip_kit_quote_above_cap' if type(price) is int and price>cap else 'strip_kit_quote_not_acceptable',
                               item_id=ident,offer=price,**evidence)
            if not accepted:
                self.panel(customer,False)
                closed,last=self.wait(lambda:self.goods_on_back(customer,ident),'strip_kit_declined_item_missing')
                if (not self.offered_strip_kit(last) or closed['cash']!=cash or closed['readiness']['negotiation_open']
                        or closed['containers']!=surface['containers'] or sum(g['side']=='back' for g in closed['goods'])!=1):
                    raise Review('strip_kit_declined_item_changed')
                self.move_strip_kit_on_counter(customer,last,source=back,destination=front,front=True)
                continue
            tx=self.change('trade.buy',{'customer_id':customer,'item_id':ident,'item_token':good['item_token'],'expected_price':price})
            verify_lot(tx,mode='buy',ident=ident,customer=customer,cash=cash,quote=price)
            if tx.get('day')!=self.day or tx['goods'][0].get('label')!=KIT:
                raise Review('strip_kit_native_receipt_day_or_label_changed')
            acquired={'item_id':ident,'receipt':tx,'available_strips_before':strips,'new_kit_strips':None,
                      'risk_budget':appraisal,'protected_cash':reserve}
            self.strip_kit_buys.append(acquired)
            self.panel(customer,False)
            owned=self.wait(lambda:self.visible(ident),'purchased_strip_kit_not_visible')
            if owned.get('label')!=KIT:
                raise Review('purchased_strip_kit_label_changed')
            if owned['container_id']!=stock:
                self.selected_move(owned,stock)
            matches=[n for box,n in self.field_kit_inventory(stock) if box['item_id']==ident]
            if len(matches)!=1:
                raise Review('purchased_strip_kit_not_verified_in_player_stock')
            acquired['new_kit_strips']=matches[0]
            self.audit.log('keeper-strip-kit-buy',acquired)
            self.customer_plan(quote,'strip_kit_buy_verified','strip_kit_owned_and_counted' if matches[0] else 'purchased_kit_was_empty',
                               item_id=ident,offer=price,new_kit_strips=matches[0],**evidence)
            return True
        return False

    def raw_supply_status(self, stock):
        """Only reserve paid raw when a powered empty purifier can take a batch."""
        owned_raw = False
        reservoir = self.find_named(field.PROCESS_BUCKET)
        if reservoir and reservoir.get('container_id') == stock:
            text = self.info(reservoir['item_id'])
            owned_raw = volume(text)[0] >= 750 and field.water_label(text) == '铁锈水'
        for ident, label in ((self.starter_source,'幽灵水'), (self.faucet_source,'铁锈水')):
            item = self.visible(ident) if ident else None
            if item and item.get('container_id') == stock:
                text = self.info(ident)
                owned_raw |= volume(text)[0] >= 750 and field.water_label(text) == label
        measure=next((r for c,r in self.empty_packages_in(stock) if c==750),None)
        faucet=self.find_named('水龙头') if measure and not owned_raw else None
        if faucet:
            # Reachability reserves the free option; only an actual fill proves the grade.
            owned_raw=('工业排放管' in plain(self.info(faucet['item_id'])) and self.usable(self.args_for(measure,faucet)))
        free_source=bool(owned_raw and measure)
        machines = self.owned_machines(stock)
        if len(machines)!=1 or self.overnight:
            return False,free_source
        m = self.read('machines.inspect',{'item_id':machines[0]['item_id']})
        if m.get('item_id')!=machines[0]['item_id'] or not self.check(m,'native_can_supply_whole_cycle'):
            return False,free_source
        try:
            water,power = self.slot(m,'water_container'), self.slot(m,'power')
        except Review:
            return False,free_source
        return not water['members'] and len(power['members'])==1, free_source

    def buy_field_water(self, customer, *, surface=None):
        t = surface if surface is not None else self.purchase_surface(customer)
        if not t or not (stock:=t['containers'].get('stock')) or any(g['side']=='back' for g in t['goods']):
            return False
        rows = [g for g in t['goods'] if g.get('side')=='front' and g.get('owned') is False
                and g.get('count')==1 and g.get('label') in field.PACKAGE]
        lots = []
        for row in rows:
            ident = row['item_id']
            d = self.read('items.detail',{'item_id':ident})
            text = d.get('text')
            if d.get('item_id')!=ident or not text:
                self.customer_plan(t,'decline_raw','raw_native_volume_unavailable',direction='customer_sells',item_id=ident)
                continue
            try:
                ml,capacity = volume(text)
            except Review:
                self.customer_plan(t,'decline_raw','raw_native_volume_unavailable',direction='customer_sells',item_id=ident)
                continue
            if ml:
                lots.append((row,ml,capacity,from_item_detail(d,ident),reusable_raw(d,ident)))
        if not lots:
            return False
        machine_ready,free_source = self.raw_supply_status(stock)
        kit = strips = None
        reserve = self.purchase_reserve(EXTRA_CASH_RESERVE)
        if not self.equipment and not self.owned_machines(stock):
            reserve += self.plan['equipment_cap']
        wallet = t['cash']
        remaining = self.policy['raw_daily_cap']-self.raw_spent
        quote_count = 0
        # Same-lot evidence goes first, then larger supported quantities.
        for row,ml,capacity,color,memo in sorted(lots,key=lambda lot:(lot[4] is None,-lot[1])):
            ident=row['item_id']
            why=economy.raw_screen(volume=ml,capacity=capacity,appearance=color,sample=memo,supply_ready=machine_ready,
                free_source=free_source,holding=bool(self.raw_purchases),strips=strips,daily_remaining=remaining)
            cap=economy.raw_budget(self.policy,volume=ml,cash=wallet,reserve=reserve,spent=self.raw_spent,sample_needed=not memo)
            if why=='raw_request_native_quote':
                if cap<=0:
                    why='raw_no_budget_after_reserve_and_processing'
                elif not memo and self.raw_samples>=1:
                    why='raw_procurement_sample_budget_exhausted'
                elif quote_count>=2:
                    why='raw_visit_quote_limit'
                else:
                    if strips is None:
                        labeler=self.find_named(LABELER)
                        kit,strips=self.field_strip_inventory(stock) if labeler else (None,0)
                    if strips < (1 if memo else 2):
                        why='raw_preserve_final_test_strip'
            proof={'direction':'customer_sells','item_id':ident,'amount_ml':ml,'capacity_ml':capacity,
                   'visual':color,'same_lot_sample':memo,'max_quote':cap,'reserved_cash':reserve,
                   'verified_processing_ready':machine_ready,'free_source_available':free_source}
            if why!='raw_request_native_quote':
                self.customer_plan(t,'decline_raw',why,**proof)
                continue
            if self.read('shop.ledger').get('actual_cash')!=wallet:
                raise Review('raw_purchase_wallet_out_of_sync')
            quote_count+=1
            offered=self.stage_raw_quote(customer,row,wallet)
            if offered is None:
                return False
            current, good = offered
            quote=good.get('offer')
            accept=self.valid_raw_quote(current,good,cap)
            if not accept:
                self.customer_plan(current,'decline_raw', 'raw_quote_above_budget' if type(quote) is int and quote>cap
                                   else 'raw_native_quote_unavailable',quote=quote,**proof)
                self.return_raw_to_front(customer,ident)
                continue
            used=0
            sample=memo
            if not sample:
                self.customer_plan(current,'sample_raw','raw_quote_within_budget_sample_can_change_decision',quote=quote,**proof)
                self.return_raw_to_front(customer,ident)
                sample=self.scan(ident,kit)
                self.raw_samples+=1
                strips-=1
                used=1
                if sample['grade'] not in economy.RAW_GRADES:
                    self.customer_plan(self.trade(),'decline_raw','raw_sample_grade_outside_supported_route',quote=quote,
                                       sample=sample,**proof)
                    continue
                offered=self.stage_raw_quote(customer,row,wallet)
                if offered is None:
                    return False
                current, good=offered
                quote=good.get('offer')
            detail=self.read('items.detail',{'item_id':ident})
            bound=reusable_raw(detail,ident)
            immutable=(bound and detail.get('item_token')==good['item_token']
                       and all(bound.get(k)==sample[k] for k in ('grade','purity','strip_id','scan_sequence'))
                       and volume(detail['text'])==(ml,capacity))
            if not immutable or not self.valid_raw_quote(current,good,cap):
                self.customer_plan(current,'decline_raw','raw_final_quote_or_sample_changed',quote=quote,sample=sample,**proof)
                self.return_raw_to_front(customer,ident)
                continue
            self.customer_plan(current,'submit_raw_buy','raw_quote_reserve_and_sample_verified',quote=quote,sample=sample,**proof)
            tx=self.change('trade.buy',{'customer_id':customer,'item_id':ident,'item_token':good['item_token'],'expected_price':quote})
            verify_lot(tx,mode='buy',ident=ident,customer=customer,cash=wallet,quote=quote)
            after=self.trade()
            if tx.get('day')!=self.day or after['cash']!=tx['cash_after']:
                raise Review('raw_purchase_native_day_or_wallet_mismatch')
            if after.get('customer_id')==customer:
                self.panel(customer,False)
            owned=self.wait(lambda:self.visible(ident),'bought_raw_water_not_visible')
            if volume(self.info(ident))!=(ml,capacity):
                raise Review('bought_raw_water_volume_changed')
            if owned['container_id']!=stock:
                self.selected_move(owned,stock)
            acquired={'origin':'paid_raw_bottle','item_id':ident,'purchased_ml':ml,'capacity_ml':capacity,
                      'purchase_price':quote,'sample':sample,'grade_label':field.water_label(detail['text']),
                      'procurement_strips':used,'transaction':tx}
            self.raw_purchases.append(acquired)
            self.raw_spent+=quote
            self.special_trades.append(tx)
            self.customer_plan(current,'raw_buy_verified','native_raw_purchase_receipt_verified',quote=quote,**proof)
            self.audit.log('water-vendor-purchase-verified',acquired)
            return True
        return False

    def stage_raw_quote(self, customer, row, wallet):
        t=self.purchase_surface(customer)
        if not t or t.get('customer_id')!=customer:
            return None
        ident=row['item_id']
        current=next((g for g in t['goods'] if g['item_id']==ident and g['label']==row['label']
                      and g.get('count')==1 and g['side']=='front' and g['owned'] is False),None)
        if not current or t['cash']!=wallet or not t['readiness']['counter_goods_complete'] or any(g['side']=='back' for g in t['goods']):
            self.customer_plan(t,'decline_raw','raw_counter_changed_before_quote',item_id=ident,direction='customer_sells')
            return None
        self.change('trade.stage',{'customer_id':customer,'item_id':ident,'item_token':current['item_token']})
        self.panel(customer,True)
        fresh, good=self.wait(lambda:self.goods_on_back(customer,ident),'raw_staged_native_item_not_seen')
        if fresh['cash']!=wallet or good['label']!=row['label']:
            raise Review('raw_counter_changed_after_staging')
        return fresh,good

    @staticmethod
    def valid_raw_quote(t, g, cap):
        price=g.get('offer')
        return (type(price) is int and 0<price<=cap and g.get('owned') is False and g.get('count')==1 and not g.get('refusal')
                and t['readiness']['negotiation_open'] is True and t['readiness']['counter_goods_complete'] is True
                and sum(row['side']=='back' for row in t['goods'])==1 and t['primary']['available'] is True
                and str(t['primary'].get('label','')).startswith('购买'))

    def return_raw_to_front(self, customer, ident):
        self.panel(customer,False)
        _,g=self.wait(lambda:self.goods_on_back(customer,ident),'raw_rejected_lot_not_confirmed')
        self.change('trade.stage',{'customer_id':customer,'item_id':ident,'item_token':g['item_token'],'side':'front'})

    def buy_field_staple(self, customer, *, surface=None):
        t=surface if surface is not None else self.purchase_surface(customer)
        if not t or not (stock:=t['containers'].get('stock')) or any(g['side']=='back' for g in t['goods']):
            return False
        rows=[g for g in t['goods'] if g['side']=='front' and g['owned'] is False and g.get('count')==1]
        safe=[g for g in rows if staples.LABEL_TAGS.get(g['label'],set()) & field.FIELD_STAPLE_CATEGORIES]
        if not safe:
            self.customer_plan(t,'no_staple_purchase','no_whitelisted_food_drink_or_household_good',direction='customer_sells')
            return False
        ledger=self.read('shop.ledger')
        if ledger.get('actual_cash')!=t['cash']:
            raise Review('staple_purchase_wallet_out_of_sync')
        reserve=self.purchase_reserve(EXTRA_CASH_RESERVE)
        equipment_hold=0 if self.equipment or self.owned_machines(stock) else self.plan['equipment_cap']
        spending=min(self.policy['staple_offer_cap'],
                     field.working_capital(t['cash'],reserve-EXTRA_CASH_RESERVE,EXTRA_CASH_RESERVE,equipment_hold,bool(self.production_pause)))
        if not spending:
            self.customer_plan(t,'no_purchase','working_capital_reserve_or_target',equipment_hold=equipment_hold)
            return False
        shelf=self.shelf()['container_id']
        inventory=[r for r in self.state('items')['data'] if r['container_id'] in (stock,shelf)]
        realized=staples.book(ledger)[2]
        ranked=sorted(safe,key=lambda g:(g['label'] not in realized,staples.PRICE[g['label']],g['item_id']))
        for row in ranked[:3]:
            label,ident=row['label'],row['item_id']
            # Unproven goods must buy below the offline retail prior, not at
            # break-even; only native prices and a completed resale prove margin.
            prior_margin=staples.PRICE[label]-(staples.minimum_margin(label) if label not in realized else 0)
            cap=min(spending,prior_margin,staples.buy_limit(label,inventory,ledger,day=self.day,cash=t['cash'],
                        reserve=reserve+equipment_hold))
            if cap<=0:
                continue
            current=self.trade()
            fresh=next((g for g in current['goods'] if g['item_id']==ident and g['label']==label
                        and g.get('count')==1 and g['side']=='front' and g['owned'] is False),None)
            if not fresh or current['customer_id']!=customer or current['cash']!=t['cash']:
                raise Review('staple_supplier_changed_before_stage')
            self.change('trade.stage',{'customer_id':customer,'item_id':ident,'item_token':fresh['item_token']})
            self.panel(customer,True)
            v,q=self.wait(lambda:self.goods_on_back(customer,ident),'field_staple_purchase_quote_missing')
            price=q.get('offer')
            yes=(type(price) is int and 0<price<=cap and q.get('label')==label and q.get('count')==1
                 and q.get('owned') is False and v['cash']==t['cash'] and not q.get('refusal')
                 and sum(g['side']=='back' for g in v['goods'])==1 and v['primary']['available'] is True
                 and str(v['primary'].get('label','')).startswith('购买'))
            self.customer_plan(v,'submit_staple_purchase' if yes else 'return_staple_to_customer',
                               'protect_water_capital_check_native_quote',item_id=ident,label=label,offer=price,cap=cap,
                               protected_cash=reserve+equipment_hold)
            if yes:
                self.settle_staple('buy',customer,v,q,label)
                self.panel(customer,False)
                item=self.wait(lambda:self.visible(ident),'purchased_field_staple_not_visible')
                if item['container_id']!=stock:
                    self.selected_move(item,stock)
                return True
            self.panel(customer,False)
            _,last=self.wait(lambda:self.goods_on_back(customer,ident),'declined_field_staple_not_seen')
            self.change('trade.stage',{'customer_id':customer,'item_id':ident,'item_token':last['item_token'],'side':'front'})
        return False

    def offer_equipment(self, customer, *, surface=None):
        t = surface if surface is not None else self.purchase_surface(customer)
        ledger = self.read('shop.ledger')
        if not t or t['cash']!=ledger.get('actual_cash') or any(g['side']=='back' for g in t['goods']):
            return False
        stock = t['containers'].get('stock')
        if not stock or self.owned_machines(stock):
            return False
        candidates = [g for g in t['goods'] if g.get('label')==MACHINE and g.get('side')=='front'
                      and g.get('owned') is False and g.get('count')==1]
        cap = min(self.plan['equipment_cap'],t['cash']-self.purchase_reserve(EXTRA_CASH_RESERVE))
        if len(candidates)!=1 or cap<=0:
            self.stage('equipment_not_offered_or_no_spendable_cash', candidate_count=len(candidates), cap=max(0,cap))
            return False
        row = candidates[0]
        ident = row['item_id']
        self.change('trade.stage',{'customer_id':customer,'item_id':ident,'item_token':row['item_token']})
        self.panel(customer,True)
        v,g = self.wait(lambda:self.goods_on_back(customer,ident),'equipment_native_quote_missing')
        offer = g.get('offer')
        yes = (type(offer) is int and 0<offer<=cap and v['cash']==t['cash'] and g.get('owned') is False
               and g.get('count')==1 and g.get('label')==MACHINE and not g.get('refusal')
               and v['primary']['available'] is True and '购买' in (v['primary'].get('label') or ''))
        self.stage('equipment_quote', item_id=ident, price=offer, cap=cap, accepted=yes)
        self.customer_plan(v,'submit_equipment_buy' if yes else 'decline_equipment',
                           'equipment_quote_within_cap' if yes else 'equipment_quote_exceeds_cap_or_unverified',
                           direction='customer_sells',item_id=ident,quote=offer,cap=cap)
        if not yes:
            self.panel(customer,False)
            _, latest = self.wait(lambda:self.goods_on_back(customer,ident),'equipment_rejected_quote_item_missing')
            self.change('trade.stage',{'customer_id':customer,'item_id':ident,'item_token':latest['item_token'],'side':'front'})
            return False
        tx = self.change('trade.buy',{'customer_id':customer,'item_id':ident,'item_token':g['item_token'],'expected_price':offer})
        verify_lot(tx,mode='buy',ident=ident,customer=customer,cash=t['cash'],quote=offer)
        self.panel(customer,False)
        owned = self.wait(lambda:self.visible(ident),'purchased_equipment_not_visible')
        if owned['container_id']!=stock:
            self.selected_move(owned,stock)
        self.equipment = tx
        self.customer_plan(t,'equipment_buy_verified','native_equipment_purchase_receipt_verified',
                           direction='customer_sells',item_id=ident,quote=offer,cap=cap)
        self.stage('equipment_purchase_verified', item_id=ident, price=offer)
        return True

    def owned_machines(self,stock):
        return [i for i in self.state('items')['data'] if i['label']==MACHINE and i['container_id']==stock and i['count']==1]

    def machine(self, ident):
        m = self.read('machines.inspect', {'item_id':ident})
        if m.get('item_id')!=ident:
            raise Review('overnight_not_the_native_water_purifier')
        return m

    @staticmethod
    def slot(machine, role):
        slots = [r for r in machine.get('containers',[]) if r.get('role')==role]
        if len(slots)!=1 or not (s:=slots[0]).get('container_id') or s.get('content_complete') is not True or not isinstance(s.get('members'),list):
            raise Review('overnight_slot_not_uniquely_observed:'+role)
        return s

    @staticmethod
    def check(machine, check):
        return [c['value'] for c in machine.get('condition_checks',[]) if c.get('check')==check]==[True]

    def preview(self, item, container):
        row = self.read('items.move.preview',{'item_id':item['item_id'],'container_id':container,'count':1})
        return row.get('available') is True and row.get('stack_target_id') is None and row.get('container_id')==container

    def queue_overnight(self, day):
        t = self.trade()
        stock = t['containers'].get('stock')
        machines = self.owned_machines(stock) if stock else []
        machine = machines[0] if len(machines)==1 else None
        if not machine or not stock or machine['container_id']!=stock:
            self.stage('waiting_for_owned_overnight_purifier', acquisition='retired_water_merchant_or_native_supplier')
            return
        kit = self.named(KIT)
        if self.count_fresh_strips(kit,stock)<field.MIN_TEST_STOCK or not self.find_named(LABELER):
            self.stage('hold_overnight_until_test_and_label_supplies')
            return
        ident = machine['item_id']
        m = self.machine(ident)
        if self.slot(m,'water_container')['members']:
            self.stage('hold_overnight_slot_already_occupied')
            return
        ids = {self.faucet_source,self.starter_source}
        candidates = [r for r in self.state('items')['data'] if r['container_id']==stock and r.get('item_id') in ids
                      and r.get('label') in BOTTLES and r.get('count')==1]
        for item in candidates:
            data = self.read('items.detail',{'item_id':item['item_id']})
            before = reusable_raw(data,item['item_id'])
            if before and volume(data['text'])[0]>0 and Decimal(before['purity'])<99:
                break
        else:
            self.stage('hold_overnight_no_traceable_sample')
            return
        load,ml = item['item_id'],volume(data['text'])[0]
        self.use_box(machine,True)
        m = self.machine(ident)
        water,power = self.slot(m,'water_container'),self.slot(m,'power')
        # Do not take power from another working machine. A healthy spare in
        # stock or the device's existing battery are the only supported paths.
        if not power['members'] and power.get('action_exposed') is True:
            spare = [r for r in self.state('items')['data'] if r.get('container_id')==stock and r.get('count')==1
                     and '能量电池' in r.get('label','')]
            for cell in spare:
                energy = self.read('power.inspect',{'item_id':cell['item_id']})
                if (type(energy.get('energy_kj')) is int and energy['energy_kj']>=4
                        and self.preview(cell,power['container_id'])):
                    self.selected_move(cell,power['container_id'])
                    break
            m = self.machine(ident)
            power = self.slot(m,'power')
        if not self.check(m,'native_can_supply_whole_cycle') or len(power['members'])!=1:
            self.use_box(machine,False)
            self.stage('hold_overnight_native_power_not_ready')
            return
        if water.get('action_exposed') is not True or not self.preview(item,water['container_id']):
            self.use_box(machine,False)
            self.stage('hold_overnight_water_slot_native_move_rejected', item_id=load)
            return
        battery = power['members'][0]
        energy = self.read('power.inspect',{'item_id':battery}).get('energy_kj')
        self.selected_move(item,water['container_id'])
        fresh = self.machine(ident)
        if self.slot(fresh,'water_container')['members']!=[load] or not self.check(fresh,'native_can_supply_whole_cycle'):
            raise Review('overnight_load_or_power_postcondition_failed')
        self.use_box(machine,False)
        self.overnight = {'day':day,'item_id':load,'machine_id':ident,'battery_id':battery,'energy_before_kj':energy,
                          'before':before,'amount_ml':ml}
        self.stage('verified_overnight_load_not_yet_processed', **self.overnight)

    def field_issue(self, code, **details):
        hint={'need_final_test':'water:restock','native_source_unavailable':'water:small-night',
              'missing_reusable_empty_containers':'water:packaging','power_or_machine_unavailable':'water:small-night',
              'micro_purifier_durability_insufficient':'water:restock',
              'postnight_below_retail_grade':'water:large-night','stored_lot_needs_recheck':'water:quality'}.get(code,'water:quality')
        row={'reason':code,'rule_id':hint,**details}
        self.field_issues.append(row)
        self.stage('field_route_blocker',**row)

    def empty_packages_in(self, stock):
        found=[]
        for row in self.state('items')['data']:
            if row.get('container_id')==stock and row.get('count')==1 and row.get('label') in field.PACKAGE:
                n,c=volume(self.info(row['item_id']))
                if n==0 and c==field.PACKAGE[row['label']][0]:
                    found.append((c,row))
        return sorted(found,key=lambda v:(-v[0],v[1]['item_id']))

    def queue_field_overnight(self, day):
        trade = self.trade()
        stock = trade['containers'].get('stock')
        machines = self.owned_machines(stock) if stock else []
        if len(machines)!=1:
            self.field_issue('power_or_machine_unavailable', machine_count=len(machines))
            return
        # One terminal test per new batch. A label-only change normally reuses
        # the sample; a lost binding with no reserve keeps that batch off sale.
        labeler=self.find_named(LABELER)
        _,ready=self.field_retail_test_supply(stock) if labeler else (None,False)
        if not ready:
            self.field_issue('need_final_test')
            return
        paid = self.raw_purchases[0] if self.raw_purchases else None
        if paid:
            bucket=self.visible(paid['item_id'])
            target_ml,bucket_capacity=paid['purchased_ml'],paid['capacity_ml']
            detail=self.read('items.detail',{'item_id':paid['item_id']})
            sample=reusable_raw(detail,paid['item_id'])
            if (not bucket or bucket.get('container_id')!=stock or volume(detail['text'])!=(target_ml,bucket_capacity)
                    or not sample or any(sample.get(k)!=paid['sample'][k] for k in ('strip_id','scan_sequence','grade','purity'))):
                self.field_issue('paid_raw_batch_no_longer_verified',item_id=paid['item_id'])
                return
            raw_proof=paid
        else:
            reservoir, faucet = self.find_named(field.PROCESS_BUCKET), self.find_named('水龙头')
            bucket=reservoir
            stored_raw, stored_ml = None, 0
            packages = self.empty_packages_in(stock)
            measuring = next((r for c,r in packages if c==750),None)
            bucket_ml=None
            bucket_capacity=6000
            if bucket and bucket.get('container_id')==stock:
                amount,capacity=volume(self.info(bucket['item_id']))
                if capacity==6000 and amount==0:
                    bucket_ml=amount
                if capacity==6000 and amount>=750 and field.water_label(self.info(bucket['item_id']))=='铁锈水':
                    stored_raw, stored_ml = bucket['item_id'], amount
            if bucket_ml!=0:
                # Do not dump the opening iron-rust stock just to obtain its bucket.
                bucket=next((r for c,r in packages if c==2000),None)
                bucket_ml,bucket_capacity=(0,2000) if bucket else (None,None)
            target_ml=field.NIGHT_BATCH_ML
            faucet_ready=bool(measuring and faucet and self.usable(self.args_for(measuring,faucet))) if stored_ml<target_ml else False
            plan=field.night_plan(strips=field.MIN_TEST_STOCK,bucket_ml=bucket_ml,measure_ml=750 if measuring else None,
                                 machine_ready=True,faucet_ready=stored_ml>=target_ml or faucet_ready,
                                 output_capacity_ml=sum(c for c,_ in packages))
            if plan=='missing_reusable_empty_containers' and measuring and (stored_ml>=750 or faucet_ready):
                # After a retail sale consumes the last large vessel, try the
                # original machine slot with the empty 750 mL bottle itself.
                bucket, bucket_capacity, target_ml = measuring, 750, 750
            elif plan!='load_1500_ml':
                self.field_issue(plan)
                return
            if stored_ml<target_ml:
                stored_raw=None
            raw_proof=(field.source_evidence(self.read('items.detail',{'item_id':stored_raw}),stored_raw,'starter_bucket','铁锈水')
                       if stored_raw else None)
        machine=machines[0]
        self.use_box(machine,True)
        def load():
            m=self.machine(machine['item_id'])
            water,power=self.slot(m,'water_container'),self.slot(m,'power')
            if water['members'] or water.get('action_exposed') is not True or not self.preview(bucket,water['container_id']):
                self.field_issue('water_slot_not_empty_or_reachable')
                return
            if power.get('action_exposed') is True:
                self.install_owned_purifier_cell(m,power,stock)
                m=self.machine(machine['item_id'])
                water,power=self.slot(m,'water_container'),self.slot(m,'power')
                if not power['members']:
                    self.reassign_printer_cell(stock,power['container_id'])
                    m=self.machine(machine['item_id'])
                    water,power=self.slot(m,'water_container'),self.slot(m,'power')
            cells=power['members']
            battery=cells[0] if len(cells)==1 else None
            energy=self.cell_energy(battery) if battery else None
            if type(energy) is not int or energy<PURIFY_KJ or not self.check(m,'native_can_supply_whole_cycle'):
                self.field_issue('power_or_machine_unavailable',machine_id=machine['item_id'],
                                 energy_kj=energy,power_cell_absent_or_depleted=not cells or type(energy) is int and energy<PURIFY_KJ)
                return
            # Use a single original water source for the whole batch. The
            # opening 6 L reservoir funds capital without a network purchase.
            raw_label=None
            if not paid:
                raw_label='铁锈水' if stored_raw else None
                for expected in range(0,target_ml,750):
                    sid,did=measuring['item_id'],bucket['item_id']
                    if volume(self.info(sid))!=(0,750) or volume(self.info(did))!=(expected,bucket_capacity):
                        raise Review('field_faucet_batch_input_changed')
                    observed=self.fill_night_measure(stock,sid,stored_raw,faucet,expected>0)
                    if not observed:
                        return
                    if raw_label and observed!=raw_label:
                        raise Review('field_faucet_source_changed_after_first_transfer')
                    raw_label=observed
                    if sid!=did:
                        self.apply(sid,did,lambda:volume(self.info(sid))==(0,750) and volume(self.info(did))==(expected+750,bucket_capacity))
            self.selected_move(self.visible(bucket['item_id']),water['container_id'])
            after=self.machine(machine['item_id'])
            if (self.slot(after,'water_container')['members']!=[bucket['item_id']]
                    or self.slot(after,'power')['members']!=[battery]
                    or not self.check(after,'native_can_supply_whole_cycle') or self.trade()['cash']!=trade['cash']):
                raise Review('field_night_load_postcondition_failed')
            self.overnight={'mode':field.PROGRAM,'day':day,'item_id':bucket['item_id'],'machine_id':machine['item_id'],
                            'battery_id':battery,'energy_before_kj':energy,'amount_ml':target_ml,
                            'capacity_ml':bucket_capacity,
                            'before':raw_proof or {'grade_label':raw_label,'historical':False,'measured':False,
                                      'origin':'native_faucet','basis':'same_fixture_same_night_verified_fills'}}
            if paid:
                self.raw_purchases.remove(paid)
            self.stage('field_night_load_verified_not_yet_processed',**self.overnight)
        load()
        self.use_box(machine,False)

    def fill_night_measure(self, stock, ident, stored_raw, faucet, partial):
        if stored_raw:
            text=self.info(stored_raw)
            if volume(text)[0]<750 or field.water_label(text)!='铁锈水':
                raise Review('field_overnight_reservoir_changed')
            if self.pour(stored_raw,ident)!=750 or field.water_label(self.info(ident))!='铁锈水':
                raise Review('field_measuring_transfer_not_full_or_source_changed')
            return '铁锈水'
        before=self.read('items.detail',{'item_id':ident})
        if before.get('item_id')!=ident or volume(before.get('text',''))!=(0,750):
            raise Review('field_faucet_requires_same_empty_measuring_bottle')
        items=self.state('items')
        matches=[r for r in items['data'] if r.get('item_id')==ident and r.get('container_id')==stock and r.get('count')==1]
        if len(matches)!=1:
            raise Review('field_measuring_bottle_not_visible')
        live_faucet=self.visible(faucet['item_id']) if faucet else None
        if not live_faucet or not self.usable(self.args_for(matches[0],live_faucet)):
            if partial:
                raise Review('field_faucet_target_lost_after_first_transfer')
            self.field_issue('native_source_unavailable')
            return None
        filled=self.change('water.fill',{'item_id':ident,'item_token':matches[0]['observation']['token'],
                        'expected_state_version':items['state_version']})
        observed=self.read('items.detail',{'item_id':ident})
        if (filled.get('verified') is not True or filled.get('item_id')!=ident or filled.get('fixture')!='faucet'
                or filled.get('operation')!='fill_to_capacity' or observed.get('item_id')!=ident
                or volume(observed.get('text',''))!=(750,750)
                or any(k in filled and filled[k]!=want for k,want in (('before_ml',0),('after_ml',750),('transferred_ml',750)))):
            raise Review('field_faucet_output_unverified')
        # Only graduated native vessels include numeric fields in the receipt.
        # Ordinary bottles have their own visible fill display, not hidden µL.
        label=field.water_label(observed['text'])
        if label in ('铁锈水','沟渠水'):
            return label
        if partial:
            raise Review('field_faucet_source_changed_after_first_transfer')
        self.field_issue('native_source_unavailable',obtained_different_water=True)
        return None

    def install_owned_purifier_cell(self, machine, power, stock):
        members=power['members']
        if len(members)>1:
            return
        old=members[0] if members else None
        if old:
            energy=self.cell_energy(old)
            if type(energy) is not int or energy>=PURIFY_KJ or self.check(machine,'native_can_supply_whole_cycle'):
                return  # never remove a live or unidentified source
        candidates=self.owned_charged_cells(stock)
        if not candidates:
            return
        energy,ident=max(candidates)
        if old:
            previous=self.visible(old)
            if not previous or previous.get('container_id')!=power['container_id'] or not self.preview(previous,stock):
                return
            self.selected_move(previous,stock)
        current=self.visible(ident)
        if not current or current.get('container_id')!=stock or not self.preview(current,power['container_id']):
            return  # no confirmed placement; both cells stay in owned storage
        self.selected_move(current,power['container_id'])
        if self.slot(self.machine(machine['item_id']),'power')['members']!=[ident]:
            raise Review('purifier_new_power_source_not_verified')
        self.stage('field_owned_cell_installed',battery_id=ident,energy_kj=energy,replaced_battery_id=old)

    def reassign_printer_cell(self, stock, destination):
        # Field pattern: running the purification cycle is useful when an
        # owned printer is idle and existing empty bottles can hold output.
        printer=self.find_named(PRINTER)
        if not printer or printer.get('container_id')!=stock:
            return
        self.use_box(printer,True)
        m=self.machine(printer['item_id'])
        slots=m.get('containers',[])
        p=[x for x in slots if x.get('role')=='power' and x.get('action_exposed') and x.get('content_complete')]
        output=[x for x in slots if x.get('role')=='output' and x.get('content_complete')]
        if len(p)==1 and len(p[0].get('members',[]))==1 and len(output)==1 and output[0].get('members')==[]:
            ident=p[0]['members'][0]
            cell=self.visible(ident)
            if cell and cell.get('container_id')==p[0]['container_id']:
                energy=self.read('power.inspect',{'item_id':ident}).get('energy_kj')
                if type(energy) is int and energy>=4 and self.preview(cell,destination):
                    self.selected_move(cell,destination)
                    self.stage('field_power_moved_from_empty_printer',battery_id=ident,energy_kj=energy)
        self.use_box(printer,False)

    def collect_field_overnight(self, day):
        task=self.overnight
        stock=self.trade()['containers'].get('stock')
        machine=self.visible(task['machine_id'])
        if day<=task['day'] or not stock or not machine or machine.get('container_id')!=stock:
            raise Review('field_overnight_tracked_machine_or_batch_changed')
        labeler=self.find_named(LABELER)
        kit,ready=self.field_retail_test_supply(stock) if labeler else (None,False)
        if not ready:
            self.field_issue('need_final_test', keep_in_machine=True)
            return
        packages=self.empty_packages_in(stock)
        capacity=task.get('capacity_ml',6000)
        if capacity==6000 and sum(c for c,_ in packages)<task['amount_ml']:
            self.field_issue('missing_reusable_empty_containers', keep_in_machine=True)
            return
        self.use_box(machine,True)
        opened=self.machine(task['machine_id'])
        if self.slot(opened,'water_container')['members']!=[task['item_id']]:
            raise Review('field_overnight_tracked_machine_or_batch_changed')
        power=self.slot(opened,'power')
        now=self.read('power.inspect',{'item_id':task['battery_id']}).get('energy_kj') if power['members']==[task['battery_id']] else None
        if type(now) is not int or type(task['energy_before_kj']) is not int or not 0<=now<task['energy_before_kj']:
            self.use_box(machine,False)
            self.field_issue('power_or_machine_unavailable', keep_in_machine=True)
            return
        bucket=self.wait(lambda:self.visible(task['item_id']),'field_overnight_bucket_not_visible')
        self.selected_move(bucket,stock)
        self.use_box(machine,False)
        ident=task['item_id']
        if volume(self.info(ident))!=(task['amount_ml'],capacity):
            raise Review('field_overnight_volume_changed')
        old_scans=len(self.used_strips)
        sample=self.field_measure(ident,kit,stock)
        self.stage('overnight_sample_verified',item_id=ident,volume_ml=task['amount_ml'],
                   before=task['before'],after=sample,energy_before_kj=task['energy_before_kj'],energy_after_kj=now)
        if sample['grade'] not in ('基础水','优质水','纯水'):
            self.overnight=None
            self.field_issue('postnight_below_retail_grade', held_in_warehouse=True, sample=sample)
            return
        sample=self.field_label_product(sample,labeler,kit,stock)
        if not sample:
            self.overnight=None
            return
        if sample['label']!=sample['grade']:
            raise Review('field_overnight_source_label_unverified')
        field.verify_bottle(self.info(ident),{'amount_ml':task['amount_ml'],'product':sample})
        if capacity in (750,2000):
            lot={'day':day,'origin':'overnight','source_id':ident,'final_id':ident,'amount_ml':task['amount_ml'],
                 'raw':task['before'],'product':sample,'purifier_id':task['machine_id'],'batch_policy':'water-field:1','strips_used':len(self.used_strips)-old_scans}
            self.pending.append(lot)
            self.stage('field_packaged_sale_lot',batch=lot)
            self.overnight=None
            return
        for capacity, package in packages:
            if not volume(self.info(ident))[0]:
                break
            out=package['item_id']
            amount=self.pour(ident,out)
            # Physical split only: do not fabricate a direct test on the child.
            child=sample | {'proof':'split_from_measured_source','current_measurement':False}
            if sample.get('method')=='aquascan':
                child=self.field_measure(out,None,stock)
                if child['grade'] not in ('基础水','优质水','纯水'):
                    self.field_issue('postnight_below_retail_grade', held_in_warehouse=True, sample=child)
                    continue
                child=self.field_label_product(child,labeler,None,stock)
            batch={'day':day,'origin':'overnight','source_id':ident,'final_id':out,'amount_ml':amount,
                   'raw':task['before'],'product':child,
                   'purifier_id':task['machine_id'],'batch_policy':'water-field:1','strips_used':len(self.used_strips)-old_scans}
            field.verify_bottle(self.info(out),batch)
            self.pending.append(batch)
            self.stage('field_packaged_sale_lot',batch=batch)
        self.overnight=None

    def collect_overnight(self, day):
        task = self.overnight
        if task.get('mode')==field.PROGRAM:
            return self.collect_field_overnight(day)
        if task['day']!=day-1:
            raise Review('overnight_expected_next_native_day')
        stock = self.trade()['containers'].get('stock')
        machine = self.visible(task['machine_id'])
        if not stock or not machine or machine['container_id']!=stock:
            raise Review('overnight_owned_machine_or_stock_missing')
        vol = self.slot(self.machine(task['machine_id']),'water_container')
        if vol['members']!=[task['item_id']]:
            raise Review('overnight_tracked_water_missing')
        kit = self.named(KIT)
        if self.count_fresh_strips(kit,stock)<1:
            raise Review('overnight_retrieval_requires_final_sample')
        self.use_box(machine,True)
        item = self.wait(lambda:self.visible(task['item_id']),'overnight_bottle_not_visible')
        self.selected_move(item,stock)
        self.use_box(machine,False)
        if volume(self.info(task['item_id']))[0]!=task['amount_ml']:
            raise Review('overnight_volume_changed')
        sample = self.scan(task['item_id'],kit)
        energy = self.read('power.inspect',{'item_id':task['battery_id']}).get('energy_kj')
        better = Decimal(sample['purity'])>Decimal(task['before']['purity'])
        self.stage('overnight_sample_verified', item_id=task['item_id'], volume_ml=task['amount_ml'],
                   before=task['before'], after=sample, improved=better,
                   energy_before_kj=task['energy_before_kj'], energy_after_kj=energy)
        self.overnight = None
        if not better or sample['grade'] not in ('优质水','纯水'):
            self.stage('overnight_did_not_qualify_for_premium', item_id=task['item_id'])
            return
        if sample['label']!=sample['grade']:
            sample=self.label_bottle(sample,self.named(LABELER)['item_id'],kit)
        batch = {'day':day,'origin':'overnight','source_id':task['item_id'],'final_id':task['item_id'],
                 'amount_ml':task['amount_ml'],'raw':task['before'],'product':sample,'purifier_id':task['machine_id']}
        verify_certified_bottle(self.info(task['item_id']),batch)
        self.selected_move(self.visible(task['item_id']),self.shelf()['container_id'],shelf_action='stock')
        self.pending.append(batch)
        self.stage('overnight_premium_stock_verified', batch=batch)

    def before_close(self,day):
        self.archive_cards(self.trade())
        super().before_close(day)

    def rent(self):
        native=super().rent()
        # On the closing night of a fully paid terminal lease, a *third*
        # lease is outside this permit. Keep working cash, not a third rent
        # that the player did not authorize us to manage.
        if getattr(self,'_final_paid_close',False):
            return min(native,EXTRA_CASH_RESERVE)
        return native

    def plan_final_actions(self, day):
        if self.plan['program']==field.PROGRAM and day>=self.plan.get('day_limit',7):
            self.stage('production_not_started_outside_authorized_sales_horizon',day=day)
            return
        # Trips can close inventory windows. Commit verified production and
        # device allocation first; shopping must not displace tonight's batch.
        if self.plan['program'] in ('upgrade',field.PROGRAM) and not self.overnight:
            if self.plan['program']==field.PROGRAM:
                self.queue_field_overnight(day)
            else:
                self.queue_overnight(day)
        self.load_fountain_night(day)
        self.visit_jackson(day)

    def finish(self, day):
        if self.plan['program']==field.PROGRAM and day in (7,14):
            rows=[r for r in self.read('shop.ledger')['transactions'] if r.get('mode')=='rent_payment' and r.get('day')==day]
            if (len(rows)!=1 or rows[0].get('verified') is not True or rows[0]['price']<=0 or
                    rows[0]['cash_before']-rows[0]['cash_after']!=rows[0]['price']):
                raise Review('scheduled_rental_cycle_missing_verified_native_payment')
        self.plan_final_actions(day)
        self._final_paid_close=self.plan['program']==field.PROGRAM and self.plan.get('day_limit')==day==14
        try:
            result = super().finish(day)
        finally:
            self._final_paid_close=False
        result.update(afterhours=self.afterhours_result,vending_job=self.vending_job,vending_events=self.vending_events,
                      journey_days=self.journey_days[-5:],last_declined_cell_quote=self.last_declined_cell_quote)
        if any(k['receipt'] not in result['ledger']['transactions'] or k['new_kit_strips'] is None for k in self.strip_kit_buys):
            raise Review('strip_kit_purchase_missing_from_reconciled_ledger_or_stock')
        result['strip_kit_buys'] = self.strip_kit_buys
        result['package_buys'] = self.package_buys
        result['field_issues'] = self.field_issues
        result['water_strips_used'] = len(self.used_strips)
        result['water_aquascan_reads'] = self.aquascan_reads
        if self.equipment and self.equipment not in result['ledger'].get('transactions',[]):
            raise Review('equipment_purchase_missing_from_reconciled_ledger')
        if any(tx not in result['ledger']['transactions'] for _,tx in self.water_sales):
            raise Review('water_sales_missing_from_reconciled_nightly_ledger')
        if any(tx not in result['ledger']['transactions'] for tx in self.special_trades):
            raise Review('special_trade_missing_from_reconciled_ledger')
        history=self.power_history(day)
        if self.overnight and self.overnight.get('mode')==field.PROGRAM and self.overnight.get('day')==day:
            history.append({'day':day,'contribution':0})
        result['power_results']=history
        self.audit.log('keeper-guest-visit-summary',list(self.guest_reviews.values()))
        return result | {'guest_reviews':list(self.guest_reviews.values()),'archived':self.archived,'special_trades':self.special_trades,
                         'raw_purchases':self.raw_purchases,
                         'realized_water_sales':[realized(batch,tx) | {'economics':self.sale_evidence.get(batch['final_id'])}
                                                 for batch,tx in self.water_sales], 'equipment_purchase':self.equipment,'upgrade_events':self.upgrade,
                         'overnight':self.overnight,'renewed_faucet':self.renewed_faucet,
                         'realized_water_sale':realized(self.sold_batch,self.sale)}

