"""Check DSH's recorded skill/model provenance against native single-action receipts.

Only emit a redacted summary. The private session may contain live credentials.
"""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
from runpy import run_path


REPO = Path(__file__).resolve().parents[2]
PREFIX = 'mcp__pawnshop__'
BUDGET_BLOCKED_ITEM=run_path(str(REPO/'pawnshop_skill_mcp'/'trade_evidence.py'))['budget_blocked_item']


SHOWCASE=run_path(str(REPO/'pawnshop_skill_mcp'/'showcase_evidence.py'))
DECISION=run_path(str(REPO/'pawnshop_skill_mcp'/'decision_evidence.py'))
VIEW=run_path(str(REPO/'pawnshop_skill_mcp'/'native_view.py'))


def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def single(folder, suffix):
    file, = folder.glob(f'*-{suffix}.json')
    return read(file)


def skill_injected(events):
    return any(e['type']=='user/message' and e['data'].get('source')==
               {'kind':'skill-invocation','name':'pawnshop','form':'instructions'} for e in events)


def public_text(text, credentials):
    text=' '.join(text.split())
    for token in credentials:
        text=text.replace(token,'[授权已隐去]')
    return text


def visible_item(item):
    look=item.get('water_appearance',{})
    return {k:item[k] for k in ('item_ref','label','owned','side','count','quote_state','price_evidence','verified_purchase_cost','quoted_less_purchase_cost','visible_trade_evidence') if k in item}|{
        'native_offer':item.get('offer') if item.get('quote_state')=='native_single_quote' else None,'declared_grade':look.get('declared_label'),
        'appearance':look.get('assessment') if look.get('available') else None,
        'same_batch_sample_available':item.get('water_memory',{}).get('available') is True,
    }


def check_decision(record, args, snap, option, returned_sources, previous_offers, credentials):
    """Check both halves independently: submitted public text and original visible evidence."""
    assert record['kind']=='public_decision_summary'
    assert isinstance(record['at'],str)
    note,model=record['model_summary'],args['decision']
    reason=args.get('reason')
    nested=model.get('reason')
    assert reason is None or nested is None or reason==nested
    for field in ('reason','alternative','uncertainty'):
        assert note[field]==public_text((reason if reason is not None else nested) if field=='reason' else model[field],credentials)
    sources=model.get('sources') or []
    assert note['source_ids']==list(dict.fromkeys(x for x in sources if x in returned_sources))
    assert note['unmatched_source_count']==len(sources)-len(note['source_ids'])
    counter={i['item_ref']:i for i in snap.get('counter',[]) if i.get('item_ref')}
    deferred=[]
    for entry in model.get('deferred_items') or []:
        ref=entry['item_ref']; item=counter.get(ref)
        if item and item.get('owned') is False:
            proof=DECISION['water_review_proof'](snap,entry)
            deferred.append({'model_reason':public_text(entry['reason'],credentials),'visible':visible_item(item),
                             'prior_same_visit_offer':previous_offers.get(ref),
                             **({'water_basis':entry['water_basis']} if entry.get('water_basis') else {}),
                             **({'depends_on_price':entry['depends_on_price'],'review_evidence':proof} if proof else {})})
    assert note['deferred_items']==deferred
    assert note['unmatched_item_count']==len(model.get('deferred_items') or [])-len(deferred)
    customer=snap['customer']; ref=option.get('item_ref')
    seen_items=(*snap.get('inventory',[]),*snap.get('water_lab',{}).get('candidates',[]))
    selected=counter.get(ref) or next((i for i in seen_items if ref and i.get('item_ref')==ref),None)
    evidence={'cash':snap['cash'],'day':snap['day'],'store_state':snap.get('store_state'),
              'customer':{k:customer.get(k) for k in ('customer_name','visit_ref','intent','arrived','greeting_started')},
              'wait_reason':snap.get('readiness',{}).get('wait_reason'),
              'selected':{k:option[k] for k in ('kind','item_ref','price','strip_cost','strip_ref') if k in option},
              'item':visible_item(selected) if selected else None,
              'available_actions':dict(Counter(o['kind'] for o in snap['options']))}
    assert evidence==record['observed'], 'decision evidence differs from the observed game state'
    # Never include tool arguments, authorizations, unknown audit fields or private thinking in the report.
    opening={}
    if option['kind']=='open_shop' and snap.get('decision_evidence_version') in (2,3):
        assert record['opening_context']==DECISION['opening_context'](snap)
        opening['opening_context']=record['opening_context']
        plan=model.get('opening_plan')
        assert DECISION['opening_plan_valid'](snap,plan)
        if plan is not None:
            plan=dict(plan)
            plan.setdefault('target_day',None)
            for field in ('priority_category','condition'):
                plan[field]=public_text(plan[field],credentials)
            assert record['opening_plan']==plan
            opening['opening_plan']=plan
        else:
            assert 'opening_plan' not in record
    return {'at':record['at'],**opening,'model_summary':{k:note[k] for k in (
        'reason','alternative','uncertainty','source_ids','unmatched_source_count','unmatched_item_count','deferred_items')},
        'observed':evidence}


def trade_account(actions):
    """Reconcile direct item costs only when both native receipts name the same item."""
    paid=received=linked_gross=unmatched_sale_revenue=0
    hold={}
    linked=[]
    lots=[]
    modified=set()
    processed_sales=0
    for row in actions:
        kind=row['action']
        if kind in ('pour_water','purify_water','fill_water','drain_water'):
            modified.update(r for r in (row.get('item_ref'),row.get('target_ref')) if r)
        if kind=='buy_wholesale':
            refs={m['item_ref'] for m in row['lot_members']}
            assert refs
            lots.append({'paid':row['price'],'received':0,'remaining':refs,'altered':False})
            paid+=row['price']
        if kind not in ('buy_one','sell_one'):
            continue
        ref,price=row['item_ref'],row['price']
        assert ref and type(price) is int and price>=0
        if kind=='buy_one':
            assert ref not in hold
            hold[ref]={'item_ref':ref,'item':row.get('item'),'paid':price}
            paid+=price
        else:
            received+=price
            lot=next((r for r in lots if ref in r['remaining']),None)
            if lot:
                lot['remaining'].remove(ref)
                lot['received']+=price
                lot['altered']|=ref in modified
            elif ref in hold and ref in modified:
                processed_sales+=price
                hold.pop(ref)
            elif ref in hold:
                basis=hold.pop(ref)['paid']
                linked_gross+=price-basis
                linked.append({'item_ref':ref,'paid':basis,'received':price,'gross_before_other_costs':price-basis})
            else:
                unmatched_sale_revenue+=price
            modified.discard(ref)
    return {'paid_for_inventory':paid,'sales_received':received,'matched_resales':linked,
            'realized_gross_before_other_costs':linked_gross if linked else None,
            'sale_proceeds_with_unknown_cost':unmatched_sale_revenue,
            'cash_tied_in_purchases_not_resold':sum(r['paid'] for r in hold.values()),
            'whole_lot_cash_not_yet_recovered':sum(max(0,r['paid']-r['received']) for r in lots if r['remaining']),
            'purchases_without_matching_sale':list(hold.values()),
            'cash_from_processed_items_with_no_direct_margin':processed_sales,
            'wholesale_lots':[{'paid':r['paid'],'received':r['received'],'remaining_refs':sorted(r['remaining']),
                'gross_before_other_costs':r['received']-r['paid'] if not r['remaining'] and not r['altered'] else None} for r in lots]}


def obscured_single_quote(snapshot):
    ready=snapshot.get('readiness',{})
    primary=snapshot.get('negotiation',{}).get('primary',{}) or {}
    if (ready.get('counter_goods_complete') is not False or ready.get('negotiation_open') is not True
            or primary.get('available') is not True):
        return None
    label=primary.get('label')
    match=re.fullmatch(r'(购买|出售)\s*1\s*(?:件)?\s*物品',label) if isinstance(label,str) else None
    if not match:
        return None
    return 'buy_one' if match[1]=='购买' else 'sell_one'


def short_item_ref(item_id):
    return 'i-'+hashlib.sha256(item_id.encode()).hexdigest()[:12]


def verify_strip_receipt(intent, receipt, after, option, snapshot):
    args=intent['args']; tool,target=args['item_id'],args['target_item_id']
    assert intent['operation']=='items.use' and tool!=target
    assert short_item_ref(tool)==option['strip_ref']==after['strip_ref']
    assert short_item_ref(target)==option['item_ref']==after['item_ref']
    assert after['cash']==snapshot['cash'] and option['strip_cost']==after['strips_used']==1
    assert snapshot['water_lab']['state']=='kit_open' and snapshot['water_lab']['fresh_strips']>=1
    before,used=(receipt['data'][key] for key in ('source_before','source_after'))
    def title(row):
        return re.sub(r'<[^>]*>','',row['text'].splitlines()[0]).strip()
    assert before['item_id']==used['item_id']==tool and before['count']==used['count']==1
    assert title(before)=='水质检测试纸' and title(used)=='水质检测试纸（已使用）'
    sample=after['water_strip_sample']
    native=receipt['data']['diagnostic']
    assert native['item_id']==target and native['tool_item_id']==tool and native['available'] is True
    assert native['kind']=='water_strip' and native['source']=='actual_native_water_strip_panel'
    assert native['sample_mode']=='single_use_strip_snapshot' and native['scan_sequence']>0
    assert all(native[k]==sample[k] for k in ('scan_sequence','tested','labelled','purity_display','sample_mode','source'))
    return tool,target,sample


def water_memory_matches(row, tool, target, sample):
    memo=row.get('water_memory',{})
    if (row.get('item_ref')!=short_item_ref(target) or memo.get('available') is not True
            or memo.get('historical') is not True or memo.get('current_measurement') is not False
            or memo.get('scope')!='same_observation_session_and_liquid_lot' or memo.get('split_count')!=0):
        return False
    evidence=memo.get('evidence',{})
    return (evidence.get('item_id')==target and evidence.get('tool_item_id')==tool
            and all(evidence.get(k)==sample[k] for k in ('source','scan_sequence','tested','purity_display')))


