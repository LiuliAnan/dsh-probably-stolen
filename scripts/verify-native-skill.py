"""Check DSH's recorded skill/model provenance against native single-action receipts.

Only emit a redacted summary. The private session may contain live credentials.
"""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path


REPO = Path(__file__).resolve().parents[1]
PREFIX = 'mcp__pawnshop__'


def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def single(folder, suffix):
    file, = folder.glob(f'*-{suffix}.json')
    return read(file)


def skill_injected(events):
    return any(e['type']=='user/message' and e['data'].get('source')==
               {'kind':'skill-invocation','name':'pawnshop','form':'instructions'} for e in events)


def summarize(work):
    run = read(work/'result.json')
    control = work/'control'
    scope = read(control/'permit.json')['scope']
    assert scope==read(control/'new-game'/'00006-confirmed-scope.json') and scope['slot_id']==run['slot']
    assert (control/'STOP.json').exists(), 'still armed or runner not finalized'
    assert (control/'pending').exists() is run['pending'], 'pending state differs from launcher result'
    journal, = (work/'sessions').glob('**/*.jsonl')
    events = [json.loads(line) for line in journal.read_text(encoding='utf-8').splitlines() if line]
    assert events[0]['id']==run['sessionId'] and events[0]['delegationDepth']==0
    model = read(REPO/'reference'/'model-route.json')
    blocks = {}
    for event in events:
        if event['type']!='assistant/message':
            continue
        msg=event['data']['message']
        assert all(msg['source'].get(k)==v for k,v in model.items()), 'unexpected host model route'
        for block in msg['content']:
            if block.get('name') in {PREFIX+n for n in ('lookup','observe','act')}:
                blocks[block['id']]=block['name']
    observations={}
    supplier_lots={}
    checked=[]
    receipts=set()
    for event in events:
        if event['type']!='tool/result':
            continue
        data=event['data']; msg=data['message']; cid=msg['toolCallId']; tool=blocks.get(cid)
        if msg.get('isError') or tool not in (PREFIX+'observe',PREFIX+'act'):
            continue
        try:
            out=json.loads(msg['content'][0]['text'])
        except (IndexError,KeyError,ValueError):
            continue
        if tool==PREFIX+'observe' and out.get('status')=='observed':
            snap=out['snapshot']
            observations[out['observation_id']]=(snap,data['step'])
            if snap['customer'].get('intent') in ('SELL','SELLNBUY'):
                for item in snap.get('counter',[]):
                    look=item.get('water_appearance',{})
                    if item.get('owned') is not False or not item.get('item_ref') or not look.get('available'):
                        continue
                    lot=supplier_lots.setdefault(item['item_ref'],{'item_ref':item['item_ref'],'item':item['label'],
                        'customer':snap['customer']['customer_name'],'declared_label':look.get('declared_label'),
                        'appearance':look.get('assessment'),'native_quotes':[]})
                    quote=item.get('offer')
                    if type(quote) is int and quote not in lot['native_quotes']:
                        lot['native_quotes'].append(quote)
        if tool!=PREFIX+'act' or out.get('status')!='verified':
            continue
        audit = control/'skill-audit'/out['dispatch_id']
        binding = single(audit,'skill-intent')
        native,receipt,effect = (single(audit,name) for name in ('dispatch-intent','dispatch-receipt','dispatch-effect'))
        snap, step = observations[binding['observation_id']]
        opt, = (o for o in snap['options'] if o['option_id']==binding['option_id'])
        assert step<data['step'] and binding['scope']==native['identity']==scope
        assert opt['kind']==out['kind']==single(audit,'skill-outcome')['kind']
        assert native['args']==receipt['request']['args'] and receipt['session_id']==scope['session_id']
        assert native['operation']==receipt['operation']==effect['operation']==out['native_operation']
        assert native['request_id']==receipt['request_id']==effect['request_id']==out['receipt_id']
        assert effect['observed'] is True and out['receipt_id'] not in receipts
        receipts.add(out['receipt_id'])
        # Directly inspect what was visible just before each game action.
        customer=snap['customer']
        if out['kind']=='dismiss_guest':
            assert customer['arrived'] and customer['greeting_started'] and not snap['readiness']['negotiation_open']
            if 'trade_panel_observed' in customer:
                assert customer['trade_panel_observed'] is True
            assert not any(x.get('owned') or x.get('side')=='back' for x in snap['counter'])
        if out['kind'] in ('close_shop','finish_night'):
            assert not snap['counter'] and snap['readiness']['counter_goods_complete']
        selected=next((i for i in snap.get('counter',[]) if i['item_ref']==opt.get('item_ref')), {})
        row={'action':out['kind'],'customer':customer.get('customer_name'),'visit_ref':customer.get('visit_ref')}
        for key in ('item','item_ref','price'):
            if key in opt: row[key]=opt[key]
        if selected.get('water_appearance',{}).get('declared_label'):
            row['water_label']=selected['water_appearance']['declared_label']
        row.update({k:v for k,v in out['after'].items() if k in ('cash','cash_before','cash_after','day','service','selected','night_total','night_report','unexplained_cash_delta')})
        checked.append(row)
    assert len(checked)==sum(a['status']=='verified' for a in run['actions'])
    assert skill_injected(events)
    after_night=next((row for row in checked if row['action']=='finish_night'),None)
    assert bool(after_night)==run['finished']
    bought={row.get('item_ref') for row in checked if row['action']=='buy_one'}
    for ref,lot in supplier_lots.items():
        lot['bought']=ref in bought
    return {'slot':run['slot'],'model':model,'skill_injected':True,'pending':run['pending'],
            'finished':run['finished'],'lookups':run['lookups'],'observations':run['observations'],
            'actions_by_kind':dict(Counter(r['action'] for r in checked)),
            'nonverified_actions':dict(Counter(r.get('code') or r['status'] for r in run['actions'] if r['status']!='verified')),
            'night':after_night,'supplier_lots':list(supplier_lots.values()),'actions':checked}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('work',type=Path)
    p.add_argument('--protected-saves',type=Path)
    p.add_argument('--summary',type=Path)
    args=p.parse_args()
    out=summarize(args.work)
    if args.protected_saves:
        out['protected_saves']={Path(s['Path']).name:hashlib.sha256(Path(s['Path']).read_bytes()).hexdigest()==s['Hash'].lower()
                                for s in read(args.protected_saves)}
        assert all(out['protected_saves'].values()), 'one or more protected saves changed'
    if args.summary:
        with args.summary.open('x',encoding='utf-8') as f:
            json.dump(out,f,ensure_ascii=False,indent=2)
    print(json.dumps({k:v for k,v in out.items() if k!='actions'},ensure_ascii=False,indent=2))


if __name__=='__main__':
    main()
