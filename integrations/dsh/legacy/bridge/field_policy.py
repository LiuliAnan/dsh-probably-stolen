"""Pure decisions from the live counter, never authorize native writes."""

import re

from water_diagnostics import same_lot, same_result

from pawnshop_mcp.shift import Review
from pawnshop_mcp.water_route import grade, plain, reusable_raw, volume
from pawnshop_mcp.water_appearance import from_item_detail
from pawnshop_mcp.water_customers import BUY_INTENTS, QUANTITY, TAG, WATER_GRADES, assessment

PROGRAM = 'water'
PACKAGE = {'瓶装水（小）': (450, 4), '瓶装水（标准）': (750, 5), '瓶装水（大）': (2000, 9)}
PROCESS_BUCKET = '桶装水'
NIGHT_BATCH_ML = 1500
MIN_TEST_STOCK = 1
FIELD_CASH_TARGET_OVER_RENT = 400
FIELD_STAPLE_CATEGORIES = {'日用品','食品','饮料'}
MAX_QUOTES_PER_VISIT = 5
MAX_SALES_PER_VISIT = 3
MAX_SALES_PER_DAY = 8


# A verified Rev13 line, not a general implementation of “也可以”.
BASIC_OR_FINE = re.compile(r'基础水就行[，,]\s*如果你有优质水也可以[！!。.]?')
CONSTRAINT = re.compile(r'不要|不买|不收|不接受|不(?:能|可)以|拒绝|只(?:要|买|收|能)|必须|至少|起售|续装|灌满')
# Rev13 interstellar buyer: this production-safe stock is standard labelled
# bottled water. The generic contraband restriction is not a water-grade term.
# Staging still has to pass the native line-item refusal and purchase checks.
WATER_COMPATIBLE_PANEL_TERMS = frozenset({'拒绝违禁品'})
NATIVE_CREDIT_QUOTE = re.compile(r'([0-9]+)<sprite name="c"(?: tint=1)?\s*>')
VALUATION_HEADERS = frozenset({'品相','市场与商人'})
VALUATION_ADJUSTMENT = re.compile(r'-[^\r\n]+ \([+-]?[0-9]+(?:\.[0-9]+)?%\)')


def customer_terms_view(trade):
    """Exclude only a price breakdown tied to a single structured native sell quote.

    Rev13 flattens the quote and buyer terms into one text list, with no section
    boundary before the item. Never use this copy to authorize a transaction.
    """
    texts = trade.get('negotiation_texts') or []
    ready = trade.get('readiness') or {}
    if (not ready.get('negotiation_open') or not ready.get('counter_goods_complete')
            or (trade.get('primary') or {}).get('label')!='出售1物品'):
        return trade
    back = [row for row in trade.get('goods',[]) if row.get('side')=='back']
    if len(back)!=1:
        return trade
    row = back[0]
    if (row.get('owned') is not True or row.get('count')!=1 or row.get('label') not in PACKAGE
            or row.get('source')!='native_counter_negotiation_UI'
            or type(row.get('offer')) is not int or row['offer']<=0):
        return trade
    pairs = [i for i in range(len(texts)-1) if texts[i]==row['label'] and isinstance(texts[i+1],str)
             and (price:=NATIVE_CREDIT_QUOTE.fullmatch(texts[i+1])) and int(price[1])==row['offer']]
    if len(pairs)!=1:
        return trade
    start = pairs[0]
    end = start+2
    # Remove only the recognized contiguous adjustment groups, not unknown
    # text or another requirements section. Keep the untouched native receipt.
    while end+1<len(texts) and texts[end] in VALUATION_HEADERS:
        if not isinstance(texts[end+1],str) or not VALUATION_ADJUSTMENT.fullmatch(texts[end+1]):
            break
        end+=2
        while end<len(texts) and isinstance(texts[end],str) and VALUATION_ADJUSTMENT.fullmatch(texts[end]):
            end+=1
    return trade | {'negotiation_texts':texts[:start]+texts[end:]}


def assess(trade):
    need = assessment(customer_terms_view(trade) if trade.get('intent') in BUY_INTENTS else trade)
    if trade.get('intent') not in BUY_INTENTS:
        return need
    speech = need['speech']
    matches = [line for line in speech if BASIC_OR_FINE.fullmatch(line)]
    if not matches:
        return need
    rest = [line for line in speech if line not in matches]
    restrictions = {TAG.sub('', line).strip() for line in need['restrictions']}
    interests = need['interests']
    conflict = (any(CONSTRAINT.search(line) or QUANTITY.search(line)
                    or any(g in line for g in WATER_GRADES) for line in rest)
                or bool(restrictions - (WATER_COMPATIBLE_PANEL_TERMS | {''}))
                or any(item not in {'水','瓶装水','基础水'} for item in interests))
    if conflict:
        return need | {'kind':'water_requirements_unclear','evidence':'conflicting_field_water_terms',
                       'minimum_grade':None,'preferred_grade':None}
    return need | {'kind':'water_buyer','evidence':'observed_rev13_basic_or_fine_line',
                   'minimum_grade':'基础水','preferred_grade':'优质水'}


