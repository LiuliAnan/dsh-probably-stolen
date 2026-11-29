"""Small working-capital lane for the water merchant; prices are ceilings, not proceeds."""
from collections import Counter
import re

from .policy import nonnegative
from .retail import PRICE as FOOD_AND_DAILY_PRICES
from .water_customers import TAG, current_header, panel_requirements

DAILY_SPEND = 40
OUTSTANDING_CAP = 60
STOCK_CAP = 5
# Offline Item Prices lines 248–260: low-cost, standalone workshop supplies.
PRICE = FOOD_AND_DAILY_PRICES | {'助熔剂（基础）':4,'电子元件（普通）':33,'废金属':10}
# Exact ordinary items, not the entire in-game category. Skip short-lived fruit/meat.
LABEL_TAGS = {
    '一卷厕纸': {'日用品'}, '一支牙膏': {'日用品'},
    '猫咪巧克力棒': {'食物', '食品'}, '轻食能量棒': {'食物', '食品'},
    '速食拉面': {'食物', '食品'}, '合成奶酪': {'食物', '食品'},
    '代糖果汁': {'饮料', '食物', '食品'}, '碳酸代乳': {'饮料', '食物', '食品'},
    '汽水': {'饮料', '食物', '食品'}, '能量饮料': {'饮料', '食物', '食品'},
    '助熔剂（基础）': {'材料', '化学用品'}, '电子元件（普通）': {'材料'}, '废金属': {'材料', '基础材料'},
}
ATTRACTION = {'展示柜内的食物': '食物', '展示柜内的食品': '食品',
              '展示柜内的饮料': '饮料', '展示柜内的材料': '材料', '展示柜内的日用品': '日用品'}


# Use explicit, directed requests only. "我有牙膏要卖" is supply, not demand.
SPEECH_TAGS = {tag for tags in LABEL_TAGS.values() for tag in tags} | {
    '工具','武器','护甲','弹药','军需品','模组','节点','垃圾','医疗品','净水用品','农业用品','烟酒类','香烟',
}
TERMS = '|'.join(map(re.escape, sorted(set(LABEL_TAGS) | SPEECH_TAGS, key=lambda x:(-len(x),x))))
DEMAND = re.compile(r'(?:想买|求购|收购|(?<!不)需要|在找|只买|只收|有没有|你这里(?:要是)?有)\s*(?:一件|一点|一些)?(?:的)?('+TERMS+')')
EXCLUDE = re.compile(r'(?:不要|不买|不收|不接受|不需要)\s*('+TERMS+')')


def spoken_tags(view):
    speech = [TAG.sub('',x) for x in (view.get('observed_customer_speech') or []) if isinstance(x,str)]
    return ({tag for line in speech for tag in DEMAND.findall(line)},
            {tag for line in speech for tag in EXCLUDE.findall(line)})


def staple(item):
    return item.get('label') in LABEL_TAGS and type(item.get('count')) is int and item['count']==1


def matches(view, item):
    if not staple(item):
        return False
    need = panel_requirements(view.get('negotiation_texts'))
    tags = LABEL_TAGS[item['label']] | {item['label']}
    wants, excludes = spoken_tags(view)
    if tags.intersection(set(need['restrictions']) | excludes) or (wants and not tags.intersection(wants-excludes)):
        return False
    if need['interests']:
        return bool(tags.intersection(need['interests']))
    if wants:
        return True
    header = current_header(view).replace('：', ':')
    if header.startswith('吸引原因:'):
        tag = ATTRACTION.get(header.split(':',1)[1].strip())
        return tag in tags
    # No explicit interests or attraction: a single native quote is a probe,
    # not an inferred preference. The caller still requires a visible budget.
    return True


def book(ledger):
    paid, resales, prices, sales, buys = {}, [], {}, [], []
    for tx in ledger['transactions']:
        goods, amount = tx.get('goods',[]), tx.get('price')
        if (tx.get('verified') is not True or not nonnegative(amount) or not amount
                or len(goods)!=1 or not staple(goods[0])):
            continue
        ident,label = goods[0]['item_id'],goods[0]['label']
        if tx['mode']=='buy':
            paid[ident] = (label,amount,tx['day'])
            buys.append(tx)
        elif tx['mode']=='sell':
            sales.append(tx)
            prices.setdefault(label,[]).append(amount)
            cost = paid.get(ident)
            if cost and cost[0]==label:
                del paid[ident]
                resales.append({'item_id':ident,'label':label,'paid':cost[1], 'received':amount,
                                'margin':amount-cost[1],'buy_day':cost[2],'sell_day':tx['day']})
    return paid, resales, prices, sales, buys


def minimum_margin(label):
    # With a 4-credit base price, a 1-credit margin still clears 25% on cost.
    return 1 if PRICE[label]<=5 else 2


def buy_limit(label, inventory, ledger, *, day, cash, reserve):
    if label not in LABEL_TAGS or not nonnegative(cash) or not nonnegative(reserve):
        return 0
    paid, _, realized, _, buys = book(ledger)
    counts = Counter(x['label'] for x in inventory if staple(x))
    history = realized.get(label,[])
    if sum(counts.values()) >= STOCK_CAP or counts[label] >= (2 if history else 1):
        return 0
    # For an unproven SKU venture at most one unit at the offline base-price ceiling.
    cap = min(PRICE[label], min(history)-minimum_margin(label)) if history else PRICE[label]
    return max(0, min(cap, cash-reserve,
                      DAILY_SPEND-sum(tx['price'] for tx in buys if tx['day']==day),
                      OUTSTANDING_CAP-sum(r[1] for r in paid.values())))


def sale_floor(item, ledger):
    cost = book(ledger)[0].get(item['item_id'])
    if cost and cost[0]!=item['label']:
        return None
    return cost[1]+minimum_margin(item['label']) if cost else PRICE[item['label']]


def summary(ledger, day):
    paid, resales, _, sales, buys = book(ledger)
    bought = sum(t['price'] for t in buys if t['day']==day)
    sold = sum(t['price'] for t in sales if t['day']==day)
    return {'day':day,'purchase_count':sum(t['day']==day for t in buys),
            'sale_count':sum(t['day']==day for t in sales),'purchase_cost':bought,'sales_income':sold,
            'cash_flow':sold-bought,'open_cost':sum(x[1] for x in paid.values()),
            'paid_resales':resales,'realized_resale_margin_to_date':sum(x['margin'] for x in resales)}