def negotiation_checks(actions, observations):
    """Classify receipt-linked examples, not model claims about why it traded."""
    seller_strips, buyer_strips, buyer_splits, split_sales = [], [], [], []
    refusals, by_observation = {}, {}
    for snap, step in observations:
        negotiation=snap.get('negotiation',{})
        counter=snap.get('counter',[])
        ready=snap.get('readiness',{})
        customer=snap['customer']
        reported=negotiation.get('budget_blocked_item')
        if not (ready.get('negotiation_open') and ready.get('counter_goods_complete') is True):
            assert not reported, 'budget refusal was asserted from incomplete counter evidence'
            continue
        blocked=BUDGET_BLOCKED_ITEM(negotiation,counter)
        if reported and len(counter)<25:
            assert reported==blocked, 'budget refusal does not match original panel evidence'
        if blocked and customer.get('visit_ref'):
            # The same still-open panel can occur in several reads; report one instance of its evidence.
            k=(customer['visit_ref'],blocked['item_ref'],blocked['displayed_total'],blocked['customer_budget'])
            row={'visit_ref':customer['visit_ref'],**blocked}
            first=refusals.setdefault(k,row | {'projection_verified':False})
            first['projection_verified'] |= reported==blocked
            by_observation[id(snap)]=blocked

    def prior_quote(row, ref, *, owned):
        for snap, step in reversed(observations):
            if (step >= row['model_step'] or snap['customer'].get('visit_ref') != row['visit_ref']
                    or not snap.get('readiness', {}).get('negotiation_open')):
                continue
            for item in snap.get('counter', []):
                if (item.get('item_ref') == ref and item.get('owned') is owned
                        and item.get('quote_state') == 'native_single_quote' and type(item.get('offer')) is int):
                    return item['offer'], snap.get('negotiation', {}), 'native_single_quote'
            blocked=by_observation.get(id(snap)) if owned else None
            if blocked and blocked['item_ref']==ref:
                return blocked['displayed_total'],snap['negotiation'],blocked['source']
        return None, {}, None

    for index, row in enumerate(actions):
        visit, ref = row.get('visit_ref'), row.get('item_ref')
        if not visit or not ref or row['action'] not in ('test_water_strip','pour_water'):
            continue
        same_visit = [later for later in actions[index + 1:] if later.get('visit_ref') == visit]
        if row['action'] == 'test_water_strip':
            if row.get('strip_target_is_seller_goods') is not True:
                visitor = row.get('decision', {}).get('observed', {}).get('customer', {})
                if visitor.get('intent') in ('BUY','SELLNBUY'):
                    price, _, evidence = prior_quote(row, ref, owned=True)
                    sale = next((r for r in same_visit if r['action']=='sell_one' and r.get('item_ref')==ref), None)
                    buyer_strips.append({'visit_ref':visit,'item_ref':ref,
                        'quoted_before_strip':price if evidence=='native_single_quote' else None,
                        'later_sale':sale['price'] if sale else None})
                continue  # Do not count testing owned stock, even at the seller's counter.
            price, _, _ = prior_quote(row, ref, owned=False)
            purchase = next((later for later in same_visit if
                (later['action'] == 'buy_one' and later.get('item_ref') == ref)
                or (later['action'] == 'buy_wholesale' and any(m['item_ref']==ref for m in later['lot_members']))), None)
            seller_strips.append({'visit_ref':visit,'item_ref':ref,'quoted_before_strip':price,
                'tested':row['water_strip_sample']['tested'],'purity_display':row['water_strip_sample']['purity_display'],
                'later_purchase':purchase['action'] if purchase else None,
                'visit_ended':any(later['action'] == 'dismiss_guest' for later in same_visit)})
        if row['action'] == 'pour_water' and row.get('target_was_empty') is True:
            target=row['target_ref']
            sold,purified=None,False
            for later in same_visit:
                if later['action']=='sell_one' and later.get('item_ref')==target:
                    sold=later['price']
                    break
                if later['action']=='purify_water' and later.get('item_ref')==target:
                    purified=True  # Verified treatment in-place, still the same filled bottle.
                if later['action'] in ('pour_water','fill_water','drain_water') and target in (
                        later.get('item_ref'),later.get('target_ref')):
                    break  # A later re-pour, fill or drain breaks the linkage.
            split={'visit_ref':visit,'source_ref':ref,'target_ref':target,
                   'transferred_ml':row['transferred_ml'],'target_sale':sold}
            if sold is not None:
                split_sales.append(split | {'purified_before_sale':purified})
            price, negotiation, source = prior_quote(row, ref, owned=True)
            budget = negotiation.get('customer_budget')
            if (type(budget) is int and type(price) is int and budget<price and
                    negotiation.get('budget_evidence') in ('native_business_label','active_panel_explicit_budget_text')):
                buyer_splits.append(split | {'source_quote':price,'budget_at_source_quote':budget,'source_price_kind':source})
    return {'budget_refusals':list(refusals.values()),'seller_strips':seller_strips,'buyer_strips':buyer_strips,'over_budget_splits':buyer_splits,
            'same_visit_split_sales':split_sales}


def printed_stock_cycles(checked):
    result=[]
    for pos,row in enumerate(checked):
        if row['action']!='print_bottle':
            continue
        change=row.get('infrastructure',{}); ref=change.get('product_ref')
        if not ref:
            continue
        tail=checked[pos+1:]
        take=next((i for i,r in enumerate(tail) if r['action']=='unload_device' and r.get('item_ref')==ref),None)
        sold=next((r for r in tail[take+1:] if r['action']=='sell_one' and r.get('item_ref')==ref),None) if take is not None else None
        result.append(change|{'took_same_instance':take is not None,'cash_from_same_instance':sold['price'] if sold else None})
    return result


def infrastructure_evidence(entry, native, receipt, observation, option, after, audit):
    """Audit each new domain from original exact receipt and/or post-action independent queries."""
    kind=entry['action']; args=native['args']; data=receipt['data']
    cash=observation['cash']
    # Readbacks must follow the dispatched request; preflight snapshots cannot prove an effect.
    dispatch=next(audit.glob('*-dispatch-receipt.json')).name
    def reads(op):
        return [read(p)['data'] for p in sorted(audit.glob(f'*-read-{op}.json')) if p.name>dispatch]
    def ref(iid):
        return 'i-'+hashlib.sha256(iid.encode()).hexdigest()[:12]
    if kind in ('load_device','unload_device'):
        assert native['operation']=='items.move' and ref(args['item_id'])==option['item_ref']
        assert after['exact_instance_relocated'] is True and after['cash']==cash
        assert any(r.get('resource')=='stored_items' and any(
            row['item_id']==args['item_id'] and row.get('container_id')==args['container_id'] and row.get('count')==1 for row in r['data'])
            for r in reads('state.query'))
        entry['infrastructure']={'device_ref':option['device_ref'],'slot':option['slot_role'],'item_ref':option['item_ref']}
    if kind=='print_bottle':
        assert native['operation']=='action.execute' and args['action_id'].startswith('machine_button:')
        assert after['capacity_ml']>0
        assert (after['cash_after']==cash and after['converter_cash_paid']==0 and after['energy_used_kj']>0 or
                after['converter_cash_paid']>0 and after['cash_after']==cash-after['converter_cash_paid'])
        assert any(m.get('item_id') and ref(m['item_id'])==option['device_ref'] and any(
            s['role']=='output' and len(s['members'])==1 and ref(s['members'][0])==after['product_ref'] for s in m['containers'])
            for m in reads('machines.inspect'))
        entry['infrastructure']={k:after[k] for k in ('product_ref','product','capacity_ml','energy_used_kj','converter_cash_paid')}
    if kind=='scan_water':
        assert native['operation']=='items.use' and ref(args['target_item_id'])==option['item_ref'] and ref(args['item_id'])==option['tool_ref']
        assert data['measurement']['item_id']==args['target_item_id'] and data['measurement']['tool_item_id']==args['item_id']
        if after['reading_verification']=='native_live_readback':
            samples=reads('water.inspect')
        else:
            assert after['reading_verification']=='matching_native_sample_record'
            samples=[r['evidence'] for k in reads('knowledge.read') if k.get('present') is True and k.get('item_id')==args['target_item_id']
                     for r in k.get('records',[]) if r.get('kind')=='water' and r.get('source')=='historical_actual_tool_result'
                     and r.get('validity')=='no_observed_change']
        assert any(m.get('available') is True and m.get('item_id')==args['target_item_id'] and m.get('tool_item_id')==args['item_id'] and
                   m.get('scan_sequence')==data['measurement']['scan_sequence']==after['reading']['scan_sequence'] and
                   m.get('tested')==after['reading']['tested'] and m.get('components')==after['reading'].get('components')
                   for m in samples)
        entry['infrastructure']={'item_ref':option['item_ref'],'tested':after['reading']['tested'],'volume_ml':option['volume_ml'],
                                 'strip_used':False}
    if kind in ('open_phone','close_phone','dial_contact','network_browse','network_select','network_tab','network_close'):
        premises=reads('network.inspect')
        assert after['cash']==cash
        if kind in ('open_phone','close_phone'):
            wanted=kind=='open_phone'
            assert native['operation']=='network.phone' and args=={'open':wanted} and after['phone_open'] is wanted
            assert any(n.get('phone',{}).get('open') is wanted for n in premises)
        elif kind=='dial_contact':
            assert native['operation']=='network.dial' and args['number']==after['dialled']==option['number']
            assert after['call_effect']=='native_phone_display_changed_not_purchase'
            preflight_reads=[read(p)['data'] for p in sorted(audit.glob('*-read-network.inspect.json')) if p.name<dispatch]
            assert preflight_reads
            before=preflight_reads[-1].get('phone',{})
            assert before.get('open') is True
            assert any(n.get('available') is True or n.get('phone',{}).get('status_text')!=before.get('status_text')
                       or n.get('phone',{}).get('number_display')!=before.get('number_display') for n in premises)
        elif kind=='network_select':
            assert native['operation']=='network.select' and args['upgrade_id']==option['upgrade_id']==after['upgrade_id']
            assert after['quote_ready'] and any(n.get('selected',{}).get('upgrade_id')==args['upgrade_id'] and n.get('quote_id') and
                       (n.get('quote') or {}).get('cost')==option['cost'] and n.get('cash')==cash for n in premises)
        elif kind=='network_tab':
            assert native['operation']=='network.tab' and after['tab_index']==args['index']
            assert any(n.get('tab_index')==args['index'] for n in premises)
        else:
            expected=kind=='network_browse'
            assert native['operation']==('action.execute' if expected else 'network.close') and after['network_open'] is expected
            assert any(n.get('available') is expected for n in premises)
        entry['infrastructure']=after
    if kind=='buy_one' and option.get('replenishment_candidate') is True:
        entry['infrastructure']={'supplier_purchase':True,'item_ref':option['item_ref'],'paid':after['price']}
    if kind in ('pay_rent','buy_property','network_purchase','collect_fountain'):
        if kind in ('pay_rent','buy_property'):
            label='rent_payment' if kind=='pay_rent' else 'property_purchase'
            assert native['operation']=='action.execute' and after['cash_before']==cash and after['day']==observation['day']
            assert after['cash_after']==cash-option['price']
            key='rent_paid' if kind=='pay_rent' else 'property_cost'
            assert after[key]==option['price']
            if kind=='buy_property':
                assert after['property_paid'] and after['ending_id']=='buyout'
                assert any(r.get('ending',{}).get('id')=='buyout' and r['ending'].get('visible') is True for r in reads('business.inspect'))
            else:
                assert after['arrears_after']==0
            field='transactions'
            eq=lambda r:r.get('mode')==label and r.get('verified') is True and r.get('day')==after['day'] and r.get('price')==after[key] and r.get('cash_before')==cash and r.get('cash_after')==after['cash_after']
        elif kind=='network_purchase':
            assert native['operation']=='network.purchase' and data['verified'] is True and data['official_unlock_event_observed'] is True
            assert data['quote_id']==args['quote_id'] and data['upgrade_id']==args['upgrade_id']==after['upgrade_id']
            assert data['cash_before']==cash and data['cash_spent']==after['cash_paid'] and data['favor_spent']==after['favor_paid']
            assert cash-after['cash_paid']==after['cash_after']
            field='network_payments'
            eq=lambda r:r.get('quote_id')==args['quote_id'] and r.get('verified') is True and r.get('upgrade_id')==args['upgrade_id']
        else:
            assert native['operation']=='vending.collect' and data['verified'] is True and data['item_id']==args['item_id']
            assert after['collected']==option['collectable']>0 and after['stored_cash_after']==0 and after['cash_after']==cash+after['collected']
            assert any(m.get('item_id')==args['item_id'] and m.get('cash_stored')==0 for m in reads('vending.inspect'))
            field='vending_collections'
            eq=lambda r:r.get('item_id')==args['item_id'] and r.get('collected')==after['collected']
        assert any(l.get('cash_reconciled') is True and l.get('unexplained_cash_delta')==0 and
                   l.get('actual_cash')==after['cash_after'] and any(eq(r) for r in l.get(field,[])) for l in reads('shop.ledger'))
        entry['infrastructure']=after
    if kind=='finish_night' and 'device_night_evidence' in after:
        entry['device_night_evidence']=after['device_night_evidence']


def recover_clipped_action(text, audit_root, observation_audit):
    """DSH may save a middle-clipped display. Never follow the footer's filesystem path."""
    marker='\n\n[...]\n\n'
    head,sep,remainder=text.partition(marker)
    assert sep and head.startswith('{') and len(head)>=1000, 'unrecognized clipped action'
    end=re.fullmatch(r'(?s)(.*)\n\n\(Omitted ([1-9][0-9]{0,7}) bytes\. Full formatted result stored at: [^\r\n]+\. Use read with offset[^\r\n]+ or grep this path to search within it\.\)',remainder)
    assert end, 'missing known DSH clipping footer'
    tail,omitted=end.groups()
    pretty=head.startswith('{\n')
    if pretty:
        dispatch,=re.findall(r'^  "dispatch_id": "(act-[a-f0-9]{32})",$',head,re.M)
        obs_id,=re.findall(r'^    "observation_id": "(obs-[1-9][0-9]{0,9})",$',head,re.M)
    else:
        dispatch,=re.findall(r'"dispatch_id":"(act-[a-f0-9]{32})",',head)
        obs_id,=re.findall(r'"next_observation":\{"status":"observed","observation_id":"(obs-[1-9][0-9]{0,9})",',head)
    outcome=single(audit_root/dispatch,'skill-outcome')
    assert outcome['status']=='verified' and isinstance(outcome.pop('at'),str)
    full=outcome|{'dispatch_id':dispatch,'next':'use_new_observation','next_observation':{
        'status':'observed','observation_id':obs_id,'snapshot':observation_audit[obs_id]}}
    if re.search(r'"view":\s*"compact-v1"',head):
        full=VIEW['render_action'](full)
    formatted=json.dumps(full,ensure_ascii=False,indent=2) if pretty else VIEW['wire_json'](full)
    assert formatted.startswith(head) and formatted.endswith(tail) and len(tail)>=1000, 'retained result fragments diverge from local audit'
    assert len(formatted.encode())-len(head.encode())-len(tail.encode())==int(omitted), 'clipped byte count differs from local audit'
    return full


