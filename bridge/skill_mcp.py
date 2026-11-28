"""DSH-native stdio MCP. No model client, business policy or generic game RPC."""
from __future__ import annotations
import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import hmac
import re
import secrets
import sys
from pathlib import Path
from threading import RLock
from time import monotonic, sleep
from typing import Annotated, Literal
from uuid import uuid4

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import BaseModel, ConfigDict, Field
from pawnshop_mcp.bridge import Game
from pawnshop_mcp.settings import Settings
from pawnshop_mcp.shift import Audit, Review

if __name__=='__main__':
    sys.path.insert(0,str(Path(__file__).resolve().parent))
from model_actions import ModelShift, reject
from observe import main as lookup_sources
from shopkeeper import arm, permit, read, scope_receipt, session_live, stop, write

RUN_NAME = re.compile(r'APIbridge-test-DSH-Skill-[a-f0-9]{10}\Z')
TRANSPORT = 'dsh_native_mcp'
READ = ToolAnnotations(readOnlyHint=True,destructiveHint=False,idempotentHint=True,openWorldHint=False)
CLAIM = ToolAnnotations(readOnlyHint=False,destructiveHint=False,idempotentHint=False,openWorldHint=False)
STEP = ToolAnnotations(readOnlyHint=False,destructiveHint=True,idempotentHint=False,openWorldHint=False)
ERRORS = (RuntimeError, OSError, ValueError, KeyError, TypeError, TimeoutError)


def digest(code):
    return hashlib.sha256(code.encode('ascii')).hexdigest()


class DeferredItem(BaseModel):
    model_config = ConfigDict(extra='forbid')
    item_ref: str = Field(pattern=r'^i-[a-f0-9]{12}$')
    reason: str = Field(min_length=1,max_length=120,description='简述这个没有购买或准备退回的商品的具体顾虑。')


class DecisionSummary(BaseModel):
    """Public decision note, not a request for hidden model reasoning."""
    model_config = ConfigDict(extra='forbid')
    alternative: str = Field(min_length=1,max_length=120,description='未选的有意义选项及简因；无则写无。')
    uncertainty: str = Field(min_length=1,max_length=120,description='尚未核实的关键信息；无则写无。')
    sources: list[Annotated[str, Field(max_length=160)]] = Field(default_factory=list,max_length=4,description='只列本次 MCP 已返回、实际引用的攻略 ID。')
    deferred_items: list[DeferredItem] = Field(default_factory=list,max_length=10,
        description='退货或送客时，可逐件记下仍在当前柜台但没买的候选；同名用 item_ref。')


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds')


def item_evidence(item):
    look=item.get('water_appearance',{})
    memory=item.get('water_memory',{})
    return {k:item[k] for k in ('item_ref','label','owned','side','count','quote_state','price_evidence','verified_purchase_cost','quoted_less_purchase_cost') if k in item}|{
        'native_offer':item.get('offer') if item.get('quote_state')=='native_single_quote' else None, 'declared_grade':look.get('declared_label'),
        'appearance':look.get('assessment') if look.get('available') else None,
        'same_batch_sample_available':memory.get('available') is True,
    }


MAX_SKILL_DAYS = 7


