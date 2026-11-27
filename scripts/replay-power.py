"""Reprice historical power decisions without connecting to the game.

Only applies to reconciled 14-day field runs. Historical inventory, native
quotes and wallet remain unchanged; a different result is not a replayed sale.
"""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'bridge'))
from late_water_commerce import power_investment


def cap_replay(root):
    loaded={}
    origin={}
    for day in range(1,15):
        r=json.loads((root/f'day-{day}'/'result.json').read_text(encoding='utf-8-sig'))
        assert r['status']=='shift_verified' and r['day_before']==day and r['day_after']==day+1
        assert r['ledger']['actual_cash']==r['cash_after'] and r['ledger']['unexplained_cash_delta']==0
        for e in r['upgrade_events']:
            if e['event']=='field_packaged_sale_lot':
                lot=e['batch']
                origin[lot['final_id']]=lot['day']-1
        for sale in r['realized_water_sales']:
            night=origin.get(sale['item_id'])
            econ=sale.get('economics') or {}
            if (night in loaded and sale['origin']=='overnight' and sale['grade'] in ('优质水','纯水') and econ.get('allowed')):
                assert any(t.get('mode')=='sell' and t.get('verified') and t.get('day')==day and
                           t.get('price')==sale['native_receipt_price'] and
                           [g.get('item_id') for g in t.get('goods',[])]==[sale['item_id']] for t in r['ledger']['transactions'])
                loaded[night]+=econ['contribution_estimate']
        task=r.get('overnight') or {}
        if task.get('day')==day:
            loaded[day]=0
        if day not in (7,9,10,12):
            continue
        issues=[i for i in r['field_issues'] if i.get('power_cell_absent_or_depleted')]
        energy=task.get('energy_before_kj',issues[-1].get('energy_kj') if issues else None)
        if type(energy) is not int:
            continue
        # These historical routes have paid their first rent; fresh second
        # lease amount is 209. Reconstruct before optional recorded purchase.
        purchase=((r.get('afterhours') or {}).get('purchase') or {}).get('price',0)
        cap=power_investment([{'day':d,'contribution':v} for d,v in loaded.items()],day=day,last_day=14,
                             current_kj=energy,starts_after=int(not issues),cash=r['cash_after']+r['night_ui_total']+purchase,
                             reserve=209+45,equipment_cap=288,trip_cost=8)
        quoted=[{'price':e['price'],'cap':e['cap']} for e in r['upgrade_events'] if e['event']=='jackson_cell_quote']
        yield {'archive':root.name,'day':day,'retrospective_only':True,'native_cell_quotes':quoted,**cap}


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('roots',nargs='+',type=Path)
    for root in p.parse_args().roots:
        for r in cap_replay(root):
            print(json.dumps(r,ensure_ascii=False))
