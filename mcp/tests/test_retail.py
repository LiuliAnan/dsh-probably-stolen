from unittest import TestCase

from pawnshop_mcp.retail import buyer_budget, cash_chain, stock_plan, supply_ceiling


def item(id, label, count=1):
    return {'item_id':id,'label':label,'count':count}


def tx(mode, day, price, id, label='一卷厕纸', **kw):
    return {'mode':mode,'verified':True,'day':day,'price':price,'goods':[item(id,label)],**kw}


class RetailPolicyTests(TestCase):
    def test_select_one_category_not_sign_or_unidentified_item(self):
        items = [item('tp','一卷厕纸'), item('pp','一支牙膏'), item('tt','一卷厕纸'),
                 item('food','“泥炭”合成肉'),item('sign','食品霓虹灯牌'),item('counterfeit','食品券'),
                 item('multi','猫咪巧克力棒',5)]
        cat, stock = stock_plan(items,1)
        self.assertEqual(cat,'daily')
        self.assertEqual(set(stock),{'tp','pp','tt'})
        self.assertEqual(stock_plan([],3),('food',[]))

    def test_rev13_current_budget_label_then_exact_currency(self):
        self.assertEqual(buyer_budget(['购买','日用品','顾客预算','100<sprite name="c" tint=1 >','总计','29信用点']),100)
        self.assertEqual(buyer_budget(['剩余预算','0\ue000']),0)
        for bad in [[],['顾客预算'],['顾客预算','100'],['顾客预算','-12信用点'],
                    ['总计','29信用点'],['顾客预算','20信用点','剩余预算','20信用点'],
                    ['顾客预算','12<sprite name="item" >']]:
            self.assertIsNone(buyer_budget(bad),bad)

    def test_prices_only_from_own_verified_trade_history(self):
        self.assertEqual(supply_ceiling('一卷厕纸',{}),25)
        real = tx('sell',2,16,'actual')
        unverified = tx('sell',2,1,'noise')|{'verified':False}
        ref = tx('buy',1,3,'purchase')
        self.assertEqual(supply_ceiling('一卷厕纸',{'transactions':[unverified,ref,real]}),14)

    def test_paid_resale_requires_same_native_instance_and_attraction_explicit(self):
        txs = [tx('sell',1,29,'starter',customer_header='吸引原因： 展示柜内的日用品'),
               tx('buy',1,11,'resold'), tx('buy',1,11,'unsold'),
               tx('sell',2,29,'resold',customer_header='other')]
        out = cash_chain({'available':True,'sales_income':58,'purchases_cost':22,'rent_cost':0,
                          'nightly_cycle_delta':-22,'unexplained_cash_delta':0,'actual_cash':564,'transactions':txs})
        self.assertEqual(out['sales_with_native_attraction_header'],1)
        self.assertEqual(out['unmatched_sales_count'],1)
        self.assertEqual(out['unsold_paid_item_ids'],['unsold'])
        self.assertEqual(out['verified_paid_resales'][0]['margin_before_overhead'],18)
        self.assertEqual(out['cash_flow_after_recorded_rent_and_nights'],14)