def logical_journal(events):
    """DSH histories append pruning metadata plus display replacements, not second executions."""
    prior={}; replacements=0; keep=[]; previous=None
    for ev in events:
        adjacent,previous=previous,ev
        if ev['type']=='tool/result':
            m=ev['data']['message']; cid=m['toolCallId']
            if cid in prior:
                src=prior[cid]; seq=src['seq']; proof=adjacent['data']
                assert src.get('surfaceOp')=='append' and type(seq) is int and ev['seq']>seq
                assert ev.get('surfaceOp')=={'op':'replace','startSeq':seq,'endSeq':seq}
                assert ev.get('sourceEventSeqs')==[seq] and adjacent['type']=='compaction/prune' and adjacent['seq']==ev['seq']-1
                assert proof['shadowedRange']=={'start':seq,'end':seq} and proof['shadowedSeqs']==[seq]
                assert all(src['data'][k]==ev['data'][k] for k in ('turn','step'))
                assert {k:v for k,v in m.items() if k!='content'}=={k:v for k,v in src['data']['message'].items() if k!='content'}
                replacements+=1
                continue
            assert not isinstance(ev.get('surfaceOp'),dict) or ev['surfaceOp'].get('op')!='replace'
            prior[cid]=ev
        keep.append(ev)
    return keep,replacements


def unmeasured_high_grade_purchases(actions):
    rows=[]
    for row in actions:
        if row['action']!='buy_one':
            continue
        item=row.get('decision',{}).get('observed',{}).get('item') or {}
        if (item.get('declared_grade') in ('优质水','纯水') and item.get('same_batch_sample_available') is False):
            rows.append({'item_ref':row['item_ref'],'declared_grade':item['declared_grade'],'price':row['price'],
                         'day':row['decision']['observed']['day']})
    return rows


def showcase_checks(observations, actions):
    blocked=set()
    for snap,_ in observations:
        offers={o.get('item_ref') for o in snap['options'] if o['kind']=='display_item'}
        for item in snap.get('inventory',[]):
            if item.get('showcase_placement')=='native_blocked_for_current_layout':
                ref=item['item_ref']
                assert ref not in offers, 'a known blocked instance was offered for showcase stocking'
                blocked.add(ref)
    purchases={}; displayed={}; chains=[]; lot_chains=[]
    def day(row):
        return row.get('decision',{}).get('observed',{}).get('day')
    def purchase_lineage(ref, buy, show):
        return {'item_ref':ref,'item':buy['item'],'bought_day':buy['bought_day'],'displayed_day':day(show)} | (
            {'paid_for_whole_lot':buy['paid_for_whole_lot']} if 'paid_for_whole_lot' in buy else {'paid':buy['paid']})
    for row in actions:
        action=row['action']; ref=row.get('item_ref')
        if action=='buy_one':
            purchases[ref]={'item':row.get('item'),'paid':row['price'],'bought_day':day(row)}
        elif action=='buy_wholesale':
            for member in row['lot_members']:
                purchases[member['item_ref']]={'item':member.get('item'),'paid_for_whole_lot':row['price'],
                                              'bought_day':day(row)}
        elif action=='display_item' and ref in purchases:
            displayed[ref]=row
        elif action=='sell_one':
            buy,show=purchases.pop(ref,None),displayed.pop(ref,None)
            if buy is not None and show is not None:
                series=lot_chains if 'paid_for_whole_lot' in buy else chains
                series.append(purchase_lineage(ref,buy,show)|{'received':row['price'],'sold_day':day(row)})
    unsold=[purchase_lineage(ref,purchases[ref],show) for ref,show in displayed.items()]
    return {'distinct_instances_with_native_blocked_placement':len(blocked),
            'verified_stock_moves':sum(r['action']=='display_item' for r in actions),
            'same_instance_purchase_display_resale':chains,
            'same_instance_purchase_display_without_sale_receipt':[r for r in unsold if 'paid' in r],
            'wholesale_member_display_resale':lot_chains,
            'wholesale_member_display_without_sale_receipt':[r for r in unsold if 'paid_for_whole_lot' in r]}


def opening_plan_checks(actions):
    """An adopted pre-opening plan is not a sale or proof of generated clientele."""
    plans=[]
    for index,row in enumerate(actions):
        d=row.get('decision',{})
        if row['action']!='open_shop' or not (plan:=d.get('opening_plan')):
            continue
        ref=plan['item_ref']
        target=next(i for i in d['opening_context']['tracked_purchases'] if i['item_ref']==ref)
        sale=next((r for r in actions[index+1:] if r['action']=='sell_one' and r.get('item_ref')==ref),None)
        plans.append({'day':d['observed']['day'],'item_ref':ref,'item':target['label'],
                      'priority_category':plan['priority_category'],'timing':plan['timing'],
                      'paid':target.get('verified_purchase_cost'),
                      **{k:target[k] for k in ('paid_for_whole_lot','cash_already_recovered') if k in target},
                      'received':sale['price'] if sale is not None else None,
                      'sold_day':sale['decision']['observed']['day'] if sale is not None else None})
    return plans


def guest_discoveries(observations, actions):
    """Keep observed first contact distinct from a verified explicit greeting."""
    first_greets={}
    for action in actions:
        if action['action']!='greet' or not (before:=observations.get(action.get('observation_id'))):
            continue
        customer=before[0]['customer']
        if (visit:=customer.get('visit_ref')) and not customer.get('greeting_started'):
            first_greets.setdefault(visit,action)
    discoveries={}
    for obs,(snap,step) in observations.items():
        customer=snap['customer']
        if not (visit:=customer.get('visit_ref')):
            continue
        facts=DECISION['guest_evidence'](snap)
        greet=first_greets.get(visit)
        if greet and obs==greet['observation_id']:
            discoveries.pop(visit,None)  # Use the exact pre-dispatch view when observable.
        row=discoveries.setdefault(visit,{'visit_ref':visit,'observation_before':obs,
            'customer':customer.get('customer_name'),'before':facts,'after':None,'observation_after':None,
            'visible_speech':[],'greeting_basis':'explicit_verified_greet' if greet else 'observed_visit_only'})
        if row['after'] is None and facts['native_panel_settled'] and (not greet or step>=greet['model_step']):
            row.update(after=facts,observation_after=obs,visible_speech=snap.get('speech',[])[:6])
    for visit,greet in first_greets.items():
        greet['guest_discovery']=discoveries[visit]
    return list(discoveries.values())


def hydra_sales(actions):
    """Exact stock-to-sale link, whether the input was bought or already in stock."""
    batches={}
    treatments=[]
    for action in actions:
        kind,ref=action['action'],action.get('item_ref')
        if kind=='purify_water' and 'hydra_treatment' in action:
            item=action.get('decision',{}).get('observed',{}).get('item') or {}
            row={'item_ref':ref,'input_label_only':item.get('declared_grade'),
                 **action['hydra_treatment'],'same_item_sale':None,'sold_label_only':None}
            batches[ref]=row
            treatments.append(row)
        elif kind in ('pour_water','fill_water','drain_water','load_device','buy_one','buy_wholesale'):
            replaced={ref,action.get('target_ref')}
            if kind=='buy_wholesale':
                replaced.update(i['item_ref'] for i in action['lot_members'])
            for changed in replaced:
                batches.pop(changed,None)
        elif kind=='sell_one' and ref in batches:
            batches.pop(ref).update(same_item_sale=action['price'],sold_label_only=action.get('water_label'))
    return treatments


def supplier_water_cycles(actions, observations):
    """Follow exact bought instances, ending attribution when their contents or lot change."""
    tracked={}
    receipts=[]
    for action in actions:
        kind=action['action']; ref=action.get('item_ref')
        snap=observations.get(action.get('observation_id'),({},None))[0]
        if kind in ('buy_one','buy_wholesale'):
            water=DECISION['supplier_water_candidates'](snap) or {}
            bought={ref} if kind=='buy_one' else {i['item_ref'] for i in action['lot_members']}
            for item in water.get('candidates',[]):
                if item['item_ref'] not in bought:
                    continue
                row={'item_ref':item['item_ref'],'original_label':item['declared_label_only'],
                     'purchase_measurement':item['same_batch_reading'],'volume_ml':item['volume_ml'],
                     'individual_paid':action['price'] if kind=='buy_one' else None,
                     'lot_paid':action['price'] if kind=='buy_wholesale' else None,
                     'purified':[],'sold':None,'contents_changed_by':None}
                tracked[row['item_ref']]=row
                receipts.append(row)
        elif kind in ('pour_water','fill_water','drain_water','load_device'):
            for changed in {ref,action.get('target_ref')}&set(tracked):
                tracked.pop(changed)['contents_changed_by']=kind
        elif kind=='purify_water' and ref in tracked and 'hydra_treatment' in action:
            tracked[ref]['purified'].append(action['hydra_treatment'])
        elif kind=='sell_one' and ref in tracked:
            tracked.pop(ref)['sold']=action['price']
    return receipts


def supplier_review_checks(actions, observations):
    """Separate quote-backed reviews, independently cited facts and legacy notes."""
    bases=Counter(); decisions=0; legacy=0; avoided_quotes=0
    for action in actions:
        if action['action']!='dismiss_guest':
            continue
        snap=observations.get(action.get('observation_id'),({},None))[0]
        items={r['item_ref']:r for r in snap.get('supplier_water',{}).get('candidates',[])}
        if not items:
            continue
        for note in action.get('decision',{}).get('model_summary',{}).get('deferred_items',[]):
            if (ref:=note['visible']['item_ref']) not in items:
                continue
            if not (proof:=note.get('review_evidence')):
                legacy+=1
                continue
            decisions+=1
            bases[proof['basis']]+=1
            quoted=any(type(items[ref].get(k)) is int for k in ('current_native_price','last_seen_same_visit_price'))
            if not note['depends_on_price'] and not quoted:
                avoided_quotes+=1
    return {'matched_current_ticket_evidence':decisions,'basis_counts':dict(bases),
            'price_independent_without_single_quote':avoided_quotes,'legacy_notes_without_bound_evidence':legacy}


def supplier_quote_coverage(observations, actions):
    """Per visit and instance. A batch total or later customer's quote does not count."""
    items = {}
    wholesale_panels={}
    for snap,_ in observations:
        customer = snap['customer']
        visit = customer.get('visit_ref')
        if not visit or customer.get('intent') not in ('SELL', 'SELLNBUY'):
            continue
        total=(snap.get('negotiation') or {}).get('wholesale_total')
        if snap.get('readiness',{}).get('negotiation_open') is True and type(total) is int and total>=0:
            wholesale_panels.setdefault(visit,set()).add(total)
        for item in snap.get('counter', []):
            ref = item.get('item_ref')
            if not ref or item.get('owned') is not False:
                continue
            entry = items.setdefault((visit,ref), {'visit_ref':visit,'item_ref':ref,'label':item['label'],
                'day':snap['day'],'customer':customer.get('customer_name'),'native_quotes':[],
                'buy_one':None,'bought_in_lot':False})
            q = item.get('offer')
            if item.get('quote_state')=='native_single_quote' and type(q) is int and q>=0 and q not in entry['native_quotes']:
                entry['native_quotes'].append(q)
    for action in actions:
        visit = action.get('visit_ref')
        if action['action']=='buy_one':
            if entry:=items.get((visit,action.get('item_ref'))):
                entry['buy_one']=action['price']
        elif action['action']=='buy_wholesale':
            for member in action['lot_members']:
                if entry:=items.get((visit,member['item_ref'])):
                    entry['bought_in_lot']=True
    for (visit,_),entry in items.items():
        entry['visit_panel_wholesale_totals']=sorted(wholesale_panels.get(visit,()))
    return list(items.values())


