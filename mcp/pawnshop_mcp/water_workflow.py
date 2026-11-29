"""Dedicated water-merchant test runner. Never load or operate the user's slot."""
import argparse
import json
from pathlib import Path

from pawnshop_mcp.bridge import Game
from pawnshop_mcp.settings import Settings
from pawnshop_mcp.shift import Audit, Review, REV13, SHA, sha
from pawnshop_mcp.water_route import WaterShift, WATER_PROFILE


def run(settings, receipt_path, game, expected, out, days, *, probe_vendor_purchase=False, allow_bottled_fallback=False, allow_staple_trading=False):
    if (not SHA.fullmatch(expected.lower())
            or sha(game/'Probably Stolen_Data'/'Managed'/'Assembly-CSharp.dll')!=REV13
            or sha(game/'Mods'/'APIbridge'/'APIbridge.dll')!=expected.lower()):
        raise Review('unreviewed_installed_water_build')
    created = json.loads(receipt_path.read_text(encoding='utf-8-sig'))
    data = created.get('data',{})
    if (created.get('status')!='completed' or created.get('operation')!='saves.new_test' or data.get('verified') is not True
            or data.get('selection')!=WATER_PROFILE or not str(data.get('name','')).startswith('APIbridge-test-')
            or type(data.get('slot_id')) is not int or not created.get('request_id')):
        raise Review('requires_native_water_merchant_named_new_run_receipt')
    b = Game(settings).client()
    scope = Game.scope(b.heartbeat())
    if scope['session_id']!=created.get('session_id') or scope['slot_id']!=data['slot_id'] or not scope['run_id']:
        raise Review('cannot_attach_water_fixture_to_another_run_or_session')
    # One attempt per native slot, even if the operator supplies a different output.
    lock = settings.index.parent/'water-attempts'/str(scope['slot_id'])
    lock.mkdir(parents=True,exist_ok=False)
    out.mkdir(parents=True,exist_ok=False)
    root = Audit(out)
    root.log('water-test-scope',{'scope':scope,'creation_receipt':created,'bridge_sha256':expected.lower()})
    results = []
    faucet_source = starter_source = None
    for day in range(1,days+1):
        dest=out/f'day-{day}'
        dest.mkdir()
        audit=Audit(dest)
        shift=WaterShift(b,scope,audit,pending=results[-1]['pending_batches'] if results else (),
                         allow_bottled_fallback=allow_bottled_fallback,faucet_source=faucet_source,starter_source=starter_source,
                         allow_staple_trading=allow_staple_trading)
        try:
            state=shift.state('run',True)['data']
            finance=shift.state('finance',True)['data']
            observed={'scenario_id':state.get('start_scenario_id'),'difficulty_id':state.get('difficulty_id'),
                      'perk_ids':state.get('starting_perk_ids'),'skip_intro':state.get('skip_intro'),
                      'endless_mode':state.get('endless_mode')}
            if (state.get('day_counter')!=day or observed!=WATER_PROFILE
                    or (day==1 and (finance.get('cash')!=550 or finance.get('rent_amount_native')!=200))):
                raise Review('water_profile_day_or_starting_finance_mismatch')
            if day==1 and shift.read('shop.ledger').get('available') is not False:
                raise Review('water_start_ledger_not_fresh')
            if day>1:
                old=results[-1]['ledger']; now=shift.read('shop.ledger')
                if now.get('ledger_id')!=old.get('ledger_id') or now.get('actual_cash')!=old.get('actual_cash') or now.get('transactions')!=old.get('transactions'):
                    raise Review('water_prior_audited_ledger_changed')
            result=shift.run(day,purchases=probe_vendor_purchase and not any(r.get('vendor_purchase') for r in results))
        except Review as error:
            result={'status':'needs_review','reason':str(error),'day_before':day,'water_batch':shift.batch,'water_sale':shift.sale}
            if allow_staple_trading:
                result['staple_receipts_before_pause'] = shift.staple_transactions
        audit.log('result',result)
        results.append(result)
        batch=result.get('water_batch')
        if result['status']=='shift_verified' and batch:
            if batch['origin']=='native_faucet':
                faucet_source=batch['source_id']
            elif batch['origin']=='starter':
                starter_source=batch['source_id']
        print(json.dumps({k:v for k,v in result.items() if k!='ledger'},ensure_ascii=False),flush=True)
        if result['status']!='shift_verified':
            break
    closed = len(results)==days and all(r['status']=='shift_verified' for r in results)
    sold_origins = {r['sold_batch']['origin'] for r in results if r['status']=='shift_verified' and r['sold_batch']}
    required = {'starter'} if days==1 else {'starter','native_faucet'}
    cleared = closed and all((r.get('counter_cleanup') or {}).get('status')=='verified' for r in results)
    verified_rent = [t for t in next((r['ledger']['transactions'] for r in reversed(results)
                                      if r['status']=='shift_verified'),[])
                     if t.get('mode')=='rent_payment' and t.get('verified') is True]
    staple_days = [r['staples'] for r in results if 'staples' in r]
    staple_totals = None
    if staple_days:
        staple_totals = {key:sum(row[key] for row in staple_days) for key in
                         ('purchase_count','sale_count','purchase_cost','sales_income','cash_flow')}
        staple_totals.update({key:staple_days[-1][key] for key in
                              ('open_cost','paid_resales','realized_resale_margin_to_date')})
    root.log('water-test-summary',{'day_results':results,'shifts_reconciled':closed,
                                   'counter_cleanup_verified':cleared,'customer_refill_verified':False,
                                   'bottled_fallback_enabled':allow_bottled_fallback,'sold_origins':sorted(sold_origins),'required_origins':sorted(required),
                                   'paid_vendor_purchase_requested':probe_vendor_purchase,
                                   'paid_vendor_purchase_verified':any(r.get('vendor_purchase') is not None for r in results),
                                   'staple_trading_enabled':allow_staple_trading,
                                   'staples':staple_totals,
                                   'staples_same_item_resale_verified':bool(staple_totals and staple_totals['paid_resales']),
                                   'paid_vendor_lot_resold':False,'sustainability_verified':False,
                                   'verified_rent_payments':verified_rent,'rent_required':days==7})
    return 0 if cleared and required<=sold_origins and (days<7 or len(verified_rent)==1) else 2