class SkillRun:
    """Plain MCP has no trusted DSH session/model metadata. Use a local, one-use grant instead.

    Only public observation IDs and the non-secret claim ID enter audit files.
    A process crash or reconnect cannot resume a claimed grant; pending state survives.
    """
    def __init__(self,settings,root=None,game=None,clock=monotonic):
        self.settings=settings
        self.root=root
        self.game=game if game is not None else Game(settings)
        self.clock=clock
        self.mutex=RLock()
        self.lease=None
        self.lease_id=None
        self.ticket=None
        self.seen_trade_panels=set()
        self.returned_sources=set()
        self.next_observation=0
        self.offer_visit=None
        self.visit_offers={}
        self.activation_code=None
        self.last_consumed=None
        self.purchase_costs={}
        self.wholesale_lots=[]
        self.modified_water=set()
        self.strip_binding=None
        self.scanner_binding=None
        self.phone_session=False
        self.phone_unavailable_day=None
        self.contact_call_pending=False
        self.card_binding=None
        self.label_binding=None
        self.used_strips=set()
        self.verified_nights=0

    def check_scope(self):
        p=permit(self.root)
        grant=read(self.root/'skill-grant.json')
        scope=scope_receipt(self.root,p)
        owner=read(self.settings.index.parent/'water-attempts'/str(scope['slot_id'])/'dsh-owner.json')
        if (not 1<=p['days']<=MAX_SKILL_DAYS or grant.get('day_limit',1)!=p['days'] or p['equipment_cap']!=0 or not RUN_NAME.fullmatch(p['name']) or
            owner!={'test_root':str(self.root),'scope':scope} or grant['scope']!=scope or grant['transport']!=TRANSPORT):
            raise Review('invalid_skill_scope')
        return scope,grant

    def frozen(self):
        return any((self.root/name).exists() for name in ('STOP.json','pending','skill-finished.json','skill-ending.json'))

    def match_lease(self,lease):
        return self.lease is not None and isinstance(lease,str) and len(lease)==len(self.lease) and lease.isascii() and hmac.compare_digest(lease,self.lease)

    def claim(self,code):
        if self.lease or (self.root/'skill-claim.json').exists():
            return reject('skill_grant_already_used')
        scope,grant=self.check_scope()
        if (not isinstance(code,str) or not re.fullmatch(r'[A-Za-z0-9_-]{32}',code) or
            not hmac.compare_digest(digest(code),grant['activation_hash'])):
            return reject('invalid_activation_code')
        if not session_live(self.game.client().heartbeat(),scope):
            return reject('original_run_not_active')
        lease_id=uuid4().hex
        try:
            write(self.root/'skill-claim.json',{'lease_id':lease_id,'scope':scope,'via':TRANSPORT})
        except FileExistsError:
            return reject('skill_grant_already_used')
        self.lease_id=lease_id
        self.activation_code=code
        self.lease=secrets.token_urlsafe(24)
        # Separate claim and observe. If reading the game fails next, the
        # caller already holds the lease and may safely retry a read only.
        return {'status':'authorized','lease':self.lease,'slot':scope['slot_id'],'next':'observe_with_lease'}

    def audit(self,prefix):
        path=self.root/'skill-audit'/f'{prefix}-{uuid4().hex}'
        path.mkdir(parents=True,exist_ok=False)
        return Audit(path)

    def visit_options(self,snapshot,options,*,remember=False):
        """Do not expose dismissal before this visit's settled trade surface has been seen."""
        visitor=snapshot.get('customer',{})
        visit=visitor.get('visit_ref')
        if not visit or visitor.get('intent') not in ('SELL','BUY','SELLNBUY'):
            return options
        r=snapshot['readiness']
        if (remember and visitor.get('arrived') is True and visitor.get('greeting_started') is True
            and r.get('wait_reason')=='ready' and not r.get('dialogue_flow_pending')
            and r.get('negotiation_open') is True and snapshot.get('negotiation') is not None):
            self.seen_trade_panels.add(visit)
        seen=visit in self.seen_trade_panels
        visitor['trade_panel_observed']=seen
        return options if seen else {k:v for k,v in options.items() if v['public']['kind']!='dismiss_guest'}

    @staticmethod
    def ticket_options(snapshot,native):
        """Short IDs are valid only in this ticket; preflight still compares the full native ID."""
        counts=Counter()
        aliases={}
        options=[]
        for key, option in native.items():
            row=option['public']
            kind=row['kind']
            counts[kind]+=1
            alias=f'{kind}:{counts[kind]}'
            aliases[alias]=key
            options.append(row|{'option_id':alias})
        snapshot['options']=options
        back=[item for item in snapshot.get('counter',[]) if item.get('side')=='back']
        if snapshot.get('readiness',{}).get('negotiation_open'):
            state='negotiation_open'
            controls=[o['option_id'] for o in options if o['kind']=='close_trade']
        elif back:
            state='back_occupied'
            refs={i.get('item_ref') for i in back if i.get('item_ref')}
            controls=[o['option_id'] for o in options if o['kind'] in ('stow_owned','return_item') and o.get('item_ref') in refs]
        else:
            state='no_panel_or_staged_item'
            controls=[]
        snapshot['staging_gate']={'state':state,'back_items':[{'item_ref':i.get('item_ref'),'label':i.get('label')} for i in back],
                                  'visible_clear_controls':controls}
        return aliases

    def head(self,scope,audit):
        head=ModelShift(self.game.client(),scope,audit,self.root,'shift')
        head.water_lab_enabled=True
        head.production_enabled=True
        head.equipment_enabled=True
        head.scanner_binding=self.scanner_binding
        head.phone_session=self.phone_session
        head.phone_unavailable_day=self.phone_unavailable_day
        head.contact_call_pending=self.contact_call_pending
        head.card_binding=self.card_binding
        head.day_limit=permit(self.root)['days']
        head.strip_binding=self.strip_binding
        head.label_binding=self.label_binding
        head.used_strips=frozenset(self.used_strips)
        return head

    def observe(self,lease=None,activation_code=None):
        with self.mutex:
            if self.root is None:
                return {'status':'reference_only','available':False,'reason':'no_live_root_configured'}
            if self.frozen():
                return reject('run_frozen')
            try:
                if activation_code:
                    if lease:
                        return reject('choose_activation_or_lease')
                    return self.claim(activation_code)
                if not self.match_lease(lease):
                    return reject('skill_lease_required')
                self.ticket=None
                scope,_=self.check_scope()
                audit=self.audit('observe')
                head=self.head(scope,audit)
                snapshot,options=head.project()
                if self.frozen():
                    return reject('run_frozen')
                if snapshot['day']!=self.verified_nights+1:
                    return reject('test_day_already_finished')
                self.next_observation+=1
                token=f'obs-{self.next_observation}'
                options=self.visit_options(snapshot,options,remember=True)
                aliases=self.ticket_options(snapshot,options)
                self.record_offers(snapshot)
                self.attach_trade_facts(snapshot)
                self.ticket=(token,self.clock()+90,aliases,snapshot)
                audit.log('skill-observation',{'transport':TRANSPORT,'lease_id':self.lease_id,'observation_id':token,
                    'at':utc_now(),'snapshot':snapshot})
                return {'status':'observed','observation_id':token,'snapshot':snapshot}
            except ERRORS:
                self.ticket=None
                return reject('native_observation_unavailable')

    def remember_sources(self,sources):
        with self.mutex:
            self.returned_sources.update(r['id'] for r in sources if isinstance(r.get('id'),str))

    def record_offers(self,snapshot):
        visit=snapshot.get('customer',{}).get('visit_ref')
        if self.offer_visit!=visit:
            self.visit_offers={}
            self.offer_visit=visit
        if visit:
            for item in snapshot.get('counter',[]):
                if item.get('item_ref') and item.get('quote_state')=='native_single_quote' and type(item.get('offer')) is int:
                    self.visit_offers[item['item_ref']]=item['offer']

    def attach_trade_facts(self,snapshot):
        """Typed price evidence per item, independent of the tooltip or model's assessment."""
        snapshot['working_capital']={'verified_unsold_items':len(self.purchase_costs),
                                     'cash_tied_in_verified_purchases':sum(self.purchase_costs.values())}
        if self.wholesale_lots:
            outstanding=[r for r in self.wholesale_lots if r['remaining']]
            snapshot['working_capital']['wholesale_lots_open']=[{'paid_for_whole_lot':r['paid'],
                'remaining_refs':sorted(r['remaining']),'cash_already_recovered':r['received']} for r in outstanding]
            snapshot['working_capital']['combined_unrecovered_cash']=sum(self.purchase_costs.values())+sum(
                max(0,r['paid']-r['received']) for r in outstanding)
        for item in snapshot.get('counter',[]):
            ref=item.get('item_ref')
            live=item.get('offer') if item.get('quote_state')=='native_single_quote' else None
            live=live if type(live) is int and live>=0 else None
            prior=self.visit_offers.get(ref)
            item['price_evidence']={'state':'current' if live is not None else 'prior_only' if prior is not None else 'unquoted',
                                    'current_native_price':live,'last_seen_same_visit_price':prior}
            if item.get('owned') is True and ref in self.purchase_costs:
                cost=self.purchase_costs[ref]
                item['verified_purchase_cost']=cost
                if live is not None and ref not in self.modified_water:
                    item['quoted_less_purchase_cost']=live-cost
        for item in snapshot.get('inventory',[]):
            ref=item.get('item_ref')
            if ref in self.purchase_costs:
                item['verified_purchase_cost']=self.purchase_costs[ref]
        for item in (*snapshot.get('counter',[]),*snapshot.get('inventory',[])):
            ref=item.get('item_ref')
            if ref in self.modified_water:
                item['water_processed_since_basis']=True
            if any(ref in lot['remaining'] for lot in self.wholesale_lots):
                item['purchase_basis_state']='whole_lot_not_allocated_per_item'

    def remember_verified_trade(self,ref,kind,result):
        if not ref or kind not in ('buy_one','sell_one'):
            return
        effect=result.get('after',{})
        price,before,after=(effect.get(k) for k in ('price','cash_before','cash_after'))
        if (not all(type(v) is int for v in (price,before,after)) or price<0 or
                after-before!=price*(1 if kind=='sell_one' else -1)):
            return
        if kind=='buy_one':
            self.purchase_costs[ref]=price
        else:
            self.purchase_costs.pop(ref,None)

    def redact(self,text):
        return ' '.join(text.split()).replace(self.lease,'[授权已隐去]').replace(self.activation_code,'[授权已隐去]')

    def summary(self,reason,decision,snapshot,option_id):
        counter={v['item_ref']:v for v in snapshot.get('counter',[]) if v.get('item_ref')}
        options=snapshot['options']
        selected=next((o for o in options if o['option_id']==option_id),None)
        if selected is None:
            raise Review('observation_option_missing')
        ref=selected.get('item_ref')
        seen_items=(*snapshot.get('inventory',[]),*snapshot.get('water_lab',{}).get('candidates',[]))
        item=counter.get(ref) or next((i for i in seen_items if ref and i.get('item_ref')==ref),None)
        customer=snapshot.get('customer',{})
        # Actual source evidence is what lookup returned, not whatever ID the model types.
        allowed=list(dict.fromkeys(x for x in decision.sources if x in self.returned_sources))
        deferred=[]
        unmatched=0
        for note in decision.deferred_items:
            visible=counter.get(note.item_ref)
            if not visible or visible.get('owned') is not False:
                unmatched+=1
                continue
            deferred.append({'model_reason':self.redact(note.reason),'visible':item_evidence(visible),
                             'prior_same_visit_offer':self.visit_offers.get(note.item_ref)})
        return {'kind':'public_decision_summary','at':utc_now(),
                'model_summary':{'reason':self.redact(reason),'alternative':self.redact(decision.alternative),
                                 'uncertainty':self.redact(decision.uncertainty),'source_ids':allowed,
                                 'unmatched_source_count':len(decision.sources)-len(allowed),
                                 'unmatched_item_count':unmatched,'deferred_items':deferred},
                'observed':{'cash':snapshot.get('cash'),'day':snapshot.get('day'),'store_state':snapshot.get('store_state'),
                            'customer':{k:customer.get(k) for k in ('customer_name','visit_ref','intent','arrived','greeting_started')},
                            'wait_reason':snapshot.get('readiness',{}).get('wait_reason'),
                            'selected':{k:selected[k] for k in ('kind','item_ref','price','strip_cost','strip_ref') if k in selected},
                            'item':item_evidence(item) if item else None,
                            'available_actions':dict(Counter(o['kind'] for o in options))}}

    def deny(self,code,observation_id=None,option_id=None,*,ticket_state=None):
        result=reject(code)
        if ticket_state:
            result.update({'ticket_state':ticket_state,'next':'observe_with_lease'})
        try:
            self.audit('reject').log('skill-rejection',result|{'at':utc_now(),
                'observation_id':observation_id if isinstance(observation_id,str) and re.fullmatch(r'obs-[0-9]{1,10}',observation_id) else None,
                'option_id':option_id if isinstance(option_id,str) and re.fullmatch(r'[a-z_]{1,40}:[0-9]{1,3}',option_id) else None,
                'current_observation_id':self.ticket[0] if self.ticket else None})
        except ERRORS:
            pass # Still reject; never access the game if the attempt could not be recorded.
        return result

    def act(self,lease,observation_id,option_id,reason,decision=None):
        with self.mutex:
            if self.root is None:
                return reject('no_live_root_configured')
            if self.frozen():
                return reject('run_frozen')
            if not self.match_lease(lease):
                return reject('skill_lease_required')
            if not isinstance(reason,str) or not reason.strip() or len(reason)>240:
                return self.deny('invalid_public_reason',observation_id,option_id)
            if decision is None or not decision.alternative.strip() or not decision.uncertainty.strip():
                return self.deny('public_decision_summary_required',observation_id,option_id)
            if self.ticket is None or self.ticket[0]!=observation_id or self.ticket[1]<=self.clock():
                state=('consumed' if observation_id is not None and observation_id==self.last_consumed else
                       'no_active_ticket' if self.ticket is None else
                       'not_latest' if observation_id!=self.ticket[0] else 'expired')
                return self.deny('refresh_observation_required',observation_id,option_id,ticket_state=state)
            if not isinstance(option_id,str) or option_id not in self.ticket[2]:
                # Do not invent buttons; expose the current ticket's real alternatives without another read.
                return self.deny('option_not_observed_copy_latest',observation_id,option_id)|{
                    'next':'choose_from_current_observation','available_option_ids':list(self.ticket[2]),
                    'staging_gate':self.ticket[3]['staging_gate']}
            _,_,aliases,observed=self.ticket
            native_id=aliases[option_id]
            self.last_consumed=observation_id
            self.ticket=None
            try:
                scope,_=self.check_scope()
                decision_record=self.summary(reason,decision,observed,option_id)
                audit=self.audit('act')
            except ERRORS:
                return self.deny('preflight_unavailable',observation_id,option_id)
            lock=self.root/'pending'
            try:
                lock.mkdir()
            except FileExistsError:
                return reject('run_frozen')
            except OSError:
                return reject('reservation_failed')
            dispatch_id=audit.path.name
            binding={'dispatch_id':dispatch_id,'observation_id':observation_id,'option_id':option_id,
                     'native_option_id':native_id,'lease_id':self.lease_id,'transport':TRANSPORT,'scope':scope}
            try:
                write(lock/'intent.json',binding)
                audit.log('skill-intent',binding|{'decision':decision_record})
                head=self.head(scope,audit)
                head.preflight_kind=decision_record['observed']['selected']['kind']
                snapshot,options=head.project(preflight=True)
                chosen=self.visit_options(snapshot,options).get(native_id)
            except ERRORS:
                # This block has not called the native mutation callback.
                result=reject('preflight_unavailable')
            else:
                try:
                    if self.frozen_after_reservation():
                        result=reject('run_frozen')
                    elif snapshot['day']!=self.verified_nights+1:
                        result=reject('test_day_already_finished')
                    elif chosen is None:
                        result=reject('option_changed_refresh')
                    else:
                        result=head.dispatch(chosen)
                        if not isinstance(result,dict) or result.get('status') not in ('verified','rejected_no_dispatch'):
                            raise Review('unverified_native_outcome')
                except ERRORS:
                    # No unlock or retry: we cannot establish whether the game applied this request.
                    outcome={'status':'unknown_after_dispatch','dispatch_id':dispatch_id,'code':'verify_receipt_do_not_retry'}
                    try:
                        audit.log('skill-outcome',outcome|{'at':utc_now()})
                    except ERRORS:
                        pass # pending remains the durable stop even if the disk cannot write the outcome
                    return outcome
            try:
                audit.log('skill-outcome',result|{'at':utc_now()})
                if result.get('status')=='verified' and result.get('kind')=='finish_night':
                    self.verified_nights+=1
                    if self.verified_nights==permit(self.root)['days']:
                        write(self.root/'skill-finished.json',result)
                elif result.get('status')=='verified' and result.get('kind')=='buy_property':
                    # The native win screen is a separate terminal state, not a nightly settlement.
                    write(self.root/'skill-ending.json',result)
                persisted=lock/'intent.json'
                if persisted.exists():
                    persisted.unlink()
                lock.rmdir()
            except ERRORS:
                return {'status':'unknown_after_dispatch','dispatch_id':dispatch_id,'code':'verify_receipt_do_not_retry'}
            reply=result|{'dispatch_id':dispatch_id,'next':'observe_with_lease'}
            if self.frozen() or result.get('code') in ('run_frozen','operator_paused'):
                return reply|{'next':'stop'}
            if result.get('status')=='verified':
                selected=decision_record['observed']['selected']
                kind=result.get('kind')
                ref=selected.get('item_ref')
                self.remember_verified_trade(ref,kind,result)
                if kind=='buy_wholesale':
                    self.wholesale_lots.append({'paid':result['after']['price'],'received':0,
                        'remaining':{m['item_ref'] for m in chosen['public']['lot_members']}})
                elif kind=='sell_one':
                    for lot in self.wholesale_lots:
                        if ref in lot['remaining']:
                            lot['remaining'].remove(ref)
                            lot['received']+=result['after']['price']
                    self.modified_water.discard(ref)
                elif kind in ('purify_water','fill_water','drain_water','pour_water'):
                    self.modified_water.add(ref)
                    if chosen['public'].get('target_ref'):
                        self.modified_water.add(chosen['public']['target_ref'])
                if kind=='test_water_strip':
                    tool,target=(chosen['args'][k] for k in ('item_id','target_item_id'))
                    self.used_strips.add(tool)
                    self.strip_binding=(tool,target,selected['item_ref'])
                elif kind=='close_strip_result':
                    self.strip_binding=None
                elif kind=='open_label_panel':
                    self.label_binding=(chosen['args']['target_item_id'],selected['item_ref'],chosen['public']['tested_grade'])
                elif kind=='close_label_panel':
                    self.label_binding=None
                elif kind=='scan_water':
                    self.scanner_binding=(chosen['args']['target_item_id'],chosen['args']['item_id'],ref)
                elif kind=='close_scanner':
                    self.scanner_binding=None
                elif kind=='open_phone':
                    self.phone_session=True
                elif kind=='dial_contact':
                    self.contact_call_pending=True
                elif kind in ('close_phone','network_close'):
                    self.phone_session=False
                    self.contact_call_pending=False
                elif kind=='network_browse':
                    self.contact_call_pending=False
                elif kind=='open_contact_card':
                    self.card_binding=chosen['args']['item_id']
            if result.get('code')=='native_phone_unreachable':
                self.phone_unavailable_day=snapshot['day']
            if result.get('status')=='verified' or result.get('code') in ('option_changed_refresh','stale_native_button_refresh',
                    'stale_native_fixture_refresh','native_phone_unreachable'):
                # A read only; the durable outcome has already been recorded. A failed read
                # does not invalidate the verified action or cause a retry of that action.
                following=self.observe(lease=lease)
                if following.get('status')=='observed':
                    return reply|{'next':'use_new_observation','next_observation':following}
                if following.get('code') in ('run_frozen','test_day_already_finished'):
                    return reply|{'next':'stop'}
            return reply

    def frozen_after_reservation(self):
        return any((self.root/name).exists() for name in ('STOP.json','skill-finished.json','skill-ending.json'))


