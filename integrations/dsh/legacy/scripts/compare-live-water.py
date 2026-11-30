"""Compare business results on the same verified horizon, never skipped days.

Input is the JSONL produced by summarize-live-dsh.py, not raw model output.
A verified prefix is not a complete game or a controlled RNG comparison.
"""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
import json


def read_rows(path):
    rows=[json.loads(s) for s in path.read_text(encoding='utf-8-sig').splitlines() if s.strip()]
    if not rows or any(r.get('status')!='shift_verified' or r.get('day')!=d or r.get('slot')!=rows[0]['slot']
                       for d,r in enumerate(rows,1)):
        raise ValueError(f'Invalid or noncontiguous verified prefix: {path}')
    return rows


def metrics(rows):
    sales = Counter()
    for r in rows:
        for lot in r['sold_lots']:
            sales[lot['grade']] += lot['ml']
    new_power_sales=[lot for r in rows for lot in r.get('purchased_cell_water_sales',[])]
    return {'slot':rows[0]['slot'],'verified_through':rows[-1]['day'],
            'retail_water_ml':sum(r['vol_ml'] for r in rows),'retail_water_cash':sum(r['sales'] for r in rows),
            'retail_water_ml_by_grade':dict(sales),'end_wallet_not_profit':rows[-1]['cash_after'],
            'paid_rent_by_day':{r['day']:r['rent_paid_today'] for r in rows if r['rent_paid_today']},
            'paper_used':sum(r['strips'] for r in rows),'paper_acquired':sum(r['strips_acquired'] for r in rows),
            'paid_special_cell_cash':sum(c['price'] for r in rows for c in r.get('cell_deliveries',[])),
            'water_linked_to_new_cell_ml':sum(x['ml'] for x in new_power_sales),
            'water_linked_to_new_cell_cash':sum(x['price'] for x in new_power_sales),
            'linked_direct_contribution_estimate_not_profit':sum(x.get('direct_contribution_estimate') or 0 for x in new_power_sales),
            'native_production_nights_after_day8_before_horizon':sum(9<=r['day']<rows[-1]['day'] and bool(r['lot_loaded']) for r in rows),
            'native_nights_with_power_or_machine_blocker':[r['day'] for r in rows
                                                          if 'power_or_machine_unavailable' in r['blockers']],
            'staple_paid':sum((r['staple_buys'] or 0) for r in rows),
            'staple_cash':sum((r['staple_sales'] or 0) for r in rows)}


if __name__=='__main__':
    parser=ArgumentParser(description=__doc__)
    parser.add_argument('summaries',nargs='+',type=Path)
    parser.add_argument('--through',type=int,choices=range(1,15),help='same horizon for all runs (defaults to shortest prefix)')
    a=parser.parse_args()
    validated=[read_rows(p) for p in a.summaries]
    horizon=a.through or min(map(len,validated))
    if any(len(rows)<horizon for rows in validated):raise SystemExit(f'Not all runs are verified through D{horizon}')
    for path,rows in zip(a.summaries,validated):
        print(json.dumps({'journal':path.parent.name,'recorded_prefix_days':len(rows),**metrics(rows[:horizon])},ensure_ascii=False))
