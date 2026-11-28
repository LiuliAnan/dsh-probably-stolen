"""Pure parsing of current, player-visible negotiation evidence (no action or price policy)."""
import re


CREDIT_TEXT = re.compile(r'\s*(\d+)\s*<sprite\b[^>]*\bname="c"[^>]*>\s*')
BUDGET_REFUSAL = '顾客没有剩余的信用点可以花费了'


def credit_after(texts, label):
    if not isinstance(texts, list) or texts.count(label) != 1:
        return None
    following=texts[texts.index(label)+1:][:1]
    m=CREDIT_TEXT.fullmatch(following[0]) if following and isinstance(following[0],str) else None
    return int(m[1]) if m else None


def budget_blocked_item(negotiation, counter):
    """A refused panel total is a price signal, never an executable single-item offer."""
    texts=negotiation.get('texts')
    budget=negotiation.get('customer_budget')
    staged=[i for i in counter if i.get('side')=='back']
    if (type(budget) is not int or budget<0 or len(staged)!=1 or
        negotiation.get('budget_evidence') not in ('native_business_label','active_panel_explicit_budget_text')):
        return None
    explicit=credit_after(texts,'顾客预算')
    if (negotiation['budget_evidence']=='active_panel_explicit_budget_text' and explicit!=budget
            or explicit is not None and explicit!=budget):
        return None
    [item]=staged
    label=item.get('label')
    primary=(negotiation.get('primary') or {}).get('label')
    if (item.get('owned') is not True or item.get('count')!=1 or not item.get('item_ref')
        or item.get('refusal')!=BUDGET_REFUSAL or item.get('offer') is not None or not isinstance(label,str)
        or not isinstance(primary,str) or not re.fullmatch(r'出售\s*1\s*(?:件)?\s*物品',primary)):
        return None
    total=credit_after(texts,'总计')
    if total is None or total<=budget or credit_after(texts,label)!=total:
        return None
    return {'item_ref':item['item_ref'],'displayed_total':total,'customer_budget':budget,
            'source':'native_refused_single_item_panel_total','executable':False}
