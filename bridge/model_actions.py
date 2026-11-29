"""Live named QA only: translate one model-selected, currently visible option.
No business policy, retry, hidden stats, or whole-shift runner.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
import time

from pawnshop_mcp.bridge import Game
from pawnshop_mcp.settings import Settings
from pawnshop_mcp.water_appearance import from_item_detail
from pawnshop_mcp.water_memory import read_item_water_memory
from pawnshop_mcp.shift import Audit, CREDIT, Review, Shift, StaleActionBeforeDispatch

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from shopkeeper import arm, permit, read, scope_receipt, write
from production_options import ProductionOptions
from decision_evidence import water_label_from_tooltip
from item_prices import price_fact
from merchant_tools import MerchantTools, ACTIONS as MERCHANT_ACTIONS, INSPECTION, BARGAIN, magnifier_facts
from water_infrastructure import WaterInfrastructure, REPLENISHMENT, NETWORK_ACTIONS
from water_lab import WaterLab, STRIP_ACTIONS, is_water, strip_marked_used
from trade_evidence import budget_blocked_item, credit_after as display_credit_after
from showcase_evidence import ERROR as SHOWCASE_CAPACITY_ERROR, REFRESH as SHOWCASE_CAPACITY_REFRESH, capacity_rejection, placement_blocked

MODEL = read(Path(__file__).resolve().parents[1]/'reference'/'model-route.json')
DISPLAY_NOTICE='当日营业开始后放入展示柜的物品，要到第二天才会生效。请在开店前布置好展示柜。'
RUN_NAME = re.compile(r'APIbridge-test-DSH-ModelQA-[a-f0-9]{10}\Z')
UUID = r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}'


def matches(value, pattern):
    return isinstance(value,str) and re.fullmatch(pattern,value)


def rect(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'))


def reject(code):
    return {'status':'rejected_no_dispatch','code':code}


def amount(text):
    match = CREDIT.fullmatch(text) if isinstance(text,str) else None
    return int(match[1]) if match else None


def display_notice_visible(rows):
    return any(isinstance(row,dict) and row.get('source')=='currently_rendered_text'
               and row.get('text')==DISPLAY_NOTICE for row in rows)


def item_ref(item):
    iid=item.get('item_id')
    return 'i-'+hashlib.sha256(iid.encode()).hexdigest()[:12] if isinstance(iid,str) else None


def exact_pre_callback_rejection(audit,scope,option,error):
    op=option['operation']
    codes={'water.fill':{'stale_state'},'water.drain':{'stale_state'},
           'network.phone':{'native_phone_unavailable','native_world_interaction_blocked',
                            'native_phone_object_unavailable','native_phone_interaction_unavailable'}}
    if op not in (codes.keys() | {'showcase.move'}) or (op=='network.phone' and option['args']!={'open':True}):
        return None
    receipts=list(audit.path.glob('*-dispatch-receipt.json'))
    intents=list(audit.path.glob('*-dispatch-intent.json'))
    if len(receipts)!=1 or len(intents)!=1 or any(audit.path.glob('*-dispatch-effect.json')):
        return None
    sent,got=read(intents[0]),read(receipts[0])
    rid=sent.get('request_id')
    if op=='showcase.move':
        if (capacity_rejection(scope,sent,got,option['args'])
                and str(error)==f'unverified_dispatch:{op}:{rid}:rejected:{SHOWCASE_CAPACITY_ERROR}'):
            return SHOWCASE_CAPACITY_REFRESH
        return None
    why=got.get('data',{}).get('error')
    exact=(bool(rid) and sent.get('identity')==scope and sent.get('operation')==got.get('operation')==op
            and got.get('request_id')==rid and got.get('session_id')==scope['session_id']
            and sent.get('args')==got.get('request',{}).get('args')==option['args']
            and got.get('status')=='rejected' and why in codes[op]
            and str(error)==f'unverified_dispatch:{op}:{rid}:rejected:{why}')
    return ('native_phone_unreachable' if op=='network.phone' else 'stale_native_fixture_refresh') if exact else None


def ledger_matches(ledger,cash):
    return ledger.get('available') is True and ledger.get('actual_cash')==cash and ledger.get('unexplained_cash_delta')==0


def nightly_price(night,cash):
    values=night.get('texts',[])
    total=display_credit_after(values,'总计')
    return total if total is not None and display_credit_after(values,'你的资金')==cash and total<=cash else None


class ModelShift(Shift,WaterLab,ProductionOptions,WaterInfrastructure,MerchantTools):
    item_reference=staticmethod(item_ref)
    day_limit=1
    preflight_kind=None
    preflight_item_ref=None

    def __init__(self,client,scope,audit,root,mode):
        super().__init__(client,scope,audit)
        self.root,self.mode=root,mode

    def dispatch(self, option):
        if (self.root/'STOP.json').exists():
            return reject('operator_paused')
        kind=option['public']['kind']
        if 'control_binding' in option:
            binding=option['control_binding']
            if (option['operation']=='action.execute' and (kind in MERCHANT_ACTIONS or kind in
                    ('close_strip_kit','open_night','ack_morning_report','print_bottle','pay_rent','buy_property','network_browse'))):
                fresh=self.state('actions')
                action_id=option['args']['action_id']
                if sum(a['id']==action_id and a.get('label')==binding['button_label'] and a.get('input')=='click' for a in fresh['data'])!=1:
                    return reject('option_changed_refresh')
            elif kind in ('fill_water','drain_water') and option['operation'] in ('water.fill','water.drain'):
                fresh=self.state('items')
                if not any(r['item_id']==binding['item_id'] and r.get('observation',{}).get('token')==option['args']['item_token']
                           for r in fresh['data']) or not any(r['item_id']==binding['fixture_id'] for r in fresh['data']):
                    return reject('option_changed_refresh')
            else:
                raise Review('unexpected_version_rebind')
            option['args']={**option['args'],'expected_state_version':fresh['state_version']}
            if (self.root/'STOP.json').exists():
                return reject('operator_paused')
        try:
            data=self.change(option['operation'],option['args'],option['verify'])
        except StaleActionBeforeDispatch:
            return reject('stale_native_button_refresh')
        except Review as error:
            # These exact 0.17.8 rejections occur before the original UI callback.
            if stopped:=exact_pre_callback_rejection(self.audit,self.scope,option,error):
                return reject(stopped)
            raise
        receipts=list(self.audit.path.glob('*-dispatch-receipt.json'))
        if len(receipts)!=1:
            raise Review('missing_single_native_receipt')
        receipt=read(receipts[0])
        if (receipt.get('operation')!=option['operation'] or receipt.get('request',{}).get('args')!=option['args']):
            raise Review('native_receipt_request_mismatch')
        if option['operation'] in ('trade.buy','trade.sell'):
            option['after'].update({k:data[k] for k in ('verified','cash_before','cash_after','price','goods') if k in data})
        if kind=='buy_wholesale':
            goods=data.get('goods',[])
            from_scope=option['binding_goods']
            if (data.get('verified') is not True or data.get('mode')!='wholesale' or
                data.get('customer_id')!=option['args']['customer_id'] or data.get('price')!=option['args']['expected_price'] or
                {g.get('item_id') for g in goods}!=set(from_scope) or len(goods)!=len(from_scope) or
                any(g.get('count')!=1 for g in goods) or data.get('cash_before')!=option['binding_cash'] or
                data.get('cash_after')!=option['binding_cash']-data['price']):
                raise Review('wholesale_receipt_cash_or_members_not_verified')
            option['after'].update({k:data[k] for k in ('verified','cash_before','cash_after','price','goods')})
        if kind in ('fill_water','drain_water') and (data.get('verified') is not True or data.get('item_id')!=option['args']['item_id']):
            raise Review('plumbing_original_receipt_not_verified')
        if kind=='inspect_merchandise':
            row=magnifier_facts(data.get('magnifier') or {},option['args']['target_item_id'],option['args']['item_id'])
            if row != option['after']['inspection']:
                raise Review('magnifier_original_same_instance_receipt_mismatch')
        if kind=='close_merchandise_inspection' and data.get('open') is not False:
            raise Review('magnifier_original_close_not_verified')
        if kind=='close_label_panel' and data.get('open') is not False:
            raise Review('original_label_panel_close_not_verified')
        if kind=='scan_water':
            scan=data.get('measurement') or {}
            if (scan.get('available') is not True or scan.get('item_id')!=option['args']['target_item_id'] or
                    scan.get('tool_item_id')!=option['args']['item_id'] or
                    any(scan.get(k)!=v for k,v in option['after']['reading'].items())):
                raise Review('scanner_original_sample_mismatch')
        if kind=='close_scanner' and data.get('open') is not False:
            raise Review('scanner_native_close_mismatch')
        if kind=='collect_fountain' and (data.get('verified') is not True or data.get('item_id')!=option['args']['item_id'] or
                any(data.get(k)!=v for k,v in option['after'].items())):
            raise Review('vending_native_cash_receipt_mismatch')
        if kind=='network_purchase' and (data.get('verified') is not True or
                data.get('official_unlock_event_observed') is not True or data.get('quote_id')!=option['args']['quote_id'] or
                data.get('upgrade_id')!=option['args']['upgrade_id'] or data.get('cash_spent')!=option['after']['cash_paid'] or
                data.get('favor_spent')!=option['after']['favor_paid'] or data.get('cash_after')!=option['after']['cash_after']):
            raise Review('network_native_spend_receipt_mismatch')
        if kind=='test_water_strip':
            if not strip_marked_used(data,option['args']['item_id']):
                raise Review('one_strip_use_not_verified_by_original_receipt')
            option['after']['native_strip_marked_used']=True
        return {'status':'verified','kind':kind,'receipt_id':receipt['request_id'], 'native_operation':receipt['operation'],
                'native_receipt_status':receipt['status'], 'after':option['after']}

    def project(self,*,preflight=False):
        run=self.state('run',True)['data']
        trade=self.trade()
        day=run['day_counter']
        store,cust,cash=trade['store_state'],trade['customer_id'],trade['cash']
        ready=trade['readiness']
        goods=trade['goods']
        safe=ready.get('counter_goods_complete') is True
        empty=safe and not goods
        blocking=any((ready['interaction_blocked'],ready['dialogue_flow_pending'],trade['dialogue_active']))
        panel=self.read('shop.report')
        ledger=self.read('shop.ledger')
        active_report=panel.get('night_report_open') is True
        options={}
        def add(kind,label,op,args,proof=None,extra=None,*,control_binding=None,binding_goods=None,inspection_visit=None):
            after={}
            def observed():
                result=proof()
                if result:
                    after.update(result)
                return bool(result)
            row={'kind':kind,'label':label,**(extra or {})}
            stable=({k:v for k,v in args.items() if k!='expected_state_version'}|{'binding':control_binding}
                    if control_binding else args)
            key='a-'+hashlib.sha256(rect([self.scope,day,store,cust,cash,row,op,stable]).encode()).hexdigest()[:20]
            if key in options:
                raise Review('ambiguous_native_option')
            options[key]={'public':{'option_id':key,**row}, 'operation':op,'args':args,
                          'verify':observed if proof else None,'after':after}
            if control_binding:
                options[key]['control_binding']=control_binding
            if inspection_visit:
                options[key]['inspection_visit']=inspection_visit
            if binding_goods:
                options[key].update(binding_goods=binding_goods,binding_cash=cash)
        def shop(kind,label,action,expected,needs_customer=False):
            def proof():
                current=self.trade()
                if expected(current):
                    return {k:current[k] for k in ('store_state','customer_id','customer_name','queue_count','readiness')}
            add(kind,label,'shop.control',{'action':action,**({'customer_id':cust} if needs_customer else {})},proof)
        if store==2 and not cust and not active_report:
            if ledger.get('available') is True:
                shop('open_shop','打开店铺','open',lambda x:x['store_state']==1)
            elif day==1 and ledger.get('reason')=='start_ledger_before_business_actions':
                add('start_audit','建立原版收支核账基线（不改变现金）','shop.ledger.start',{},
                    lambda: {'ledger_available':True} if self.read('shop.ledger').get('available') is True else None)
        if store==1 and not cust and trade['can_call'] and not blocking and not ready['bell_locked']:
            shop('call_guest','叫下一位顾客','call',lambda x:bool(x['customer_id']))
        public={'available':True,'day':day,'day_limit':self.day_limit,'store_state':store,'cash':cash,'queue_count':trade['queue_count'],
                'customer':{k:trade[k] for k in ('customer_name','intent','arrived','greeting_started','header')}|
                    {'visit_ref': 'v-'+hashlib.sha256(cust.encode()).hexdigest()[:12] if cust else None},
                'dialogue':trade.get('dialogue_history',[])[-8:], 'speech':trade.get('observed_customer_speech',[])[-6:],
                'readiness':ready,'ledger_ready':ledger.get('available') is True,'night_report_open':active_report,
                'night_report':panel.get('night_report_texts',[])[:16] if active_report else []}
        if self.mode=='shift':
            public['run_context']={k:run[k] for k in ('start_scenario_id','difficulty_id','skip_intro') if k in run}
            self.shift_options(public,add,shop,trade,panel,day,store,cust,cash,ready,goods,safe,empty,blocking,active_report,preflight)
        if active_report:
            options={key:o for key,o in options.items() if o['public']['kind']=='ack_morning_report'}
        elif public.get('modal'):
            options={key:o for key,o in options.items() if o['public']['kind']=='ack_display_notice'}
        elif public.get('label_panel'):
            options={key:o for key,o in options.items() if o['public']['kind'] in ('set_water_label','close_label_panel')}
        elif public.get('exclusive_native_surface'):
            allowed=public.pop('exclusive_native_surface')
            options={key:o for key,o in options.items() if o['public']['kind'] in allowed}
        elif public.get('water_lab',{}).get('active'):
            options={key:o for key,o in options.items() if o['public']['kind'] in STRIP_ACTIONS}
        public['options']=[o['public'] for o in options.values()]
        return public,options

    def shift_options(self,public,add,shop,t,panel,day,store,cust,cash,r,goods,safe,empty,blocking,active_report,preflight):
        business=self.read('business.inspect')
        night=business.get('night_services',{}) if store==0 else {}
        obligations=business.get('obligations',{}); rent=obligations.get('rent',{})
        public['rent']={k:rent.get(k) for k in ('active','weekly_amount','current_total','cycle_days_remaining','arrears')}
        if self.equipment_enabled:
            public['property']={'owned':obligations.get('property_paid'),'mortgage_active':obligations.get('paying_mortgage'),
                                'buy_price_planning_only':obligations.get('property_buy_price')}
        if r['negotiation_open']:
            public['negotiation']={'texts':t.get('negotiation_texts',[])[:18],
                'primary':t.get('primary'),'wholesale':t.get('wholesale'),'wholesale_total':t.get('wholesale_total')}
            if self.production_enabled:
                negotiated=business.get('negotiation',{})
                if negotiated.get('source')=='active_native_negotiation_UI':
                    public['negotiation']['needs_and_restrictions_texts']=negotiated.get('needs_and_restrictions_texts',[])[:12]
                    stated=negotiated.get('customer_budget')
                else:
                    stated=None
                tagged=display_credit_after(t.get('negotiation_texts',[]),'顾客预算')
                consistent=type(stated) is int and stated>=0 and tagged in (None,stated)
                public['negotiation']['customer_budget']=stated if consistent else tagged if stated is None else None
                public['negotiation']['budget_evidence']=('native_business_label' if consistent else
                    'active_panel_explicit_budget_text' if stated is None and tagged is not None else 'not_verified')
                public['negotiation']['staged_quote_scope']='current_panel_only'
            if t.get('wholesale',{}).get('available'):
                public['negotiation']['wholesale_adapter_available']=self.production_enabled
                if self.production_enabled:
                    public['negotiation']['wholesale_scope']='all_unowned_goods_in_this_visit_not_a_subset'
        actions=self.state('actions')
        clicks=[x for x in actions['data'] if x.get('input')=='click']
        def click(kind,label,row,proof,extra=None,*,rebind=False):
            add(kind,label,'action.execute',{'action_id':row['id'],'expected_state_version':actions['state_version']},proof,extra,
                control_binding={'button_label':row['label']} if rebind else None)
        def unique(pred):
            rows=[x for x in clicks if pred(x)]
            return rows[0] if len(rows)==1 else None
        def trade_after(control):
            x=self.trade()
            fields=('customer_id','dialogue_active','dialogue_history','observed_customer_speech','greeting_started','cash')
            if any(x.get(k)!=t.get(k) for k in fields):
                return {k:x.get(k) for k in fields}
            if not any(a['id']==control for a in self.state('actions')['data']):
                return {'original_control_no_longer_available':True}
        before_devices={}
        def report_after():
            new_day=self.state('run',True)['data']['day_counter']
            report=self.read('shop.report')
            if new_day==day+1 and report.get('night_report_open') is True:
                ledger=self.read('shop.ledger')
                if ledger_matches(ledger,report.get('cash')) and (not self.production_enabled or
                        ledger.get('cash_reconciled') is True and ledger.get('current_day')==new_day):
                    return {'day':new_day,'cash':report['cash'],'night_report':report.get('night_report_texts',[])[:16],
                            'unexplained_cash_delta':0,'ledger_totals':{k:ledger[k] for k in ('opening_cash','sales_income',
                                'purchases_cost','nightly_services_delta','nightly_other_delta','rent_cost','actual_cash',
                                'network_cash_cost','daytime_converter_cost','vending_collected_income','property_purchase_cost') if k in ledger},
                            **({'device_night_evidence':self.compare_night_devices(before_devices,
                                self.night_devices({iid:a['role'] for iid,a in before_devices.items()}))} if before_devices else {})}
        if active_report:
            if day<=self.day_limit and ledger_matches(self.read('shop.ledger'),cash):
                row=unique(lambda x:x['id'].startswith('button:') and x['label']=='关闭窗口（原版按钮）')
                if row and actions.get('complete') is True and not cust:
                    def acknowledged():
                        report=self.read('shop.report')
                        if (self.state('run',True)['data']['day_counter']==day and
                            report.get('night_report_open') is False and self.trade()['store_state']==2 and
                            ledger_matches(self.read('shop.ledger'),cash)):
                            return {'day':day,'cash':cash,'report_closed':True}
                    click('ack_morning_report','确认原版次晨报告（不自动开店）',row,acknowledged,rebind=True)
            return
        if self.equipment_enabled and self.scanner_panel(public,add,cash):
            public['exclusive_native_surface']=['close_scanner']
            return
        if self.production_enabled and self.label_panel(public,add,cash):
            return
        if self.water_lab_enabled and store in (1,2) and (self.strip_binding or not r['negotiation_open']):
            can_open=(not blocking and safe and r['can_arrange'] and
                      (not cust or t['arrived'] is True and t['greeting_started'] is True))
            if self.water_lab(public,add,t,cash,actions,item_ref,can_open=can_open,preflight=preflight):
                public['counter']=[self.describe_item(g,enrich=not preflight) for g in goods[:25]]
                return
        # Recognize one documented informational modal, not any generic confirmation.
        confirm=unique(lambda x:x['id'].startswith('button:') and x['label']=='确认')
        if actions.get('complete') is True and confirm and all(x is confirm or x['id'].startswith('control_hints:') for x in clicks):
            text=self.state('texts')
            if text.get('complete') is True and display_notice_visible(text['data']):
                public['modal']={'kind':'display_takes_effect_tomorrow','text':DISPLAY_NOTICE}
                def notice_dismissed():
                    view=self.state('texts')
                    if view.get('complete') is True and not display_notice_visible(view['data']):
                        after=self.state('run',True)['data']
                        if after['day_counter']==day and self.trade()['cash']==cash:
                            return {'display_notice_no_longer_visible':True,'day':day,'cash':cash}
                click('ack_display_notice','确认原版展示柜说明（不结束营业）',confirm,notice_dismissed)
            else:
                public['modal']={'kind':'unclassified_native_confirmation'}
            return
        if self.equipment_enabled and store in (1,2) and not cust and (self.phone_session or not blocking):
            if self.network_options(public,add,click,clicks,cash,can_start=not blocking and empty):
                public['exclusive_native_surface']=sorted(NETWORK_ACTIONS)
                return
        arrived=t.get('arrived') is True
        greeted=t.get('greeting_started') is True
        intent=t.get('intent')
        trading=intent in ('BUY','SELL','SELLNBUY')
        if self.merchant_tools_enabled:
            seller=bool(cust and store==1 and arrived and greeted and intent in ('SELL','SELLNBUY'))
            if self.inspection_options(public,add,click,clicks,t,item_ref,
                    can_start=seller and safe and r['can_arrange'] and not blocking and not r['negotiation_open']):
                public['counter']=[self.describe_item(g,enrich=False) for g in goods[:25]]
                public['exclusive_native_surface']=sorted(INSPECTION)
                return
            if not blocking and self.seller_bargaining(public,click,clicks,t,business,item_ref,can_start=seller and safe):
                public['counter']=[self.describe_item(g,enrich=False) for g in goods[:25]]
                public['exclusive_native_surface']=sorted(BARGAIN)
                return
        if cust and store==1 and arrived:
            choices=[x for x in clicks if x['id'].startswith('button:') and x['label'].startswith('[')]
            for row in choices:
                if self.equipment_enabled and any(x in row['label'] for x in ('支付租金','买下店铺')) and sum(
                        x['label']==row['label'] for x in choices)!=1:
                    continue
                if self.equipment_enabled and self.finance_choice(click,row,business,t):
                    continue
                click('answer_dialogue',row['label'],row,lambda row=row:trade_after(row['id']))
            advance=unique(lambda x:x['id'].startswith('advance:'))
            if advance and not choices:
                click('advance_dialogue',advance['label'],advance,lambda:trade_after(advance['id']))
            if r['can_greet'] and not blocking and not r['negotiation_open']:
                shop('greet','交谈／打开议价','greet',lambda x:x['customer_id']==cust and
                     (x['readiness']['negotiation_open'] or x['greeting_started'] or x['dialogue_active']),True)
            # The original UI may close itself after a batch payment. During a
            # scheduled dialogue transition there is no durable close target.
            if r['negotiation_open'] and r['can_close_trade'] and not r.get('dialogue_flow_pending'):
                shop('close_trade','关闭议价面板以整理或挑一件询价（不送客）','close_trade',lambda x:x['customer_id']==cust and not x['readiness']['negotiation_open'],True)
            if t['can_dismiss'] and greeted and not r['negotiation_open'] and not blocking and safe and not any(g.get('owned') is True or g['side']=='back' for g in goods):
                shop('dismiss_guest','本次接待结束，送客','dismiss',lambda x:x['customer_id']!=cust,True)
        if store==1 and not cust and t['queue_count']==0 and t['can_close'] and not r['bell_locked'] and not blocking and empty:
            shop('close_shop','关店（不结算）','close',lambda x:x['store_state']==0)
        def night_view():
            return self.read('business.inspect')['night_services']
        if store==0 and not cust and empty:
            if not night.get('available'):
                row=unique(lambda x:x['id'].startswith('bedroll:'))
                if row:
                    click('open_night','打开夜间服务菜单',row,lambda: {'night_open':True} if night_view().get('available') else None,rebind=True)
            else:
                total=nightly_price(night,cash)
                public['night']={'total':total,'services':[]}
                for service in night.get('rows',[]):
                    sid=service['service_id']; selected=service['selected']
                    price=next((p for text in service.get('displayed_texts',[]) if (p:=amount(text)) is not None),None)
                    name=next((text for text in service.get('displayed_texts',[]) if amount(text) is None),sid)
                    public['night']['services'].append({'service':sid,'label':name,'price':price,'selected':selected})
                    row=unique(lambda x:x['id']==service.get('toggle_action_id'))
                    if row and service['can_toggle'] and type(selected) is bool and price is not None:
                        def toggled(sid=sid,expected=not selected):
                            current=night_view()
                            if any(x['service_id']==sid and x['selected'] is expected for x in current['rows']):
                                return {'service':sid,'selected':expected,'night_total':nightly_price(current,cash)}
                        click('toggle_night',('取消' if selected else '选择')+name,row,toggled,{'price':price})
                row=unique(lambda x:x['id'].startswith('button:') and x.get('label')=='结束营业')
                if row and total is not None:
                    if self.equipment_enabled and preflight and self.preflight_kind=='finish_night':
                        before_devices=self.night_devices()
                    click('finish_night','支付所有已选项目并结束营业',row,report_after,{'price':total})
        public['counter']=[self.describe_item(g,enrich=not preflight) for g in goods[:25]]
        if self.production_enabled and r['negotiation_open'] and safe and intent in ('BUY','SELLNBUY'):
            # Bind against all staged instances, not the public counter preview (which is capped).
            blocked=budget_blocked_item(public['negotiation'],[self.describe_item(g,enrich=False) for g in goods])
            if blocked:
                public['negotiation']['budget_blocked_item']=blocked
        if (store in (1,2) and not r['negotiation_open'] and r['can_arrange'] and safe
            and not blocking and (not cust or (arrived and greeted))):
            # Share native reads only inside this projection (never with the act preflight or effect proof).
            details={}
            items=self.inventory_options(public,add,t,store,cust,goods,preflight,details=details)
            if self.equipment_enabled:
                self.equipment_options(public,add,click,clicks,t,items,item_ref,details)
                self.add_scans(public,add,t,items,item_ref,details)
            if self.production_enabled and self.preflight_kind in (None,'fill_water','drain_water',
                    'purify_water','pour_water','open_label_panel'):
                self.production_options(public,add,t,cash,item_ref,view=items,details=details)
        if night.get('available') or blocking:
            return
        staged=[g for g in goods if g['side']=='back']
        # The negotiation tablet can cover unrelated front goods. For just one staged
        # item the native trade operation separately verifies actual target count,
        # identity, ownership and expected quote before invoking the original button.
        # Full projection remains required for stock moves, departure, and closure.
        primary=t['primary']
        if self.production_enabled:
            self.wholesale_option(add,t,cust,cash,safe,arrived,greeted,goods,staged)
        if not safe and not (r['negotiation_open'] and len(staged)==1 and primary.get('available') is True):
            return
        stock=t.get('containers',{}).get('stock')
        for g in goods[:25]:
            iid,tok=g.get('item_id'),g.get('item_token')
            if not iid or not tok:
                continue
            label=g['label']; item={'item_id':iid,'item_token':tok}
            detail={'item':label,'item_ref':item_ref(g),'side':g['side'],'count':g.get('count')}
            if safe and g.get('owned') is True and stock and not r['negotiation_open'] and r['can_arrange']:
                def stowed(iid=iid):
                    if not any(x['item_id']==iid for x in self.trade()['goods']):
                        items=self.state('items')['data']
                        if any(x['item_id']==iid and x.get('container_id')==stock for x in items):
                            return {'destination':'stock','item_id':iid}
                add('stow_owned','收入库存：'+label,'items.move',{'container_id':stock,**item},stowed,detail)
            if safe and cust and store==1 and arrived and greeted and trading and not r['negotiation_open'] and r['can_arrange'] and g.get('owned') is False:
                back=g['side']=='back'
                for_lot=(self.production_enabled and staged and all(x.get('owned') is False for x in staged)
                         and intent in ('SELL','SELLNBUY'))
                if back or (g['side']=='front' and (not staged or for_lot) and g.get('count')==1):
                    side='front' if back else 'back'
                    def moved(iid=iid,side=side):
                        x=self.trade()
                        if x['customer_id']==cust and any(v['item_id']==iid and v['side']==side for v in x['goods']):
                            return {'side':side,'item_id':iid}
                    add('return_item' if back else 'stage_for_wholesale' if for_lot else 'stage_for_quote',
                        ('退回：' if back else '暂存整批成员（原版批发不支持自选子集，不付款）：' if for_lot else '摆一件到后柜，再打开议价查单价：')+label,
                        'trade.stage',{'customer_id':cust,'side':side,**item},moved,detail)
            if (cust and store==1 and arrived and greeted and r['negotiation_open'] and len(staged)==1
                    and g['side']=='back' and primary.get('available') is True and isinstance(g.get('owned'),bool)):
                price=g.get('offer'); owned=g['owned']
                wanted=('BUY','SELLNBUY') if owned else ('SELL','SELLNBUY')
                verb='出售' if owned else '购买'
                native_confirms_single=(g.get('count')==1 and isinstance(primary.get('label'),str)
                    and re.fullmatch(verb+r'\s*1\s*(?:件)?\s*物品',primary['label']) is not None)
                if (intent in wanted and (safe or native_confirms_single) and type(price) is int and price>=0
                        and (owned and not g.get('refusal') or not owned and price<=cash)):
                    add('sell_one' if owned else 'buy_one',('出售：' if owned else '买入：')+label,
                        'trade.sell' if owned else 'trade.buy', {'customer_id':cust,'expected_price':price,**item},
                        extra={**detail,'price':price,**({'replenishment_candidate':True} if self.equipment_enabled and not owned and label in REPLENISHMENT else {})})


    def wholesale_option(self,add,t,cust,cash,safe,arrived,greeted,goods,staged):
        total=t.get('wholesale_total')
        if (not safe or not cust or not arrived or not greeted or t['intent'] not in ('SELL','SELLNBUY')
            or not t['readiness']['negotiation_open'] or t.get('wholesale',{}).get('available') is not True
            or len(staged)<2 or len(staged)!=len(goods) or type(total) is not int or not 0<=total<=cash
            or any(g.get('owned') is not False or g.get('count')!=1 or not g.get('item_id') for g in staged)):
            return
        members=sorted(staged,key=lambda g:g['item_id'])
        ids=[g['item_id'] for g in members]
        if len(set(ids))!=len(ids):
            return
        add('buy_wholesale','按原版整批总价买下后柜全部暂存商品','trade.wholesale',
            {'customer_id':cust,'expected_price':total},extra={'price':total,
                'lot_members':[{'item_ref':item_ref(g),'item':g['label']} for g in members]},binding_goods=ids)


    def describe_item(self,item,*,enrich=True,details=None):
        fields=('label','side','owned','offer','count','location','refusal')
        public={k:item[k] for k in fields if k in item}
        public['item_ref']=item_ref(item)
        if self.merchant_tools_enabled:
            if value:=price_fact(item.get('label')):
                public['catalog_base_price']=value
        if item.get('side') in ('front','back'):
            price=item.get('offer')
            public['quote_state']=('native_single_quote' if type(price) is int and price>=0 else
                                    'front_no_single_quote' if item['side']=='front' else 'single_quote_not_visible')
        if enrich and (item.get('side') in ('front','back') or is_water(item.get('label'))):
            iid,token=item.get('item_id'),item.get('item_token') or item.get('observation',{}).get('token')
            if iid and token:
                detail=self.detail_for_projection({'item_id':iid,'item_token':token},details)
                if not detail:
                    return {**public,'water_appearance':{'available':False,'reason':'native_detail_unavailable'},
                            'water_memory':{'available':False,'reason':'native_detail_unavailable'}}
                look=from_item_detail(detail,iid,token)
                memory=read_item_water_memory(detail,iid,token)
                public['water_appearance']=look
                public['water_memory']=memory
                if detail.get('valid') and detail.get('item_token')==token:
                    public['visible_tooltip']=detail.get('text','')[:420]
                    if look.get('available') is True and look.get('declared_label') is None:
                        if label:=water_label_from_tooltip(public['visible_tooltip']):
                            public['water_appearance']=look|{'declared_label':label,
                                'declared_label_source':'exact_native_water_tooltip_tag'}
        return public

    def inventory_options(self,public,add,t,store,cust,goods,preflight,*,details=None):
        stock=t.get('containers',{}).get('stock')
        back=t.get('containers',{}).get('back')
        display=self.read('showcase.inspect')
        if self.production_enabled:
            public['showcase']={k:display[k] for k in ('open','customer_information','native_sales_model') if k in display}
            public['showcase']['customer_forecast_state']=('visible_native_text' if display.get('customer_information')
                                                         else 'not_visible_or_no_text')
        shelf=display.get('container_id') if (display.get('container') or {}).get('content_complete') is True else None
        items=self.state('items')
        inventory=[i for i in items['data'] if i.get('container_id') and i['container_id'] in (stock,shelf)][:32]
        public['inventory']=[]
        for item in inventory:
            iid,token=item['item_id'],item.get('observation',{}).get('token')
            cid,label=item['container_id'],item['label']
            listed=self.describe_item(item,enrich=not preflight,details=details)
            listed['storage_group']='showcase' if cid==shelf else 'stock'
            public['inventory'].append(listed)
            if not token or item['count']!=1:
                continue
            # Mechanism eligibility only: inventory items are options, not ranked or auto-selected.
            at_shelf=cid==shelf
            can_stage=(store==1 and t['intent'] in ('BUY','SELLNBUY') and bool(cust and back)
                       and not any(g['side']=='back' for g in goods))
            if at_shelf or can_stage:
                dest=back if can_stage else stock
                if not dest:
                    continue
                def moved(iid=iid,dest=dest):
                    if any(i['item_id']==iid and i.get('container_id')==dest for i in self.state('items')['data']):
                        return {'destination':'back' if dest==back else 'stock','item_id':iid}
                add('present_for_sale' if can_stage else 'unstock',('移到后柜展示报价：' if can_stage else '撤回库存：')+label,
                    'items.move',{'item_id':iid,'item_token':token,'count':1,'container_id':dest},moved,{'item':label,'item_ref':item_ref(item)})
            if shelf and not at_shelf and not cust:
                # Native grid/admission only, not merchandising policy. Do not spend
                # preflight reads for display when the model chose a different action.
                if preflight and (self.preflight_kind not in (None,'display_item') or
                                  self.preflight_item_ref not in (None,item_ref(item))):
                    continue
                query={'item_id':iid,'count':1,'container_id':shelf}
                try:
                    admission=self.read('storage.accepts',query)
                except Review as error:
                    if str(error)!='cannot_read:storage.accepts':
                        raise
                    admission={}
                if placement_blocked(admission,query):
                    listed['showcase_placement']='native_blocked_for_current_layout'
                    continue
                def stocked(iid=iid):
                    s=self.read('showcase.inspect')
                    if iid in (s.get('container') or {}).get('members',[]):
                        return {'destination':'showcase','item_id':iid}
                add('display_item','放到展示柜：'+label,'showcase.move',
                    {'action':'stock','item_id':iid,'item_token':token,'count':1,'container_id':shelf},stocked,{'item':label,'item_ref':item_ref(item)})
        return items


def session(root,settings,game,request):
    p=permit(root)
    live=read(root/'model-live.json')
    scope=scope_receipt(root,p)
    owner=read(settings.index.parent/'water-attempts'/str(scope['slot_id'])/'dsh-owner.json')
    if (not RUN_NAME.fullmatch(p['name']) or owner!={'test_root':str(root),'scope':scope}
        or live.get('scope')!=scope or live.get('mode') not in ('probe','shift') or p['days']!=1):
        raise Review('invalid_model_live_permit')
    basic={'op','job','session_id'}
    expected=basic if request['op']=='model_live_observe' else basic|{'option_id','dispatch_id','call'}
    if set(request)!=expected:
        return reject('invalid_live_envelope')
    if not matches(request.get('job'),UUID) or not matches(request.get('session_id'),'session-'+UUID):
        raise Review('invalid_model_live_session')
    if (root/'STOP.json').exists() or (root/'pending').exists():
        return reject('model_live_frozen')
    claim={'job':request['job'],'session_id':request['session_id']}
    path=root/'model-job.json'
    try:
        write(path,claim)
    except FileExistsError:
        if read(path)!=claim:
            return reject('live_run_already_bound')
    op=request['op']
    dispatch=request.get('dispatch_id')
    base=root/'native-audit'
    if op=='model_live_observe':
        import uuid
        directory=base/f'observe-{uuid.uuid4().hex}'
    elif op=='model_live_act' and matches(dispatch,UUID):
        call=request.get('call',{})
        if (not isinstance(call,dict) or call.get('name')!='pawnshop_act' or call.get('multipleWrites') is not False
            or any(call.get(k)!=v for k,v in MODEL.items()) or not matches(call.get('id'),r'[\w.:/-]{1,180}')):
            return reject('model_tool_not_bound')
        directory=base/dispatch
    else:
        return reject('invalid_live_operation')
    directory.mkdir(parents=True,exist_ok=False)
    audit=Audit(directory)
    audit.log('model-binding',{'identity':scope,**claim,'dispatch_id':dispatch,'call':request.get('call'),'option':request.get('option_id')})
    head=ModelShift(game.client(),scope,audit,root,live['mode'])
    if op=='model_live_observe':
        result=head.project()[0]
        audit.log('model-observation',result)
        return result
    # Atomic inter-process reservation; a crash leaves it in place. A separate
    # exclusive audit directory permanently consumes each dispatch ID.
    lock=root/'pending'
    try:
        lock.mkdir()
    except FileExistsError:
        return reject('live_step_in_flight')
    completed=False
    try:
        write(lock/'intent.json',{'dispatch_id':dispatch,**claim})
        snapshot,options=head.project(preflight=True)
        key=request.get('option_id')
        option=options.get(key) if isinstance(key,str) else None
        if option is None:
            outcome=reject('option_changed_refresh')
        elif snapshot['day']!=1:
            outcome=reject('test_day_already_finished')
        else:
            outcome=head.dispatch(option)
        audit.log('model-outcome',outcome)
        completed=True
        return outcome
    finally:
        if completed:
            (lock/'intent.json').unlink()
            lock.rmdir()


if __name__=='__main__':
    parser=argparse.ArgumentParser(description='Create a new, normal Water Merchant test save; does not open shop.')
    for option in ('config','root','game','name'):
        parser.add_argument('--'+option,required=True)
    parser.add_argument('--mode',choices=['probe','shift'],required=True)
    parser.add_argument('--confirm-named-test',action='store_true',required=True)
    args=parser.parse_args()
    if not RUN_NAME.fullmatch(args.name) or not Path(args.root).is_absolute():
        parser.error('expected a unique absolute QA path and name APIbridge-test-DSH-ModelQA-<10 hex>')
    root=Path(args.root).resolve()
    result=arm(root,Settings.load(Path(args.config)),Path(args.game),args.name,1,0)
    write(root/'model-live.json',{'mode':args.mode,'scope':result['scope'],'format':1})
    print(rect(result))