def make_server(settings,root=None):
    run=SkillRun(settings,root)
    server=FastMCP('Pawnshop DSH native skill',instructions=(
        'Local game API adapter, not an agent. Use the pawnshop skill in the current DSH conversation. '
        'Lookup is reference only. Native tools need a separate local one-use grant. '
        'Never repeat an action with an uncertain receipt.'))

    @server.tool(annotations=READ)
    def lookup(query:str,kind:Literal['search','rules','section']='search',
               topic:Literal['shift','restock','trade','night','buyout']='shift')->dict:
        """按需查简中水商规则和本地 Wiki。返回资料和出处，不是现场报价。"""
        if not query.strip() or len(query)>160:
            return {'status':'invalid_query','sources':[]}
        try:
            data=lookup_sources({'op':'lookup','kind':kind,'query':query,'topic':topic},settings,run.game)
        except ERRORS:
            return {'status':'reference_unavailable','sources':[]}
        found=data.get('sources',[])[:4]
        fields=('id','title','kind','excerpt','body','conditions','steps','verification','references','path','line_start','line_end')
        sources=[{k:r[k] for k in fields if k in r} for r in found]
        run.remember_sources(sources)
        return {'status':'reference' if sources else 'reference_no_match','sources':sources}

    @server.tool(annotations=CLAIM)
    def observe(lease:str|None=None,activation_code:str|None=None)->dict:
        """读原版状态和单步选项。只有用户提供新档授权码时才用 activation_code 绑定；绑定不写游戏。"""
        return run.observe(lease,activation_code)

    @server.tool(annotations=STEP)
    def act(lease:str,observation_id:str,option_id:str,reason:str,decision:DecisionSummary|None=None)->dict:
        """执行一项刚观察到的原版操作；填写一句公开理由及 decision（备选和未核实信息），无需提供内部思维。未知回执冻结。"""
        return run.act(lease,observation_id,option_id,reason,decision)

    return server