class RetrievalAudit:
    """Public projection of original lookup results, not display previews or model narration."""

    def __init__(self):
        self.results = []
        self.errors = Counter()
        self._vector_matches = {}
        self._actions = []

    def record_error(self, content):
        text = next((block.get('text') for block in (content or []) if block.get('type')=='text'), None)
        self.errors['timeout' if text=='Error: Request timed out' else 'other'] += 1

    def record(self, out, seq):
        retrieval = out.get('retrieval') or {}
        mode = retrieval.get('mode')
        if mode not in ('exact', 'rules', 'semantic', 'hybrid', 'lexical', 'legacy_lexical', 'unavailable'):
            mode = 'not_reported'
        vector = retrieval.get('vector')
        if vector not in ('skipped', 'index_missing', 'unavailable', 'used'):
            vector = 'not_reported'
        matches = []
        if out.get('status') == 'reference' and mode in ('hybrid', 'semantic') and vector == 'used':
            matches = list(dict.fromkeys(row['id'] for row in out.get('sources', [])
                                        if isinstance(row.get('id'), str) and re.fullmatch(r'[\w.:/-]{1,200}', row['id'])
                                        and 'vector' in (row.get('matched_by') or ())))
            for source in matches:
                self._vector_matches.setdefault(source, []).append((seq, len(self.results)+1))
        self.results.append({'mode':mode,'vector':vector,'vector_source_ids':matches})

    def link_verified(self, action, call_seq):
        ids = action.get('decision', {}).get('model_summary', {}).get('source_ids', [])
        matches = [
            {'source_id':source,'lookup':match}
            for source in ids
            if (match:=next((index for seq,index in reversed(self._vector_matches.get(source, ()))
                             if seq<call_seq), None)) is not None
        ]
        if matches:
            self._actions.append({'action':action['action'],'dispatch_id':action['dispatch_id'],'sources':matches})

    def summary(self):
        return {'modes':dict(Counter(row['mode'] for row in self.results)),
                'errors':dict(self.errors),
                'vector_searches':sum(row['vector']=='used' for row in self.results),
                'searches_with_vector_matches':sum(bool(row['vector_source_ids']) for row in self.results),
                'semantic_searches_with_vector_matches':sum(row['mode']=='semantic' and bool(row['vector_source_ids'])
                                                            for row in self.results),
                'results':self.results,'verified_actions_citing_vector_sources':self._actions}


def legacy_nested_reason_validation_error(content, raw_args):
    """A known old schema error occurred before the MCP handler, not after dispatch."""
    try:
        args=json.loads(raw_args)
    except (ValueError,TypeError):
        return False
    if not isinstance(args,dict) or 'reason' in args or not isinstance(args.get('decision'),dict):
        return False
    if not isinstance(args['decision'].get('reason'),str):
        return False
    message=next((b.get('text','') for b in (content or []) if b.get('type')=='text'),'')
    lines=message.splitlines()
    return (len(lines)==7 and lines[0]=='Error: Error executing tool act: 2 validation errors for actArguments' and
            lines[1]=='reason' and lines[2].lstrip().startswith('Field required [type=missing,') and
            lines[4]=='decision.reason' and lines[5].lstrip().startswith('Extra inputs are not permitted [type=extra_forbidden,'))


