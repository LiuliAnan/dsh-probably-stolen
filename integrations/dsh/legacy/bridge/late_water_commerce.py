"""Gated second-week night commerce using only observable original game operations."""
import uuid
from math import ceil

from pawnshop_mcp.shift import Review
from pawnshop_mcp.water_route import plain, verify_lot, volume

import field_policy as field
from water_diagnostics import SCANNER

JACKSON='dr_jackson'
POWER_CELLS=('能量电池','能量电池（2型）','自充电能量电池')
PURIFY_KJ=4
NIGHT_FLOOR=45
WATER_SLOTS={'基础水':'base_water','优质水':'hq_water','纯水':'pure_water'}


def scanner_budget(policy, *, cash, reserve, equipment_cap, strips_used, strips_left, near_term):
    """Permanent equipment: compare up to four weeks of *observed* scan demand.

    This is a spending ceiling, not forecast revenue or known shop price. Do
    not go shopping solely to convert unused cash into unneeded equipment.
    """
    uses=[min(n,4) for n in strips_used[-7:] if type(n) is int and n>=0]
    if len(uses)<3 or near_term<2:
        return 0
    rate=sum(uses)/len(uses)
    if rate<.7 or strips_left>=ceil(rate*min(near_term,7))+2:
        return 0
    avoidable=max(0,int(28*rate)-strips_left)
    # Reusable diagnostics can also make decisions when consumables go out of
    # stock. Limit that continuity premium to one week of observed usage.
    value=(avoidable+min(7,ceil(7*rate)))*policy['estimated_strip_cost']
    return max(0,min(cash-reserve,equipment_cap,value))


def power_investment(history, *, day, last_day, current_kj, starts_after, cash, reserve, equipment_cap, trip_cost=0):
    """Value only additional cycles before the last morning, using reconciled sales.

    A night with no realized premium contribution is counted as zero. Do not
    value surplus kJ, unsold stock, or possible revenue beyond the permit.
    """
    observed=[r['contribution'] for r in history if day-5<=r['day']<day]
    runway=current_kj//PURIFY_KJ
    useful=max(0,last_day-day-max(runway,starts_after))
    rate=sum(observed)*4//(5*len(observed)) if len(observed)>=3 else 0
    free=max(0,min(cash-reserve,equipment_cap))
    cap=max(0,min(free,rate*useful-trip_cost))
    return {'energy_kj':current_kj,'runway_nights':runway,'useful_nights':useful,'history':observed,
            'credits_per_night':rate,'reserve':reserve,'free_cap':free,'trip_cost':trip_cost,'cap':cap}


