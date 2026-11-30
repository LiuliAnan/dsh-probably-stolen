"""Synthetic native counter/volume fixture, based on manually observed 366 events.

No test below connects to the running game, creates a slot or calls APIbridge.
"""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'integrations'/'dsh'/'legacy'/'bridge'))
import field_policy as field
import operating_policy as economy
from pawnshop_skill_mcp.field_knowledge import field_lookup, pack
from keeper_route import ShopkeeperShift
from shopkeeper import operator_day, preopening_ready, ui_state, validate_order
from pawnshop_mcp.shift import Review
from unittest.mock import Mock, patch


class Counter(ShopkeeperShift):
    def __init__(self, *, unknown=False):
        self.plan={'program':'water','equipment_cap':0}
        self.policy=economy.DEFAULT; self.sale_evidence={}
        self.equipment=None
        self.day=3
        self.pending=[{'final_id':id,'amount_ml':ml,'product':{'grade':grade},'origin':'starter','strips_used':1,'day':3}
                      for id,ml,grade in [('large',2000,'优质水'),('a',750,'优质水'),('b',750,'优质水')]]
        self.wallet, self.budget=309,120
        self.open=False
        self.quoted=[]
        self.items={id:{'item_id':id,'count':1,'container_id':'shelf','label':'瓶装水（大）' if id=='large' else '瓶装水（标准）'}
                    for id in ('large','a','b')}
        self.empty={'item_id':'customer-bottle','side':'front','owned':False,'count':1,
                    'item_token':'token','label':'瓶装水（标准）'}
        self.unknown=unknown
        self.requests=[];self.water_sales=[];self.package_buys=[];self.special_trades=[]
        self.audit=type('Audit',(),{'log':lambda *args:None})()

    def trade(self):
        back=next((r for r in self.items.values() if r['container_id']=='back'),None)
        wanted=[self.empty] if self.empty else []
        if back:
            p=148 if back['item_id']=='large' else 57
            wanted.append(back|{'side':'back','owned':True,'item_token':'token','offer':p if p<=self.budget else None,
                                'refusal':None if p<=self.budget else '预算不足'})
        buy=any(r['side']=='back' and r['owned'] is False for r in wanted)
        return {'customer_id':'c','customer_name':'星际客','intent':'SELLNBUY','header':'吸引原因： 展示柜内的水','goods':wanted,
                'observed_customer_speech':['基础水就行，如果你有优质水也可以！'],'cash':self.wallet,
                'containers':{'stock':'stock','back':'back'},
                'readiness':{'negotiation_open':self.open,'can_arrange':True,'counter_goods_complete':True},'primary':{'available':True,'label':'购买1物品' if buy else '出售1物品'},
                'negotiation_texts':['你的资金',f'{self.wallet}<sprite name="c" tint=1 >'] if buy else ['顾客预算',f'{self.budget}<sprite name="c" tint=1 >']}

    def panel(self, c, opened):
        self.open=opened
        return self.trade()

    def read(self,op,args):
        assert op=='items.detail'
        return {'item_id':args['item_id'],'text':self.info(args['item_id'])}

    def purchase_surface(self,c):
        return self.panel(c,False)

    def rent(self):return 200
    def owned_machines(self,stock):return []
    def shelf(self):return {'container_id':'shelf'}
    def visible(self, ident):return self.items.get(ident)
    def state(self,name):return {'data':list(self.items.values())}
    def preview(self,r,dest):return dest=='shelf'
    def selected_move(self, r, dest, **_kw):
        if dest=='shelf' and r['container_id']=='back':
            # 375: preflight passes, but the late-restock modal masks all items.
            raise Review('retail_item_not_observed_at_destination')
        self.items[r['item_id']]=r|{'container_id':dest}
        if dest=='back':self.quoted.append(r['item_id'])
    def wait(self, f, reason):
        if not (value:=f()):raise Review(reason)
        return value
    def info(self, ident):
        if ident=='customer-bottle': return '0 ml / 750 ml'
        batch=next(p for p in self.pending if p['final_id']==ident)
        ml=batch['amount_ml']
        return f"{ml} ml / {ml} ml\n[标签] {batch['product']['grade']}"
    def customer_plan(self,*_a,**_kw):pass

    def change(self, op, args, proof=None):
        self.requests.append((op,args))
        iid=args['item_id']
        if self.unknown:
            raise Review('unknown_native_receipt_do_not_retry')
        if op=='trade.stage':
            self.empty=self.empty|{'side':args.get('side','back'),'offer':5}
            return {'verified':True}
        before=self.wallet
        p=args['expected_price']
        if op=='trade.sell':
            self.wallet+=p;self.budget-=p;del self.items[iid]
        else:
            self.wallet-=p
            self.items[iid]={'item_id':iid,'count':1,'container_id':'back','label':self.empty['label']}
            self.empty=None
        return {'verified':True,'status':'completed','mode':op.split('.')[1],'customer_id':'c','price':p,
                'cash_before':before,'cash_after':self.wallet,'day':3,'goods':[{'item_id':iid,'count':1}]}