def summarize(work):
    run = read(work/'result.json')
    control = work/'control'
    permit=read(control/'permit.json')
    scope=permit['scope']
    days=permit.get('days',1)
    assert run.get('dayLimit',days)==days
    assert scope==read(control/'new-game'/'00006-confirmed-scope.json') and scope['slot_id']==run['slot']
    assert (control/'STOP.json').exists(), 'still armed or runner not finalized'
    assert (control/'pending').exists() is run['pending'], 'pending state differs from launcher result'
    journal, = (work/'sessions').glob('**/*.jsonl')
    events = [json.loads(line) for line in journal.read_text(encoding='utf-8').splitlines() if line]
    events,compacted_results=logical_journal(events)
    telemetry_error=run.get('telemetryError')
    clipped_telemetry=telemetry_error in ('native_skill_journal_clipped_action','native_skill_journal_invalid_json')
    duplicate_telemetry=telemetry_error=='native_skill_journal_duplicate_result'
    recovered_telemetry=clipped_telemetry or duplicate_telemetry
    if recovered_telemetry:
        assert not run.get('actions') and run['otherTools']==0
        if duplicate_telemetry:
            assert compacted_results
    elif 'compactedResults' in run:
        assert run['compactedResults']==compacted_results
    assert events[0]['id']==run['sessionId'] and events[0]['delegationDepth']==0
    end=next((e['data']['reason'] for e in reversed(events) if e['type']=='turn/end'),{})
    terminal_error=None
    if end.get('kind')=='error':
        error=end.get('error')
        terminal_error=('MALFORMED_RESPONSE' if isinstance(error,dict) and error.get('code')=='MALFORMED_RESPONSE'
                        else 'HOST_ERROR_UNCLASSIFIED')
    if 'terminalErrorCode' in run:
        assert run['terminalErrorCode']==terminal_error
    # Check against the launcher overlay, not today's default or the response itself.
    config, = (row['config'] for row in read(work/'overlay.json') if row.get('id')=='agent-default-model')
    model = {key:config[key] for key in ('provider','model')}
    assert all(isinstance(value,str) and value for value in model.values()), 'invalid launch model route'
    blocks = {}
    call_sequences = {}
    retrieval_audit = RetrievalAudit()
    for journal_order,event in enumerate(events):
        if event['type']=='compaction/summary':
            assert all(event['data'].get(k)==v for k,v in model.items()), 'unexpected compaction model route'
        if event['type']!='assistant/message':
            continue
        msg=event['data']['message']
        assert all(msg['source'].get(k)==v for k,v in model.items()), 'unexpected host model route'
        for block in msg['content']:
            if block.get('name') in {PREFIX+n for n in ('lookup','observe','act')}:
                assert block['id'] not in blocks
                blocks[block['id']]=(block['name'],block['arguments'])
                call_sequences[block['id']]=journal_order
            elif recovered_telemetry:
                assert 'name' not in block or 'id' not in block, 'unexpected tool in recovery journal'
    claim_path=control/'skill-claim.json'
    claim=read(claim_path) if claim_path.is_file() else None
    observation_audit={}
    for file in (control/'skill-audit').glob('observe-*/*-skill-observation.json'):
        row=read(file)
        assert claim and row['lease_id']==claim['lease_id']
        assert row['observation_id'] not in observation_audit
        observation_audit[row['observation_id']]=row['snapshot']
    observations={}
    current=None
    actual_sources=set()
    activation=None
    visit=None
    last_offers={}
    reconciled_intents=set()
    consumed_by={}
    not_executed=[]
    unknown=[]
    tool_errors=Counter()
    confirmed_pre_dispatch_schema_errors=0
    timeline=[]
    supplier_lots={}
    checked=[]
    receipts=set()
    embedded_observations=0
    detail_reads=0
    embedded_ids=set()
    used_embedded_ids=set()
    recovered_clipped_actions=0
    journal_actions=[]
    purchase_costs={}
    strip_evidence=[]
    wholesale_lots=[]
    modified=set()

    def record_observation(out,step,*,embedded=False):
        nonlocal current,visit,last_offers,embedded_observations
        current=out['observation_id']
        snap=observation_audit[current]
        expected=snap
        if 'view' in out:
            assert out['view']==VIEW['VIEW'], 'unknown model observation view'
            expected=VIEW['render_observation']({'status':'observed','snapshot':snap})['snapshot']
        assert out['snapshot']==expected, 'journal and local observation diverged'
        observations[current]=(snap,step)
        if protection:=snap.get('night',{}).get('opening_protection'):
            assert protection.get('source')=='verified_native_morning_report' and protection['report_day']==snap['day']
            previous,=(r for r in checked if r['action']=='finish_night' and r['day']==snap['day'])
            remaining,=(int(m[1]) for text in previous['night_report']
                       if (m:=re.fullmatch(r'-?新开张的店铺暂时不会遭贼，保护期还剩([0-9]{1,2})晚。',text.strip())))
            assert protection['remaining_nights']==remaining
        if 'working_capital' in snap:
            expected={'verified_unsold_items':len(purchase_costs),'cash_tied_in_verified_purchases':sum(purchase_costs.values())}
            if wholesale_lots:
                expected['wholesale_lots_open']=[{'paid_for_whole_lot':r['paid'],'remaining_refs':sorted(r['remaining']),
                    'cash_already_recovered':r['received']} for r in wholesale_lots if r['remaining']]
            if 'combined_unrecovered_cash' in snap['working_capital']:
                assert wholesale_lots
                expected['combined_unrecovered_cash']=sum(purchase_costs.values())+sum(
                    max(0,r['paid']-r['received']) for r in wholesale_lots if r['remaining'])
            assert snap['working_capital']==expected
        if snap.get('decision_evidence_version') in (2,3):
            for item in (*snap.get('counter',[]),*snap.get('water_lab',{}).get('candidates',[])):
                facts=DECISION['visible_trade_evidence'](item)
                assert item.get('visible_trade_evidence')==(facts if any(v is not None for v in facts.values()) else None)
            if any(o['kind']=='open_shop' for o in snap['options']):
                assert snap['opening_stock']==DECISION['opening_stock'](snap)
        if snap.get('guest_and_water_evidence_version') in (1,2):
            assert snap.get('guest_evidence')==DECISION['guest_evidence'](snap)
            expected_water=DECISION['supplier_water_candidates'](snap) if snap['customer'].get('intent') in ('SELL','SELLNBUY') else None
            assert snap.get('supplier_water')==expected_water
        if embedded:
            embedded_observations+=1
            embedded_ids.add(current)
        active=snap['customer'].get('visit_ref')
        if active!=visit:
            visit=active
            last_offers={}
        for item in snap.get('counter',[]):
            if active and item.get('item_ref') and item.get('quote_state')=='native_single_quote' and type(item.get('offer')) is int:
                last_offers[item['item_ref']]=item['offer']
        if snap.get('decision_evidence_version')==3:
            assert snap.get('wholesale_comparison')==DECISION['wholesale_comparison'](snap,last_offers)
        for item in snap.get('counter',[]):
            ref=item.get('item_ref')
            if 'price_evidence' in item:
                live=item.get('offer') if item.get('quote_state')=='native_single_quote' else None
                live=live if type(live) is int and live>=0 else None
                prior=last_offers.get(ref)
                assert item['price_evidence']=={'state':'current' if live is not None else 'prior_only' if prior is not None else 'unquoted',
                    'current_native_price':live,'last_seen_same_visit_price':prior}
                expected=purchase_costs.get(ref) if item.get('owned') is True else None
                assert item.get('verified_purchase_cost')==expected
                assert item.get('quoted_less_purchase_cost')==(live-expected if live is not None and expected is not None and not item.get('water_processed_since_basis') else None)
        for item in snap.get('water_lab',{}).get('candidates',[]):
            if item.get('owned') is False and 'price_evidence' in item:
                prior=last_offers.get(item.get('item_ref'))
                assert item['price_evidence']=={'state':'prior_only' if prior is not None else 'unquoted',
                    'current_native_price':None,'last_seen_same_visit_price':prior}
        for item in snap.get('inventory',[]):
            if 'verified_purchase_cost' in item:
                assert item['verified_purchase_cost']==purchase_costs.get(item.get('item_ref'))
        if snap['customer'].get('intent') in ('SELL','SELLNBUY'):
            for item in snap.get('counter',[]):
                look=item.get('water_appearance',{})
                if item.get('owned') is not False or not item.get('item_ref') or not look.get('available'):
                    continue
                lot=supplier_lots.setdefault(item['item_ref'],{'item_ref':item['item_ref'],'item':item['label'],
                    'customer':snap['customer']['customer_name'],'declared_label':look.get('declared_label'),
                    'appearance':look.get('assessment'),'native_quotes':[]})
                if item.get('visible_tooltip'):
                    lot['visible_tooltip']=item['visible_tooltip']
                quote=item.get('offer')
                if type(quote) is int and item.get('quote_state','native_single_quote')=='native_single_quote' and quote not in lot['native_quotes']:
                    lot['native_quotes'].append(quote)

    def attach_follow_up(out,entry,step):
        if 'next_observation' not in out:
            return
        assert out['next']=='use_new_observation' and (out.get('kind')!='finish_night' or out['after']['day']<=days)
        nxt=out['next_observation']
        assert nxt['status']=='observed' and nxt['observation_id'] not in observations
        record_observation(nxt,step,embedded=True)
        entry['next_observation_id']=current

    for journal_order,event in enumerate(events):
        if event['type']!='tool/result':
            continue
        data=event['data']; msg=data['message']; cid=msg['toolCallId']
        tool, raw_args=blocks.get(cid,(None,None))
        if tool is None:
            assert not recovered_telemetry, 'unattributed tool result in recovery journal'
            continue
        if msg.get('isError'):
            tool_errors[tool.rsplit('__',1)[-1]]+=1
            if tool==PREFIX+'lookup':
                retrieval_audit.record_error(msg.get('content'))
            if tool==PREFIX+'act':
                confirmed_pre_dispatch_schema_errors+=legacy_nested_reason_validation_error(msg.get('content'),raw_args)
                journal_actions.append({'status':'tool_error'})
            continue
        try:
            out=json.loads(msg['content'][0]['text'])
        except (IndexError,KeyError,ValueError):
            if tool!=PREFIX+'act':
                continue
            assert clipped_telemetry, 'invalid durable game action result'
            out=recover_clipped_action(msg['content'][0]['text'],control/'skill-audit',observation_audit)
            recovered_clipped_actions+=1
        if tool==PREFIX+'lookup':
            retrieval_audit.record(out,journal_order)
            if out.get('status')=='reference':
                actual_sources.update(x['id'] for x in out.get('sources',[]) if isinstance(x.get('id'),str))
            continue
        if tool==PREFIX+'observe' and out.get('status')=='authorized':
            activation=json.loads(raw_args).get('activation_code')
            continue
        if tool==PREFIX+'observe' and out.get('status')=='observed':
            record_observation(out,data['step'])
        elif tool==PREFIX+'observe' and out.get('status')=='observation_detail':
            args=json.loads(raw_args)
            assert args['observation_id']==current==out['observation_id'], 'detail used a different observation'
            assert out==VIEW['detail'](observations[current][0],current,args['section'],args.get('item_ref'),args.get('page',1)), 'journal detail diverged from local observation'
            detail_reads+=1
        if tool!=PREFIX+'act':
            continue
        args=json.loads(raw_args)
        status=out.get('status')
        dispatch=out.get('dispatch_id')
        entry={'status':status,'model_step':data['step']}
        journal_actions.append({k:out[v] for k,v in (('status','status'),('kind','kind'),('code','code'),('dispatch','dispatch_id')) if v in out})
        if dispatch:
            assert re.fullmatch(r'act-[0-9a-f]{32}',dispatch) and dispatch not in reconciled_intents
            audit=control/'skill-audit'/dispatch
            binding=single(audit,'skill-intent')
            reconciled_intents.add(dispatch)
            assert claim and binding['lease_id']==claim['lease_id']
            assert binding['dispatch_id']==dispatch and binding['scope']==claim['scope']==scope
            assert current==binding['observation_id']==args['observation_id']
            assert binding['option_id']==args['option_id']
            snap,step=observations[current]
            opt,=(o for o in snap['options'] if o['option_id']==binding['option_id'])
            assert step<data['step']
            entry.update({'dispatch_id':dispatch,'observation_id':current,'option_id':opt['option_id'],
                          'action':opt['kind']})
            if opt['kind']=='finish_night' and snap.get('night',{}).get('opening_protection'):
                entry['opening_protection_before']=snap['night']['opening_protection']
            if opt['kind'] in ('buy_one','sell_one','buy_wholesale') and 'working_capital' in snap:
                entry['working_capital_before']=snap['working_capital']
            if 'decision' in binding:
                entry['decision']=check_decision(binding['decision'],args,snap,opt,actual_sources,last_offers,
                                                 [x for x in (args.get('lease'),activation) if x])
            if current in embedded_ids:
                used_embedded_ids.add(current)
            consumed_by[current]=data['step']
            current=None # An intent consumes the observation ticket even if native preflight rejects it.
        if status=='rejected_no_dispatch':
            entry['code']=out.get('code')
            attempted=args.get('observation_id')
            if not dispatch and isinstance(attempted,str) and attempted in observations:
                entry['observation_id']=attempted
                if entry['code']=='refresh_observation_required' and attempted in consumed_by:
                    entry['ticket_consumed_at_step']=consumed_by[attempted]
            attempt_option=args.get('option_id')
            if isinstance(attempt_option,str) and re.fullmatch(r'[a-z_]{1,40}:[0-9]{1,3}',attempt_option):
                entry.setdefault('option_id',attempt_option)
            if entry['code']=='option_not_observed_copy_latest' and attempted==current and current in observations:
                assert not any(o['option_id']==attempt_option for o in observations[current][0]['options'])
            if entry['code']=='opening_plan_required_or_invalid':
                assert not dispatch and attempted==current and attempted in observations
                snap=observations[attempted][0]
                assert any(o['option_id']==attempt_option and o['kind']=='open_shop' for o in snap['options'])
                assert not DECISION['opening_plan_valid'](snap,args['decision'].get('opening_plan'))
                assert out['opening_stock']==snap['opening_stock']
            if entry['code']=='supplier_water_review_required':
                assert not dispatch and attempted==current and attempted in observations
                snap=observations[attempted][0]
                assert any(o['option_id']==attempt_option and o['kind']=='dismiss_guest' for o in snap['options'])
                missing=DECISION['missing_water_reviews'](snap,args['decision'].get('deferred_items',[]))
                assert out['missing_item_refs']==missing
                if snap.get('guest_and_water_evidence_version')==2:
                    assert out['review_evidence']=={r['item_ref']:r['review_evidence']
                        for r in snap['supplier_water']['candidates'] if r['item_ref'] in missing}
            if entry['code']=='stale_native_fixture_refresh':
                assert dispatch and opt['kind'] in ('fill_water','drain_water')
                sent=single(audit,'dispatch-intent'); receipt=single(audit,'dispatch-receipt')
                assert sent['request_id']==receipt['request_id'] and sent['identity']==scope
                assert sent['operation']==receipt['operation'] in ('water.fill','water.drain')
                assert sent['args']==receipt['request']['args'] and receipt['session_id']==scope['session_id']
                assert receipt['status']=='rejected' and receipt['data']['error']=='stale_state'
                assert not list(audit.glob('*-dispatch-effect.json'))
            if entry['code']=='native_phone_unreachable':
                assert dispatch and opt['kind']=='open_phone'
                sent=single(audit,'dispatch-intent'); receipt=single(audit,'dispatch-receipt')
                assert sent['request_id']==receipt['request_id'] and sent['identity']==scope and receipt['session_id']==scope['session_id']
                assert sent['operation']==receipt['operation']=='network.phone'
                assert sent['args']==receipt['request']['args']=={'open':True}
                assert receipt['status']=='rejected' and receipt['data']['error'] in {
                    'native_phone_unavailable','native_world_interaction_blocked',
                    'native_phone_object_unavailable','native_phone_interaction_unavailable'}
                assert not list(audit.glob('*-dispatch-effect.json'))
            if entry['code']==SHOWCASE['REFRESH']:
                assert dispatch and opt['kind']=='display_item'
                sent=single(audit,'dispatch-intent'); receipt=single(audit,'dispatch-receipt')
                assert SHOWCASE['capacity_rejection'](scope,sent,receipt,sent['args'])
                assert opt['item_ref']=='i-'+hashlib.sha256(sent['args']['item_id'].encode()).hexdigest()[:12]
                assert not list(audit.glob('*-dispatch-effect.json'))
            if out.get('ticket_state') in ('consumed','not_latest','expired','no_active_ticket'):
                entry['ticket_state']=out['ticket_state']
            not_executed.append(entry); timeline.append(entry)
            attach_follow_up(out,entry,data['step'])
            continue
        if status=='unknown_after_dispatch':
            entry['code']=out.get('code')
            unknown.append(entry); timeline.append(entry)
            continue
        assert status=='verified' and dispatch, 'unrecognized action result'
        native,receipt,effect = (single(audit,name) for name in ('dispatch-intent','dispatch-receipt','dispatch-effect'))
        assert binding['scope']==native['identity']==scope
        final=single(audit,'skill-outcome')
        assert final['status']=='verified' and opt['kind']==out['kind']==final['kind']
        assert final['receipt_id']==out['receipt_id'] and final['after']==out['after']
        assert native['args']==receipt['request']['args'] and receipt['session_id']==scope['session_id']
        assert native['operation']==receipt['operation']==effect['operation']==out['native_operation']
        assert native['request_id']==receipt['request_id']==effect['request_id']==out['receipt_id']
        assert effect['observed'] is True and out['receipt_id'] not in receipts
        receipts.add(out['receipt_id'])
        infrastructure_evidence(entry,native,receipt,snap,opt,out['after'],audit)
        if out['kind'] in ('buy_one','sell_one'):
            # The server-side request used this exact single-item price and its receipt matches cash.
            price=opt['price']; after=out['after']
            assert native['args']['expected_price']==after['price']==price
            assert snap['cash']==after['cash_before']
            [receipt_item]=after['goods']
            assert receipt_item['item_id']==native['args']['item_id'] and receipt_item['count']==1
            assert opt['item_ref']=='i-'+hashlib.sha256(receipt_item['item_id'].encode()).hexdigest()[:12]
            assert after['verified'] is True
            assert after['cash_after']==after['cash_before']+price*(1 if out['kind']=='sell_one' else -1)
            if snap.get('readiness',{}).get('counter_goods_complete') is False:
                assert obscured_single_quote(snap)==out['kind'], 'no exact native single-item confirmation under occlusion'
                [staged]=[item for item in snap['counter'] if item['side']=='back']
                assert staged['item_ref']==opt['item_ref'] and staged['offer']==price and staged['count']==1
                assert staged['owned'] is (out['kind']=='sell_one')
                entry['single_trade_under_occlusion']=True
            ref=opt['item_ref']
            if out['kind']=='buy_one':
                purchase_costs[ref]=price
            else:
                purchase_costs.pop(ref,None)
                for r in wholesale_lots:
                    if ref in r['remaining']:
                        r['remaining'].remove(ref)
                        r['received']+=price
                modified.discard(ref)
        if out['kind']=='buy_wholesale':
            after=out['after']; price=opt['price']; refs={m['item_ref'] for m in opt['lot_members']}
            assert len(refs)>=2 and len(refs)==len(opt['lot_members'])==len(after['goods'])
            assert {g['item_ref'] for g in snap['counter'] if g['side']=='back' and not g['owned']}==refs
            assert refs=={'i-'+hashlib.sha256(g['item_id'].encode()).hexdigest()[:12] for g in after['goods']}
            assert all(g['count']==1 for g in after['goods']) and after['verified'] is True
            assert snap['cash']==after['cash_before'] and after['cash_after']==snap['cash']-price
            assert native['args']['expected_price']==price==after['price']
            wholesale_lots.append({'paid':price,'remaining':refs,'received':0})
            if comparison:=snap.get('wholesale_comparison'):
                entry['wholesale_comparison_before']=comparison
        if out['kind'] in ('inspect_merchandise','close_merchandise_inspection','mark_inspection_issue',
                            'confront_seller','open_seller_bargain','close_seller_bargain','request_seller_discount'):
            kind=out['kind']; after=out['after']
            assert after['cash']==snap['cash']
            if kind=='inspect_merchandise':
                assert native['operation']=='items.use' and short_item_ref(native['args']['target_item_id'])==opt['item_ref']
                reading=receipt['data']['magnifier']
                assert reading['item_id']==native['args']['target_item_id'] and reading['tool_item_id']==native['args']['item_id']
                assert reading['hidden_answer_read'] is False and all(reading[k]==v for k,v in after['inspection'].items())
            elif kind=='close_merchandise_inspection':
                assert native['operation']=='inspection.close' and receipt['data']['open'] is False
            else:
                assert native['operation']=='action.execute'
                if kind=='confront_seller':
                    assert after['response_observed'] is True
                    assert snap['inspection']['item_ref']==opt['item_ref']
                    assert snap['inspection']['selected_reasons']==[opt['issue']]
                    assert opt['issue'] in snap['inspection']['supported_reasons']
                if kind=='request_seller_discount':
                    assert after['before_native_price']==opt['price'] and after['price_state']=='observe_fresh_quote_before_buy'
                if kind in ('confront_seller','request_seller_discount'):
                    last_offers.clear()
            entry['merchant_evidence']=after
        if out['kind']=='ack_morning_report':
            assert snap['night_report_open'] and 2<=snap['day']<=days and out['after']['report_closed'] is True
            assert out['after']['day']==snap['day'] and out['after']['cash']==snap['cash']
        if out['kind'] in ('fill_water','drain_water'):
            full=out['kind']=='fill_water'; fixture='faucet' if full else 'drain'; plumbing=receipt['data']
            assert native['operation']==('water.fill' if full else 'water.drain')
            assert plumbing.get('verified') is True and plumbing.get('fixture')==fixture
            assert plumbing.get('item_id')==native['args']['item_id']
            assert out['after']['volume_ml']==(opt['capacity_ml'] if full else 0)
            entry['plumbing_source']=fixture
        if out['kind'] in ('pour_water','purify_water','fill_water','drain_water'):
            modified.update(r for r in (opt.get('item_ref'),opt.get('target_ref')) if r)
            assert out['after']['cash']==snap['cash']
        if out['kind']=='purify_water':
            assert native['operation']=='items.use'
            assert short_item_ref(native['args']['item_id'])==opt['tool_ref']
            assert short_item_ref(native['args']['target_item_id'])==opt['item_ref']
            after=out['after']
            assert after['durability_used']==opt['durability_cost']==(opt['volume_ml']+99)//100
            assert after['volume_ml']==opt['volume_ml']
            assert after['post_process_grade_verified'] is False
            entry['hydra_treatment']={'volume_ml':after['volume_ml'],'durability_used':after['durability_used'],
                                      'grade_measured_by_this_action':False}
        if out['kind']=='pour_water':
            assert native['operation']=='items.use'
            assert short_item_ref(native['args']['item_id'])==opt['item_ref']
            assert short_item_ref(native['args']['target_item_id'])==opt['target_ref']
            after,ml=out['after'],opt['transferred_ml']
            assert type(ml) is int and ml>0 and after['transferred_ml']==ml
            assert after['source_after_ml']==opt['volume_ml']-ml
            assert after['target_after_ml']==opt['target_before_ml']+ml
            entry['target_was_empty']=opt['target_before_ml']==0
        # Directly inspect what was visible just before each game action.
        customer=snap['customer']
        if out['kind']=='dismiss_guest':
            if snap.get('guest_and_water_evidence_version') in (1,2):
                assert not DECISION['missing_water_reviews'](snap,args['decision'].get('deferred_items',[]))
            assert customer['arrived'] and customer['greeting_started'] and not snap['readiness']['negotiation_open']
            if 'trade_panel_observed' in customer:
                assert customer['trade_panel_observed'] is True
            assert not any(x.get('owned') or x.get('side')=='back' for x in snap['counter'])
        if out['kind']=='ack_display_notice':
            assert snap['modal']['kind']=='display_takes_effect_tomorrow'
            entry['visible_notice']=snap['modal']['text']
            assert out['after']['display_notice_no_longer_visible'] is True
            assert out['after']['day']==snap['day'] and out['after']['cash']==snap['cash']
        if out['kind']=='test_water_strip':
            tool,target,sample=verify_strip_receipt(native,receipt,out['after'],opt,snap)
            assert not any(prior==tool for prior,_,_,_ in strip_evidence), 'tested with same original strip twice'
            entry['water_strip_sample']=sample
            entry['strips_used']=1
            entry['fresh_strips_before']=snap['water_lab']['fresh_strips']
            entry['strip_target_is_seller_goods']=any(i.get('item_ref')==opt['item_ref'] and i.get('owned') is False
                                                       for i in snap.get('counter',[]))
            strip_evidence.append((tool,target,sample,entry))
        if out['kind']=='close_strip_result':
            assert snap['water_lab']['state']=='strip_result' and snap['water_lab']['item_ref']==opt['item_ref']
            assert out['after']['strip_panel_closed'] is True and out['after']['cash']==snap['cash']
            assert native['operation']=='tools.close' and native['args']=={'kind':'water_strip'}
        if out['kind']=='close_strip_kit':
            assert snap['water_lab']['state']=='kit_open' and snap['water_lab']['kit_ref']==opt['item_ref']
            assert out['after']['strip_kit_open'] is False and out['after']['cash']==snap['cash']
            assert native['operation']=='action.execute' and native['args']['action_id'].startswith('window_close:')
        if out['kind']=='finish_night':
            entry['selected_services']=[s['service'] for s in snap.get('night',{}).get('services',[]) if s.get('selected') is True]
            entry['cleanup_reported']=any('垃圾也已清理' in text for text in out['after']['night_report'])
            ledger=None
            for lfile in sorted(audit.glob('*-read-shop.ledger.json'),reverse=True):
                d=read(lfile)['data']
                if (d.get('available') is True and d.get('current_day')==out['after']['day'] and
                    d.get('actual_cash')==out['after']['cash'] and d.get('cash_reconciled') is True):
                    ledger=d
                    break
            assert ledger and ledger['unexplained_cash_delta']==0
            [cycle]=[r for r in ledger['nightly_cycles'] if r['day']==snap['day']]
            assert cycle['cash_before']==snap['cash'] and cycle['cash_after']==out['after']['cash']
            entry['observed_nightly_cash_delta']=cycle['delta']
            entry['native_cumulative_ledger']={k:ledger[k] for k in ('opening_cash','sales_income','purchases_cost',
                'nightly_cycle_delta','rent_cost','actual_cash','unexplained_cash_delta',
                'network_cash_cost','vending_collected_income','daytime_converter_cost','property_purchase_cost') if k in ledger}
            entry['native_cumulative_ledger']['vending_uncollected_total']=sum(r['cash_stored'] for r in ledger.get('vending_uncollected',[]))
        if out['kind'] in ('close_shop','finish_night'):
            assert not snap['counter'] and snap['readiness']['counter_goods_complete']
        selected=next((i for i in snap.get('counter',[]) if i['item_ref']==opt.get('item_ref')), {})
        row={'action':out['kind'],'customer':customer.get('customer_name'),'visit_ref':customer.get('visit_ref')}
        for key in ('item','item_ref','price','target_ref','lot_members','tested_grade','printed_grade'):
            if key in opt: row[key]=opt[key]
        if selected.get('water_appearance',{}).get('declared_label'):
            row['water_label']=selected['water_appearance']['declared_label']
        row.update({k:v for k,v in out['after'].items() if k in ('cash','cash_before','cash_after','day','service','selected','night_total','night_report','unexplained_cash_delta','ledger_totals','transferred_ml','volume_ml','durability_used','labelled_grade')})
        entry.update(row)
        entry.update({'native_operation':out['native_operation'],'native_receipt_id':out['receipt_id'],
                      'native_effect_verified':True})
        retrieval_audit.link_verified(entry,call_sequences[cid])
        checked.append(entry); timeline.append(entry)
        attach_follow_up(out,entry,data['step'])
    assert skill_injected(events)
    logged_actions=journal_actions if recovered_telemetry else run['actions']
    assert len(logged_actions)==len(journal_actions)
    journal_recoveries=0
    for logged,actual in zip(logged_actions,journal_actions,strict=True):
        if run.get('telemetrySource')=='dsh_persisted_journal':
            assert {k:v for k,v in logged.items() if k in ('status','kind','code','dispatch')}==actual
            continue
        if run.get('telemetrySource') is None and logged['status']=='completed' and len(logged)==1:
            # Before journal telemetry, the DSH CLI cropped long previews; 'completed' was
            # a tool-transport status, not a native receipt. Reconstruct from the full journal.
            journal_recoveries+=1
            continue
        if run.get('telemetrySource') is None and logged['status']=='failed' and actual['status']=='tool_error':
            continue
        assert all(logged.get(k)==v for k,v in actual.items() if k in logged or k=='status'), 'launcher and journal action differ'
    if 'followUpObservations' in run:
        missed=embedded_observations-run['followUpObservations']
        assert 0<=missed<=journal_recoveries
    all_intents={p.parent.name for p in (control/'skill-audit').glob('act-*/*-skill-intent.json')}
    orphaned=sorted(all_intents-reconciled_intents)
    for name in orphaned:
        # Journal loss is not proof of a failed native action. Leave it for manual reconciliation.
        unknown.append({'status':'unlinked_intent','dispatch_id':name})
    if clipped_telemetry:
        assert recovered_clipped_actions>0 and not unknown, 'cannot fully reconcile a clipped journal'
    guard_records=[]
    for f in (control/'skill-audit').glob('reject-*/*-skill-rejection.json'):
        record=read(f)
        guard_records.append({k:record.get(k) for k in ('at','code','observation_id','current_observation_id','option_id','ticket_state')})
    guard_records.sort(key=lambda row:row['at'])
    coverage={'verified_with_summary':sum('decision' in r for r in checked),'verified_total':len(checked),
              'issued_intents_with_linked_summary':sum('decision' in r for r in timeline),
              'issued_intents_total':len(all_intents)}
    nights=[row for row in checked if row['action']=='finish_night']
    assert len(nights)<=days and [r['day'] for r in nights]==list(range(2,2+len(nights)))
    assert (len(nights)==days)==run['finished']
    ending_file=control/'skill-ending.json'
    if run.get('ending'):
        assert run['ending']=='buyout' and not run['finished'] and not run['pending'] and ending_file.is_file()
        marker=read(ending_file)
        assert checked[-1]['action']=='buy_property' and checked[-1]['native_receipt_id']==marker['receipt_id']
        assert checked[-1]['infrastructure']==marker['after'] and marker['after']['ending_id']=='buyout'
    else:
        assert not ending_file.exists()
    report_days=[r['day'] for r in checked if r['action']=='ack_morning_report']
    assert report_days==list(range(2,2+len(report_days)))
    assert max(0,len(nights)-1)<=len(report_days)<=min(len(nights),days-1)
    after_night=nights[-1] if nights else None
    bought={row.get('item_ref') for row in checked if row['action']=='buy_one'} | {
        m['item_ref'] for row in checked if row['action']=='buy_wholesale' for m in row['lot_members']}
    for ref,lot in supplier_lots.items():
        lot['bought']=ref in bought
    for row in timeline:
        for item in row.get('decision',{}).get('model_summary',{}).get('deferred_items',[]):
            lot=supplier_lots.get(item['visible']['item_ref'])
            if lot is not None:
                lot.setdefault('deferred',[]).append({'action':row.get('action'),'status':row['status'],**item})
    obscured_quotes=[(snap,kind) for snap,_ in observations.values() if (kind:=obscured_single_quote(snap))]
    for tool,target,sample,row in strip_evidence:
        result_closed=next((r for r in checked if r['action']=='close_strip_result' and r['model_step']>row['model_step']),None)
        kit_closed=next((r for r in checked if r['action']=='close_strip_kit' and r['model_step']>row['model_step']),None)
        row['fresh_strips_after']=None
        row['memory_seen_after_result_closed']=False
        row['memory_seen_after_kit_closed']=False
        row['memory_seen_on_later_day']=False
        if not result_closed:
            continue
        for snap,step in observations.values():
            if step<result_closed['model_step']:
                continue
            lab=snap.get('water_lab',{})
            if lab.get('state')=='kit_open' and type(lab.get('fresh_strips')) is int and row['fresh_strips_after'] is None:
                row['fresh_strips_after']=lab['fresh_strips']
            seen=(*snap.get('counter',[]),*snap.get('inventory',[]),*lab.get('candidates',[]))
            if not any(water_memory_matches(item,tool,target,sample) for item in seen):
                continue
            row['memory_seen_after_result_closed']=True
            if snap['day']>row['decision']['observed']['day']:
                row['memory_seen_on_later_day']=True
            if kit_closed and step>=kit_closed['model_step'] and not lab.get('active'):
                row['memory_seen_after_kit_closed']=True
    if 'detailReads' in run:
        assert run['detailReads']==detail_reads, 'detail count differs from launcher result'
    return {'slot':run['slot'],'model':model,'skill_injected':True,'pending':run['pending'],
            'finished':run['finished'],'ending':run.get('ending'),'terminal_error_code':terminal_error,
            'compacted_display_results':compacted_results,'telemetry_recovered_from_originals':recovered_telemetry,
            'recovered_clipped_actions':recovered_clipped_actions,
            'lookups':sum(e['type']=='tool/result' and blocks.get(e['data']['message']['toolCallId'],('',''))[0]==PREFIX+'lookup' for e in events) if recovered_telemetry else run['lookups'],
            'observations':sum(e['type']=='tool/result' and blocks.get(e['data']['message']['toolCallId'],('',''))[0]==PREFIX+'observe' for e in events) if recovered_telemetry else run['observations'],
            'retrieval_audit':retrieval_audit.summary(),
            'observation_detail_reads':detail_reads,
            'follow_up_observations':embedded_observations,'follow_up_tickets_used':len(used_embedded_ids),
            'occlusion_checks':{'observed_single_buttons':len(obscured_quotes),
                'observed_single_options':sum(any(o['kind']==kind for o in snap['options']) for snap,kind in obscured_quotes),
                'verified_single_trades':sum(r.get('single_trade_under_occlusion') is True for r in checked)},
            'strip_checks':{'verified_consumed':len(strip_evidence),
                'used_without_customer':sum(not row['visit_ref'] for _,_,_,row in strip_evidence),
                'used_on_seller_goods':sum(row['strip_target_is_seller_goods'] for _,_,_,row in strip_evidence),
                'memory_confirmed_after_result_close':sum(row['memory_seen_after_result_closed'] for _,_,_,row in strip_evidence),
                'memory_confirmed_after_kit_close':sum(row['memory_seen_after_kit_closed'] for _,_,_,row in strip_evidence),
                'memory_confirmed_on_later_day':sum(row['memory_seen_on_later_day'] for _,_,_,row in strip_evidence)},
            'cli_preview_actions_recovered':journal_recoveries,'cli_preview_omissions':run.get('previewOmissions',0),
            'actions_by_kind':dict(Counter(r['action'] for r in checked)),
            'nonverified_actions':dict(Counter(r.get('code') or r['status'] for r in journal_actions if r['status']!='verified')),
            'night':after_night,'nights':nights,'authorized_days':days,'supplier_lots':list(supplier_lots.values()),'actions':checked,
            'supplier_quote_coverage':supplier_quote_coverage(observations.values(),checked),
            'supplier_review_checks':supplier_review_checks(checked,observations),
            'guest_discoveries':guest_discoveries(observations,checked),
            'supplier_water_cycles':supplier_water_cycles(checked,observations),
            'hydra_sales':hydra_sales(checked),
            'showcase_checks':showcase_checks(observations.values(),checked),
            'opening_plan_checks':opening_plan_checks(checked),
            'unmeasured_high_grade_purchases':unmeasured_high_grade_purchases(checked),
            'negotiation_checks':negotiation_checks(checked,list(observations.values())),
            'trade_account':trade_account(checked),
            'printed_stock_cycles':printed_stock_cycles(checked),
            'infrastructure_checks':[{k:r[k] for k in ('day','action','infrastructure','device_night_evidence') if k in r}
                                     for r in checked if 'infrastructure' in r or 'device_night_evidence' in r],
            'decision_coverage':coverage,'timeline':timeline,'guard_rejections':guard_records,
            'no_dispatch':not_executed,'unknown_or_unlinked':unknown,'tool_errors_by_kind':dict(tool_errors),
            'verified_pre_dispatch_schema_errors':confirmed_pre_dispatch_schema_errors}