def cell_offer_cap(projection, energy):
    useful=min(projection['useful_nights'],energy//PURIFY_KJ)
    return max(0,min(projection['free_cap'],projection['credits_per_night']*useful-projection['trip_cost']))


def power_retry_candidate(day, recent, last, *, last_day):
    # Only one recovery trip inside the usual four-day no-trip window, at
    # least two nights apart and with at least three mornings worth saving.
    return (len(recent)==1 and last and last.get('day')==recent[0] and day-recent[0]>=2
            and last_day-day>=3 and type(last.get('price')) is int and type(last.get('cap')) is int
            and 0<last['cap']<last['price'])


def power_retry_ready(projection, last):
    return bool(projection and projection['runway_nights']==0 and projection['cap']>=last['price'])


class LateWaterCommerce:
    def cell_energy(self, ident, *, offer_token=None):
        # The merchant's current native token anchors the inspected object to
        # this offer. Owned cells may use the native owned-storage lookup.
        args={'item_id':ident}
        if offer_token is not None:
            args['item_token']=offer_token
        p=self.read('power.inspect',args)
        energy,capacity=p.get('energy_kj'),p.get('capacity_kj')
        if (p.get('item_id')==ident and p.get('source')=='ordinary_native_tooltip' and
                type(energy) is int and type(capacity) in (int,float) and 0<=energy<=capacity):
            return energy
        return None

    def owned_charged_cells(self, stock):
        rows=[]
        for item in self.state('items')['data']:
            if item.get('container_id')==stock and item.get('count')==1 and item.get('label') in POWER_CELLS:
                energy=self.cell_energy(item['item_id'])
                if type(energy) is int and energy>=PURIFY_KJ:
                    rows.append((energy,item['item_id']))
        return rows

    def power_history(self, day):
        history={r['day']:r['contribution'] for r in self.power_results if day-5<=r['day']<day}
        for batch,tx in self.water_sales:
            night=batch['day']-1
            if night not in history or batch['origin']!='overnight' or batch['product']['grade'] not in ('优质水','纯水'):
                continue
            econ=self.sale_evidence.get(batch['final_id']) or {}
            net=econ.get('contribution_estimate')
            if econ.get('allowed') is True and type(net) is int:
                history[night]+=max(0,net)
        return [{'day':n,'contribution':v} for n,v in sorted(history.items())]

    def purifier_runway(self, day, stock):
        """Read the owned native slot. None means unknown, never empty."""
        if self.owned_charged_cells(stock):
            return None  # install the owned spare instead of purchasing
        machines=self.owned_machines(stock)
        if len(machines)!=1:
            return None
        m=self.machine(machines[0]['item_id'])
        slots=[s for s in m.get('containers',[]) if s.get('role')=='power' and s.get('content_complete') is True]
        if len(slots)!=1 or not isinstance(cells:=slots[0].get('members'),list) or len(cells)>1:
            return None
        # Routine knows the native 4 kJ consumption only for its standard
        # unmodified purifier. Do not extrapolate an upgraded power train.
        modules=[s for s in m.get('containers',[]) if s.get('role')=='modules']
        if len(modules)!=1 or modules[0].get('content_complete') is not True or modules[0].get('members')!=[]:
            return None
        if not cells:
            return 0
        source=m.get('power_source') or {}
        e,c=source.get('energy_kj'),source.get('capacity_kj')
        return e if (source.get('item_id')==cells[0] and source.get('source')=='ordinary_native_tooltip'
                     and type(e) is int and type(c) in (int,float) and 0<=e<=c) else None

    def purchase_reserve(self, buffer, *, day=None):
        """At the lease rollover, a daytime decision has two obligations.

        The second native amount isn't exposed until the first is settled.
        Use a rounded 5% planning cushion, not a claim about the future quote.
        Night close still requires the exact native second rent and fee.
        """
        rent=self.rent()
        if (day if day is not None else getattr(self,'day',None))!=7 or not self.late_enabled():
            return rent+buffer
        ledger=self.read('shop.ledger')
        if ledger.get('available') is not True:
            raise Review('rollover_discretionary_budget_missing_native_ledger')
        payments=[t for t in ledger['transactions'] if t.get('mode')=='rent_payment' and t.get('day')==7]
        if not payments:
            next_lease_estimate=rent+(rent+19)//20
            return rent+next_lease_estimate+20
        if len(payments)!=1 or payments[0].get('verified') is not True:
            raise Review('rollover_discretionary_budget_unverified_rent_payment')
        return rent+buffer

    def power_projection(self, day, stock, cash, *, travel):
        energy=self.purifier_runway(day,stock)
        if energy is None:
            return None
        # An otherwise blocked night can be filled after the verified return.
        # Don't credit it when another blocker (packaging/input/testing) exists.
        stopped=any(r.get('reason')=='power_or_machine_unavailable' and r.get('power_cell_absent_or_depleted') is True
                    for r in self.field_issues)
        if travel and not stopped and (self.overnight or {}).get('day')!=day:
            return None  # don't assume a cell fixes a missing package, raw input or blocked batch
        delay=int(travel and not stopped)
        projection=power_investment(self.power_history(day),day=day,last_day=self.plan['day_limit'],current_kj=energy,
                                    starts_after=delay,cash=cash,reserve=self.purchase_reserve(NIGHT_FLOOR,day=day),
                                    equipment_cap=self.plan['equipment_cap'],trip_cost=8 if travel else 0)
        self.stage('purifier_power_investment_evaluated',day=day,travel=travel,**projection)
        return projection

    def buy_daytime_cell(self, day, observation):
        stock=observation['containers'].get('stock')
        if (not self.late_enabled() or not stock or not any(g.get('side')=='front' and g.get('owned') is False
                    and g.get('count')==1 and plain(g.get('label')) in POWER_CELLS for g in observation['goods'])):
            return False
        projection=self.power_projection(day,stock,observation['cash'],travel=False)
        if not projection or projection['cap']<=0:
            self.customer_plan(observation,'decline_power_supply','no_verified_need_or_protected_capital',
                               direction='customer_sells',cap=(projection or {}).get('cap'))
            return False
        receipt=self.jackson_equipment(day,observation['cash'],projection['cap'],device='cell',
                                       projection=projection,observation=observation)
        if not receipt:
            return False
        ident=receipt['goods'][0]['item_id']
        item=self.wait(lambda:self.visible(ident),'daytime_cell_not_visible')
        if item['container_id']!=stock:
            self.selected_move(item,stock)
        stored=self.wait(lambda:(i:=self.visible(ident)) and i['container_id']==stock,'daytime_cell_not_in_owned_stock')
        energy=self.cell_energy(ident)
        if not stored or type(energy) is not int or energy<2*PURIFY_KJ:
            raise Review('daytime_cell_energy_unverified')
        self.stage('daytime_cell_stock_verified',day=day,item_id=ident,price=receipt['price'],energy_kj=energy)
        return True

    def late_enabled(self):
        return self.plan.get('day_limit',7)>7 and self.plan['program']==field.PROGRAM

    def dispatch_night(self, op, args, proof=None, *, harmless_errors=()):
        """Travel Bridge has a 25s native poll; never replace an uncertain request."""
        self.guard()
        rid=uuid.uuid4().hex
        self.audit.log('dispatch-intent',{'identity':self.scope,'request_id':rid,'operation':op,'args':args})
        r=self.b.call(op,args,request_id=rid,timeout=30)
        self.audit.log('dispatch-receipt',r)
        self.guard()
        if (r.get('request_id')!=rid or r.get('session_id')!=self.scope['session_id'] or r.get('operation')!=op
                or r.get('request',{}).get('args')!=args):
            raise Review(f'night_dispatch_envelope_mismatch:{op}:{rid}')
        d=r.get('data') or {}
        if r.get('status')=='rejected' and d.get('error') in harmless_errors:
            self.stage('night_preflight_refused',operation=op,reason=d['error'])
            return None
        if r.get('status') not in ('completed','invoked'):
            raise Review(f'night_dispatch_not_verified:{op}:{rid}:{r.get("status")}')
        if proof:
            self.wait(proof,f'night_effect_not_verified:{op}:{rid}')
        elif r.get('status')!='completed' or d.get('verified') is not True:
            raise Review(f'night_receipt_not_verified:{op}:{rid}')
        self.audit.log('dispatch-effect',{'request_id':rid,'operation':op,'observed':True})
        return d

    def afterhours(self):
        return self.read('afterhours.inspect')

    def visit_jackson(self, day):
        # A trip can cost tomorrow's random guest. Prefer the first Sunday
        # and do not visit again right after an unproductive trip.
        if not self.late_enabled() or day not in (7,9,10,12):
            return
        recent=[today for today in self.journey_days if today>day-4]
        last=getattr(self,'last_declined_cell_quote',None)
        if recent and not power_retry_candidate(day,recent,last,last_day=self.plan['day_limit']):
            self.stage('night_visit_skipped',reason='avoid_repeating_recent_trip_and_losing_another_guest')
            return
        t=self.trade()
        stock=t['containers'].get('stock')
        if not stock or t['store_state']!=0 or t.get('customer_id'):
            return
        if any(g.get('owned') is True for g in t.get('goods',[])):
            self.stage('night_visit_skipped',reason='owned_goods_on_counter')
            return
        _,strips=self.field_strip_inventory(stock)
        cash=t['cash']
        reserve=self.rent()+NIGHT_FLOOR
        remaining=self.plan['day_limit']-day
        if any(r['event']=='daytime_cell_stock_verified' for r in self.upgrade):
            self.stage('night_visit_skipped',reason='power_already_purchased_keep_tomorrow_guest')
            return
        projection=self.power_projection(day,stock,cash,travel=True)
        if recent:
            if not power_retry_ready(projection,last):
                self.stage('night_visit_skipped',reason='power_retry_still_cannot_protect_cash_or_no_outage',day=day)
                return
            self.stage('jackson_power_retry_budget_now_covers_previous_quote',day=day,previous_quote=last,
                       native_current_quote_still_required=True,new_cap=projection['cap'])
        power_priority=projection is not None and projection['useful_nights']>0 and projection['runway_nights']<4
        cell_cap=projection['cap'] if power_priority else 0
        scanner_cap=0 if power_priority or day==9 or self.field_scanner(stock) else scanner_budget(
            self.policy,cash=cash,reserve=reserve,equipment_cap=self.plan['equipment_cap'],
            strips_used=[*self.strip_use_history,len(self.used_strips)],strips_left=strips,near_term=remaining)
        target,cap=('cell',cell_cap) if cell_cap else ('scanner',scanner_cap)
        if cap<=0:
            self.stage('night_visit_skipped',reason='no_scanner_or_power_investment_budget')
            return
        def door():
            a=self.afterhours()
            c=a.get('departure_confirmation') or {}
            return a if a.get('map_open') or c.get('pending') or any(b.get('can_choose') for b in a.get('bag_choices',[])) else None
        a=self.afterhours()
        left=a.get('visits_left_tonight')
        if type(left) is not int or left<=0 or a.get('outside') or a.get('in_transit') or a.get('map_open'):
            self.stage('night_visit_skipped',reason='no_clean_native_departure_slot')
            return
        opened=self.dispatch_night('afterhours.open',{},door,harmless_errors=(
            'native_afterhours_door_unavailable','native_afterhours_door_not_reachable','afterhours_transition_or_world_locked'))
        if opened is None:
            return
        a=self.afterhours()
        if (c:=a.get('departure_confirmation') or {}).get('pending'):
            self.dispatch_night('afterhours.confirm_departure',{'confirmation_id':c['confirmation_id'],'accept':False},
                               lambda:not (self.afterhours().get('departure_confirmation') or {}).get('pending'))
            self.stage('night_visit_skipped',reason='native_departure_warning_cancelled',texts=c.get('texts',[]))
            return
        if not a.get('map_open'):
            choices=[r for r in a.get('bag_choices',[]) if r.get('can_choose') is True and r.get('item_id')]
            if not choices:
                raise Review('native_afterhours_bag_choice_not_exposed')
            # No transport needed for Jackson: sold goods use original store delivery.
            bag=min(choices,key=lambda r:(plain(r.get('label'))!='不带背包出门',r['item_id']))
            self.dispatch_night('afterhours.choose_bag',{'choice_id':bag['item_id']},lambda:self.afterhours().get('map_open') is True)
            a=self.afterhours()
        loc=[r for r in a.get('locations',[]) if r.get('location_id')==JACKSON and r.get('available') is True]
        if len(loc)!=1:
            self.dispatch_night('afterhours.close_map',{},lambda:self.afterhours().get('map_open') is False)
            if self.afterhours().get('visits_left_tonight')!=left:
                raise Review('cancelled_map_used_night_trip')
            self.stage('night_visit_skipped',reason='jackson_not_available_on_native_map')
            return
        offer=self.dispatch_night('afterhours.select',{'location_id':JACKSON},lambda:any(
            r.get('location_id')==JACKSON and r.get('selected') is True for r in self.afterhours().get('locations',[])))
        if not offer.get('quote_id'):
            raise Review('jackson_travel_quote_missing')
        journey=self.dispatch_night('afterhours.travel',{'location_id':JACKSON,'quote_id':offer['quote_id']})
        if journey.get('location_id')!=JACKSON or journey.get('visits_left_tonight')!=left:
            raise Review('jackson_arrival_receipt_mismatch')
        outside=self.afterhours()
        if outside.get('outside') is not True or outside.get('location_id')!=JACKSON:
            raise Review('jackson_live_location_mismatch')
        self.stage('jackson_visit_verified',day=day,cap=cap,available_strips=strips,map_event=loc[0].get('displayed_texts',[]))
        receipt=self.jackson_scanner(day,cash,cap) if target=='scanner' else self.jackson_cell(day,cash,cap,projection=projection)
        self.return_jackson(day,stock,left,receipt)
        if target=='cell':
            self.last_declined_cell_quote=getattr(self,'_declined_night_power_quote',None)
        if receipt and target=='cell' and not self.overnight and projection['runway_nights']==0:
            self.queue_field_overnight(day)
        self.journey_days.append(day)
        self.afterhours_result={'day':day,'location':JACKSON,'visits_used':1,'purchase':receipt,
                                'purchase_target':target,'scanner_cap':scanner_cap,'cell_cap':cell_cap}

    def return_jackson(self, day, stock, left, receipt):
        """Return and reconcile an already settled purchase; never buys anything."""
        returned=self.dispatch_night('afterhours.return',{},lambda:(q:=self.afterhours()).get('outside') is False or
                                     (q.get('return_confirmation') or {}).get('pending') is True)
        if (warn:=returned.get('return_confirmation') or {}).get('pending'):
            now=self.afterhours()
            bought=receipt['goods'][0]['item_id'] if receipt else None
            ground=(now.get('ground') or {}).get('items',[])
            confirm=now.get('return_confirmation') or {}
            # Historical native Jackson returns have a separate auto-delivery
            # confirmation. Consent only to the exact newly paid single parcel.
            if (bought and now.get('location_id')==JACKSON and now.get('outside') is True
                    and len(ground)==1 and ground[0].get('item_id')==bought and ground[0].get('count')==1
                    and warn.get('ground_signature')==bought+':1' and confirm==warn
                    and '助手' in plain(warn.get('text')) and '回收' in plain(warn.get('text'))
                    and warn.get('confirm_label')=='离开'):
                returned=self.dispatch_night('afterhours.confirm_return',{'confirmation_id':warn['confirmation_id'],'accept':True})
            elif confirm.get('pending') is True and confirm.get('confirmation_id')==warn.get('confirmation_id'):
                self.dispatch_night('afterhours.confirm_return',{'confirmation_id':warn['confirmation_id'],'accept':False},
                                   lambda:not (self.afterhours().get('return_confirmation') or {}).get('pending'))
                raise Review('jackson_return_warning_requires_manual_review_no_goods_abandoned')
            else:
                raise Review('jackson_return_warning_changed_no_consent_sent')
        if (returned.get('verified') is not True or returned.get('returned_from')!=JACKSON
                or returned.get('visits_left_tonight')!=left-1 or self.afterhours().get('outside') is not False):
            raise Review('jackson_return_not_verified')
        if receipt:
            self.stock_jackson_scanner(day,stock,receipt)
        return returned

    def stock_jackson_scanner(self, day, stock, receipt):
        item=receipt['goods'][0]['item_id']
        label=plain(receipt['goods'][0].get('label'))
        if label not in (SCANNER,*POWER_CELLS):
            raise Review('jackson_receipt_delivery_label_not_allowed')
        device='scanner' if label==SCANNER else 'cell'
        def delivered():
            t=self.trade()
            if t['store_state']!=0 or t.get('customer_id') or t['cash']!=receipt['cash_after'] or t['containers'].get('stock')!=stock:
                return None
            l=self.read('storage.layout')
            if l.get('source')!='live_owned_storage_graph_native_shapes_forward_transform':
                return None
            rows=[(r['container_id'],g) for r in l['containers'] if r.get('content_complete') is True
                  for g in r.get('items',[]) if g.get('item_id')==item]
            if len(rows)!=1 or plain(rows[0][1].get('label'))!=label or rows[0][1].get('count')!=1:
                return None
            cid=rows[0][0]
            if cid==stock:
                return stock
            # The assistant can deliver to our back counter, not directly to the
            # main stock. Only move the exact owned original receipt item.
            matching=[g for g in t['goods'] if g.get('side')=='back' and g.get('owned') is True
                      and g.get('item_id')==item and g.get('count')==1 and plain(g.get('label'))==label]
            if cid==t['containers'].get('back') and len(matching)==1:
                return cid
        source=self.wait(delivered,'jackson_scanner_not_delivered_to_owned_store_inventory')
        if source!=stock:
            current=self.visible(item)
            if not current or current.get('container_id')!=source:
                raise Review('jackson_delivered_scanner_not_reachable_at_store_counter')
            if not self.preview(current,stock):
                raise Review('jackson_scanner_owned_on_counter_no_clear_storage_slot')
            self.selected_move(current,stock)
            if delivered()!=stock:
                raise Review('jackson_scanner_final_storage_not_verified')
        extra={}
        if device=='cell':
            energy=self.cell_energy(item)
            if type(energy) is not int or energy<2*PURIFY_KJ:
                raise Review('jackson_cell_delivered_energy_unverified')
            extra={'energy_kj':energy}
        self.stage(f'jackson_{device}_delivered',day=day,item_id=item,price=receipt['price'],recovered_from=source,**extra)

    def jackson_scanner(self, day, cash, cap):
        return self.jackson_equipment(day,cash,cap,device='scanner')

    def jackson_cell(self, day, cash, cap, *, projection):
        return self.jackson_equipment(day,cash,cap,device='cell',projection=projection)

    def jackson_equipment(self, day, cash, cap, *, device, projection=None, observation=None):
        def surface():
            t=self.trade()
            r=t.get('readiness') or {}
            return t if t.get('customer_id') and r.get('counter_goods_complete') is True and r.get('can_arrange') is True else None
        t=observation if observation is not None else self.wait(surface,'jackson_counter_not_exposed')
        front,back=(t['containers'].get(k) for k in ('front','back'))
        if not front or not back or t['cash']!=cash or t['readiness']['negotiation_open'] or any(g['side']=='back' for g in t['goods']):
            raise Review('jackson_counter_not_clear')
        customer=t['customer_id']
        allowed=(SCANNER,) if device=='scanner' else POWER_CELLS
        candidates=[g for g in t['goods'] if g['side']=='front' and g.get('owned') is False
                    and g.get('count')==1 and plain(g.get('label')) in allowed]
        if device=='cell':
            charged=[]
            for good in candidates:
                token=good.get('item_token')
                if not isinstance(token,str) or not token:
                    continue
                try:
                    energy=self.cell_energy(good['item_id'],offer_token=token)
                except Review as error:
                    if str(error)!='cannot_read:power.inspect':
                        raise
                    continue  # item energy is not visible through this counter
                if type(energy) is int and energy>=2*PURIFY_KJ and cell_offer_cap(projection,energy)>0:
                    charged.append((good,energy))
            # Prefer the ordinary cell: no reason to pay for a 250 kJ tank
            # when only a few more runs are authorized. Unknown/empty is passed.
            charged.sort(key=lambda pair:(-cell_offer_cap(projection,pair[1]),plain(pair[0]['label'])!='能量电池',-pair[1],pair[0]['item_id']))
            candidates=[charged[0][0]] if charged else []
            if charged:
                cap=cell_offer_cap(projection,charged[0][1])
        if len(candidates)!=1:
            self.stage(f'jackson_{device}_not_available',day=day,matching_offers=len(candidates))
            return None
        good=candidates[0]; ident=good['item_id']; label=plain(good.get('label'))
        # Item reads may outlive the first counter projection.
        if device=='cell':
            fresh=self.trade()
            matches=[g for g in fresh['goods'] if g.get('item_id')==ident and g.get('side')=='front'
                     and g.get('owned') is False and g.get('count')==1 and plain(g.get('label'))==label]
            if (fresh.get('customer_id')!=customer or fresh['cash']!=cash or len(matches)!=1
                    or fresh['containers'].get('front')!=front or fresh['containers'].get('back')!=back
                    or any(g['side']=='back' for g in fresh['goods'])):
                raise Review('jackson_cell_offer_changed_before_quote')
            good=matches[0]
        self.move_strip_kit_on_counter(customer,good,source=front,destination=back)
        self.panel(customer,True)
        q,lot=self.wait(lambda:self.goods_on_back(customer,ident),'jackson_scanner_quote_not_exposed')
        if (q.get('customer_id')!=customer or q['cash']!=cash or lot.get('owned') is not False or lot.get('count')!=1
                or plain(lot.get('label'))!=label or [g for g in q['goods'] if g['side']=='back']!=[lot]):
            raise Review('jackson_offer_binding_changed')
        price=lot.get('offer')
        route='jackson' if observation is None else 'daytime'
        self.stage(f'{route}_{device}_quote',day=day,price=price,cap=cap,item_id=ident)
        if (type(price) is not int or not 0<price<=cap or lot.get('refusal') or not q['primary']['available']
                or not plain(q['primary'].get('label')).startswith('购买')):
            if observation is not None:
                self.customer_plan(q,'decline_power_supply','cell_quote_exceeds_cap_or_unverified',
                                   direction='customer_sells',item_id=ident,quote=price,cap=cap)
            self.panel(customer,False)
            closed,last=self.wait(lambda:self.goods_on_back(customer,ident),'declined_equipment_not_on_counter')
            if closed['cash']!=cash or last.get('owned') is not False:
                raise Review('jackson_declined_lot_changed')
            self.move_strip_kit_on_counter(customer,last,source=back,destination=front,front=True)
            if (device=='cell' and observation is None and type(price) is int and price>cap and not lot.get('refusal')
                    and q['primary']['available'] is True and plain(q['primary'].get('label')).startswith('购买')):
                self._declined_night_power_quote={'day':day,'price':price,'cap':cap}
            return None
        r=self.change('trade.buy',{'customer_id':customer,'item_id':ident,'item_token':lot['item_token'],'expected_price':price})
        verify_lot(r,mode='buy',ident=ident,customer=customer,cash=cash,quote=price)
        if r.get('day')!=day or plain(r['goods'][0].get('label'))!=label:
            raise Review('jackson_bank_receipt_mismatch')
        self.special_trades.append(r)
        if observation is not None:
            self.customer_plan(q,'power_supply_buy_verified','native_cell_purchase_receipt_verified',
                               direction='customer_sells',item_id=ident,quote=price,cap=cap)
        self.panel(customer,False)
        return r

    def fountain(self):
        l=self.read('shop.ledger')
        rows=[r for r in l.get('vending_uncollected',[]) if r.get('machine_kind')=='vending_fountain']
        if len(rows)>1:
            raise Review('multiple_native_water_fountains_not_supported')
        if not rows:
            return None
        return self.fountain_info(rows[0]['item_id'])

    def fountain_info(self, ident):
        m=self.read('vending.inspect',{'item_id':ident})
        if (m.get('item_id')!=ident or m.get('sale_drive')!='normal_late_nightly_cycle'
                or type(m.get('cash_stored')) is not int or m['cash_stored']<0):
            raise Review('native_fountain_identity_or_balance_unverified')
        return m

    def managed_fountain_window(self, ident, operation):
        def wins():
            return {r['id']:r for r in self.state('windows')['data']['entries'] if r.get('open') is True}
        before=wins()
        if self.fountain_info(ident).get('window_open'):
            raise Review('fountain_window_already_manually_open')
        self.change('vending.open',{'item_id':ident},lambda:self.fountain_info(ident).get('window_open') is True)
        native=[w for k,w in wins().items() if k not in before and w.get('can_close') is True and
                any(a.startswith('window_close:') for a in w.get('actions',[]))]
        if len(native)!=1:
            raise Review('fountain_window_close_control_not_uniquely_bound')
        output=operation()
        choices=[a for a in native[0]['actions'] if a.startswith('window_close:')]
        view,a=self.stable_choice(lambda a,_:a['id'] in choices,'fountain_close_action_not_stable')
        self.click(view,a,lambda:self.fountain_info(ident).get('window_open') is False)
        return output

    def settle_fountain_morning(self, day):
        if not self.late_enabled():
            return
        m=self.fountain()
        job=self.vending_job
        if not m:
            if job:raise Review('managed_water_fountain_missing')
            return
        ident=m['item_id']
        stock=self.trade()['containers'].get('stock')
        balance=m['cash_stored']
        if not job and balance==0:
            return
        if job and (not stock or job['machine_id']!=ident or job['loaded_day']!=day-1 or
                    len(self.slot(m,job['role'])['members'])!=1 or self.slot(m,job['role'])['members']!=[job['item_id']]):
            raise Review('managed_water_fountain_night_link_mismatch')
        cash=self.read('shop.ledger')['actual_cash']
        event={'day':day,'machine_id':ident,'machine_balance_before_collection':balance,'collection':None}
        def conclude():
            if job:
                item=self.visible(job['item_id'])
                if not item or item.get('container_id')!=job['slot_id'] or not self.preview(item,stock):
                    raise Review('managed_vending_water_not_retrievable')
                amount=volume(self.info(job['item_id']))[0]
                if (amount>job['amount_ml'] or balance<job['cash_stored_before'] or
                        (amount<job['amount_ml'])!=(balance>job['cash_stored_before'])):
                    raise Review('vending_consumption_and_machine_balance_disagree')
                self.selected_move(item,stock)
                event.update(item_id=job['item_id'],sold_ml=job['amount_ml']-amount,
                             earned_in_machine=balance-job['cash_stored_before'],held_for_recheck_ml=amount)
                # If unconsumed and still the exact same lot, resume ordinary retail.
                b=job['batch']
                if amount==job['amount_ml'] and field.carryover_matches(self.read('items.detail',{'item_id':job['item_id']}),b):
                    self.pending.append(b)
                elif amount:
                    self.field_issue('vending_residue_held_for_retest',item_id=job['item_id'],amount_ml=amount)
            if balance:
                r=self.change('vending.collect',{'item_id':ident})
                end=self.read('shop.ledger')
                if (r['item_id']!=ident or r['collected']!=balance or r['cash_before']!=cash or r['cash_after']!=cash+balance
                        or r.get('cash_stored_after')!=0 or end.get('actual_cash')!=r['cash_after'] or
                        not any(k.get('item_id')==ident and k.get('collected')==balance and k.get('day')==day
                                for k in end.get('vending_collections',[]))):
                    raise Review('vending_collection_missing_native_wallet_and_ledger_effect')
                event['collection']=r
        self.managed_fountain_window(ident,conclude)
        self.vending_job=None
        self.vending_events.append(event)
        self.stage('water_vending_settled',**event)

    def load_fountain_night(self, day):
        if not self.late_enabled() or day>=self.plan['day_limit'] or self.vending_job or len(self.pending)<2:
            return
        m=self.fountain()
        if not m or not self.check(m,'native_can_supply_whole_cycle'):
            return
        if any(self.slot(m,r)['members'] for r in WATER_SLOTS.values()):
            self.stage('water_vending_load_skipped',reason='non_plugin_water_already_loaded')
            return
        total=sum(b['amount_ml'] for b in self.pending)
        t=self.trade(); stock=t['containers'].get('stock')
        # Retain at least 1.5L and a bottle of premium for daytime buyers.
        candidates=sorted((b for b in self.pending if b['product']['grade'] in ('基础水','优质水') and
                          total-b['amount_ml']>=1500 and 750<=b['amount_ml']<=2000 and
                          any(x is not b and x['product']['grade'] in ('优质水','纯水') for x in self.pending)),
                          key=lambda b:(b['product']['grade']!='基础水',b['amount_ml'],b['final_id']))
        for b in candidates:
            item=self.visible(b['final_id'])
            if not item or item.get('container_id')!=stock:
                continue  # Do not take pre-displayed stock out after close.
            field.verify_bottle(self.info(b['final_id']),b)
            if not field.carryover_matches(self.read('items.detail',{'item_id':b['final_id']}),b):
                continue
            role=WATER_SLOTS[b['product']['grade']]
            slot=self.slot(m,role)['container_id']
            def load():
                current=self.fountain_info(m['item_id'])
                if not self.check(current,'native_can_supply_whole_cycle') or self.slot(current,role)['members']:
                    return
                if not self.preview(item,slot):
                    return
                self.selected_move(item,slot)
                if self.slot(self.fountain_info(m['item_id']),role)['members']!=[b['final_id']]:
                    raise Review('water_fountain_load_not_verified')
                self.pending.remove(b)
                self.vending_job={'loaded_day':day,'machine_id':m['item_id'],'role':role,'slot_id':slot,'item_id':b['final_id'],
                                  'amount_ml':b['amount_ml'],'batch':b,'cash_stored_before':m['cash_stored']}
                self.stage('water_vending_load_verified',**self.vending_job)
            self.managed_fountain_window(m['item_id'],load)
            return
