from pathlib import Path
from runpy import run_path
import unittest

E=run_path(str(Path(__file__).resolve().parents[1]/'pawnshop_skill_mcp'/'decision_evidence.py'))


class DecisionEvidence(unittest.TestCase):
    def test_estimate_is_only_a_unique_native_tooltip_line(self):
        read=E['visible_trade_evidence']
        self.assertEqual(read({'visible_tooltip':'[水]\n<color=#eee>预估价值：50，基础价值：35</color>'})['tooltip_estimated_value'],50)
        for text in ('基础价值：35','预估价值：50元整','预估价值：1,234','话术中说预估价值：50','预估价值：50\n预计价值：49'):
            self.assertIsNone(read({'visible_tooltip':text})['tooltip_estimated_value'],text)

    def test_no_stale_reading_and_split_explicit(self):
        read=E['visible_trade_evidence']
        sample={'tested':'[已检测]\n基础水','purity_display':'98.00%','item_id':'engine-id'}
        for memory in ({}, {'available':False,'evidence':sample}, {'history_only':[sample]}):
            self.assertIsNone(read({'water_memory':memory})['same_batch_reading'])
        result=read({'water_memory':{'available':True,'evidence':sample,'split_count':1}})
        self.assertEqual(result['same_batch_split_count'],1)
        self.assertEqual(result['same_batch_reading'],{'tested':'[已检测]\n基础水','purity_display':'98.00%'})

    def test_opening_can_select_either_category_without_claiming_buyer(self):
        make=E['opening_plan_valid']
        snap={'day':2,'day_limit':3,'opening_stock':[{'item_ref':'snack','location':'showcase'}]}
        plan={'priority_category':'食品','item_ref':'snack','timing':'today_display','condition':'改成食品展，核到柜后原版报价'}
        self.assertTrue(make(snap,plan))
        self.assertTrue(make(snap,plan|{'priority_category':'水','timing':'later_opening','target_day':3}))
        self.assertFalse(make(snap,plan|{'priority_category':'水','timing':'later_opening','target_day':2}))
        self.assertFalse(make(snap,plan|{'priority_category':'水','timing':'later_opening','target_day':4}))
        self.assertTrue(make(snap,plan|{'priority_category':'水','timing':'outside_authorized_days'}))

    def test_full_lot_prices_and_shortlist_are_separate_comparisons(self):
        compare=E['wholesale_comparison']
        five=[{'item_ref':str(i)} for i in range(5)]
        snap={'cash':351,'options':[{'kind':'buy_wholesale','price':198,'lot_members':five}]}
        prices=dict(zip((m['item_ref'] for m in five),[89,89,35,35,12]))
        result=compare(snap,prices)
        self.assertEqual(result['all_seen_single_prices_sum'],260)
        self.assertEqual(result['savings_vs_buying_all_individually'],62)
        self.assertEqual(result['whole_lot_native_price']-result['same_visit_single_quotes'][0]['last_seen_single_native_price'],109)
        self.assertEqual(result['cash_if_paid'],153)
        self.assertIsNone(compare(snap,{'0':89})['savings_vs_buying_all_individually'])
        self.assertIsNone(compare(snap,{})['all_seen_single_prices_sum'])

    def test_visible_batch_member_can_plan_display_without_an_imagined_unit_cost(self):
        snapshot={'day':2,'day_limit':3,'decision_evidence_version':3,
            'inventory':[{'item_ref':'in','label':'2 L','storage_group':'showcase'},{'item_ref':'sold','label':'2 L','storage_group':'stock'}],
            'working_capital':{'wholesale_lots_open':[{'paid_for_whole_lot':198,'cash_already_recovered':102,
                                                     'remaining_refs':['in','unobserved']}]}}
        stock=E['opening_stock'](snapshot)
        self.assertEqual(stock,[{'item_ref':'in','label':'2 L','location':'showcase',
            'purchase_basis_state':'whole_lot_not_allocated_per_item','paid_for_whole_lot':198,
            'cash_already_recovered':102,'remaining_lot_members':2}])
        self.assertTrue(E['opening_plan_valid'](snapshot|{'opening_stock':stock},
            {'item_ref':'in','priority_category':'水','timing':'today_display','condition':'询本件买家实际报价'}))
        self.assertEqual(E['opening_stock'](snapshot|{'decision_evidence_version':2}),[])

    def test_guest_facts_keep_public_intent_before_greet_and_only_current_budget(self):
        fn=E['guest_evidence']
        snap={'customer':{'visit_ref':'v-1','intent':'SELLNBUY','greeting_started':False},'counter':[]}
        self.assertEqual(fn(snap)['visible_intent'],'SELLNBUY')
        self.assertEqual(fn(snap)['budget_state'],'before_greeting')
        self.assertIsNone(fn(snap)['current_native_budget'])
        snap['customer']['greeting_started']=True
        snap['negotiation']={'customer_budget':149,'budget_evidence':'active_panel_explicit_budget_text'}
        snap['readiness']={'negotiation_open':True,'wait_reason':'ready','counter_goods_complete':False}
        snap['counter']=[{'item_ref':'r1','label':'报纸','owned':True},{'item_ref':'r2','label':'空瓶','owned':False}]
        facts=fn(snap)
        self.assertEqual(facts['current_native_budget'],149)
        self.assertEqual(facts['visible_seller_goods'],[{'item_ref':'r2','label':'空瓶'}])
        self.assertFalse(facts['counter_complete'])
        snap['readiness']['dialogue_flow_pending']=True
        self.assertIsNone(fn(snap)['current_native_budget'])
        snap['readiness']['dialogue_flow_pending']=False
        snap['negotiation']['budget_evidence']='not_verified'
        snap['customer']['intent']='SELL'
        self.assertEqual(fn(snap)['budget_state'],'sell_only_no_buyer_budget_shown')

    def test_native_low_water_volume_and_wear_not_a_quote_or_purity(self):
        fn=E['supplier_water_candidates']
        water={'item_ref':'r1','label':'瓶装水（标准）','owned':False,'count':1,
               'water_appearance':{'declared_label':'幽灵水'},'visible_tooltip':'瓶装水\n<color=#eee> [水]</color>\n 750 ml / 750 ml'}
        snap={'negotiation':{'wholesale_total':25},'counter':[water], 'production':{'tools':[
            {'label':'海德拉科技微型净水器','durability':[31,300],'item_ref':'hydra'}]}}
        result=fn(snap)
        self.assertEqual(result['current_native_wholesale_total'],25)
        self.assertEqual(result['visible_hydra_tools'],[{'item_ref':'hydra','durability_left':31}])
        [row]=result['candidates']
        self.assertEqual((row['declared_label_only'],row['volume_ml'],row['hydra_wear_if_one_pass']),('幽灵水',750,8))
        self.assertIsNone(row['current_native_price'])
        self.assertIsNone(row['same_batch_reading'])
        snap.pop('production')
        self.assertEqual(fn(snap)['production_state'],'not_visible_now')
        for patch in ({'count':2},{'owned':True},{'visible_tooltip':'[水]\n0 ml / 750 ml'},
                      {'visible_tooltip':'[果汁]\n750 ml / 750 ml'}, {'visible_tooltip':'[水]\n750 ml / 750 ml\n1 ml / 2 ml'}):
            self.assertIsNone(fn({'counter':[water|patch]}))

    def test_water_review_asks_for_input_not_a_preselected_outcome(self):
        fn=E['missing_water_reviews']
        info={'item_ref':'r1','current_native_price':None,'last_seen_same_visit_price':None}
        snap={'supplier_water':{'candidates':[info]},'options':[{'kind':'stage_for_quote','item_ref':'r1'}]}
        note={'item_ref':'r1','reason':'比较这件','water_basis':'single_price'}
        self.assertEqual(fn(snap,[]),['r1'])
        self.assertEqual(fn(snap,[note]),['r1'])
        self.assertEqual(fn(snap,[note|{'water_basis':'quote_unavailable'}]),['r1'])
        self.assertFalse(fn(snap,[note|{'water_basis':'sufficient_alternative_stock'}]))
        info['last_seen_same_visit_price']=0
        self.assertFalse(fn(snap,[note]))

    def test_430_replay_estimate_is_not_a_quote_or_concrete_quality_risk(self):
        def water(ref,grade,assessment):
            return {'item_ref':ref,'owned':False,'label':'瓶装水（大）','count':1,
                    'visible_tooltip':f'[水]\n预估价值：134，基础价值：89\n2000 ml / 2000 ml\n[标签] {grade}\n[标签] 受供水危机影响，水的市场价格发生了变动',
                    'water_appearance':{'available':True,'assessment':assessment}}
        first=water('untested_a','基础水','no_obvious_discoloration')
        second=water('untested_b','基础水','ambiguous_dark_tint')
        rust=water('rust','铁锈水','discolored')|{'price_evidence':{'last_seen_same_visit_price':44}}
        stock=water('own','铁锈水','discolored')|{'owned':True}
        stock['visible_tooltip']=stock['visible_tooltip'].replace('2000 ml / 2000 ml','2200 ml / 6000 ml')
        snap={'guest_and_water_evidence_version':2,'counter':[first,second,rust], 'inventory':[stock],
              'production':{'tools':[{'label':'海德拉科技微型净水器','item_ref':'hydra','durability':[15,100]}]},
              'options':[{'kind':'stage_for_quote','item_ref':i['item_ref']} for i in (first,second,rust)],
              'negotiation':{'wholesale_total':152}}
        snap['supplier_water']=E['supplier_water_candidates'](snap)
        self.assertEqual([r['review_evidence'] for r in snap['supplier_water']['candidates'][:2]],[[],[]])
        self.assertEqual(snap['supplier_water']['candidates'][0]['declared_label_only'],'基础水')
        fake=[{'item_ref':ref,'reason':'估值134利润薄，可能是幽灵水','depends_on_price':price,
               'water_basis':basis,'evidence_key':key} for ref,basis,price,key in (
                   ('untested_a','specific_quality_risk',False,'water_visible_discoloration'),
                   ('untested_b','single_price',True,'single_price'))]
        keep={'item_ref':'rust','reason':'已有同用途2200mL，耐久只有15点','depends_on_price':False,
              'water_basis':'sufficient_alternative_stock','evidence_key':'stock:own'}
        self.assertEqual(E['missing_water_reviews'](snap,[*fake,keep]),['untested_a','untested_b'])
        self.assertEqual(E['water_review_proof'](snap,keep)['volume_ml'],2200)
        self.assertIsNone(E['water_review_proof'](snap,keep|{'depends_on_price':True}))
        self.assertIsNone(E['water_review_proof'](snap,keep|{'evidence_key':'stock:someone_else'}))
        self.assertIn('rust',E['missing_water_reviews'](snap,[*fake,keep,keep]))
        self.assertIsNone(E['water_review_proof'](snap,keep|{'item_ref':'untested_a'}))
        self.assertEqual(E['water_review_proof'](snap,keep|{'water_basis':'processing_constraint',
                             'evidence_key':'hydra_whole_bottle_limit'})['best_visible_hydra_durability'],15)
        first['price_evidence']={'current_native_price':0,'last_seen_same_visit_price':52}
        second['water_memory']={'available':True,'evidence':{'tested':'幽灵水'}}
        snap['supplier_water']=E['supplier_water_candidates'](snap)
        self.assertEqual(E['water_review_proof'](snap,fake[0]|{'depends_on_price':True,'water_basis':'single_price',
                             'evidence_key':'single_price'})['price'],0)
        self.assertEqual(E['water_review_proof'](snap,fake[1]|{'depends_on_price':False,'water_basis':'specific_quality_risk',
                             'evidence_key':'water_test_conflict'})['tested'],'幽灵水')

    def test_quote_path_and_unknown_equipment_are_not_price_independent_evidence(self):
        row={'item_ref':'raw','owned':False,'label':'瓶装水（大）','count':1,
             'visible_tooltip':'[水]\n2000 ml / 2000 ml\n[标签] 铁锈水'}
        snap={'guest_and_water_evidence_version':2,'counter':[row],
              'guest_evidence':{'counter_complete':True},
              'staging_gate':{'state':'no_panel_or_staged_item'}, 'options':[]}
        def keys():
            [proofs]=[r['review_evidence'] for r in E['supplier_water_candidates'](snap)['candidates']]
            return [p['key'] for p in proofs]
        self.assertEqual(keys(),['no_visible_quote_path'])
        snap['guest_evidence']['counter_complete']=False
        self.assertEqual(keys(),[])
        snap['guest_evidence']['counter_complete']=True
        snap['staging_gate']['state']='back_occupied'
        self.assertEqual(keys(),[])
        snap['staging_gate']['state']='no_panel_or_staged_item'
        snap['options']=[{'kind':'stage_for_quote','item_ref':'raw'}]
        snap['production']={'tools':[{'label':'海德拉科技微型净水器','item_ref':'tool','durability':[None,100]}]}
        self.assertEqual(keys(),[])

    def test_grade_tag_survives_extra_market_notice_but_cannot_pick_between_grades(self):
        parse=E['water_label_from_tooltip']
        banner='\n<color=#eee>[标签] </color>受供水危机影响，水的市场价格发生了变动'
        water='<color=#eee> [水]</color>\n预估价值：134，基础价值：89\n750 ml / 750 ml'
        grade='\n<color=#eee>[标签] </color>基础水'
        self.assertEqual(parse(water+grade+banner),'基础水')
        self.assertIsNone(parse(water+grade+'\n[标签] 幽灵水'+banner))
        self.assertIsNone(parse(water+banner))
        self.assertIsNone(parse('[日用品]\n[标签] 基础水'))
        self.assertIsNone(parse(water+'\n[标签] 假称基础水'))
