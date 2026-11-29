"""Deterministic dry-run strategy. Missing or contradictory evidence never authorizes action."""
import json
from importlib.resources import files

WATER_PERKS = ('saving', 'working_pipes')
WATER_CARDS = ('WATER-01', 'WATER-02', 'WATER-03', 'WATER-04', 'WATER-05', 'WATER-06')


def rules():
    return json.loads(files('pawnshop_mcp').joinpath('rules.zh-CN.json').read_text(encoding='utf-8-sig'))


def nonnegative(x):
    return type(x) is int and x >= 0


def is_water_profile(run):
    return (run.get('difficulty_id') == 'normal' and run.get('start_scenario_id') == 'water_merchant'
            and run.get('starting_perk_ids') == list(WATER_PERKS) and run.get('skip_intro') is True
            and run.get('endless_mode') is False)


def decide(snapshot):
    if not snapshot.get('available'):
        return {'mode':'dry_run','status':'paused','reason':snapshot.get('reason','no_live_observation'),
                'suggestions':[]}
    run = snapshot.get('run', {})
    finance = snapshot.get('finance', {})
    obligations = snapshot.get('obligations', {})
    cash, day = finance.get('cash'), run.get('day_counter')
    rent = obligations.get('rent') or {}
    amount, remaining = rent.get('current_total'), rent.get('cycle_days_remaining')
    owner, loan = obligations.get('property_paid'), obligations.get('paying_mortgage')
    price = obligations.get('property_buy_price')
    base = {'mode':'dry_run', 'identity':snapshot.get('identity'), 'cash':cash, 'day':day,
            'suggestions':[], 'cash_buyout_price':price}
    def result(status, reason, *cards, **rest):
        return base | {'status':status, 'reason':reason, 'suggestions':list(cards), **rest}
    if (not nonnegative(cash) or not nonnegative(day) or type(owner) is not bool or type(loan) is not bool
            or finance.get('property_paid') is not owner or finance.get('mortgage_active') is not loan):
        return result('paused','missing_or_conflicting_finance_evidence')
    if owner:
        return result('ownership_observed_not_ending','需要另核房契交接和原版买断结算。','BUY-06')
    if loan:
        return result('outside_profile','活动按揭不是现金买断路线。')
    standard = (run.get('difficulty_id') == 'normal' and run.get('skip_intro') is True
                and run.get('endless_mode') is False)
    water = is_water_profile(run)
    apprentice = standard and run.get('start_scenario_id') == 'apprentice' and run.get('starting_perk_ids') == []
    if not (water or apprentice):
        return result('outside_profile','仅覆盖普通学徒无特性，或普通水商＋存款／管道畅通；均跳开场、非无尽。')
    if (rent.get('active') is not True or not nonnegative(price) or price == 0
            or not nonnegative(amount) or not nonnegative(remaining)
            or finance.get('rent_amount_native') != amount or finance.get('rent_cycle_days_remaining') != remaining):
        return result('paused','missing_or_conflicting_rent_evidence')
    budget = {'reserve_rent':amount, 'cash_excluding_reserve':max(0,cash-amount),
              'unfunded_rent':max(0,amount-cash), 'rent_days_remaining':remaining,
              'operating_budget_note':'未扣待办许可及必要夜费；不是可直接花完的预算。'}
    if water:
        if remaining<=1 or cash<amount:
            return result('rent_shortfall' if cash<amount else 'rent_priority',
                          '先核对应付房租及必要夜费；暂不建议付费补货。','BUY-04','WATER-02',**budget)
        return result('water_route_review','水商主业及小额杂货周转参考；每客分判断买卖两向。本快照未核对库存、现场报价或单位成本，不授权交易。',
                      *WATER_CARDS,**budget)
    if cash >= price:
        return result('buyout_funds_ready','保留现金。只有当前房东实际给出现金买店选项时才可评估。',
                      'BUY-06','BUY-04',**budget)
    if remaining <= 1 and cash < amount:
        return result('rent_shortfall','优先筹足本期现金，不自行选择拒付或开启按揭。','BUY-03','BUY-04',**budget)
    if remaining <= 1:
        return result('rent_priority','保留房租，观察当前原版付款选项。','BUY-04','BUY-05','BUY-03',**budget)
    return result('trade_priority','先保租和必要夜费；仅以当前实际报价作买卖决策。',
                  'BUY-03','BUY-05','BUY-01','BUY-02','BUY-07',**budget)
