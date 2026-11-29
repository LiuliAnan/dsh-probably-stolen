"""Replay scoped native customer evidence for a completed or paused water test; no game calls."""
import argparse
import json
from pathlib import Path
import re

from pawnshop_mcp.retail import buyer_budget
from pawnshop_mcp.water_customers import assessment


FILES = re.compile(r'([0-9]{5,})-(.+)\.json')
DAYS = re.compile(r'day-([1-9][0-9]*)')
READ = {'read-trade.inspect','read-state.query','dispatch-intent','dispatch-receipt','dispatch-effect',
        'water-customer-bottles','water-customer-assessment','water-customer-outcome','water-sale-verified',
        'water-vendor-purchase-verified','water-staple-buy-verified','water-staple-sell-verified','result'}


def load(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def replay_day(folder, day, scope):
    people, requests, actions = {}, {}, {}
    current = None
    result = None
    for path in sorted(folder.iterdir(),key=lambda p:p.name):
        f = FILES.fullmatch(path.name)
        if not f or f[2] not in READ:
            continue
        name = f[2]
        data = load(path)
        if name in {'read-trade.inspect','read-state.query'}:
            if data.get('session_id')!=scope['session_id'] or data.get('status')!='completed':
                continue
            v = data.get('data') or {}
            if name=='read-state.query':
                if v.get('resource')=='actions' and v.get('session_id')==scope['session_id'] and v.get('complete') is True:
                    actions = {(v.get('state_version'),a['id']):a.get('label') for a in v.get('data',[])}
                continue
            now = v.get('customer_id')
            if current!=now and current:
                people[current]['departures'].append(path.name)
            current = now
            if not current:
                continue
            row = people.setdefault(current,{'customer_id':current,'first':path.name,'last':None,'speech':{},
                'name':None,'intent':None,'header':None,'negotiation_texts':[],'buyer_panel':None,'budgets':[],'cash_seen':[], 'front_goods':{},
                'departures':[],'actions':[],'transactions':[],'bottle_checks':[],'recorded_decisions':[]})
            row['last'] = path.name
            for key in ('customer_name','intent','header'):
                if v.get(key):
                    row['name' if key=='customer_name' else key]=v[key]
            for said in v.get('observed_customer_speech') or []:
                row['speech'].setdefault(said,path.name)
            cash = v.get('cash')
            if type(cash) is int and cash not in row['cash_seen']:
                row['cash_seen'].append(cash)
            if v.get('negotiation_texts'):
                row['negotiation_texts'] = v['negotiation_texts']
            budget = buyer_budget(v.get('negotiation_texts') or [])
            if budget is not None:
                row['buyer_panel'] = {'header':v.get('header'),'negotiation_texts':v['negotiation_texts']}
                if budget not in row['budgets']:
                    row['budgets'].append(budget)
            for g in v.get('goods') or []:
                if g.get('side')=='front' and g.get('owned') is False and g.get('item_id'):
                    row['front_goods'][g['item_id']] = {'label':g.get('label'),'count':g.get('count'),'source':path.name}
        elif name=='dispatch-intent' and data.get('identity')==scope:
            args = data.get('args',{})
            explicit = args.get('customer_id')
            who = explicit if explicit and explicit==current else (current if not explicit else None)
            if who and who in people:
                op = data.get('operation')
                label = actions.get((args.get('expected_state_version'),args.get('action_id')))
                req = data['request_id']
                action = {'request_id':req,'operation':op,'action':args.get('action'),'label':label,
                          'intent_file':path.name,'receipt_file':None,'effect_file':None,'verified':False}
                requests[req]=action
                people[who]['actions'].append(action)
        elif name in {'dispatch-receipt','dispatch-effect'}:
            x = requests.get(data.get('request_id'))
            if not x or x['operation']!=data.get('operation'):
                continue
            if name=='dispatch-receipt' and data.get('session_id')==scope['session_id']:
                x.update(receipt_file=path.name,receipt_status=data.get('status'))
            if (name=='dispatch-effect' and data.get('observed') is True and x.get('receipt_status') in {'completed','invoked'}):
                x.update(effect_file=path.name,verified=True)
        elif name=='water-customer-bottles' and data.get('customer_id') in people:
            people[data['customer_id']]['bottle_checks'].append({'source':path.name,**data})
        elif name in {'water-customer-assessment','water-customer-outcome'} and data.get('customer_id') in people:
            people[data['customer_id']]['recorded_decisions'].append({'source':path.name,**data})
        elif name in {'water-sale-verified','water-vendor-purchase-verified','water-staple-buy-verified','water-staple-sell-verified'}:
            tx = data.get('transaction') or {}
            if tx.get('verified') is True and tx.get('customer_id') in people:
                people[tx['customer_id']]['transactions'].append({'source':path.name,**tx})
        elif name=='result':
            result = data
            ledger = data.get('ledger') or {}
            rent = [tx for tx in ledger.get('transactions',[]) if tx.get('mode')=='rent_payment'
                    and tx.get('day')==day and tx.get('verified') is True]
            landlord = [p for p in people.values() if p['intent']=='RENT' and
                         any(a['verified'] and (a['label'] or '').startswith('[支付租金') for a in p['actions'])]
            if len(rent)==len(landlord)==1:
                landlord[0]['transactions'].append({'source':path.name,**rent[0]})
    for person in people.values():
        person['analysis'] = assessment({'customer_id':person['customer_id'],'customer_name':person['name'],
            'intent':person['intent'],'header':person['header'],'observed_customer_speech':list(person['speech']),
            'negotiation_texts':person['negotiation_texts']} | (person['buyer_panel'] or {}))
        if person['analysis']['kind'] not in {'water_buyer','rent'} and not person['speech']:
            person['analysis']['confidence_note'] = '当前客人原话未绑定；不得用全场对话历史补成确定需求。'
    return {'day':day,'shift_status':(result or {}).get('status'),'visits':list(people.values())}


def coverage(days):
    visits = [p for day in days for p in day['visits']]
    plans = [(p,[d for d in p['recorded_decisions'] if d.get('operation')]) for p in visits]
    dual = [(p,d) for p,d in plans if p['intent']=='SELLNBUY']
    return {'visits':len(visits),'visits_with_recorded_decision':sum(bool(d) for _,d in plans),
            'visits_with_observed_departure':sum(bool(p['departures']) for p in visits),
            'dual_direction_visits':len(dual),
            'dual_visits_with_both_directions_recorded':sum({'customer_buys','customer_sells'} <=
                                                            {d.get('direction') for d in decisions}
                                                            for _,decisions in dual),
            'missing_decision_ids':[p['customer_id'] for p,d in plans if not d]}



def replay(root):
    scope = load(root/'00001-water-test-scope.json')['scope']
    selected = [(int(m[1]),d) for d in root.iterdir() if d.is_dir() and (m:=DAYS.fullmatch(d.name))]
    days = [replay_day(d,i,scope) for i,d in sorted(selected)]
    return {'identity':scope,'origin':'replay_of_native_audit_not_new_gameplay','coverage':coverage(days),'days':days}


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__); ap.add_argument('run',type=Path)
    print(json.dumps(replay(ap.parse_args().run),ensure_ascii=False,indent=2))