MENU_STARTING=('APIbridge is not running in the game','Game heartbeat is stale; no command submitted')


def await_idle_menu(client,timeout):
    """Read only; never leave another save, clear a dialog, or retry arming."""
    deadline=monotonic()+timeout
    while True:
        try:
            h=client.heartbeat()
        except RuntimeError as error:
            if str(error) not in MENU_STARTING:
                raise
        else:
            if h.get('ready') or h.get('native_dev_mode') or h.get('stopped'):
                raise Review('active_or_stopped_game_session')
            if h.get('scene')=='EmporiumMenu':
                if (h.get('mod_version')!='0.17.8' or not h.get('developer_enabled') or
                    h.get('load_menu_open') or (h.get('load_dialog') or {}).get('open')):
                    raise Review('main_menu_version_config_or_dialog_blocked')
                return
        if monotonic()>=deadline:
            raise Review('main_menu_not_observed_before_timeout')
        sleep(.5)


def cli():
    parser=argparse.ArgumentParser(description=__doc__)
    commands=parser.add_subparsers(dest='command',required=True)
    serve=commands.add_parser('serve'); serve.add_argument('--config',required=True,type=Path); serve.add_argument('--live-root',type=Path)
    start=commands.add_parser('arm-new'); start.add_argument('--config',required=True,type=Path)
    start.add_argument('--root',required=True,type=Path); start.add_argument('--game',required=True,type=Path)
    start.add_argument('--confirm-named-test',action='store_true',required=True)
    start.add_argument('--days',type=int,default=1,choices=range(1,MAX_SKILL_DAYS+1))
    await_menu=commands.add_parser('await-menu'); await_menu.add_argument('--config',required=True,type=Path)
    await_menu.add_argument('--timeout',type=int,default=45,choices=range(0,61))
    halt=commands.add_parser('stop'); halt.add_argument('--root',type=Path,required=True)
    args=parser.parse_args()
    if args.command=='stop':
        root=args.root.resolve()
        if not (root/'skill-grant.json').is_file():
            parser.error('not a native skill control root')
        print(stop(root)); return
    settings=Settings.load(args.config.resolve())
    if args.command=='await-menu':
        try:
            await_idle_menu(Game(settings).client(),args.timeout)
        except Review as error:
            parser.exit(2,str(error)+'\n')
        print('Original main menu verified without changing the game.'); return
    if args.command=='serve':
        make_server(settings,args.live_root.resolve() if args.live_root else None).run(transport='stdio'); return
    if not args.root.is_absolute() or not args.game.is_absolute():
        parser.error('absolute root and game paths required; start the game at the original main menu')
    root=args.root.resolve()
    result=arm(root,settings,args.game,'APIbridge-test-DSH-Skill-'+uuid4().hex[:10],args.days,0)
    code=secrets.token_urlsafe(24)
    write(root/'skill-grant.json',{'activation_hash':digest(code),'scope':result['scope'],'transport':TRANSPORT,'day_limit':args.days})
    print(f"Dedicated QA slot: {result['scope']['slot_id']}\nControl root: {root}\nOne-use activation code: {code}")


if __name__=='__main__':
    cli()
