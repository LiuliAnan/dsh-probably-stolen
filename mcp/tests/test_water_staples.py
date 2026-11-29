import unittest
from unittest.mock import Mock

from pawnshop_mcp import water_staples as staples
from pawnshop_mcp.shift import Review, Shift
from pawnshop_mcp.trace_store import describe
from pawnshop_mcp.water_customers import assessment
from pawnshop_mcp.water_route import WaterShift


def item(label='一支牙膏', ident='one', count=1, **extra):
    return {'label':label,'item_id':ident,'count':count,**extra}


def tx(mode, goods, price, day=1, cash=550, verified=True):
    return {'mode':mode,'goods':[goods],'day':day,'price':price,'status':'completed','verified':verified,
            'customer_id':'c','cash_before':cash,'cash_after':cash+(price if mode=='sell' else -price)}


def view(intent='SELLNBUY', texts=None, **extra):
    return {'customer_id':'c','customer_name':'访客','cash':550,'intent':intent,
            'negotiation_texts':['买卖','顾客预算','90信用点','总计','0'] if texts is None else texts,
            'goods':[],'containers':{'front':'front','back':'back','stock':'stock'},'primary':{'available':True}} | extra


class StaplePolicyTests(unittest.TestCase):
    def test_match_respects_current_interests_exclusion_and_attraction(self):
        v=view(texts=['购买','限制条件：','饮料','感兴趣的商品：','食物','日用品','顾客预算','90信用点'])
        self.assertTrue(staples.matches(v,item()))
        self.assertTrue(staples.matches(v,item('猫咪巧克力棒')))
        self.assertFalse(staples.matches(v,item('汽水')))
        self.assertFalse(staples.matches(v,item('电子元件（普通）')))
        self.assertFalse(staples.matches(view(header='吸引原因： 展示柜内的水',texts=['吸引原因： 展示柜内的水']),item()))
        self.assertTrue(staples.matches(view(header='吸引原因： 展示柜内的材料',texts=['吸引原因： 展示柜内的材料']),item('废金属')))

    def test_explicit_spoken_buy_request_blocks_unrelated_stock_without_panel_interest(self):
        v=view(observed_customer_speech=['我有电子元件（普通）要卖。','你这里有没有一支牙膏？'])
        self.assertTrue(staples.matches(v,item()))
        self.assertFalse(staples.matches(v,item('电子元件（普通）')))
        self.assertFalse(staples.matches(view(observed_customer_speech=['我不要日用品。']),item()))

    def test_reserve_and_daily_limit_and_unproven_one_unit(self):
        lot=tx('buy',item('电子元件（普通）'),33)
        def limit(cash=550,day=1,stock=()):
            return staples.buy_limit('一支牙膏',stock,{'transactions':[lot]},day=day,cash=cash,reserve=245)
        self.assertEqual(limit(),7)
        self.assertEqual(limit(cash=245),0)
        self.assertEqual(limit(cash=248),3)
        self.assertEqual(limit(day=2),15)
        self.assertEqual(limit(day=2,stock=[item()]),0)
        many={'transactions':[lot,tx('buy',item('一卷厕纸','two'),25,day=2)]}
        self.assertEqual(staples.buy_limit('废金属',[],many,day=3,cash=600,reserve=245),2)

    def test_cash_and_margin_are_tied_to_the_same_item_id(self):
        opening = tx('sell',item(ident='starter'),20,day=1)
        bought = tx('buy',item(),13)
        sold = tx('sell',item(),17,day=2)
        other = tx('sell',item(ident='bystander'),19,day=2)
        ledger={'transactions':[opening,bought,other,sold,tx('buy',item(ident='bad'),9,verified=False)]}
        self.assertEqual(staples.sale_floor(item(),{'transactions':[bought]}),15)
        self.assertEqual(staples.sale_floor(item(ident='bystander'),{'transactions':[bought]}),15)
        self.assertIsNone(staples.sale_floor(item('一卷厕纸'),{'transactions':[bought]}))
        s=staples.summary(ledger,2)
        self.assertEqual((s['purchase_cost'],s['sales_income'],s['open_cost']),(0,36,0))
        self.assertEqual([r['item_id'] for r in s['paid_resales']],['one'])
        self.assertEqual(s['realized_resale_margin_to_date'],4)
        self.assertEqual(staples.buy_limit('一支牙膏',[],ledger,day=3,cash=600,reserve=245),15)

    def test_keep_water_tools_and_risky_goods_out(self):
        for label in ('水质检测试剂盒','瓶装水（小）','海德拉科技微型净水器','一包海明威香烟','咖啡因药片'):
            self.assertFalse(staples.staple(item(label)))
        self.assertFalse(staples.staple(item(count=2)))


