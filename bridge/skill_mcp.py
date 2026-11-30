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
from mcp.types import TextContent, ToolAnnotations
from pydantic import BaseModel, ConfigDict, Field
from pawnshop_mcp.bridge import Game
from pawnshop_mcp.settings import Settings
from pawnshop_mcp.shift import Audit, Review

if __name__=='__main__':
    sys.path.insert(0,str(Path(__file__).resolve().parent))
from decision_evidence import (guest_evidence, missing_water_reviews, opening_context, opening_plan_valid,
                               opening_stock, supplier_water_candidates, visible_trade_evidence, water_review_proof, wholesale_comparison)
from model_actions import ModelShift, reject
from native_reference import action_help, lookup_native
from native_view import detail, render_action, render_observation, wire_json
from item_prices import lookup_price
from rag import DEFAULT_INDEX, DEFAULT_MODEL_CACHE, Rag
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
    reason: str = Field(min_length=1,max_length=160,description='本件未买的依据，例：实价、净化耐久/替代原料、销路或无法询价的具体条件。')
    water_basis: Literal['single_price','sufficient_alternative_stock','no_viable_outlet','processing_constraint','specific_quality_risk','quote_unavailable']|None = Field(
        default=None,description='照抄本件 review_evidence 中所选事实的 basis；供水送客不能只填分类。')
    depends_on_price: bool|None = Field(default=None,strict=True,description='本件拒绝会随实价而改变则 true，并引用 single_price；false 必须写明即使低价也成立的独立事实。')
    evidence_key: str|None = Field(default=None,max_length=80,description='照抄本件 supplier_water.candidates[].review_evidence 的 key。估值、别件价格和批发价不能当单件证据。')


class OpeningPlan(BaseModel):
    model_config = ConfigDict(extra='forbid')
    priority_category: str = Field(min_length=1,max_length=40,description='今日主推的商品买家品类；供货灯牌不算商品买家。')
    item_ref: str = Field(pattern=r'^i-[a-f0-9]{12}$',description='从 opening_stock 选一件重点待回款采购；未出现它的销售回执就不记回款。')
    timing: Literal['today_display','today_matching_customer','later_opening','outside_authorized_days']
    target_day: int|None = Field(default=None,ge=1,le=7,description='仅 later_opening 填授权内拟陈列的营业日。')
    condition: str = Field(min_length=1,max_length=160,description='实际安排、争位如需如何处理，或等待的明确需求；不要保证来客。')


class DecisionSummary(BaseModel):
    """Public decision note, not a request for hidden model reasoning."""
    model_config = ConfigDict(extra='forbid')
    reason: str|None = Field(default=None,max_length=240,description='兼容把公开理由放在 decision 时使用；不要同时提交两份不同理由。')
    alternative: str = Field(min_length=1,max_length=120,description='未选的有意义选项及简因；无则写无。')
    uncertainty: str = Field(min_length=1,max_length=120,description='尚未核实的关键信息；无则写无。')
    sources: list[Annotated[str, Field(max_length=160)]] = Field(default_factory=list,max_length=4,description='只列本次 MCP 已返回、实际引用的攻略 ID。')
    deferred_items: list[DeferredItem] = Field(default_factory=list,max_length=25,
        description='送客时给 supplier_water 的未买水逐件填写；也可记录其余商品。认 item_ref，不按同名归并。')
    opening_plan: OpeningPlan|None = Field(default=None,description='仅 open_shop 使用；若最新观察 opening_stock 非空则必填。')


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds')


def morning_opening_protection(verified_after):
    day=verified_after.get('day')
    if type(day) is not int or day<2:
        return None
    matches=[int(m[1]) for text in verified_after.get('night_report',[]) if isinstance(text,str)
             and (m:=re.fullmatch(r'-?新开张的店铺暂时不会遭贼，保护期还剩([0-9]{1,2})晚。',text.strip()))]
    if len(matches)==1:
        return {'source':'verified_native_morning_report','report_day':day,'remaining_nights':matches[0]}
    return None