def markdown(report):
    def text(value):
        # Model/game text is data, not Markdown, HTML, links or instructions.
        return re.sub(r'([\\`*_{}\[\]<>|#!])',r'\\\1',' '.join(str(value).split())) if value is not None else '无'

    coverage=report['decision_coverage']
    account=report['trade_account']
    lines=[f"# 水商测试档 {report['slot']} · 决策复盘",'',
           '模型：'+text(report['model']['provider']+' / '+report['model']['model']),
           f"已核实动作的摘要：{coverage['verified_with_summary']}/{coverage['verified_total']}；"
           f"未执行：{len(report['no_dispatch'])}；未知或未对上：{len(report['unknown_or_unlinked'])}。",'',
           '这里只记录模型主动填写的公开决策摘要；原版现场和回执单列，不代表赞同模型判断。',
           '标签／颜色不是试纸测量，估值不是报价；历史单价不是当前单价。','',
           f"采购支出：{account['paid_for_inventory']}；销售实收：{account['sales_received']}；"
           f"单件未匹配到转售的采购占款：{account['cash_tied_in_purchases_not_resold']}；"
           f"仍有余货的整批尚未回款：{account['whole_lot_cash_not_yet_recovered']}。",
           ('无可配对的已实现转售毛利。' if account['realized_gross_before_other_costs'] is None else
            f"同件已实现买卖差额：{account['realized_gross_before_other_costs']}（未扣其他直接费用，不是净利润）。"),'',
           ]
    if retrieval:=report.get('retrieval_audit'):
        cited=retrieval['verified_actions_citing_vector_sources']
        lines.extend(['## 主动检索与原版操作', '',
                      f"检索方式：{text(retrieval['modes'])}。向量计算成功 {retrieval['vector_searches']} 次，"
                      f"有向量命中 {retrieval['searches_with_vector_matches']} 次，"
                      f"其中纯语义命中 {retrieval['semantic_searches_with_vector_matches']} 次；"
                      f"引用先前向量命中来源的已核实动作 {len(cited)} 个。", ''])
        if retrieval['errors']:
            lines.extend([f"检索工具错误：{text(retrieval['errors'])}；未计入命中。", ''])
        for row in cited:
            cites='、'.join(f"{text(s['source_id'])}（第 {s['lookup']} 次有效解析的检索回执）" for s in row['sources'])
            lines.append(f"- {text(row['action'])}（{text(row['dispatch_id'])}）：{cites}。")
        if cited:
            lines.extend(['', '引用说明资料用于决策，不等于证明检索提高了利润。'])
        lines.append('')
    if recovered:=report.get('recovered_clipped_actions'):
        lines.extend([f'DSH 截断了 {recovered} 条工具展示；已核对保留片段、遗漏字节数、本地快照及原版请求与回执后恢复复盘。',''])
    if termination:=report.get('terminal_error_code'):
        lines.extend([f"DSH 中断类别：{termination}。此类别不代表游戏回调成功或失败，请看独立审计。",''])
    if occlusion:=report.get('occlusion_checks'):
        lines.extend([f"前柜投影不完整时：看到原版单件按钮的观察 {occlusion['observed_single_buttons']}；"
                      f"成功生成对应指定单件选项的观察 {occlusion['observed_single_options']}；"
                      f"核实成交 {occlusion['verified_single_trades']}。",''])
    if shelf:=report.get('showcase_checks'):
        lines.extend([f"展示柜：原版预检拒绝并隐藏上架选项的不同实例 {shelf['distinct_instances_with_native_blocked_placement']}；"
                      f"已核实上架 {shelf['verified_stock_moves']} 次。",''])
        for row in shelf['same_instance_purchase_display_resale']:
            lines.extend([f"- {text(row['item'])}（{text(row['item_ref'])}）：第 {row['bought_day']} 天付 {row['paid']}，"
                          f"第 {row['displayed_day']} 天陈列，第 {row['sold_day']} 天实收 {row['received']}。"
                          '陈列先于出售，不证明陈列产生了该顾客。',''])
        for row in shelf.get('same_instance_purchase_display_without_sale_receipt',[]):
            lines.extend([f"- {text(row['item'])}（{text(row['item_ref'])}）：付 {row['paid']}，已核实上架，本轮没有同件售出回执。",''])
        for row in (*shelf.get('wholesale_member_display_resale',[]),*shelf.get('wholesale_member_display_without_sale_receipt',[])):
            ending=(f"第 {row['sold_day']} 天实收 {row['received']}" if 'received' in row else '本轮无同件售出回执')
            lines.extend([f"- 批发成员 {text(row['item'])}（{text(row['item_ref'])}）：第 {row['bought_day']} 天整批实付 "
                          f"{row['paid_for_whole_lot']}（不分摊单件），第 {row['displayed_day']} 天上架；{ending}。"
                          '先陈列后成交不证明引来了该客。',''])
    if plans:=report.get('opening_plan_checks'):
        lines.extend(['## 开店前回款安排与后续实际成交',''])
        for row in plans:
            ending=(f"第 {row['sold_day']} 天同件实收 {row['received']}" if row['received'] is not None
                    else '本轮无同件售出回执')
            basis=(f"单件进价 {row['paid']}" if row['paid'] is not None else
                   f"整批进价 {row['paid_for_whole_lot']}，当时整批已回款 {row['cash_already_recovered']}（未分摊到单件）")
            lines.append(f"- 第 {row['day']} 天，{text(row['item'])}（{text(row['item_ref'])}）{basis}："
                         f"主推 {text(row['priority_category'])}，{text(row['timing'])}；{ending}。")
        lines.append('')
    if strip:=report.get('strip_checks'):
        lines.extend([f"试纸原版确认用量：{strip['verified_consumed']}；"
                      f"无顾客时用纸：{strip.get('used_without_customer','–')}，测卖家货：{strip.get('used_on_seller_goods','–')}；"
                      f"关闭结果后核对同批历史：{strip['memory_confirmed_after_result_close']}；"
                      f"关盒后仍核对到：{strip['memory_confirmed_after_kit_close']}；跨天仍核对到：{strip.get('memory_confirmed_on_later_day',0)}。",''])
    if flagged:=report.get('unmeasured_high_grade_purchases'):
        lines.extend(['## 高档标签但未见同批实测的单件进货','',
                      '留给人工复盘：这些回执证明买入，不证明实物不合格或已付溢价。',''])
        for row in flagged:
            lines.append(f"- 第 {row['day']} 天 · {text(row['item_ref'])}：标{row['declared_grade']}，实付 {row['price']}。")
        lines.append('')
    if checks:=report.get('negotiation_checks'):
        lines.extend(['## 当客分装与付款前验货',''])
        for r in checks['budget_refusals']:
            lines.append(f"- {text(r['visit_ref'])}：原版拒绝 {text(r['item_ref'])} 的预算不符报价，"
                         f"面板总计 {r['displayed_total']}，明示预算 {r['customer_budget']}；不是可成交价。")
        for r in checks['same_visit_split_sales']:
            lines.append(f"- {text(r['visit_ref'])}：从 {text(r['source_ref'])} 分装 {r['transferred_ml']} mL 到空瓶 {text(r['target_ref'])}；"
                         f"{'原瓶净化后' if r['purified_before_sale'] else ''}同访次实收 {r['target_sale']}。")
        if not checks['over_budget_splits']:
            lines.append('- 未见「原件面板金额超过明示预算 → 同访次从该件分装至空瓶」的完整证据。')
        for r in checks['over_budget_splits']:
            lines.append(f"- {text(r['visit_ref'])}：原件 {text(r['source_ref'])} 面板金额 {r['source_quote']}（{'拒售时的总计' if r['source_price_kind']=='native_refused_single_item_panel_total' else '单件报价'}）、预算 {r['budget_at_source_quote']}；"
                         f"向 {text(r['target_ref'])} 分装 {r['transferred_ml']} mL；同访次新瓶实收 {text(r['target_sale'])}。")
        for r in checks.get('buyer_strips',[]):
            lines.append(f"- 买客在场时测 {text(r['item_ref'])}：检测前原版单价 {text(r['quoted_before_strip'])}；"
                         f"同访次同件售出实收 {text(r['later_sale'])}。")
        if not checks['seller_strips']:
            lines.append('- 未见仍归卖家所有的柜台水样消耗原版试纸。')
        for r in checks['seller_strips']:
            outcome='后来买入' if r['later_purchase'] else '本访次未买' if r['visit_ended'] else '无后续成交回执'
            lines.append(f"- {text(r['visit_ref'])} · {text(r['item_ref'])}：付款前仍为卖家货；"
                         f"检测前所见原版单价 {text(r['quoted_before_strip'])}；"
                         f"读数 {text(r['tested'])} {text(r['purity_display'])}；{outcome}。")
        lines.append('')
    if infra:=report.get('infrastructure_checks'):
        lines.extend(['## 设备、补货及付款原版回执',''])
        for check in infra:
            if effect:=check.get('infrastructure'):
                lines.append(f"- 第 {text(check.get('day'))} 天 · {text(check['action'])}：{text(effect)}。")
            for device in check.get('device_night_evidence',[]):
                lines.append(f"- 原版过夜观察：{text(device)}。无水量或质量读数不判定净化/出水成功，机内余额不计钱包。")
        for chain in report.get('printed_stock_cycles',[]):
            lines.append(f"- 同一打印品 {text(chain['product_ref'])}：{text(chain['capacity_ml'])} mL，"
                         f"取回：{'已核验' if chain['took_same_instance'] else '未核验'}；零售实收 {text(chain['cash_from_same_instance'])}（不是净利润）。")
        lines.append('')
    if report.get('nights'):
        lines.extend(['## 每晚核账',''])
        for night in report['nights']:
            lines.append(f"- 第 {night['day']-1} 天 → 第 {night['day']} 天：原版所选项目总额 {night.get('price','–')}，次晨现金 {night['cash']}，未解释差额 {night['unexplained_cash_delta']}；"
                         f"次晨报告确认清理：{'是' if night.get('cleanup_reported') else '未确认'}；"
                         f"实际启用保险：{'是' if 'INSURANCE_SERVICE' in night.get('selected_services',[]) else '否'}。")
            if previous:=night.get('opening_protection_before'):
                lines.append(f"  - 本次结算前有同日原版晨报：开张防盗保护还剩 {previous['remaining_nights']} 晚。")
        lines.append('')
    if discoveries:=report.get('guest_discoveries'):
        lines.extend(['## 来客信息何时可见',''])
        for visit in discoveries:
            before,after=visit['before'],visit['after']
            after_budget=(str(after['current_native_budget']) if after['current_native_budget'] is not None else '原版未显示') if after else '未见稳定面板'
            lines.append(f"- {text(visit['customer'])} · {text(visit['visit_ref'])} · {text(before['visible_intent'])}："
                         f"初次依据 {text(visit['observation_before'])}；稳定面板 {text(visit['observation_after'])}；"
                         f"明示预算 {after_budget}；可见卖家货 {len(after['visible_seller_goods']) if after else '未核实'} 件。")
        lines.append('')
    if coverage:=report.get('supplier_quote_coverage'):
        lines.extend(['## 卖家逐件询价覆盖', '', '只算原版单件报价；整批总计不算该件已询价。', ''])
        for row in coverage:
            purchased=(f"单件实付 {row['buy_one']}" if row['buy_one'] is not None else
                       '随整批买入' if row['bought_in_lot'] else '未买')
            lines.append(f"- 第 {row['day']} 天 · {text(row['customer'])} · {text(row['label'])} ({text(row['item_ref'])})："
                         f"{text(row['native_quotes']) if row['native_quotes'] else '未询得单件价'}；{purchased}。")
        visits={r['visit_ref']:r['visit_panel_wholesale_totals'] for r in coverage if r.get('visit_panel_wholesale_totals')}
        for visit, totals in visits.items():
            lines.append(f"- 访次 {text(visit)} 的原版面板批发价：{text(totals)}（不是任何一件的报价，也不代表成交）。")
        lines.append('')
    if treatments:=report.get('hydra_sales'):
        lines.extend(['## 便携净化与同件销售（含自有原料）',''])
        for row in treatments:
            lines.append(f"- {text(row['item_ref'])} · 加工前标签 {text(row['input_label_only'])} · "
                         f"处理 {row['volume_ml']} mL，耗 {row['durability_used']} 耐久；之后同件实收 "
                         f"{text(row['same_item_sale'])}。净化回执不证明纯度。")
        lines.append('')
    if cycles:=report.get('supplier_water_cycles'):
        lines.extend(['## 买入水的同件加工与回款',''])
        for row in cycles:
            paid=(f"单瓶实付 {row['individual_paid']}" if row['individual_paid'] is not None else
                  f"整批实付 {row['lot_paid']}，不摊单件成本")
            wear=sum(x['durability_used'] for x in row['purified'])
            lines.append(f"- {text(row['item_ref'])} · 买前标签 {text(row['original_label'])} · {row['volume_ml']} mL："
                         f"{paid}；海德拉耐久 {wear} 点（不是纯度读数）；同件实收 {text(row['sold'])}；"
                         f"中止追溯的操作 {text(row['contents_changed_by'])}。")
        lines.append('')
    lines.extend(['## 卖水货品',''])
    if review:=report.get('supplier_review_checks'):
        lines.extend([f"送客时有同票据事实的逐件判断 {review['matched_current_ticket_evidence']}；"
                      f"未询价、确实引用了非报价证据 {review['price_independent_without_single_quote']}；"
                      f"历史仅有文字分类 {review['legacy_notes_without_bound_evidence']}。",''])
    for lot in report['supplier_lots']:
        lines.append(f"- {text(lot['item_ref'])} · {text(lot['item'])} · {text(lot['declared_label'])} · "
                     f"外观：{text(lot['appearance'])}；原版单价：{text(lot['native_quotes'] or None)}；"
                     f"{'已买' if lot['bought'] else '未买'}。")
        if lot.get('visible_tooltip'):
            lines.append(f"  - 原版提示（不是报价）：{text(lot['visible_tooltip'])}")
        for note in lot.get('deferred',[]):
            lines.append(f"  - 模型记载（{text(note['action'])}）：{text(note['model_reason'])}；"
                         f"同访次先前实价：{text(note['prior_same_visit_offer'])}。"
                         + (f" 依据分类：{text(note['water_basis'])}。" if note.get('water_basis') else ''))
        if not lot.get('deferred') and not lot['bought']:
            lines.append('  - 缺少该件的放弃摘要；不要从估值或其他商品推断拒绝原因。')
    lines.extend(['','## 按操作查证',''])
    for row in report['timeline']:
        lines.extend([f"### 模型步 {row['model_step']} · {text(row.get('action') or row.get('code'))}",
                      f"- 结果：{text(row['status'])}；观察：{text(row.get('observation_id'))}；选项：{text(row.get('option_id'))}；"
                      f"原版回执：{text(row.get('native_receipt_id'))}。"])
        if discovery:=row.get('guest_discovery'):
            before,after=discovery['before'],discovery['after']
            lines.append(f"- 交谈前（{text(discovery['observation_before'])}）：原版意图 {text(before['visible_intent'])}，"
                         f"预算 {('尚未显示' if before['current_native_budget'] is None else before['current_native_budget'])}。")
            if after:
                goods='、'.join(text(item['label']) for item in after['visible_seller_goods']) or '未看到卖家货'
                speech=' / '.join(text(q) for q in discovery['visible_speech']) or '无明确可见话术'
                budget=after['current_native_budget'] if after['current_native_budget'] is not None else '面板无明确预算'
                lines.append(f"- 交谈后（{text(discovery['observation_after'])}）：{speech}；原版预算 {budget}；{goods}。")
            else:
                lines.append('- 交谈后尚未记录到本访次的稳定议价面板；不推断货品或预算。')
        if row.get('single_trade_under_occlusion'):
            lines.append('- 前柜投影视野不完整；已用原版单件按钮、唯一后柜货和该件报价核验。')
        if sample:=row.get('water_strip_sample'):
            lines.append(f"- 原版一次性试纸：{text(sample['tested'])}，{text(sample['purity_display'])}；"
                         f"{text(sample['labelled'])}；用量 {row['strips_used']} 张。")
            lines.append(f"- 未用试纸可见张数：{row['fresh_strips_before']} → {text(row['fresh_strips_after'])}；"
                         f"关面板后同批历史：{'有' if row['memory_seen_after_result_closed'] else '未核实'}；"
                         f"关盒后：{'有' if row['memory_seen_after_kit_closed'] else '未核实'}。")
        if 'visible_notice' in row:
            lines.append(f"- 已核验原版提示关闭：{text(row['visible_notice'])}")
        if 'ticket_consumed_at_step' in row:
            lines.append(f"- 未执行原因：这张观察票据已由模型步 {row['ticket_consumed_at_step']} 的操作使用；需要重新观察。")
        decision=row.get('decision')
        if decision:
            note,seen=decision['model_summary'],decision['observed']
            lines.extend([f"- 模型理由：{text(note['reason'])}",f"- 备选：{text(note['alternative'])}",
                          f"- 未核实：{text(note['uncertainty'])}；实际已查来源：{text(note['source_ids'] or None)}。",
                          f"- 现场：现金 {text(seen['cash'])}，来客 {text(seen['customer']['customer_name'])}，"
                          f"所选项价格 {text(seen['selected'].get('price'))}。"])
            if opening:=decision.get('opening_context'):
                lines.append(f"- 开店前原版预览状态：{text(opening['forecast_state'])}；展示物："
                             +', '.join(text(i['label']) for i in opening['showcase_items'])+'。')
                if plan:=decision.get('opening_plan'):
                    lines.append(f"- 主陈列 {text(plan['priority_category'])}；待回款实例 {text(plan['item_ref'])}，"
                                 f"安排 {text(plan['timing'])}，目标日 {text(plan['target_day'])}：{text(plan['condition'])}。"
                                 "仅记计划，不计售出。")
            item=seen['item']
            if item:
                lines.append(f"- 所选货品：{text(item['item_ref'])}，当前实价 {text(item['native_offer'])}，"
                             f"标签 {text(item['declared_grade'])}，外观 {text(item['appearance'])}，"
                             f"同批历史测量：{'有' if item['same_batch_sample_available'] else '无'}。")
                if 'price_evidence' in item:
                    price=item['price_evidence']
                    lines.append(f"- 报价状态：{text(price['state'])}；本客最近看到的原版单价："
                                 f"{text(price['last_seen_same_visit_price'])}。")
                if 'verified_purchase_cost' in item:
                    lines.append(f"- 本件核验采购成本：{text(item['verified_purchase_cost'])}；"
                                 f"当前报价减采购成本：{text(item.get('quoted_less_purchase_cost'))}（未扣其他成本）。")
            for skip in note['deferred_items']:
                v=skip['visible']
                lines.append(f"- 未选 {text(v['label'])}（{text(v['item_ref'])}）：模型判断：{text(skip['model_reason'])}。")
                facts=v.get('visible_trade_evidence',{})
                reading=facts.get('same_batch_reading')
                if proof:=skip.get('review_evidence'):
                    lines.append(f"  - 本票据核验引用：{text(proof)}；拒绝是否取决于价格：{text(skip['depends_on_price'])}。")
                lines.append(f"  - 原版证据：{text(v.get('price_evidence',{}).get('state'))}；"
                             f"当前单价 {text(v['native_offer'])}；同访次历史单价 {text(skip['prior_same_visit_offer'])}；"
                             f"提示估值（非报价）{text(facts.get('tooltip_estimated_value'))}；"
                             f"同批实测 {'可复用' if v['same_batch_sample_available'] else '不可用'}"
                             f"{('，'+text(reading)) if reading else ''}。")
        elif row['status']=='verified':
            lines.append('- 此历史动作无新版决策摘要。')
        if capital:=row.get('working_capital_before'):
            lines.append(f"- 操作前已核验但未转售采购：{capital['verified_unsold_items']} 件，"
                         f"历史占款 {capital['cash_tied_in_verified_purchases']}。")
        if 'cash_after' in row or 'cash' in row:
            lines.append(f"- 原版核实动作后现金：{text(row.get('cash_after',row.get('cash')))}。")
        lines.append('')
    return '\n'.join(lines)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('work',type=Path)
    p.add_argument('--protected-saves',type=Path)
    p.add_argument('--summary',type=Path)
    p.add_argument('--markdown',type=Path)
    args=p.parse_args()
    out=summarize(args.work)
    if args.protected_saves:
        out['protected_saves']={Path(s['Path']).name:hashlib.sha256(Path(s['Path']).read_bytes()).hexdigest()==s['Hash'].lower()
                                for s in read(args.protected_saves)}
        assert all(out['protected_saves'].values()), 'one or more protected saves changed'
    if args.summary:
        with args.summary.open('x',encoding='utf-8') as f:
            json.dump(out,f,ensure_ascii=False,indent=2)
    if args.markdown:
        with args.markdown.open('x',encoding='utf-8') as f:
            f.write(markdown(out))
    compact={k:v for k,v in out.items() if k not in ('actions','timeline','no_dispatch','guard_rejections','supplier_lots','supplier_quote_coverage','nights')}
    compact['retrieval_audit']={k:v for k,v in out['retrieval_audit'].items() if k not in ('results','verified_actions_citing_vector_sources')}
    compact['retrieval_audit']['verified_actions_citing_vector_sources']=len(out['retrieval_audit']['verified_actions_citing_vector_sources'])
    compact['night_balances']=[{'day':r['day'],'cash':r['cash']} for r in out['nights']]
    print(json.dumps(compact,ensure_ascii=False,indent=2))


if __name__=='__main__':
    main()
