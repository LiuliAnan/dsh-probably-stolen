"""Projection of opening and decision evidence; never chooses a transaction."""
import re

ESTIMATE=re.compile(r'(?:^|\n)\s*(?:预计价值|预估价值)[：:]\s*(\d{1,9})(?=[ \t]*，|[ \t]*,[ \t]*(?:基础价值|$)|[ \t]*(?:\n|$))')


def visible_trade_evidence(item):
    tooltip=item.get('visible_tooltip')
    estimates=ESTIMATE.findall(re.sub(r'<[^>]*>','',tooltip)) if isinstance(tooltip,str) else []
    memory=item.get('water_memory') or {}
    sample=(memory.get('evidence') or {}) if memory.get('available') is True else {}
    return {'tooltip_estimated_value':int(estimates[0]) if len(estimates)==1 else None,
            'same_batch_reading':({k:sample[k] for k in ('tested','purity_display') if isinstance(sample.get(k),str)} or None),
            'same_batch_split_count':memory.get('split_count') if memory.get('available') is True else None,
            **{k:item[k] for k in ('catalog_base_price','same_visit_inspection') if k in item}}


def opening_stock(snapshot):
    lots = {ref: lot for lot in snapshot.get('working_capital',{}).get('wholesale_lots_open',[])
            for ref in lot['remaining_refs']} if snapshot.get('decision_evidence_version') == 3 else {}
    result = []
    for item in snapshot.get('inventory',[]):
        ref = item.get('item_ref')
        if not ref:
            continue
        row = {'item_ref':ref,'label':item['label'],'location':item.get('storage_group') or item.get('location')}
        if type(item.get('verified_purchase_cost')) is int:
            result.append(row | {'verified_purchase_cost':item['verified_purchase_cost']})
        elif ref in lots:
            lot = lots[ref]
            result.append(row | {'purchase_basis_state':'whole_lot_not_allocated_per_item',
                'paid_for_whole_lot':lot['paid_for_whole_lot'],'cash_already_recovered':lot['cash_already_recovered'],
                'remaining_lot_members':len(lot['remaining_refs'])})
    return result


def wholesale_comparison(snapshot, offers):
    lot = next((a for a in snapshot.get('options',[]) if a['kind'] == 'buy_wholesale'),None)
    if not lot:
        return None
    price = lot['price']
    rows = [{'item_ref':m['item_ref'],'last_seen_single_native_price':offers.get(m['item_ref'])} for m in lot['lot_members']]
    values = [row['last_seen_single_native_price'] for row in rows]
    full_sum = sum(values) if all(type(v) is int for v in values) else None
    return {'whole_lot_native_price':price,'cash_if_paid':snapshot['cash']-price,'same_visit_single_quotes':rows,
            'all_seen_single_prices_sum':full_sum,'savings_vs_buying_all_individually':full_sum-price if full_sum is not None else None,
            'quote_basis':'same_visit_last_seen_single_native_prices_not_simultaneous_offers'}


def opening_plan_valid(snapshot, plan):
    stock=snapshot.get('opening_stock',[])
    if plan is None:
        return not stock
    target=next((i for i in stock if i['item_ref']==plan.get('item_ref')),None)
    if target is None or not plan.get('priority_category','').strip() or not plan.get('condition','').strip():
        return False
    day,limit=snapshot['day'],snapshot.get('day_limit',snapshot['day'])
    timing,target_day=plan.get('timing'),plan.get('target_day')
    if timing=='today_display':
        return target['location']=='showcase' and target_day is None
    if timing=='today_matching_customer':
        return target_day is None
    if timing=='later_opening':
        return type(target_day) is int and day<target_day<=limit
    return timing=='outside_authorized_days' and target_day is None


def opening_context(snapshot):
    shelf=[i for i in snapshot.get('inventory',[]) if (i.get('storage_group') or i.get('location'))=='showcase']
    return {'tracked_purchases':snapshot['opening_stock'],
            'showcase_items':[{'item_ref':i.get('item_ref'),'label':i['label']} for i in shelf],
            'forecast_state':('visible_native_text' if snapshot.get('showcase',{}).get('customer_information') else 'not_visible_or_no_text')}


VOLUME=re.compile(r'(\d{1,9})\s*m[lL]\s*/\s*(\d{1,9})\s*m[lL]')
BUDGET_SOURCES=('native_business_label','active_panel_explicit_budget_text')


