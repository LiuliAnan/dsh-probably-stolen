"""Assess a consecutive retail journal; evidence consistency, not live authentication."""
import argparse
import json
from pathlib import Path

from pawnshop_mcp.retail import cash_chain
from pawnshop_mcp.shift import PROFILE


def load(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def assess(slot_root, until):
    slot_id = int(slot_root.name)
    start = load(slot_root/'day-1'/'00001-test-scope.json')
    identity = start['scope']
    if (identity.get('slot_id') != slot_id or start.get('retail') is not True or
            start.get('new_game', {}).get('data', {}).get('selection')!=PROFILE):
        raise ValueError('not a journal for the matching retail normal apprentice test')
    days, last = [], None
    expected_cash = 550
    for day in range(1, until+1):
        base = slot_root / f'day-{day}'
        candidates = list(base.glob('*-result.json'))
        if not candidates:
            break
        if len(candidates)!=1:
            raise ValueError('duplicate shift result')
        dscope = load(base/'00001-test-scope.json')
        r = load(candidates[0])
        if (dscope.get('scope')!=identity or dscope.get('retail') is not True or
                dscope.get('build_sha256')!=start.get('build_sha256') or
                dscope.get('policy_sha256')!=start.get('policy_sha256') or
                dscope.get('purchases')!=start.get('purchases') or dscope.get('new_game')!=start.get('new_game')):
            raise ValueError('unbound scope, build, purchase policy, or new-game receipt')
        if r.get('status')!='shift_verified':
            days.append({'day':day,'status':r['status'],'reason':r.get('reason')})
            break
        led = r['ledger']
        if (r.get('day_before')!=day or r.get('day_after')!=day+1 or led.get('current_day')!=day+1
                or led.get('opening_day')!=1 or led.get('opening_cash')!=550
                or led.get('cash_reconciled') is not True or led.get('unexplained_cash_delta')!=0
                or led.get('expected_cash')!=led.get('actual_cash') or r.get('cash_after')!=led.get('actual_cash')
                or last and last['ledger_id']!=led.get('ledger_id')):
            raise ValueError('shift/date/wallet/ledger mismatch')
        before_rows = (last or {}).get('transactions',[])
        after_rows = led['transactions']
        if after_rows[:len(before_rows)]!=before_rows or any(t.get('verified') is not True or t.get('day')!=day for t in after_rows[len(before_rows):]):
            raise ValueError('ledger history rewritten or unordered')
        planned, = base.glob('*-retail-opening-display.json')
        p = load(planned)
        cash = cash_chain(led)
        days.append({'day':day,'status':'verified','display_category':p['category'],
                     'displayed_labels':[i['label'] for i in p['stock']],
                     'cash_before':expected_cash, 'cash_after':led['actual_cash'],
                     'receipts_including_rent':len(after_rows)-len(before_rows),
                     'purchases_cash_to_date':cash['purchases_cash'],'sales_cash_to_date':cash['sales_cash']})
        last, expected_cash = led, led['actual_cash']
    stats = cash_chain(last) if last else None
    consecutive = len([r for r in days if r['status']=='verified'])
    after_cost = stats and stats['cash_flow_after_recorded_rent_and_nights']
    paid = stats and stats['verified_paid_resales']
    matched_cost = sum(r['paid'] for r in paid) if stats else None
    matched_revenue = sum(r['received'] for r in paid) if stats else None
    economics = None if not stats else {
        'matched_paid_inventory_cost':matched_cost,
        'matched_paid_inventory_revenue':matched_revenue,
        'matched_paid_inventory_margin':matched_revenue-matched_cost,
        'restock_cash_before_recorded_overhead':matched_revenue-stats['purchases_cash'],
        # Keeps the starting stock (and any unclassified sales) out of the
        # cash-flow numerator; not an inventory valuation or a margin forecast.
        'restock_cash_after_recorded_rent_and_nights':matched_revenue-stats['purchases_cash']
                                                      -stats['rent_expense']-stats['night_expense'],
    }
    return {'scope':'consistency of supplied local journal only', 'slot':slot_id, 'identity':identity,
            'policy_sha256':start.get('policy_sha256'), 'consecutive_closed_days':consecutive, 'days':days, 'totals':stats, 'restock_economics':economics,
            'checks': {'attracted_native_sale':bool(stats and stats['sales_with_native_attraction_header']),
                       'purchased_instance_resold_above_cost':bool(paid and any(i['margin_before_overhead']>0 for i in paid)),
                       'first_week_paid_and_closed':bool(consecutive>=7 and stats and stats['rent_expense']==200),
                       'first_week_nonnegative_ordinary_cash_flow':bool(consecutive>=7 and stats and after_cost>=0),
                       'sustainable_verified':False,
                       'buyout_verified':False}}


def main():
    p=argparse.ArgumentParser()
    p.add_argument('slot_root',type=Path)
    p.add_argument('--until',type=int,choices=range(1,8),default=7)
    args=p.parse_args()
    print(json.dumps(assess(args.slot_root,args.until),ensure_ascii=False,indent=2))


if __name__=='__main__':
    main()