def item_evidence(item):
    look=item.get('water_appearance',{})
    memory=item.get('water_memory',{})
    return {k:item[k] for k in ('item_ref','label','owned','side','count','quote_state','price_evidence','verified_purchase_cost','quoted_less_purchase_cost','visible_trade_evidence') if k in item}|{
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
        self.opening_protection=None
        self.strip_binding=None
        self.scanner_binding=None
        self.magnifier_binding=None
        self.inspection_visit=None
        self.inspection_memory={}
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
        snapshot['action_help']=action_help(counts)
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
        head.merchant_tools_enabled=True
        head.magnifier_binding=self.magnifier_binding
        head.inspections_seen=frozenset(self.inspection_memory)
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
                snapshot['guest_and_water_evidence_version']=2
                if (guest:=guest_evidence(snapshot)) is not None:
                    snapshot['guest_evidence']=guest
                if (snapshot.get('customer',{}).get('intent') in ('SELL','SELLNBUY')
                        and (water:=supplier_water_candidates(snapshot))):
                    snapshot['supplier_water']=water
                if self.opening_protection and self.opening_protection['report_day']==snapshot['day'] and 'night' in snapshot:
                    snapshot['night']['opening_protection']=self.opening_protection.copy()
                self.ticket=(token,self.clock()+90,aliases,snapshot)
                audit.log('skill-observation',{'transport':TRANSPORT,'lease_id':self.lease_id,'observation_id':token,
                    'at':utc_now(),'snapshot':snapshot})
                return {'status':'observed','observation_id':token,'snapshot':snapshot}
            except ERRORS:
                self.ticket=None
                return reject('native_observation_unavailable')

    def inspect_observation(self,lease,observation_id,section,item_ref=None,page=1):
        """Read details from a valid ticket, without touching the game or extending the lease."""
        with self.mutex:
            if self.root is None:
                return {'status':'reference_only','available':False,'reason':'no_live_root_configured'}
            if self.frozen():
                return reject('run_frozen')
            if not self.match_lease(lease):
                return reject('skill_lease_required')
            if self.ticket is None or self.ticket[0]!=observation_id or self.ticket[1]<=self.clock():
                return reject('observation_detail_ticket_stale')
            return detail(self.ticket[3],observation_id,section,item_ref,page)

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
            reading=self.inspection_memory.get((snapshot.get('customer',{}).get('visit_ref'),ref))
            if reading is not None:
                item['same_visit_inspection']={'state':'previous_native_snapshot_exact_instance_not_a_live_read',
                    'family':reading['family'],'assessment':reading['assessment'],
                    'visible_issues':[part['part'] for part in reading['parts'] if part.get('visible_issue') is True]}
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
        # Strip tools open a new UI surface. Carry forward the visible quote for
        # this exact item and visit, not the batch total or a similar bottle.
        for item in snapshot.get('water_lab',{}).get('candidates',[]):
            prior=self.visit_offers.get(item.get('item_ref'))
            if item.get('owned') is False:
                item['price_evidence']={'state':'prior_only' if prior is not None else 'unquoted',
                                        'current_native_price':None,'last_seen_same_visit_price':prior}
        for item in snapshot.get('inventory',[]):
            ref=item.get('item_ref')
            if ref in self.purchase_costs:
                item['verified_purchase_cost']=self.purchase_costs[ref]
        for item in (*snapshot.get('counter',[]),*snapshot.get('water_lab',{}).get('candidates',[])):
            facts=visible_trade_evidence(item)
            if any(value is not None for value in facts.values()):
                item['visible_trade_evidence']=facts
        snapshot['decision_evidence_version']=3
        if any(o['kind']=='open_shop' for o in snapshot.get('options',[])):
            snapshot['opening_stock']=opening_stock(snapshot)
        if comparison:=wholesale_comparison(snapshot,self.visit_offers):
            snapshot['wholesale_comparison']=comparison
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
            proof=water_review_proof(snapshot,note.model_dump())
            deferred.append({'model_reason':self.redact(note.reason),'visible':item_evidence(visible),
                             'prior_same_visit_offer':self.visit_offers.get(note.item_ref),
                             **({'water_basis':note.water_basis} if note.water_basis else {}),
                             **({'depends_on_price':note.depends_on_price,'review_evidence':proof} if proof else {})})
        opening={}
        if selected['kind']=='open_shop':
            opening['opening_context']=opening_context(snapshot)
            if decision.opening_plan is not None:
                plan=decision.opening_plan.model_dump()
                for field in ('priority_category','condition'):
                    plan[field]=self.redact(plan[field])
                opening['opening_plan']=plan
        return {'kind':'public_decision_summary','at':utc_now(),**opening,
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
            nested=decision.reason if decision else None
            if reason is None:
                reason=nested
            elif nested is not None and reason!=nested:
                return self.deny('conflicting_public_reason',observation_id,option_id)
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
            if option_id.startswith('open_shop:') and not opening_plan_valid(observed,
                    decision.opening_plan.model_dump() if decision.opening_plan else None):
                return self.deny('opening_plan_required_or_invalid',observation_id,option_id)|{
                    'next':'choose_from_current_observation','opening_stock':observed.get('opening_stock',[])}
            if option_id.startswith('dismiss_guest:') and (missing:=missing_water_reviews(
                    observed,[n.model_dump() for n in decision.deferred_items])):
                return self.deny('supplier_water_review_required',observation_id,option_id)|{
                    'next':'choose_from_current_observation','missing_item_refs':missing,
                    'review_evidence':{r['item_ref']:r['review_evidence'] for r in observed['supplier_water']['candidates']
                                       if r['item_ref'] in missing},
                    'instruction':'Quote this exact item if price matters or no price-independent evidence applies; '
                                  "otherwise copy that item's evidence key and explain the independent reason."}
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
                head.preflight_item_ref=decision_record['observed']['selected'].get('item_ref')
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
                    self.opening_protection=morning_opening_protection(result.get('after',{}))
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
                elif kind=='inspect_merchandise':
                    target,tool=(chosen['args'][k] for k in ('target_item_id','item_id'))
                    visit=snapshot['customer']['visit_ref']
                    if self.inspection_visit!=visit:
                        self.inspection_memory.clear()
                        self.inspection_visit=visit
                    self.magnifier_binding=(target,tool,chosen['inspection_visit'],ref)
                    self.inspection_memory[(visit,ref)]=result['after']['inspection']
                elif kind in ('close_merchandise_inspection','confront_seller'):
                    self.magnifier_binding=None
                if kind in ('confront_seller','request_seller_discount'):
                    # Either native mechanism may reprice this visit. Do not combine those old
                    # single prices with a new batch price, even if the proposal was refused.
                    self.visit_offers.clear()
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


def reference_family(row):
    sid=row.get('id','')
    if row.get('kind')=='rule':
        return 'rules'
    if sid.startswith('price:'):
        return 'prices'
    if sid.startswith(('guide-v1.2:', 'pdf-v1.2:')):
        return 'guide'
    if sid.startswith(('api:', 'apibridge:')):
        return 'api'
    if sid.startswith('wiki:') or row.get('path'):
        return 'wiki'
    return 'other'


def inline_tool_schema(schema):
    """Publish self-contained input schemas; provider adapters may strip $defs."""
    definitions=schema.get('$defs',{})

    def expand(value):
        if isinstance(value,list):
            return [expand(item) for item in value]
        if not isinstance(value,dict):
            return value
        fields={k:expand(v) for k,v in value.items() if k not in ('$ref','$defs')}
        ref=value.get('$ref')
        if ref is None:
            return fields
        prefix='#/$defs/'
        if not ref.startswith(prefix) or ref[len(prefix):] not in definitions:
            raise ValueError('unsupported tool schema reference')
        return expand(definitions[ref[len(prefix):]])|fields

    return expand(schema) if definitions else schema


class PawnshopMCP(FastMCP):
    async def list_tools(self):
        return [tool.model_copy(update={'inputSchema':inline_tool_schema(tool.inputSchema)})
                for tool in await super().list_tools()]


def make_server(settings,root=None,*,rag=None):
    run=SkillRun(settings,root)
    rag=Rag() if rag is None else rag
    server=PawnshopMCP('Pawnshop DSH native skill',instructions=(
        'Local game API adapter, not an agent. Use the pawnshop skill in the current DSH conversation. '
        'Lookup is reference only; look up api:<kind> for the effect and limits of an action. '
        'Native tools need a separate local one-use grant. '
        'Never repeat an action with an uncertain receipt.'))

    @server.tool(annotations=READ)
    def lookup(query:str,kind:Literal['search','rules','section','semantic']='search',
               topic:Literal['shift','restock','trade','night','buyout']='shift',
               scope:Literal['all','guide','api','wiki','rules','prices']='all')->dict:
        """自行查离线资料：search 混合全文+语义；semantic 仅向量；section 查确切 ID；scope 可限攻略、接口、Wiki、规则或 prices（中英文物品名查基础价）。资料不是当前报价或操作。"""
        if not query.strip() or len(query)>200:
            return {'status':'invalid_query','sources':[]}
        query=query.strip()
        retrieval={'mode':'exact' if kind=='section' else 'rules','lexical':'skipped','vector':'skipped'}
        found=[]
        matches=lambda rows: [r for r in rows if scope=='all' or reference_family(r)==scope]
        try:
            if kind!='semantic':
                from field_knowledge import field_lookup
                if scope in ('all','api'):
                    found=lookup_native(kind,query)
                if not found and scope in ('all','prices'):
                    found=lookup_price(kind,query,scope)
                if not found and kind in ('section','search'):
                    found=matches(field_lookup('section',query,topic))
                if found:
                    retrieval['mode']='exact'
            if not found and kind=='section':
                found=rag.section(query,scope)
            if not found and kind in ('search','semantic'):
                found,retrieval=rag.search(query,scope=scope,semantic_only=kind=='semantic')
            if not found and kind!='semantic':
                data=lookup_sources({'op':'lookup','kind':kind,'query':query,'topic':topic},settings,run.game)
                found=matches(data.get('sources',[]))
                if kind=='search':
                    retrieval.update(mode='legacy_lexical',lexical='legacy')
        except ERRORS:
            return {'status':'reference_unavailable','retrieval':retrieval,'sources':[]}
        fields=('id','title','kind','excerpt','body','conditions','steps','verification','references','source','authority',
                'page_start','page_end','bridge_operation','path','line_start','line_end','matched_by',
                'name','english_name','base_value','currency')
        sources=[{k:r[k] for k in fields if k in r} for r in found[:4]]
        run.remember_sources(sources)
        status=('reference' if sources else 'reference_unavailable' if kind=='semantic' and retrieval['vector']!='used'
                else 'reference_no_match')
        return {'status':status,'retrieval':retrieval,'sources':sources}

    @server.tool(annotations=CLAIM,structured_output=False)
    def observe(lease:str|None=None,activation_code:str|None=None,observation_id:str|None=None,
                section:Literal['inventory','counter','action_help','run_context']|None=None,
                item_ref:Annotated[str,Field(pattern=r'^i-[a-f0-9]{12}$')]|None=None,
                page:Annotated[int,Field(strict=True,ge=1,le=10_000)]=1)->list[TextContent]:
        """默认读精简现场及完整选项并发新票据。只在明确授权后用 activation_code。带 lease、当前 observation_id 和 section 是按需读已有票据细节（可按 item_ref 或 page），不刷新现场、权限或票据。"""
        if section is not None:
            out=(reject('invalid_observation_detail') if activation_code is not None or observation_id is None
                 else run.inspect_observation(lease,observation_id,section,item_ref,page))
        elif observation_id is not None or item_ref is not None or page!=1:
            out=reject('invalid_observation_detail')
        else:
            out=render_observation(run.observe(lease,activation_code))
        return [TextContent(type='text',text=wire_json(out))]

    @server.tool(annotations=STEP,structured_output=False)
    def act(lease:str,observation_id:str,option_id:str,reason:str|None=None,decision:DecisionSummary|None=None)->list[TextContent]:
        """选最新观察的一个 option_id，提交公开理由及备选/未知；可在 decision 提交 reason，不能给两份不同理由。有 next_observation 就用新票据，未知回执立即停。动作详解查 api:<kind>。"""
        out=render_action(run.act(lease,observation_id,option_id,reason,decision))
        return [TextContent(type='text',text=wire_json(out))]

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
    serve.add_argument('--rag-index',type=Path,default=DEFAULT_INDEX)
    serve.add_argument('--rag-model-cache',type=Path,default=DEFAULT_MODEL_CACHE)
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
        rag=Rag(args.rag_index.resolve(),args.rag_model_cache.resolve())
        rag.prepare_stdio_runtime()
        make_server(settings,args.live_root.resolve() if args.live_root else None,rag=rag).run(transport='stdio'); return
    if not args.root.is_absolute() or not args.game.is_absolute():
        parser.error('absolute root and game paths required; start the game at the original main menu')
    root=args.root.resolve()
    result=arm(root,settings,args.game,'APIbridge-test-DSH-Skill-'+uuid4().hex[:10],args.days,0)
    code=secrets.token_urlsafe(24)
    write(root/'skill-grant.json',{'activation_hash':digest(code),'scope':result['scope'],'transport':TRANSPORT,'day_limit':args.days})
    print(f"Dedicated QA slot: {result['scope']['slot_id']}\nControl root: {root}\nOne-use activation code: {code}")


if __name__=='__main__':
    cli()
