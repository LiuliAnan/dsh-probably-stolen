"""Operator-only buyout probe, not callable through MCP. One intent per named fork."""
import hashlib
import json
import os
from pathlib import Path
import re
import time
import unicodedata
import uuid

from .bridge import Game
from .evidence import verify

REV13 = '725cb999d019dff1ff31bed353c7f9bb8d81a7605a15de1f80f5a3a6cf7b1d05'
SHA = re.compile('[a-f0-9]{64}')

def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def select_buyout(actions, price):
    if type(price) is not int or price <= 0:
        raise ValueError('Price must be a positive native integer')
    expected = f'[买下店铺({price}信用点)]'
    rows = [a for a in actions if str(a.get('id','')).startswith('button:') and a.get('input')=='click'
            and unicodedata.normalize('NFKC', str(a.get('label',''))).strip()==expected]
    if len(rows) != 1:
        raise RuntimeError('Current priced cash-buyout choice is not uniquely reachable; do not substitute another option')
    return rows[0]


def probe(settings, duplicate_file, fork_file, game_dir, expected_bridge_sha):
    """Caller must explicitly authorize this local operator tool, never pass untrusted receipts."""
    if not SHA.fullmatch(expected_bridge_sha.lower()):
        raise ValueError('Provide the checked candidate DLL SHA-256')
    game_dir = Path(game_dir)
    game_sha = sha(game_dir / 'Probably Stolen_Data' / 'Managed' / 'Assembly-CSharp.dll')
    bridge_sha = sha(game_dir / 'Mods' / 'APIbridge' / 'APIbridge.dll')
    if game_sha != REV13 or bridge_sha != expected_bridge_sha.lower():
        raise RuntimeError('Installed binaries do not match this probe')
    duplicate = Path(duplicate_file)
    fork = Path(fork_file)
    d = json.loads(duplicate.read_text(encoding='utf-8-sig'))
    f = json.loads(fork.read_text(encoding='utf-8-sig'))
    dc, fc = d.get('data',{}), f.get('data',{})
    slot, source = dc.get('slot_id'),dc.get('source_slot')
    lineage = fc.get('lineage')
    fingerprints = (d.get('operation')=='saves.duplicate' and f.get('operation')=='persistence.fork'
                    and d.get('status')==f.get('status')=='completed' and dc.get('verified') is True
                    and type(slot) is int and type(source) is int and slot != source
                    and isinstance(dc.get('name'),str) and dc['name'].startswith('APIbridge-test-')
                    and isinstance(lineage,str) and re.fullmatch('[a-f0-9]{32}',lineage)
                    and any(row.get('target_slot')==slot and row.get('source_slot')==source and row.get('target_lineage')==lineage
                            for row in fc.get('fork_history',[])))
    if not fingerprints:
        raise ValueError('Verified named-copy duplication and exact fork receipts are required')
    b = Game(settings).client()
    h = b.heartbeat()
    scope = Game.scope(h)
    def guard():
        hb = b.heartbeat()
        if (hb.get('mod_version')!='0.17.8' or not hb.get('ready') or hb.get('native_dev_mode')
                or hb.get('stopped') or hb.get('slot_id')!=slot or not scope['run_id'] or Game.scope(hb)!=scope):
            raise RuntimeError('Candidate test slot is not active or its identity changed')
    def raw(op, args=None):
        guard()
        res = b.call(op, args or {}, timeout=8)
        guard()
        if res.get('status')!='completed' or res.get('session_id')!=scope['session_id']:
            raise RuntimeError(f'Unavailable native evidence: {op}')
        return res
    def state(resource, capture=None):
        query={'resource':resource}
        if capture:
            query['capture']=capture
        else:
            query['limit']=2048
        res=raw('state.query',query)
        if res['data'].get('available') is not True or res['data'].get('complete') is not True:
            raise RuntimeError(f'Incomplete native projection: {resource}')
        return res
    def unpack(res): return res['data']['data']
    p = raw('persistence.inspect')['data']
    if p.get('available') is not True or p.get('lineage')!=lineage or p.get('fork_candidate') is not None:
        raise RuntimeError('Live run lineage is not the expected explicitly forked named test slot')
    pre={'run':state('run','light'),'finance':state('finance','light'),'business':raw('business.inspect'),
         'ledger':raw('shop.ledger'),'trade':raw('trade.inspect'),'items':state('stored_items')}
    rc, money=unpack(pre['run']),unpack(pre['finance'])
    current=pre['trade']['data']
    o=pre['business']['data']['obligations']
    price=o.get('property_buy_price')
    if not (type(price) is int and 0 < price <= money.get('cash',-1) and current.get('cash')==money.get('cash')
            and current.get('intent')=='RENT' and current.get('customer_name')=='房东' and current.get('arrived') is True
            and o.get('property_paid') is False and o.get('paying_mortgage') is False
            and o.get('rent',{}).get('cycle_days_remaining')==0 and pre['ledger']['data'].get('available') is True):
        raise RuntimeError('Cash, landlord, due-day, current quote, or ownership/ledger preconditions are not satisfied')
    old_deeds={a['item_id'] for a in unpack(pre['items']) if a.get('label')=='房契'}
    # A fresh action observation is separate from the lightweight financial samples.
    act=state('actions')
    option=select_buyout(unpack(act),price)
    parent=settings.index.parent / 'terminal-probes'
    parent.mkdir(parents=True, exist_ok=True)
    audit=parent / f'{slot}-{lineage}'
    audit.mkdir(exist_ok=False)  # one attempt per test lineage, also across concurrent operator processes
    def save(name,obj):
        with (audit/f'{name}.json').open('x',encoding='utf-8') as out:
            json.dump(obj,out,ensure_ascii=False,indent=2); out.flush(); os.fsync(out.fileno())
    save('pre',pre)
    rid=uuid.uuid4().hex
    args={'action_id':option['id'],'expected_state_version':act['data']['state_version']}
    save('intent',{'request_id':rid,'scope':scope,'quote':price,'option':option,'args':args,'operation':'action.execute',
                   'candidate_sha256':bridge_sha,'game_sha256':game_sha,'lineage':lineage})
    guard()
    res=b.call('action.execute',args,request_id=rid,timeout=12)
    save('receipt',res)
    if res.get('request_id')!=rid or res.get('session_id')!=scope['session_id']:
        raise RuntimeError('Receipt identity mismatch; retain the intent, do not retry')
    if res.get('status') not in ('invoked','completed','outcome_unknown'):
        return {'status':'needs_review','request_id':rid,'audit':str(audit),'reason':'native_call_not_confirmed'}
    deadline=time.monotonic()+30
    while time.monotonic()<deadline:
        after=raw('business.inspect')
        ending=after['data'].get('ending') or {}
        if after['data']['obligations']['property_paid'] is True and ending.get('visible') is True and ending.get('id')=='buyout':
            break
        time.sleep(.25)
    else:
        save('last-business',after)
        return {'status':'needs_review','request_id':rid,'audit':str(audit),'reason':'missing_native_ending_or_ownership'}
    post={'business':after,'run':state('run','light'),'finance':state('finance','light'),
          'items':state('stored_items'),'ledger':raw('shop.ledger')}
    save('post',post)
    deeds=[a['item_id'] for a in unpack(post['items']) if a.get('label')=='房契' and a.get('location')=='owned_storage' and a['item_id'] not in old_deeds]
    led1, led2=pre['ledger']['data'],post['ledger']['data']
    payment_rows=[t for t in led2.get('transactions',[]) if t.get('mode')=='property_purchase' and t.get('verified') is True]
    before_count=sum(t.get('mode')=='property_purchase' and t.get('verified') is True for t in led1.get('transactions',[]))
    audit_balance=(led2.get('property_purchase_cost',0)-led1.get('property_purchase_cost',0)==price
                   and len(payment_rows)==before_count+1 and led2.get('unexplained_cash_delta')==led1.get('unexplained_cash_delta'))
    bundle={'kind':'cash_buyout','identity':scope,'bridge_sha256':bridge_sha,'game_sha256':game_sha,
            'before':money|{'identity':scope,'day':rc['day_counter'],'property_buy_price':price},
            'after':unpack(post['finance'])|{'identity':scope,'day':unpack(post['run'])['day_counter']},
            'action':{'identity':scope,'request_id':rid,'kind':'cash_buyout','price':price,'count':1,'reachable':True,'receipt_status':res['status']},
            'native':{'visitor_role':'landlord','document_id':deeds[0] if len(deeds)==1 else None,'document_owned':len(deeds)==1,
                      'document_kind':'property_deed','ending':'buyout','ending_observed':True}}
    save('bundle',bundle)
    checked=verify(bundle)
    checked['native_ledger_once_no_new_gap']=audit_balance
    if not audit_balance:
        checked['status']='needs_review'
        checked['not_proven'].append('native_ledger_once_no_new_gap')
    save('verified',checked)
    return checked | {'request_id':rid,'audit':str(audit),'cash_before':money['cash'],'cash_after':bundle['after']['cash'],
                      'deed_item':bundle['native']['document_id']}