class MixedExecutionTests(unittest.TestCase):
    def setUp(self):
        self.shift = WaterShift(Mock(),{},Mock(),allow_staple_trading=True)
        self.shift.day = 1

    def test_same_guest_has_separate_directions_and_no_repeat(self):
        v=view()
        s=self.shift
        s.panel=Mock(return_value=v); s.trade=Mock(return_value=v)
        s.sell_staple=Mock(return_value=True); s.buy_staple=Mock(return_value=True)
        self.assertFalse(s.handle_customer(v,purchases=False))
        s.sell_staple.assert_called_once_with('c',v); s.buy_staple.assert_called_once_with('c',v)
        self.assertEqual(assessment(v)['directions'],['customer_buys','customer_sells'])

    def test_water_guest_still_gets_independent_supplier_check(self):
        v=view(observed_customer_speech=['我需要一瓶水。'])
        s=self.shift
        s.panel=Mock(return_value=v); s.trade=Mock(return_value=v)
        s.offer_sale=Mock(return_value=True); s.sell_staple=Mock(); s.buy_staple=Mock(return_value=True)
        self.assertFalse(s.handle_customer(v,purchases=False))
        s.offer_sale.assert_called_once_with('c'); s.sell_staple.assert_not_called(); s.buy_staple.assert_called_once_with('c',v)

    def test_sale_rejects_quote_below_same_instance_cost_plus_two(self):
        s=self.shift
        initial=view(); row=item(container_id='stock')
        g=item(owned=True,offer=14,item_token='t')
        s.panel=Mock(return_value=initial); s.shelf=Mock(return_value={'container_id':'shelf'})
        s.read=Mock(return_value={'actual_cash':550,'transactions':[tx('buy',item(),13)]})
        s.state=Mock(return_value={'data':[row]}); s.selected_move=Mock(return_value=row)
        s.wait=Mock(return_value=(initial,g)); s.change=Mock()
        self.assertFalse(s.sell_staple('c',initial))
        s.change.assert_not_called()
        self.assertEqual([c.args[1] for c in s.selected_move.call_args_list],['back','stock'])

    def test_speech_on_seller_tablet_can_probe_but_cannot_sell_without_native_budget(self):
        s=self.shift
        initial=view(texts=['买卖','你的资金','550信用点'],header='吸引原因： 展示柜内的水',
                     observed_customer_speech=['你这里要是有化学用品的话，我全要了。'])
        row=item('助熔剂（基础）',container_id='stock')
        staged=row|{'owned':True,'offer':5,'item_token':'t'}
        s.panel=Mock(return_value=initial); s.shelf=Mock(return_value={'container_id':'shelf'})
        s.read=Mock(return_value={'actual_cash':550,'transactions':[tx('buy',row,4)]})
        s.state=Mock(return_value={'data':[row]}); s.selected_move=Mock(return_value=row)
        s.wait=Mock(return_value=(initial,staged)); s.settle_staple=Mock()
        self.assertFalse(s.sell_staple('c',initial))
        self.assertEqual([c.args[1] for c in s.selected_move.call_args_list],['back','stock'])
        s.settle_staple.assert_not_called()
        final = initial | {'negotiation_texts':['买卖','顾客预算','66信用点'],
                           'primary':{'available':True,'label':'出售1物品'}}
        s.wait.return_value=(final,staged)
        self.assertTrue(s.sell_staple('c',initial))
        s.settle_staple.assert_called_once_with('sell','c',final,staged,row['label'],purchase_cost=4)

    def test_unverified_transaction_is_not_retried_or_logged_as_sale(self):
        s=self.shift; s.change=Mock(return_value={'verified':False})
        with self.assertRaises(Review):
            s.settle_staple('buy','c',view(),item(offer=9,item_token='t'),'一支牙膏')
        s.change.assert_called_once()
        self.assertEqual(s.staple_transactions,[])

    def test_wrong_customer_good_cannot_be_purchased(self):
        t=view(goods=[item(owned=False,side='front',item_token='t')])
        s=self.shift; s.purchase_surface=Mock(return_value=t); s.trade=Mock(return_value=t|{'customer_id':'other'})
        s.shelf=Mock(return_value={'container_id':'shelf'}); s.state=Mock(return_value={'data':[]})
        s.read=Mock(return_value={'actual_cash':550,'transactions':[]}); s.rent=Mock(return_value=200)
        s.change=Mock()
        with self.assertRaises(Review): s.buy_staple('c',t)
        s.change.assert_not_called()

    def test_display_never_replaces_water_or_sign(self):
        s=self.shift; s.trade=Mock(return_value=view(customer_id=None,queue_count=0,store_state=2))
        s.shelf=Mock(return_value={'container_id':'shelf','goods':[item('瓶装水（小）'),item('水霓虹灯牌')]})
        row=item(ident='q',container_id='stock'); s.state=Mock(return_value={'data':[row]})
        s.read=Mock(return_value={'available':True,'stack_target_id':None,'container_id':'shelf'})
        s.selected_move=Mock(); s.display_staple(1)
        s.selected_move.assert_called_once_with(row,'shelf',shelf_action='stock')

    def test_trace_distinguishes_an_offer_from_real_margin(self):
        event=describe('water-customer-assessment',{'direction':'customer_sells','operation':'submit_staple_purchase','offer':7})
        self.assertEqual(event[0],'decision'); self.assertIn('顾客卖／店买',event[2]); self.assertIn('报价 7',event[2])
        event=describe('water-staple-sell-verified',{'transaction':tx('sell',item(),16),'realized_resale_margin':3})
        self.assertEqual(event[3],'verified'); self.assertIn('毛利 +3',event[2])