class NightBench(ShopkeeperShift):
    """Known storage layout and original-size moves, not a claimed game result."""
    def __init__(self):
        self.plan={'program':'water'}
        self.overnight=None;self.pending=[];self.field_issues=[];self.events=[];self.raw_purchases=[];self.used_strips=set()
        self.assets={i:{'item_id':i,'container_id':'stock','count':1,'label':name} for i,name in
                     [('machine','净水器'),('kit','水质检测试剂盒'),('labeler','标签打印机'),
                      ('raw','桶装水'),('measure','瓶装水（标准）'),('batch','瓶装水（大）')]}
        self.liquid={'raw':[6000,6000,'铁锈水'],'measure':[0,750,None],'batch':[0,2000,None]}
        self.energy=25
        self.powerslot={'container_id':'power','role':'power','content_complete':True,'action_exposed':True,'members':['cell']}

    def trade(self):return {'cash':400,'containers':{'stock':'stock'}}
    def owned_machines(self,stock):return [self.assets['machine']]
    def find_named(self,label):return next((r for r in self.assets.values() if r['label']==label),None)
    def field_strip_inventory(self,stock):return self.assets['kit'],3
    def state(self,name):return {'data':list(self.assets.values())}
    def preview(self,r,dest):return True
    def visible(self,ident):return self.assets.get(ident)
    def use_box(self,*_):pass
    def wait(self,f,msg):return f()
    def machine(self,ident):
        wat={'container_id':'water','role':'water_container','content_complete':True,'action_exposed':True,
             'members':[i for i,r in self.assets.items() if r['container_id']=='water']}
        return {'containers':[wat,self.powerslot],'condition_checks':[{'check':'native_can_supply_whole_cycle','value':True}]}
    def info(self,ident):
        ml,cap,label=self.liquid[ident]
        return f'{ml} ml / {cap} ml'+(f'\n[标签] {label}' if label and ml else '')
    def read(self,op,args):
        if op=='items.detail':
            return {'item_id':args['item_id'],'valid':True,'text':self.info(args['item_id'])}
        assert op=='power.inspect' and args=={'item_id':'cell'}
        return {'item_id':'cell','source':'ordinary_native_tooltip','energy_kj':self.energy,'capacity_kj':100}
    def apply(self,source,dest,proof):
        s,d=self.liquid[source],self.liquid[dest]; move=min(s[0],d[1]-d[0]);s[0]-=move;d[0]+=move;d[2]=s[2]
        assert proof()
    def selected_move(self,row,dest):self.assets[row['item_id']]['container_id']=dest
    def change(self,*args,**kwargs):raise AssertionError('stored raw path must not call faucet')
    def stage(self,code,**data):self.events.append((code,data))
    def scan(self,ident,kit):
        self.used_strips.add(f'strip:{len(self.used_strips)+1}')
        return {'item_id':ident,'purity':'99.01','grade':'优质水','label':self.liquid[ident][2]}
    def label_bottle(self,product,tool,kit):
        self.liquid[product['item_id']][2]=product['grade']
        return product|{'label':product['grade']}


