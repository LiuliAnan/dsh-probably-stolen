"""Replay recorded D1–D5 reads. No game API, no writes to the archived run."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'bridge'))
from operating_policy import DEFAULT, sale_economics, raw_screen
from field_policy import PACKAGE, assess, water_label
from pawnshop_mcp.water_customers import assessment
from pawnshop_mcp.water_route import volume


def load(file):
    return json.loads(file.read_text(encoding='utf-8-sig'))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('journal',type=Path)
    journal=parser.parse_args().journal
    scan_counts={}
    for n in range(1,5):
        day=journal/f'day-{n}'
        audit=load(day/'result.json')
        for f in sorted(day.glob('*-water-strip.json')):
            row=load(f); ident=row['item_id']
            scan_counts.setdefault(ident,set()).add(row['scan_sequence'])
        for f in sorted(day.glob('*-water-sale-verified.json')):
            row=load(f); batch=row['batch']; ident=batch['final_id']
            seq=batch['product']['scan_sequence']
            # This archived case certifies the physical bottle; verify its
            # product sample is in the historical strip events before use.
            assert seq in scan_counts[ident]
            label=row['transaction']['goods'][0]['label']
            quote=row['transaction']['price']
            count=sum(1 for x in scan_counts[ident] if x<=seq)
            # Equipment had not been bought for the historical D1–D3 sales,
            # but was in stock for D4. D1–D4 live observations show rent 200.
            unreserved=row['transaction']['cash_before']-200-45-(audit['plan']['equipment_cap'] if n<4 else 0)
            econ=sale_economics(DEFAULT,batch|{'strips_used':count},PACKAGE[label][1],quote,unreserved_cash=unreserved)
            print(json.dumps({'day':n,'type':'verified_historical_sale_rechecked','grade':batch['product']['grade'],
                'ml':batch['amount_ml'],'old_floor':audit['plan']['minimum_price_per_100ml'],'quote':quote,
                'default_current_policy':econ['reason'],'estimated_contribution':econ.get('contribution_estimate'),
                'new_minimum_quote':econ.get('minimum_quote')},ensure_ascii=False))
        if n not in (1,3):continue
        details={load(f)['data']['item_id']:load(f)['data'] for f in sorted(day.glob('*-read-items.detail.json'))}
        for f in sorted(day.glob('*-keeper-guest-decision.json')):
            old=load(f)
            if old['decision']!='skip_discolored_without_strip':continue
            text=details[old['item_id']]['text']
            kept,cap=volume(text)
            # Supply trace and readiness were not captured in one instant;
            # do not infer a lost deal or fabricate a vendor quote.
            conditional=raw_screen(volume=kept,capacity=cap,appearance=old['visual'],sample=None,
                supply_ready=True,free_source=False,holding=False,strips=2,daily_remaining=DEFAULT['raw_daily_cap'])
            print(json.dumps({'day':n,'type':'vendor_candidate_conditional_only','label':water_label(text),'ml':kept,
                'customer':old['name'],'old_reason':old['decision'],'new_when_short_and_powered':conditional,
                'historical_native_quote':None},ensure_ascii=False))
    read=load(journal/'day-5'/'00138-read-trade.inspect.json')['data']
    assert assessment(read)['kind']=='water_requirements_unclear' and assess(read)['kind']=='water_buyer'
    assert (journal/'STOP.json').is_file() and not (journal/'day-5'/'result.json').exists()
    print(json.dumps({'day':5,'type':'assessment_replay_no_trade','old_audit':assessment(read)['kind'],
        'unified_audit':assess(read)['kind'],'stop_still_present':True},ensure_ascii=False))


if __name__=='__main__':main()
