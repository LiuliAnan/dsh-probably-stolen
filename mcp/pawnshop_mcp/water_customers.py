"""Interpret only current-customer, player-visible evidence; not a general dialogue parser."""
import re

WATER_GRADES = ('沟渠水','铁锈水','幽灵水','基础水','优质水','纯水')
BUY_INTENTS = {'BUY','SELLNBUY'}
SELL_INTENTS = {'SELL','SELLNBUY'}
TAG = re.compile(r'<[^>]+>')
WANTS_WATER = re.compile(r'囤水|(?:需要|求购|买|来点|给我|有没有|有)(?:一瓶|一点|一些|多瓶)?(?:水|沟渠水|铁锈水|幽灵水|基础水|优质水|纯水)|喝的')
SUPPLIES_WATER = re.compile(r'水要卖|水.{0,5}出售|带了些.{0,4}水|有很多.{0,4}水|出售.{0,6}水')

PANEL_HEADS = {'感兴趣的商品':'interests','限制条件':'restrictions'}
PANEL_ENDS = {'顾客预算','预算','总计','剩余预算','你的资金','买入总计','出售总计','可用商品','购买','出售','买卖'}
QUANTITY = re.compile(r'(?:至少|需要|求购|想买|只买|要买|要)\s*([1-9][0-9]*|[一二两三四五六七八九十])\s*瓶(?:装)?(?:基础|优质|纯|幽灵|铁锈|沟渠)?水')
NUMBERS = dict(zip('一二两三四五六七八九十',(1,2,2,3,4,5,6,7,8,9,10)))


def panel_requirements(texts):
    result = {'interests':[],'restrictions':[]}
    active = None
    for raw in texts or []:
        if not isinstance(raw,str):
            continue
        value = TAG.sub('',raw).strip().rstrip('：:')
        if value in PANEL_HEADS:
            active = PANEL_HEADS[value]
        elif value in PANEL_ENDS or raw.rstrip().endswith(('：',':')):
            active = None
        elif active and value and value not in result[active]:
            result[active].append(value)
    return result


def current_header(trade):
    """REV13 can retain the previous subtitle even when it is not rendered."""
    header = TAG.sub('',trade.get('header') or '').strip()
    visible = {TAG.sub('',x).strip() for x in (trade.get('negotiation_texts') or []) if isinstance(x,str)}
    return header if header in visible else ''


def assessment(trade):
    """Use the native per-customer speech, never the rolling dialogue history."""
    ident = trade.get('customer_id')
    intent = trade.get('intent')
    speech = [TAG.sub('',x).strip() for x in (trade.get('observed_customer_speech') or []) if isinstance(x,str) and x.strip()]
    speech = list(dict.fromkeys(speech))
    text = ' '.join(speech)
    header = TAG.sub('',trade.get('header') or '').strip()
    live_header = current_header(trade)
    words = [line for line in speech if WANTS_WATER.search(line) and not SUPPLIES_WATER.search(line)]
    attraction = live_header in {'吸引原因： 展示柜内的水','吸引原因：展示柜内的水'}
    panel = panel_requirements(trade.get('negotiation_texts'))
    explicit_water_tag = any(v in {'水','瓶装水','基础水','优质水','纯水'} for v in panel['interests'])
    quantities = [NUMBERS[x] if x in NUMBERS else int(x) for x in QUANTITY.findall(text)]
    min_bottles = max(quantities,default=None)
    kind, evidence, minimum, preference = 'unclassified','need_not_established',None,None
    if intent == 'RENT':
        kind,evidence = 'rent','native_rent_intent'
    elif intent == 'DIALOGUE':
        kind,evidence = 'business_dialogue','native_dialogue_intent'
    elif intent == 'INFORMATION_DEALER':
        kind,evidence = 'information_offer','native_information_intent'
    elif intent == 'SELL' and (SUPPLIES_WATER.search(text) or live_header.endswith('展示柜内的水霓虹灯牌')):
        kind,evidence = 'water_supply_lead','seller_speech_or_neon_attraction'
    elif intent in BUY_INTENTS and (words or min_bottles is not None or explicit_water_tag
                                    or (attraction and not panel['interests'])):
        kind = 'water_buyer'
        evidence = ('current_customer_speech' if words or min_bottles is not None else 'native_water_interest_tag' if explicit_water_tag
                    else 'native_water_attraction_only')
        # Only an explicitly signalled alternative/preference allows a lower grade.
        # Contradictory or exclusive grade mentions are interpreted conservatively.
        all_grades = [g for g in WATER_GRADES if g in text]
        negated = {g for g in all_grades if re.search(r'(?:不要|不买|不收|不接受|拒绝)\s*'+g, text)}
        positive = [g for g in all_grades if g not in negated]
        if negated or (len(positive)>1 and not any(s in text for s in ('或者','也行','就再好不过'))):
            kind,evidence = 'water_requirements_unclear','verify_grade_constraint_before_offer'
        elif panel['interests'] and not explicit_water_tag:
            kind,evidence = 'water_requirements_unclear','native_interests_conflict_with_water'
        elif min_bottles is not None and min_bottles>1:
            kind,evidence = 'water_requirements_unclear','single_bottle_policy_cannot_fill_required_quantity'
        elif positive:
            minimum = positive[0]
            if len(positive)>1:
                preference = positive[-1]
    elif intent == 'SELL':
        kind,evidence = 'supplier','native_sell_intent_not_water_verified'
    elif intent in BUY_INTENTS:
        kind,evidence = 'other_purchase_or_unverified','no_current_water_request_evidence'
    elif intent == 'BARTER':
        kind,evidence = 'barter','native_barter_intent'
    return {'customer_id':ident,'customer_name':trade.get('customer_name'),'intent':intent,
            'header':header,'header_rendered':bool(live_header),'speech':speech,'kind':kind,'evidence':evidence,
            'directions':[direction for direction, intents in (('customer_buys',BUY_INTENTS),
                          ('customer_sells',SELL_INTENTS)) if intent in intents],
            'minimum_grade':minimum,'preferred_grade':preference,'requested_bottles':min_bottles,**panel}


def batch_matches(need, batch):
    grade = (batch.get('product') or {}).get('grade')
    floor = need.get('minimum_grade') or '基础水'
    return (need.get('kind')=='water_buyer' and grade in WATER_GRADES and floor in WATER_GRADES
            and WATER_GRADES.index(grade)>=max(WATER_GRADES.index(floor), WATER_GRADES.index('基础水')))