def main():
    p=argparse.ArgumentParser()
    p.add_argument('--config',type=Path,default=Path('config.json'))
    p.add_argument('--new-game-receipt',type=Path,required=True)
    p.add_argument('--game-dir',type=Path,required=True)
    p.add_argument('--expected-bridge-sha256',required=True)
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--confirm-named-test-water',action='store_true',required=True)
    p.add_argument('--days',type=int,choices=range(1,8),default=2,
                   help='Default: two days; 3–5 test resupply and 6–7 observe the first native rent with production permitted only if verified.')
    p.add_argument('--probe-vendor-purchase',action='store_true',
                   help='Allow one experimental raw-water purchase on a naturally arriving water vendor, up to 40 credits.')
    p.add_argument('--allow-bottled-fallback',action='store_true',
                   help='Explicitly allow selling store bottles when potential refills are unsupported.')
    p.add_argument('--allow-staple-trading',action='store_true',
                   help='Assess both directions and allow capped working-capital trades in whitelisted goods.')
    a=p.parse_args()
    return run(Settings.load(a.config),a.new_game_receipt,a.game_dir,a.expected_bridge_sha256,a.output,a.days,
               probe_vendor_purchase=a.probe_vendor_purchase, allow_bottled_fallback=a.allow_bottled_fallback,
               allow_staple_trading=a.allow_staple_trading)


if __name__=='__main__':
    raise SystemExit(main())
