"""Summarize native day evidence for two or more explicitly named QA journals.

Read-only. No receipt replay, no inferred sale, no connection to the game.
"""
from argparse import ArgumentParser
from collections import Counter
import json
import sys
from pathlib import Path


def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def matches_trade(t, *, mode, ident, price, day):
    return (t.get('verified') is True and t.get('mode')==mode and t.get('price')==price and t.get('day')==day
            and t.get('cash_after',0)-t.get('cash_before',0)==(price if mode=='sell' else -price)
            and len(t.get('goods',[]))==1 and t['goods'][0].get('item_id')==ident)


def summarize(root):
    permit=read(root/'permit.json')
    assert permit['name'].startswith('APIbridge-test-DSH-')
    previous = None
    verified = 0
    held_basic = {}
    verified_rents = 0
    acquired_cells = {}
    installed_cells = set()
    powered_lineage = {}
    for folder in sorted(root.glob('day-*'),key=lambda p:int(p.name.split('-')[1])):
        day=int(folder.name.split('-')[1])
        if day!=verified+1:
            raise ValueError(f'missing journal for D{verified+1}: {root}')
        r=folder/'result.json'
        if not r.is_file():
            print(f"{permit['scope']['slot_id']} D{day}: no final receipt",file=sys.stderr)
            return verified
        data=read(r)
        if data['status']!='shift_verified':
            intents=len(list(folder.glob('*-dispatch-intent.json')))
            print(f"{permit['scope']['slot_id']} D{day}: {data['status']} ({data.get('reason')}); {intents} dispatched intents",file=sys.stderr)
            return verified
        assert data['day_before']==day and data['day_after']==day+1
        assert data['ledger']['actual_cash']==data['cash_after']
        assert data['ledger']['unexplained_cash_delta']==0
        receipt_files=sorted(folder.glob('*-dispatch-receipt.json'))
        replies=[read(p) for p in receipt_files]
        req=[r.get('data') or {} for r in replies]
        watch_rows=[read(p) for p in sorted(folder.glob('*-keeper-watch.json'))]
        if watch_rows:
            assert data['plan']['pace']=='watch' and all(x['day']==day for x in watch_rows)
            assert len({x['ends_at_ms'] for x in watch_rows})==len(watch_rows)
            assert all(x['phase'] in ('ready','before_dismiss') for x in watch_rows)
            watch_files=sorted(folder.glob('*-keeper-watch.json'))
            for path,watch in zip(watch_files,watch_rows):
                if watch['phase']!='before_dismiss':
                    continue
                sent=next(rp for rp in receipt_files if rp.name>path.name)
                r=read(sent)
                assert r['operation']=='shop.control' and r['request']['args'].get('action')=='dismiss'
                assert r['finished_at_ms']>=watch['ends_at_ms']-100
        wild_rows=[x for x in data['upgrade_events'] if x['event']=='wild_intro_network_closed_no_purchase']
        assert len(wild_rows)<=1
        if wild_rows:
            w=wild_rows[0]
            assert w['day']==day and w['cash_after']==w['cash_before'] and len([r for r in replies
                        if r['operation']=='network.close' and r['status']=='completed' and r['data'].get('closed') is True])==1
            assert not any(r['operation']=='network.purchase' for r in replies)
        quote_returns=[]
        for event in sorted(folder.glob('*-water-quote-return-verified.json')):
            row=read(event)
            reply=next(reply for path,reply in reversed(list(zip(receipt_files,replies))) if path.name<event.name)
            moved=reply['data']
            assert row['day']==day and row['destination']=='stock' and reply['operation']=='items.move'
            assert reply['status']=='completed' and moved['verified'] and moved['moved']==1
            assert row['item_id']==moved['item_id']==moved['result_item_id']
            assert moved['destination_after'].get(row['item_id'])==1
            quote_returns.append(row)
        sales=data['realized_water_sales']
        rotated=0
        for sale in sales:
            assert any(matches_trade(t,mode='sell',ident=sale['item_id'],price=sale['native_receipt_price'],day=day) for t in req)
            if economy:=sale.get('economics'):
                assert economy['allowed'] and sale['native_receipt_price']>=economy['minimum_quote']
                assert sale['native_receipt_price']-economy['direct_cost_estimate']==economy['contribution_estimate']
                if economy.get('floor_mode')=='basic_aged_rotation':
                    rotated+=1
                    assert sale['grade']=='基础水' and len(held_basic.get(sale['item_id'],set()))>=2
        assert rotated<=1
        ledger=data['ledger']
        raw_buys=[read(f) for f in folder.glob('*-water-vendor-purchase-verified.json')]
        for lot in raw_buys:
            if lot.get('origin')=='paid_raw_bottle':
                assert any(matches_trade(t,mode='buy',ident=lot['item_id'],price=lot['purchase_price'],day=day) for t in req)
        staples=data.get('staples') or {}
        for lot in staples.get('paid_resales',[]):
            for mode,price_key,day_key in [('buy','paid','buy_day'),('sell','received','sell_day')]:
                assert any(matches_trade(t,mode=mode,ident=lot['item_id'],price=lot[price_key],day=lot[day_key]) for t in ledger['transactions'])
            assert lot['margin']==lot['received']-lot['paid']
        strips=len(list(folder.glob('*-water-strip.json')))
        if 'water_strips_used' in data:assert data['water_strips_used']==strips
        scanner_reads=[read(f) for f in sorted(folder.glob('*-water-aquascan.json'))]
        if 'water_aquascan_reads' in data:
            assert data['water_aquascan_reads']==len(scanner_reads)
        assert all(row['method']=='aquascan' and row['source']=='active_native_water_scanner_UI'
                   and row['current_measurement'] is True and row['item_id'] and row['tool_item_id']
                   and type(row['scan_sequence']) is int and row['scan_sequence']>0 for row in scanner_reads)
        assert len({(row['tool_item_id'],row['item_id'],row['scan_sequence']) for row in scanner_reads})==len(scanner_reads)
        decisions=[read(f) for f in sorted(folder.glob('*-keeper-guest-decision.json'))]
        skipped_sizes={}
        for decision in decisions:
            if decision.get('decision')!='skip_unaffordable_sizes':
                continue
            budget=decision['budget']
            assert type(budget) is int and budget>0
            assert decision['reason']=='water_budget_below_even_optimistic_floor' and decision['excluded_lots']
            for row in decision['excluded_lots']:
                assert row['minimum_optimistic_quote']>budget
                # A two-sale visit may log the same excluded size again with the updated budget.
                key=(decision['customer_id'],row['item_id'])
                skipped_sizes.setdefault(key,{'guest':decision.get('name'),'budget':budget,**row})
        rejected_water=[{'guest':d.get('name'),'quote':d.get('quote'),'minimum':d.get('economics',{}).get('minimum_quote'),
                         'reason':d.get('reason')} for d in decisions if d.get('decision')=='try_different_bottle']
        raw_reasons=Counter(d['reason'] for d in decisions if d.get('decision')=='decline_raw')
        for d in decisions:
            if d.get('decision')=='try_different_bottle' and day in d.get('profitable_basic_hold_days',[]):
                held_basic.setdefault(d['item_id'],set()).add(day)
        assessments=[read(f) for f in sorted(folder.glob('*-water-customer-assessment.json'))]
        compatible_panel_sales=[]
        for row in assessments:
            if row.get('operation')!='sale_verified' or row.get('restrictions')!=['拒绝违禁品']:
                continue
            assert any(matches_trade(t,mode='sell',ident=row['item_id'],price=row['quote'],day=day)
                       and t.get('customer_id')==row['customer_id'] for t in req)
            compatible_panel_sales.append({'customer':row['customer_name'],'item_id':row['item_id'],
                                           'native_price':row['quote'],'grade_floor':row['minimum_grade']})
        rent_rows=[t for t in ledger['transactions'] if t.get('mode')=='rent_payment' and t.get('day')==day]
        rent_today=sum(t['price'] for t in rent_rows)
        assert all(t.get('verified') is True and t['cash_before']-t['cash_after']==t['price'] for t in rent_rows)
        assert ledger['rent_cost']-((previous or {}).get('ledger') or {}).get('rent_cost',0)==rent_today
        for_rental_expansion=(data.get('plan') or {}).get('day_limit',0)>=14
        if for_rental_expansion and day in (7,14):
            assert len(rent_rows)==1 and rent_today>0
        verified_rents+=len(rent_rows)
        afterhours=data.get('afterhours')
        if afterhours:
            assert afterhours['day']==day and afterhours['location']=='dr_jackson' and afterhours['visits_used']==1
            if purchase:=afterhours.get('purchase'):
                assert purchase in req and purchase in ledger['transactions']
                device=afterhours.get('purchase_target','scanner')
                assert device in ('cell','scanner') and 0<purchase['price']<=afterhours[device+'_cap']
                assert any(x['event']==f'jackson_{device}_delivered' and x['item_id']==purchase['goods'][0]['item_id']
                           and (device!='cell' or x['energy_kj']>=8) for x in data['upgrade_events'])
        vending=data.get('vending_events',[])
        for event in vending:
            assert event['day']==day and event['machine_id']
            if collection:=event.get('collection'):
                assert collection in req and collection['verified'] and collection['cash_stored_after']==0
                assert collection['cash_after']-collection['cash_before']==collection['collected']>0
                assert any(row['item_id']==event['machine_id'] and row['day']==day and
                           row['collected']==collection['collected'] for row in ledger['vending_collections'])
            if event.get('item_id'):
                j=(previous or {}).get('vending_job')
                assert j and j['item_id']==event['item_id'] and j['loaded_day']==day-1
                assert j['amount_ml']==event['sold_ml']+event['held_for_recheck_ml']
        if for_rental_expansion and day==14:
            assert verified_rents==2
        samples=[x for x in data['upgrade_events'] if x['event']=='overnight_sample_verified']
        for sample in samples:
            task=(previous or {}).get('overnight')
            assert task and sample['item_id']==task['item_id'] and sample['volume_ml']==task['amount_ml']
            assert sample['energy_before_kj']==task['energy_before_kj'] and sample['energy_after_kj']<sample['energy_before_kj']
            assert sample['after']['item_id']==sample['item_id']
        kits=data.get('strip_kit_buys',[])
        assert kits==[read(p) for p in sorted(folder.glob('*-keeper-strip-kit-buy.json'))] and len(kits)<=1
        for k in kits:
            assert k['receipt'] in ledger['transactions'] and k['receipt'] in req
            assert matches_trade(k['receipt'],mode='buy',ident=k['item_id'],price=k['receipt']['price'],day=day)
            cap=(k.get('risk_budget') or {}).get('cap',8)
            assert 0<k['receipt']['price']<=cap<=40 and 0<=k['available_strips_before']<=3
            if 'protected_cash' in k:
                assert k['receipt']['cash_after']>=k['protected_cash']
            assert type(k['new_kit_strips']) is int and k['new_kit_strips']>=0
        kit_reviews=Counter(event['reason'] for guest in data.get('guest_reviews',[]) for event in guest['decisions']
                            if event['decision'] in ('skip_strip_restock','return_strip_kit_to_supplier','strip_kit_buy_verified'))
        kit_returns=[]
        for event_file in sorted(folder.glob('*-keeper-guest-decision.json')):
            event=read(event_file)
            if event.get('decision')!='return_strip_kit_to_supplier':
                continue
            ident=event['item_id']
            def verified_move(reply, side):
                q=reply.get('request',{}).get('args',{})
                move=reply.get('data',{})
                return (reply['operation']=='trade.stage' and reply['status']=='completed' and move.get('verified') is True
                        and q.get('customer_id')==event['customer_id'] and q.get('side','back')==side
                        and move.get('item_id')==ident and move.get('result_item_id')==ident
                        and move['source_after'].get(ident,0)==0 and move['destination_after'].get(ident)==1)
            moved_in=next(reply['data'] for path,reply in reversed(list(zip(receipt_files,replies)))
                          if path.name<event_file.name and verified_move(reply,'back'))
            moved_out=next(reply['data'] for path,reply in zip(receipt_files,replies)
                           if path.name>event_file.name and verified_move(reply,'front'))
            assert moved_in['source_container_id']==moved_out['destination_container_id']
            assert moved_in['destination_container_id']==moved_out['source_container_id']
            kit_returns.append({'item_id':ident,'offer':event.get('offer'),'cap':event['cap'],'reason':event['reason']})
        events=data['upgrade_events']
        delivered=[x for x in events if x['event'] in ('jackson_cell_delivered','daytime_cell_stock_verified')]
        for x in delivered:
            ident=x['item_id']
            assert x['day']==day and x['energy_kj']>=8 and ident not in acquired_cells
            assert any(matches_trade(t,mode='buy',ident=ident,price=x['price'],day=day) for t in req)
            assert any(matches_trade(t,mode='buy',ident=ident,price=x['price'],day=day) for t in ledger['transactions'])
            acquired_cells[ident]=x
        installed_today=[]
        for x in events:
            ident=x.get('battery_id')
            if x['event']!='field_owned_cell_installed' or ident not in acquired_cells:
                continue
            assert any(r['operation']=='items.move' and r['status']=='completed' and (r.get('data') or {}).get('item_id')==ident
                       and (r.get('data') or {}).get('verified') is True for r in replies)
            installed_cells.add(ident); installed_today.append(ident)
        powered_samples=[]
        old=(previous or {}).get('overnight') or {}
        if old.get('battery_id') in installed_cells:
            for sample in samples:
                if sample['item_id']==old['item_id'] and sample['energy_before_kj']==old['energy_before_kj']:
                    spent=sample['energy_before_kj']-sample['energy_after_kj']
                    assert spent>0
                    powered_samples.append({'battery_id':old['battery_id'],'source_id':old['item_id'],'energy_used_kj':spent,
                                            'grade':sample['after']['grade'],'purity':sample['after']['purity'],'ml':sample['volume_ml']})
            sources={(x['source_id'],x['grade']):x for x in powered_samples}
            for x in events:
                if x['event']!='field_packaged_sale_lot':
                    continue
                batch=x['batch']
                if proof:=sources.get((batch['source_id'],batch['product']['grade'])):
                    powered_lineage[batch['final_id']]=proof['battery_id']
        powered_sales=[{'battery_id':powered_lineage[x['item_id']],'price':x['native_receipt_price'],
                        'ml':x['amount_ml'],'grade':x['grade'],
                        'direct_contribution_estimate':(x.get('economics') or {}).get('contribution_estimate')}
                       for x in sales if x['item_id'] in powered_lineage]
        ps=data.get('profit_evidence') or {}
        print(json.dumps({'slot':permit['scope']['slot_id'],'day':day,'status':'shift_verified',
              'sales':sum(t['native_receipt_price'] for t in sales),'vol_ml':sum(t['amount_ml'] for t in sales),
              'package_paid':sum(x['receipt']['price'] for x in data.get('package_buys',[])),
              'strips':strips,'scanner_reads':len(scanner_reads),'size_exclusions':list(skipped_sizes.values()),
              'strip_kit_paid':sum(k['receipt']['price'] for k in kits),
              'strips_acquired':sum(k['new_kit_strips'] for k in kits),'strip_restock_reviews':kit_reviews,'strip_kit_quote_returns':kit_returns,'raw_buys':len(raw_buys),'raw_reasons':raw_reasons,'aged_basic_rotated':rotated,
              'sold_lots':[{'grade':x['grade'],'ml':x['amount_ml'],'price':x['native_receipt_price'],
                            'floor_mode':(x.get('economics') or {}).get('floor_mode')} for x in sales],
              'rejected_water_quotes':rejected_water,'verified_quote_returns':quote_returns,
              'verified_sales_with_ordinary_restriction':compatible_panel_sales,
              'staple_buys':staples.get('purchase_cost'),
              'staple_sales':staples.get('sales_income'),'staple_resales':staples.get('paid_resales'),
              'machine_paid_today':(data['equipment_purchase'] or {}).get('price',0),'cash_after':data['cash_after'],
              'night':data['night_ui_total'],'rent_paid_today':rent_today,'rent_paid_to_date':ps.get('rent_cash_paid'),
              'verified_rent_cycles':verified_rents,'afterhours':afterhours,'vending_events':vending,
              'cell_deliveries':delivered,'purchased_cells_installed':installed_today,
              'purchased_cell_water_samples':powered_samples,'purchased_cell_water_sales':powered_sales,
              'power_forecast':[x for x in events if x['event']=='purifier_power_investment_evaluated'],
              'watch_counts':dict(Counter(w['phase'] for w in watch_rows)),'wild_visit_closed_without_purchase':bool(wild_rows),
              'tested_lots':[{'ml':x['volume_ml'],'purity':x['after']['purity'],'grade':x['after']['grade'],
                             'energy_used_kj':x['energy_before_kj']-x['energy_after_kj']} for x in samples],
              'lot_loaded':data.get('overnight'),'events':[x['event'] for x in data['upgrade_events']],
              'blockers':[x['reason'] for x in data['field_issues']]},ensure_ascii=False))
        previous=data
        verified+=1
    return verified


if __name__=='__main__':
    p=ArgumentParser(description=__doc__)
    p.add_argument('roots',nargs='+',type=Path)
    p.add_argument('--require-through',type=int,choices=range(1,15),help='fail unless every journal through this day is verified')
    args=p.parse_args()
    for root in args.roots:
        verified=summarize(root)
        if args.require_through is not None and verified<args.require_through:
            raise SystemExit(f'{root}: expected through D{args.require_through}, verified only through D{verified}')