def guest_evidence(snapshot):
    """Current public UI evidence, never hidden intent details or an inferred wallet."""
    customer=snapshot.get('customer',{})
    if not customer.get('visit_ref'):
        return None
    panel=snapshot.get('negotiation')
    ready=snapshot.get('readiness',{})
    active=(panel is not None and ready.get('negotiation_open') is True and
            ready.get('wait_reason')=='ready' and not ready.get('dialogue_flow_pending'))
    budget=panel.get('customer_budget') if active and panel.get('budget_evidence') in BUDGET_SOURCES else None
    if type(budget) is not int or budget<0:
        budget=None
    state=('visible_native_budget' if budget is not None else
           'before_greeting' if not customer.get('greeting_started') else
           'panel_closed_or_pending' if not active else
           'sell_only_no_buyer_budget_shown' if customer.get('intent')=='SELL' else 'no_verified_budget_on_panel')
    complete=ready.get('counter_goods_complete') is True
    seller_goods=[{'item_ref':i['item_ref'],'label':i['label']} for i in snapshot.get('counter',[])
                  if i.get('owned') is False and i.get('item_ref')]
    return {'visible_intent':customer.get('intent'),'native_panel_settled':active,'budget_state':state,
            'current_native_budget':budget,'budget_source':panel['budget_evidence'] if budget is not None else None,
            'visible_seller_goods':seller_goods,
            'seller_goods_state':('visible' if seller_goods else 'before_greeting' if not customer.get('greeting_started')
                                  else 'none_visible' if complete else 'counter_not_fully_visible'),
            'counter_complete':complete}


WATER_KIND=re.compile(r'^\s*\[水\]\s*$',re.M)
WATER_LABEL=re.compile(r'^\s*\[标签\][ \t]*(沟渠水|铁锈水|幽灵水|基础水|优质水|纯水)[ \t]*$',re.M)


def water_label_from_tooltip(tooltip):
    """Read an exact grade tag, ignoring market notices that use the same tag prefix."""
    if not isinstance(tooltip,str):
        return None
    plain=re.sub(r'<[^>]*>','',tooltip)
    labels=WATER_LABEL.findall(plain) if WATER_KIND.search(plain) else []
    return labels[0] if len(labels)==1 else None


def native_water_volume(item):
    tooltip=item.get('visible_tooltip')
    if not isinstance(tooltip,str) or item.get('count')!=1:
        return None
    plain=re.sub(r'<[^>]*>','',tooltip)
    volumes=VOLUME.findall(plain)
    if not WATER_KIND.search(plain) or len(volumes)!=1:
        return None
    amount,capacity=map(int,volumes[0])
    return (amount,capacity) if 0<amount<=capacity else None


def supplier_water_candidates(snapshot):
    """Expose volume and prospective Hydra wear, not an inferred grade, route or value."""
    panel=snapshot.get('negotiation') or {}
    production=snapshot.get('production')
    candidates=[]
    for item in snapshot.get('counter',[]):
        ref=item.get('item_ref')
        if item.get('owned') is not False or not ref or not (vol:=native_water_volume(item)):
            continue
        facts=visible_trade_evidence(item)
        look=item.get('water_appearance') or {}
        price=item.get('price_evidence') or {}
        candidates.append({'item_ref':ref,'label':item['label'],'volume_ml':vol[0],'capacity_ml':vol[1],
            'declared_label_only':look.get('declared_label'),'same_batch_reading':facts['same_batch_reading'],
            'current_native_price':price.get('current_native_price'),
            'last_seen_same_visit_price':price.get('last_seen_same_visit_price'),
            'hydra_wear_if_one_pass':(vol[0]+99)//100})
    if not candidates:
        return None
    tools=[{'item_ref':t['item_ref'],'durability_left':t['durability'][0]}
           for t in (production or {}).get('tools',[]) if t.get('label')=='海德拉科技微型净水器'
           and isinstance(t.get('durability'),(list,tuple)) and len(t['durability'])==2]
    wholesale=panel.get('wholesale_total')
    return {'candidates':candidates,'production_state':'visible_when_arranging' if production is not None else 'not_visible_now',
            'visible_hydra_tools':tools,'current_native_wholesale_total':wholesale if type(wholesale) is int and wholesale>=0 else None}


def missing_water_reviews(snapshot, notes):
    """Require an auditable model assessment, never a purchase or a fixed selling policy."""
    supplied={n['item_ref']:n for n in notes}
    missing=[]
    for item in snapshot.get('supplier_water',{}).get('candidates',[]):
        ref=item['item_ref']
        note=supplied.get(ref,{})
        basis=note.get('water_basis')
        quoted=any(type(item.get(k)) is int for k in ('current_native_price','last_seen_same_visit_price'))
        if (not basis or not note.get('reason','').strip() or
                (basis=='single_price' and not quoted) or
                (basis=='quote_unavailable' and any(o['kind']=='stage_for_quote' and o.get('item_ref')==ref
                                                   for o in snapshot.get('options',[])))):
            missing.append(ref)
    return missing