def can_decline_waste(trade, labels):
    readiness=trade.get('readiness') or {}
    goods=[g for g in trade.get('goods',[]) if g.get('label')=='放射性废料']
    return (labels=={'[接收1桶]','[接收3桶]','[接收5桶]'} and trade.get('intent')=='DIALOGUE'
            and trade.get('customer_name')=='企业废弃物管理员' and bool(trade.get('customer_id'))
            and trade.get('arrived') is True and trade.get('can_dismiss') is True
            and trade.get('dialogue_active') is False and readiness.get('negotiation_open') is False
            and readiness.get('bell_locked') is False and readiness.get('interaction_blocked') is False
            and readiness.get('counter_goods_complete') is True and type(trade.get('cash')) is int
            and len(goods)==5 and all(g.get('item_id') and g.get('owned') is False and g.get('side')=='front'
                                      and g.get('count')==1 for g in goods))


def water_label(text):
    # A retail/price tag is not a water-quality claim.
    quality_tags = []
    for line in plain(text).splitlines():
        if re.match(r'^\s*\[(?:标签|已贴标)\]',line):
            label = grade(line,labelled=True)
            if label is not None:
                quality_tags.append(label)
    return quality_tags[0] if len(quality_tags)==1 else None


def source_evidence(detail, ident, origin, expected_label):
    """For a non-retail source: original fixture, visual hint, or same-lot sample."""
    if detail.get('item_id')!=ident or water_label(detail.get('text',''))!=expected_label:
        raise Review('field_raw_source_label_changed')
    look=from_item_detail(detail,ident)
    remembered=reusable_raw(detail,ident)
    if remembered and remembered['grade']!=expected_label:
        raise Review('field_known_source_conflicts_with_same_lot_measurement')
    raw={'grade_label':expected_label,'origin':origin,'measured':False,'current_measurement':False,
         'visual':look,'basis':'native_source_provenance_and_visible_label'}
    return raw|{'sample':remembered,'basis':'reused_same_liquid_sample'} if remembered else raw


def carryover_matches(detail, batch):
    """A label alone does not prove an unchanged lot at the next opening."""
    product=batch['product']
    return same_result(product,same_lot(detail,batch['final_id']))


def working_capital(cash, rent, buffer, equipment_hold, water_paused):
    if (type(cash) is not int or type(rent) is not int or type(equipment_hold) is not int
            or equipment_hold<0 or (not water_paused and cash-equipment_hold>rent+FIELD_CASH_TARGET_OVER_RENT)):
        return 0
    return min(20,spendable(cash,rent,buffer+equipment_hold))


def verify_bottle(text, batch):
    if volume(text)[0]!=batch['amount_ml'] or water_label(text)!=batch['product']['grade']:
        raise Review('certified_water_volume_or_label_changed')


def spendable(cash, rent, buffer):
    """Unknown wallet/obligations disable spending rather than defaulting to zero."""
    if any(type(v) is not int or v < 0 for v in (cash, rent, buffer)):
        return 0
    return max(0, cash-rent-buffer)


def sale_candidates(batches, matches, *, preferred=None):
    # Exact requested preference first. Otherwise consume the least scarce
    # grade that meets demand; within grade, try a larger lot before smaller.
    rank = {'基础水':1, '优质水':2, '纯水':3}
    valid = [b for b in batches if b.get('final_id') and type(b.get('amount_ml')) is int
             and 0<b['amount_ml']<=2000 and matches(b)]
    def order(batch):
        grade = batch['product']['grade']
        return (grade != preferred, rank.get(grade,4), -batch['amount_ml'])
    return sorted(valid,key=order)


def package_candidate(label, fill, capacity, *, empty_capacities, available):
    spec = PACKAGE.get(label)
    if not spec or type(fill) is not int or fill!=0 or type(capacity) is not int or capacity!=spec[0]:
        return 0
    # Need a 750 mL measure plus enough packaging for the entire batch.
    # A second standard bottle can be the cheapest way to close the gap.
    if 750 in empty_capacities and sum(empty_capacities)>=NIGHT_BATCH_ML:
        return 0
    if capacity!=750 and 750 not in empty_capacities and sum(empty_capacities)>=NIGHT_BATCH_ML:
        return 0
    return min(spec[1],available)


def night_plan(*, strips, bucket_ml, measure_ml, machine_ready, faucet_ready, output_capacity_ml):
    if type(strips) is not int or strips < MIN_TEST_STOCK:
        return 'need_final_test'
    if (type(bucket_ml) is not int or bucket_ml != 0 or measure_ml != 750
            or type(output_capacity_ml) is not int or output_capacity_ml < NIGHT_BATCH_ML):
        return 'missing_reusable_empty_containers'
    if not machine_ready:
        return 'power_or_machine_unavailable'
    if not faucet_ready:
        return 'native_source_unavailable'
    return 'load_1500_ml'