class FieldTests(unittest.TestCase):
    def test_rule_queries_have_resolvable_distinct_sources(self):
        result=field_lookup('rules','2.25 L 出水为什么不是优质，要补药吗','shift')
        self.assertEqual(result[0]['id'],'water:large-night')
        for row in pack()['cards']:
            self.assertTrue(all(field_lookup('section',r,row['topic']) for r in row['references']))
        guide=field_lookup('section','guide-v1.2:p24-25','shift')[0]
        sample=field_lookup('section','run366:D4','shift')[0]
        self.assertEqual((guide['kind'], sample['kind']),('guide','sample'))
        self.assertIn('99.28',sample['excerpt'])
        self.assertEqual(field_lookup('rules','并不存在的受支持设备','trade'),[])

    def test_only_exact_native_waste_offer_may_be_refused_without_a_choice(self):
        t={'intent':'DIALOGUE','customer_name':'企业废弃物管理员','customer_id':'w','arrived':True,
           'can_dismiss':True,'dialogue_active':False,'cash':362,
           'readiness':{'negotiation_open':False,'bell_locked':False,'interaction_blocked':False,
                        'counter_goods_complete':True},
           'goods':[{'label':'放射性废料','item_id':str(i),'owned':False,'side':'front','count':1} for i in range(5)]}
        labels={'[接收1桶]','[接收3桶]','[接收5桶]'}
        self.assertTrue(field.can_decline_waste(t,labels))
        self.assertFalse(field.can_decline_waste(t,labels|{'[签约]'}))
        self.assertFalse(field.can_decline_waste(t|{'can_dismiss':False},labels))
        self.assertFalse(field.can_decline_waste(t|{'customer_name':'陌生人'},labels))
        self.assertFalse(field.can_decline_waste(t|{'goods':t['goods'][:-1]+[t['goods'][-1]|{'owned':True}]},labels))

    def test_certification_ignores_price_tag_not_conflicting_water_label(self):
        batch={'amount_ml':750,'product':{'grade':'优质水'}}
        tooltip='750 ml / 750 ml\n[标签] 优质水\n[标签] 零售加价'
        field.verify_bottle(tooltip,batch)
        for text in (tooltip+'\n[标签] 基础水',tooltip+'\n[标签] 优质水',tooltip.replace('750 ml /','450 ml /',1)):
            with self.assertRaises(Review):
                field.verify_bottle(text,batch)

    def test_budget_and_packaging(self):
        self.assertEqual(field.spendable(249,200,45),4)
        self.assertEqual(field.spendable(500,None,45),0)
        self.assertEqual(field.package_candidate('瓶装水（标准）',0,750,empty_capacities=[],available=50),5)
        self.assertEqual(field.package_candidate('瓶装水（标准）',10,750,empty_capacities=[],available=50),0)
        self.assertEqual(field.package_candidate('瓶装水（标准）',0,750,empty_capacities=[750],available=50),5)
        self.assertEqual(field.package_candidate('瓶装水（标准）',0,750,empty_capacities=[750,750],available=50),0)
        self.assertEqual(field.package_candidate('桶装水',0,6000,empty_capacities=[],available=50),0)

    def test_bottle_sales_with_buyer_empty_and_budget_fallback_then_repurchase(self):
        c=Counter()
        c.handle_customer(c.trade(),purchases=False)
        self.assertEqual(c.quoted,['a','b'])
        self.assertEqual(c.visible('large')['container_id'],'shelf')
        self.assertEqual([v[1]['price'] for v in c.water_sales],[57,57])
        self.assertEqual(c.wallet,418)
        self.assertEqual(c.visible('customer-bottle')['container_id'],'stock')
        self.assertEqual([r[0] for r in c.requests],['trade.sell','trade.sell','trade.stage','trade.buy'])

    def test_rev13_alternative_does_not_override_other_requirements(self):
        c=Counter()
        t=c.trade()
        self.assertEqual(field.assess(t)['minimum_grade'],'基础水')
        for evidence in ('我不收基础水。','我需要两瓶优质水。','只要优质水。'):
            result=field.assess(t|{'observed_customer_speech':t['observed_customer_speech']+[evidence]})
            self.assertEqual(result['kind'],'water_requirements_unclear')
        self.assertEqual(field.assess(t|{'negotiation_texts':['感兴趣的商品','优质水','顾客预算','120信用点']})['kind'],
                         'water_requirements_unclear')
        self.assertNotEqual(field.assess(t|{'header':'','observed_customer_speech':['基础水不行，优质水也可以！']})['kind'],
                            'water_buyer')

    def test_unknown_settlement_stops_without_a_second_sale_or_empty_purchase(self):
        c=Counter(unknown=True)
        with self.assertRaisesRegex(Review,'unknown_native_receipt'):
            c.sell_field_water('c')
        self.assertEqual([r[0] for r in c.requests],['trade.sell'])
        self.assertEqual(c.quoted,['a'])
        self.assertEqual(c.wallet,309)

    def test_rev13_interstellar_restriction_does_not_hide_bottled_water_sale(self):
        c=Counter()
        def attach_panel(counter, *, refuse=False):
            native_trade=counter.trade
            def visit():
                t=native_trade()
                if t['primary']['label'].startswith('出售'):
                    t['negotiation_texts'][:0]=['买卖','限制条件：','拒绝违禁品']
                    good=next((g for g in t['goods'] if g['side']=='back' and g.get('offer')),None)
                    if good:
                        t['primary']['label']='出售1物品'
                        good['source']='native_counter_negotiation_UI'
                        t['negotiation_texts'][3:3]=[good['label'],f"{good['offer']}<sprite name=\"c\" tint=1 >",
                                                     '品相','-优质水 (+50%)','市场与商人','-零售加价 (+15%)']
                t['observed_customer_speech']=['喂！我想买些水。','基础水就行，如果你有优质水也可以！','我有192信用点']
                if refuse:
                    for row in t['goods']:
                        if row['side']=='back':row['refusal']='拒绝违禁品'
                return t
            counter.trade=visit
        attach_panel(c)
        self.assertEqual(field.assess(c.trade())['restrictions'],['拒绝违禁品'])
        self.assertTrue(c.sell_field_water('c'))
        self.assertEqual([tx['price'] for _,tx in c.water_sales],[57,57])
        t=c.trade()
        t['negotiation_texts'].insert(3,'只要纯水')
        self.assertEqual(field.assess(t)['kind'],'water_requirements_unclear')
        refused=Counter()
        attach_panel(refused,refuse=True)
        self.assertFalse(refused.sell_field_water('c'))
        self.assertEqual(refused.requests,[])

    def test_native_valuation_row_is_not_a_customer_requirement(self):
        label='瓶装水（标准）'
        credit='57<sprite name="c" tint=1 >'
        t={'intent':'SELLNBUY','observed_customer_speech':['基础水就行，如果你有优质水也可以！'],
           'readiness':{'negotiation_open':True,'counter_goods_complete':True},'primary':{'label':'出售1物品'},
           'goods':[{'owned':True,'side':'back','label':label,'count':1,'offer':57,'source':'native_counter_negotiation_UI'}],
           'negotiation_texts':['买卖','限制条件：','拒绝违禁品',label,credit,'品相','-优质水 (+50%)',
                                '市场与商人','-零售加价 (+15%)','顾客预算','184<sprite name="c" tint=1 >']}
        original=t['negotiation_texts'].copy()
        self.assertEqual(field.assess(t)['restrictions'],['拒绝违禁品'])
        self.assertEqual(field.assess(t)['kind'],'water_buyer')
        self.assertEqual(t['negotiation_texts'],original)
        for unknown in ('只要纯水','未知条件'):
            for i in (3,9):
                self.assertEqual(field.assess(t|{'negotiation_texts':original[:i]+[unknown]+original[i:]})['kind'],
                                 'water_requirements_unclear')
        self.assertEqual(field.assess(t|{'goods':[t['goods'][0]|{'offer':58}]})['kind'],'water_requirements_unclear')
        self.assertEqual(field.assess(t|{'negotiation_texts':original[:9]+[label,credit]+original[9:]})['kind'],
                         'water_requirements_unclear')

    def test_below_floor_quote_from_showcase_is_stored_not_sold(self):
        c=Counter()
        c.pending=c.pending[1:2]
        c.items={'a':c.items['a']}
        c.pending[0]['product']['grade']='基础水'
        c.items['a']['label']='瓶装水（标准）'
        trade=c.trade
        def low_quote():
            view=trade()
            for row in view['goods']:
                if row['side']=='back':row['offer']=40
            return view
        c.trade=low_quote
        c.rent=lambda:0
        self.assertFalse(c.sell_field_water('c'))
        self.assertEqual(c.quoted,['a'])
        self.assertEqual(c.requests,[])
        self.assertEqual(c.visible('a')['container_id'],'stock')
        self.assertEqual(c.pending[0]['profitable_basic_hold_days'],[3])

    def test_small_batch_gate_requires_stock_and_test(self):
        args=dict(strips=2,bucket_ml=0,measure_ml=750,machine_ready=True,faucet_ready=True,output_capacity_ml=1500)
        self.assertEqual(field.night_plan(**args),'load_1500_ml')
        self.assertEqual(field.night_plan(**(args|{'bucket_ml':6000})),'missing_reusable_empty_containers')
        self.assertEqual(field.night_plan(**(args|{'output_capacity_ml':750})),'missing_reusable_empty_containers')
        self.assertEqual(field.night_plan(**(args|{'strips':1})),'load_1500_ml')
        self.assertEqual(field.night_plan(**(args|{'strips':0})),'need_final_test')
        self.assertEqual(field.night_plan(**(args|{'machine_ready':False})),'power_or_machine_unavailable')
        self.assertEqual(field.night_plan(**(args|{'faucet_ready':False})),'native_source_unavailable')

    def test_starter_reservoir_small_night_and_separate_morning_test(self):
        b=NightBench()
        b.queue_field_overnight(3)
        self.assertEqual(tuple(b.liquid['raw'][:2]),(4500,6000))
        self.assertEqual(tuple(b.liquid['measure'][:2]),(0,750))
        self.assertEqual(b.liquid['batch'][0],1500)
        self.assertEqual(b.overnight['before']['origin'],'starter_bucket')
        self.assertFalse(b.overnight['before']['measured'])
        b.collect_field_overnight(4)
        self.assertFalse(b.pending)
        self.assertEqual(b.visible('batch')['container_id'],'water')
        b.energy=21
        b.collect_field_overnight(4)
        self.assertIsNone(b.overnight)
        self.assertEqual(b.pending[0]['product']['grade'],'优质水')
        self.assertEqual(b.visible('batch')['container_id'],'stock')

    def test_750_ml_fallback_uses_the_final_bottle_without_double_pour(self):
        b=NightBench()
        del b.assets['batch'],b.liquid['batch']
        b.queue_field_overnight(4)
        self.assertEqual(b.overnight['item_id'],'measure')
        self.assertEqual((b.overnight['amount_ml'],b.overnight['capacity_ml']),(750,750))
        self.assertEqual(b.liquid['raw'][0],5250)
        self.assertEqual(b.visible('measure')['container_id'],'water')
        b.energy=21
        b.collect_field_overnight(5)
        self.assertIsNone(b.overnight)
        self.assertEqual([(r['amount_ml'],r['product']['grade']) for r in b.pending],[(750,'优质水')])

    def test_no_small_batch_load_if_native_slot_rejects_the_bottle(self):
        b=NightBench()
        del b.assets['batch'],b.liquid['batch']
        b.preview=lambda *_:False
        b.queue_field_overnight(4)
        self.assertIsNone(b.overnight)
        self.assertEqual(b.liquid['raw'][0],6000)
        self.assertEqual(b.liquid['measure'][0],0)
        self.assertEqual(b.field_issues[-1]['reason'],'water_slot_not_empty_or_reachable')

    def test_loaded_small_batch_is_not_claimed_as_product_without_energy_use(self):
        b=NightBench()
        del b.assets['batch'],b.liquid['batch']
        b.queue_field_overnight(4)
        task=b.overnight.copy()
        b.scan=Mock(side_effect=AssertionError('unprocessed water must not be measured as a product'))
        b.collect_field_overnight(5)
        self.assertEqual(b.overnight,task)
        self.assertFalse(b.pending)
        self.assertFalse(b.scan.called)
        self.assertEqual(b.field_issues[-1]['reason'],'power_or_machine_unavailable')
        self.assertTrue(b.field_issues[-1]['keep_in_machine'])

    def test_processed_small_batch_below_retail_grade_is_held_not_sold(self):
        b=NightBench()
        del b.assets['batch'],b.liquid['batch']
        b.queue_field_overnight(4)
        b.energy=21
        b.scan=lambda ident,kit:{'item_id':ident,'purity':'97.56','grade':'幽灵水','label':'铁锈水'}
        b.label_bottle=Mock(side_effect=AssertionError('not for sale'))
        b.collect_field_overnight(5)
        self.assertFalse(b.pending)
        self.assertIsNone(b.overnight)
        self.assertFalse(b.label_bottle.called)
        self.assertEqual(b.visible('measure')['container_id'],'stock')
        self.assertEqual(b.field_issues[-1]['reason'],'postnight_below_retail_grade')

    def test_final_receipt_is_visible_without_a_live_active_day(self):
        with TemporaryDirectory() as temp:
            root=Path(temp)
            (root/'permit.json').touch()
            folder=root/'day-1'
            folder.mkdir()
            (folder/'result.json').write_text(json.dumps({'status':'shift_verified','day_before':1}),encoding='utf-8')
            (folder/'00003-dispatch-effect.json').write_text(json.dumps({'operation':'shop.close','observed':True}),encoding='utf-8')
            p={'name':'APIbridge-test-DSH-Fixture','days':1,'equipment_cap':0}
            with patch('shopkeeper.permit',return_value=p),patch('shopkeeper.scope_receipt',return_value={}):
                result=ui_state(root,None,Mock())
            self.assertEqual(result['status'],'limit_reached')
            self.assertEqual(result['last_dispatch_day'],1)
            self.assertEqual(result['last_dispatch']['operation'],'shop.close')
            self.assertNotIn('day_plan_id',result)

    def test_water_program_buys_small_positive_margin_staple_not_overpriced(self):
        row={'item_id':'toothpaste','label':'一支牙膏','count':1,'side':'front','owned':False,'item_token':'token'}
        t={'cash':550,'customer_id':'c','goods':[row],'containers':{'stock':'stock','back':'back'}}
        for price,expected in ((10,True),(15,False)):
            with self.subTest(price=price):
                shift=ShopkeeperShift(Mock(),{},Mock(),plan={'program':'water','equipment_cap':288},stop=lambda:False)
                shift.day=1
                shift.purchase_surface=Mock(return_value=t);shift.rent=Mock(return_value=200)
                shift.read=Mock(return_value={'actual_cash':550,'transactions':[]})
                shift.owned_machines=Mock(return_value=[]);shift.trade=Mock(return_value=t);shift.state=Mock(return_value={'data':[]})
                shift.shelf=Mock(return_value={'container_id':'shelf'});shift.change=Mock();shift.panel=Mock()
                q=row|{'offer':price,'side':'back'}
                v=t|{'goods':[q],'primary':{'available':True,'label':'购买1物品'}}
                shift.wait=Mock(side_effect=[(v,q),row|{'container_id':'stock'} if expected else (v,q)])
                shift.settle_staple=Mock();shift.customer_plan=Mock()
                self.assertEqual(shift.buy_field_staple('c'),expected)
                if expected:
                    shift.settle_staple.assert_called_once_with('buy','c',v,q,'一支牙膏')
                else:
                    shift.settle_staple.assert_not_called()
                    self.assertEqual(shift.change.call_args.args[1]['side'],'front')

    def test_working_capital_never_consumes_machine_or_rent_reserve(self):
        self.assertEqual(field.working_capital(550,200,45,288,False),17)
        self.assertEqual(field.working_capital(533,200,45,288,False),0)
        self.assertEqual(field.working_capital(642,200,45,288,False),20)
        self.assertEqual(field.working_capital(642,200,45,0,False),0)
        self.assertEqual(field.working_capital(315,200,45,0,True),20)
        self.assertEqual(field.working_capital(225,200,45,0,True),0)

    def test_source_color_is_hint_even_when_blue(self):
        look={'available':True,'source':'native_visible_liquid_overlay','sprite':'large_blue_100','color_family':'blue',
              'tint_rgb':'#87D8CE','assessment':'no_obvious_discoloration','declared_label':'幽灵水',
              'is_measurement':False,'strip_used':False}
        d={'item_id':'b','valid':True,'text':'2000 ml / 2000 ml\n[标签] 幽灵水','water_appearance':look}
        proof=field.source_evidence(d,'b','starter_bottle','幽灵水')
        self.assertFalse(proof['measured'])
        self.assertNotIn('purity',proof)
        self.assertEqual(proof['visual']['assessment'],'no_obvious_discoloration')
        with self.assertRaises(Review):
            field.source_evidence(d,'b','native_faucet','铁锈水')

    def test_verified_native_memory_reuses_same_lot_not_after_change(self):
        sample={'available':True,'kind':'water_strip','item_id':'b','tool_item_id':'t','scan_sequence':5,
                'source':'actual_native_water_strip_panel','tested':'[已检测] 优质水','labelled':'[已贴标] 优质水',
                'purity_display':'99.01%','sample_mode':'single_use_strip_snapshot'}
        memo={'available':True,'historical':True,'current_measurement':False,
              'scope':'same_observation_session_and_liquid_lot','split_count':0,'rounding_allowance_pp':0,'evidence':sample}
        d={'item_id':'b','valid':True,'text':'750 ml / 750 ml\n[标签] 优质水','water_memory':memo}
        batch={'final_id':'b','product':{'grade':'优质水','purity':'99.01','strip_id':'t','scan_sequence':5}}
        self.assertTrue(field.carryover_matches(d,batch))
        self.assertFalse(field.carryover_matches(d|{'water_memory':{'available':False,'reason':'liquid_changed_since_sample'}},batch))
        self.assertFalse(field.carryover_matches(d|{'water_memory':memo|{'split_count':1,'rounding_allowance_pp':.003}},batch))

    def test_startup_overlay_is_not_a_ready_workbench(self):
        t={'store_state':2,'customer_id':None,'containers':{'stock':'s','back':'b'},
           'readiness':{'can_arrange':True,'negotiation_open':False}}
        self.assertTrue(preopening_ready(t))
        self.assertFalse(preopening_ready(t|{'containers':{}}))
        self.assertFalse(preopening_ready(t|{'containers':{'stock':'s'}}))
        self.assertFalse(preopening_ready(t|{'store_state':1}))
        self.assertFalse(preopening_ready(t|{'customer_id':'alien'}))

    def test_day_one_waits_for_stock_but_carryover_day_can_close_native_report(self):
        identity={'session_id':'s','slot_id':370,'run_id':'r'}
        price={'cash':642,'rent_amount_native':200}
        profile={'start_scenario_id':'water_merchant','difficulty_id':'normal',
                 'starting_perk_ids':['saving','working_pipes'],'skip_intro':True,'endless_mode':False}
        game=Mock()
        with TemporaryDirectory() as temp:
            root=Path(temp)
            (root/'permit.json').touch()
            p={'scope':identity,'name':'APIbridge-test-DSH-Fixture','days':7,'equipment_cap':0,'key':'a'*32}
            for day in (1,2):
                data={'heartbeat':identity|{'ready':True,'mod_version':'0.17.8'},
                      'run':profile|{'day_counter':day},'finance':price,
                      'trade':{'store_state':2,'cash':642,'containers':{}}}
                game.reset_mock()
                game.observe.side_effect=lambda key:{'available':True,'identity':identity,'data':data[key]}
                with patch('shopkeeper.permit',return_value=p),patch('shopkeeper.scope_receipt',return_value=identity),\
                     patch('shopkeeper.locate_ledger',return_value=(day,None,None)):
                    status=ui_state(root,None,game)
                self.assertEqual(status['status'],'workbench_not_ready' if day==1 else 'ready')
                self.assertEqual('day_plan_id' in status,day>1)
                self.assertEqual(any(c.args==('trade',) for c in game.observe.call_args_list),day==1)

    def test_disarmed_or_stale_console_never_dispatches(self):
        args={'op':'keeper_operator_day','day_plan_id':'a'*32,'strategy_revision':0,'operating_policy':economy.DEFAULT,'pace':'watch'}
        with patch('shopkeeper.ui_state',return_value={'status':'disarmed'}),patch('shopkeeper.execute') as run:
            self.assertEqual(operator_day(None,None,None,args)['status'],'not_dispatched')
            run.assert_not_called()
        live={'status':'ready','day_plan_id':'a'*32,'equipment_cap':288}
        with patch('shopkeeper.ui_state',return_value=live),patch('shopkeeper.execute') as run:
            operator_day(None,None,None,args)
            _,_,_,order=run.call_args.args
            self.assertEqual(validate_order(order,288)['program'],'water')
            self.assertEqual(run.call_args.kwargs['pace'],'watch')
            self.assertEqual(validate_order(order,75)['equipment_cap'],75)
            self.assertEqual(run.call_args.kwargs,{'operator':True,'pace':'watch'})

if __name__=='__main__':unittest.main()
