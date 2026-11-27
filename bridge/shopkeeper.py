"""Operator arming + one-day DSH dispatch. No arbitrary APIbridge method is exposed."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time
import uuid

from pawnshop_mcp.bridge import Game
from pawnshop_mcp.named_run import create, verify_build
from pawnshop_mcp.settings import Settings
from pawnshop_mcp.shift import Audit, Review, Shift
# Isolated Python does not add the package's trusted script directory.
if __name__=='__main__':
    sys.path.insert(0,str(Path(__file__).resolve().parent))

from keeper_route import WATER_PROFILE, ShopkeeperShift, compare_sales, profile
from operating_policy import validate as validate_policy

BRIDGE_HASH = '84651b9f57b90407324205a6cc0df6b970e55057cc7095df34fd0844e0774958'
NAME = re.compile(r'APIbridge-test-[A-Za-z0-9_-]{1,46}\Z')
KEY = re.compile(r'[a-f0-9]{32}\Z')
MAX_DAYS = 14


def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def write(path, value):
    with path.open('x',encoding='utf-8') as f:
        json.dump(value,f,ensure_ascii=False,allow_nan=False,indent=2)
        f.flush()
        os.fsync(f.fileno())


def permit(root):
    p = read(root/'permit.json')
    if (not KEY.fullmatch(p['key']) or p['bridge_sha256']!=BRIDGE_HASH
            or not NAME.fullmatch(p['name']) or type(p['days']) is not int or not 1<=p['days']<=MAX_DAYS
            or type(p['equipment_cap']) is not int or not 0<=p['equipment_cap']<=400):
        raise Review('invalid_operator_permit')
    return p


def session_live(hb, scope):
    return (Game.scope(hb)==scope and hb.get('ready') is True and hb.get('mod_version')=='0.17.8'
            and not hb.get('stopped') and not hb.get('native_dev_mode'))


def scope_receipt(root,p):
    scope = p['scope']
    created = read(root/'new-game'/'00005-new-receipt.json')
    d = created.get('data',{})
    if (created.get('status')!='completed' or created.get('operation')!='saves.new_test' or not created.get('request_id')
            or d.get('verified') is not True or d.get('selection')!=WATER_PROFILE or d.get('name')!=p['name']
            or created.get('session_id')!=scope['session_id'] or d.get('slot_id')!=scope['slot_id']
            or scope!=read(root/'new-game'/'00006-confirmed-scope.json') or not scope['run_id']):
        raise Review('native_named_scope_receipt_mismatch')
    return scope


def arm(root, settings, game, name, days, equipment_cap):
    if (not NAME.fullmatch(name) or not 1<=days<=MAX_DAYS or not 0<=equipment_cap<=400 or not game.is_absolute()):
        raise Review('invalid_operator_setup')
    verify_build(game, BRIDGE_HASH)
    root.mkdir(parents=True,exist_ok=False) # cannot replace an existing permit/journal, even after a crash
    returned = create(settings,name,root/'new-game',game,BRIDGE_HASH,profile='water-merchant')
    row = read(returned)
    p = {'name':name,'key':uuid.uuid4().hex,'days':days,'equipment_cap':equipment_cap,'game_dir':str(game),
         'bridge_sha256':BRIDGE_HASH,'scope':read(root/'new-game'/'00006-confirmed-scope.json')}
    scope_receipt(root,p)
    if not session_live(Game(settings).client().heartbeat(),p['scope']):
        raise Review('new_run_no_longer_active')
    # Share the existing water-run slot-lock namespace, so a concurrent older
    # executor cannot start a second policy on the same save.
    lock = settings.index.parent/'water-attempts'/str(row['data']['slot_id'])
    lock.mkdir(parents=True,exist_ok=False)
    write(lock/'dsh-owner.json',{'test_root':str(root),'scope':p['scope']})
    write(root/'permit.json',p)
    return {'status':'armed','name':p['name'],'scope':p['scope'],'days':days,'equipment_cap':equipment_cap,'audit_root':str(root)}


def stop(root):
    if not root.is_dir():
        return {'status':'disarmed'}
    try:
        write(root/'STOP.json',{'operator_stop':True})
    except FileExistsError:
        pass
    return {'status':'stopped','may_have_in_flight_native_callback':True}


def locate_ledger(root, p):
    last, directory = None,None
    for day in range(1,p['days']+1):
        directory = root/f'day-{day}'
        if not directory.is_dir():
            return day,last,None
        file = directory/'result.json'
        # Incomplete json is never a close/commit; a crash leaves the day reserved.
        try:
            outcome = read(file)
        except (FileNotFoundError,ValueError,OSError):
            return day,last,directory
        if outcome.get('status')!='shift_verified':
            return day,outcome,directory
        last = outcome
    return p['days']+1,last,None


def progress(directory):
    if directory is None or not directory.is_dir():
        return None
    names = [p for p in directory.iterdir() if p.is_file() and re.fullmatch(r'\d+-dispatch-(intent|receipt|effect)\.json',p.name)]
    for path in sorted(names,reverse=True)[:3]:
        try:
            row=read(path)
            return {k:row[k] for k in ('operation','request_id','status','observed') if k in row} | {'event':path.name}
        except (ValueError,OSError):
            continue
    return None


def watch_state(directory, day):
    if not directory or not directory.is_dir():
        return None
    for path in sorted(directory.glob('*-keeper-watch.json'),reverse=True)[:2]:
        try:
            row = read(path)
            if row.get('day')==day and row['ends_at_ms']>int(time.time()*1000):
                return row
            break
        except (OSError,ValueError,KeyError,TypeError):
            continue
    return None


def summary(result):
    if not result:
        return None
    fields = ('status','plan','reason','day_before','day_after','cash_after','night_ui_total','water_batch','realized_water_sale',
              'price_comparison','profit_evidence','realized_water_sales','history','staples','production_pause','equipment_purchase','upgrade_events','renewed_faucet',
              'overnight','pending_batches','raw_purchases','recent_guest_decisions','wallet_movement_not_profit','package_buys','strip_kit_buys','field_issues','water_strips_used','water_aquascan_reads','vending_job','vending_events','afterhours')
    return {k:result[k] for k in fields if k in result}


def plan_id(p, day):
    return hashlib.sha256(f"{p['key']}:{p['scope']['run_id']}:{day}".encode()).hexdigest()[:32]


def preopening_ready(t):
    containers=t.get('containers') or {}
    ready=t.get('readiness') or {}
    return (t.get('store_state')==2 and not t.get('customer_id') and bool(containers.get('stock'))
            and bool(containers.get('back')) and ready.get('can_arrange') is True
            and not t.get('dialogue_active') and ready.get('negotiation_open') is False)


def ui_state(root, settings, game):
    if not (root/'permit.json').is_file():
        return {'status':'disarmed','can_execute':False}
    p = permit(root)
    scope = scope_receipt(root,p)
    if p['name'].startswith(('APIbridge-test-DSH-ModelQA-','APIbridge-test-DSH-Skill-')) or (root/'model-live.json').exists():
        return {'status':'model_live_only','can_execute':False,'identity':scope,'name':p['name']}
    day,last,active = locate_ledger(root,p)
    status = 'ready'
    if (root/'STOP.json').exists():
        status = 'stopped'
    elif active:
        status = 'needs_review' if last and last['status']=='needs_review' else 'running_or_unresolved'
    elif day>p['days']:
        status = 'limit_reached'
    else:
        h = game.observe('heartbeat').get('data') or {}
        if not session_live(h,scope):
            status = 'scope_unavailable'
    # Keep the last dispatch navigable after a verified night, when the active
    # directory no longer exists. Do not use it as evidence for a new day's action.
    receipt_day = day if active else (last or {}).get('day_before')
    receipt_folder = root/f'day-{receipt_day}' if type(receipt_day) is int else None
    state = {'status':status,'can_execute':status=='ready','name':p['name'],'identity':scope,'next_day':day,
             'day_limit':p['days'],'equipment_cap':p['equipment_cap'],'available_programs':['water'],'recommended_program':'water','knowledge_pack':'water-field:1',
             'last_dispatch':progress(receipt_folder),'last_dispatch_day':receipt_day,'last_result':summary(last),'audit_root':str(root)}
    if status=='running_or_unresolved' and (watch:=watch_state(active,day)):
        state['guest_watch']=watch
    if active and (active/'00001-keeper-plan.json').is_file():
        try:
            state['current_plan'] = read(active/'00001-keeper-plan.json')['plan']
        except (OSError,ValueError,KeyError):
            pass
    if status=='ready':
        live = game.observe('run')
        run = live.get('data') or {}
        if (not live.get('available') or live.get('identity')!=scope or profile(run)!=WATER_PROFILE
                or run.get('day_counter')!=day):
            state.update(status='scope_or_day_changed',can_execute=False)
        else:
            f = game.observe('finance')
            if f.get('available') and f.get('identity')==scope:
                data=f.get('data') or {}
                state.update(cash=data.get('cash'),rent=data.get('rent_amount_native'),rent_in_days=data.get('rent_cycle_days_remaining'))
                if type(state['cash']) is int and type(state['rent']) is int:
                    # When warming a fresh store the opening overlay may cover
                    # all original inventory surfaces for longer than a read timeout.
                    # Do not reserve a day or start its ledger during this phase.
                    if day==1:
                        trade=game.observe('trade')
                        t=trade.get('data') or {}
                        if (not trade.get('available') or trade.get('identity')!=scope
                                or t.get('cash')!=state['cash'] or not preopening_ready(t)):
                            state.update(status='workbench_not_ready',can_execute=False)
                            return state
                    state['day_plan_id'] = plan_id(p,day)
                    return state
            state.update(status='finance_unavailable',can_execute=False)
    return state


def validate_order(request, approved_equipment_cap):
    keys = {'op','day_plan_id','reason','session','strategy_revision','operating_policy'}
    if (set(request)!=keys or request.get('op')!='keeper_execute'
            or not isinstance(request['day_plan_id'],str) or not KEY.fullmatch(request['day_plan_id'])
            or not isinstance(request['reason'],str) or not 1<=len(request['reason'].strip())<=450
            or not isinstance(request['session'],str) or not 1<=len(request['session'])<=256
            or type(request['strategy_revision']) is not int or request['strategy_revision']<0):
        raise Review('invalid_keeper_order')
    policy = validate_policy(request['operating_policy'])
    return {'program':'water','equipment_cap':min(policy['equipment_cap'],approved_equipment_cap),
            'reason':request['reason'],'strategy_revision':request['strategy_revision'],'operating_policy':policy}


def profit_evidence(result, previous, water_history):
    ledger = result['ledger']
    prev = (previous or {}).get('profit_evidence',{})
    new_equipment = result.get('equipment_purchase')
    capital = prev.get('purifier_cash_paid',0) + (new_equipment['price'] if new_equipment else 0)
    advanced = [r for r in water_history if r['origin']=='overnight']
    premium = compare_sales(water_history)
    # This is deliberately a lower bound ON TIME to payback: assumes no
    # consumable cost and all batches yield the one observed premium.
    payback = None
    if capital>0 and premium and premium['premium_observed']:
        from fractions import Fraction
        from math import ceil
        a,b = premium['upgraded'],premium['basic']
        gross_per_batch = Fraction(a['native_receipt_price'])-Fraction(a['amount_ml']*b['native_receipt_price'],b['amount_ml'])
        payback = ceil(capital/gross_per_batch)
    excursion=result.get('afterhours') or {}
    scanner_today=(excursion.get('purchase') or {}).get('price',0) if excursion.get('purchase_target','scanner')=='scanner' else 0
    cells_today=sum(e['price'] for e in result.get('upgrade_events',[])
                    if e['event'] in ('jackson_cell_delivered','daytime_cell_stock_verified'))
    return {'realized_water_receipts':sum(r['native_receipt_price'] for r in water_history),
            'realized_overnight_water_receipts':sum(r['native_receipt_price'] for r in advanced),
            'purifier_cash_paid':capital,
            'strip_kit_cash_paid':prev.get('strip_kit_cash_paid',0)+sum(k['receipt']['price'] for k in result.get('strip_kit_buys',[])),
            'same_item_misc_realized_margin':result['staples']['realized_resale_margin_to_date'],
            'rent_cash_paid':ledger['rent_cost'],
            'paid_rental_cycles':sum(t.get('mode')=='rent_payment' and t.get('verified') is True for t in ledger['transactions']),
            'scanner_cash_paid':prev.get('scanner_cash_paid',0)+scanner_today,
            'cell_cash_paid':prev.get('cell_cash_paid',0)+cells_today,
            'vending_cash_collected':ledger.get('vending_collected_income',0),
            'overnight_services_today':result['night_ui_total'],
            'cumulative_wallet_movement_not_profit':ledger['actual_cash']-ledger['opening_cash'],
            'optimistic_minimum_batches_to_recoup_capex':payback,
            'payback_basis':'observed gross unit premium at one observed volume; assumes repeat demand and zero incremental costs',
            'estimated_water_direct_contribution_total':sum(row['economics']['contribution_estimate']
                 for row in water_history if row.get('economics')),
            'estimated_contribution_sales_count':sum(1 for row in water_history if row.get('economics')),
            'net_water_profit_verified':False,
            'unallocated_costs':['start-stock and container opportunity cost','strip and filter replacement','overnight energy and shared services']}


def execute(root, settings, game, request, *, operator=False, pace='fast'):
    if not callable(getattr(Shift,'service_customer_interlude',None)) or not callable(getattr(Shift,'may_finish_dialogue_visit',None)):
        return {'status':'not_dispatched','reason':'update_local_mcp_customer_flow_hooks'}
    state = ui_state(root,settings,game)
    if state['status']!='ready' or state.get('day_plan_id')!=request['day_plan_id']:
        return {'status':'not_dispatched','reason':state['status'] if state['status']!='ready' else 'stale_day_plan_id'}
    p = permit(root)
    order = validate_order(request,p['equipment_cap']) | {'pace':pace}
    scope = scope_receipt(root,p)
    verify_build(Path(p['game_dir']),p['bridge_sha256'])
    day,previous,active = locate_ledger(root,p)
    if active or request['day_plan_id']!=plan_id(p,day) or day>p['days']:
        return {'status':'not_dispatched','reason':'stale_day_plan_id'}
    owner = root/'dsh-session.json'
    if not operator:
        try:
            write(owner,{'session':request['session']})
        except FileExistsError:
            if read(owner).get('session')!=request['session']:
                return {'status':'not_dispatched','reason':'operator_run_bound_to_other_dsh_chat'}
    dest = root/f'day-{day}'
    try:
        dest.mkdir() # permanent exclusive reservation; never reopen a partially executed day
    except FileExistsError:
        return {'status':'not_dispatched','reason':'day_already_reserved'}
    audit = Audit(dest)
    audit.log('keeper-plan',{'day':day,'identity':scope,'plan':order,'session':request['session'],'initiator':'local_operator' if operator else 'dsh_agent'})
    shift = None
    try:
        b = game.client()
        order['day_limit']=p['days']
        shift = ShopkeeperShift(b,scope,audit,plan=order,stop=lambda:(root/'STOP.json').exists(),
                     pending=previous['pending_batches'] if previous else (), overnight=previous.get('overnight') if previous else None,
                     raw_purchases=previous.get('raw_purchases',[]) if previous else (),
                     kit_history=(previous or {}).get('kit_history',[]),
                     strip_use_history=(previous or {}).get('strip_use_history',[]),
                     vending_job=(previous or {}).get('vending_job'),journey_days=(previous or {}).get('journey_days',[]),
                     power_results=(previous or {}).get('power_results',[]),
                     last_declined_cell_quote=(previous or {}).get('last_declined_cell_quote'),
                     faucet_source=previous.get('faucet_source') if previous else None,
                     starter_source=previous.get('starter_source') if previous else None,
                     allow_bottled_fallback=False,allow_staple_trading=True)
        start = shift.state('run',True)['data']
        f = shift.state('finance',True)['data']
        if profile(start)!=WATER_PROFILE or start.get('day_counter')!=day:
            raise Review('changed_native_day_or_profile')
        ledger = shift.read('shop.ledger')
        if day==1:
            if (f.get('cash')!=550 or f.get('rent_amount_native')!=200 or start.get('last_save_time_recorded') is not None
                    or ledger.get('available') is not False):
                raise Review('not_untouched_native_day_one')
        else:
            old=previous['ledger']
            if any(ledger.get(k)!=old.get(k) for k in ('ledger_id','actual_cash','transactions')) or ledger.get('actual_cash')!=f.get('cash'):
                raise Review('native_ledger_changed_after_previous_shift')
        if day==1:
            # Opening overlay must clear before ledger initialization. On
            # later days the stock is intentionally covered by the preceding
            # night's native report; WaterShift closes and verifies that
            # report before calling prepare_day, not during this preflight.
            shift.state('containers')
            shift.state('items')
            t=shift.wait(lambda:(v if preopening_ready(v:=shift.trade()) else None),
                         'native_preopening_containers_not_projected')
            if t['cash']!=f['cash']:
                raise Review('native_wallet_changed_priming_day_projection')
        # Source replenishment only reuses the same owned, actually empty faucet
        # container. Paid vendor stock stays disabled until a margin-bound known
        # supply-to-sale path verifies it; no purchase merely to test a button.
        result = shift.run(day,purchases=False)
        result['recent_guest_decisions'] = [
            {'name':row['name'],'intent':row['intent'],'decisions':row['decisions'][-4:]}
            for row in list(shift.guest_reviews.values())[-6:]
        ]
        result['kit_history']=[*shift.kit_history,*result['strip_kit_buys']][-6:]
        result['strip_use_history']=[*shift.strip_use_history,result['water_strips_used']][-5:]
        batch = result.get('water_batch') or {}
        history = list(previous.get('history',[])) if previous else []
        history.extend(result['realized_water_sales'])
        result |= {'history':history,'price_comparison':compare_sales(history),
                   'faucet_source':batch['source_id'] if batch.get('origin')=='native_faucet' else shift.faucet_source,
                   'starter_source':batch['source_id'] if batch.get('origin')=='starter' else shift.starter_source,
                   'wallet_movement_not_profit':result['cash_after']-f['cash'],
                   'profit_evidence':profit_evidence(result,previous,history)}
    except Exception as error:
        result = {'status':'needs_review','reason':str(error) if isinstance(error,Review) else type(error).__name__,
                  'day_before':day,'upgrade_events':shift.upgrade if shift else []}
        if shift:
            result |= {'pending_batches':shift.pending,'overnight':shift.overnight,
                       'equipment_purchase':shift.equipment,'production_pause':shift.production_pause,
                       'field_issues':shift.field_issues,'package_buys':shift.package_buys,'strip_kit_buys':shift.strip_kit_buys,
                       'raw_purchases':shift.raw_purchases,'vending_job':shift.vending_job,
                       'vending_events':shift.vending_events,'afterhours':shift.afterhours_result}
    result['plan'] = order
    write(dest/'result.json',result)
    return summary(result)


def operator_day(root, settings, game, request):
    """Only used by the trust-checked loopback operator route, not a DSH tool."""
    if (set(request)!={'op','day_plan_id','strategy_revision','operating_policy','pace'}
            or request['pace'] not in ('fast','watch')):
        raise ValueError('invalid_payload')
    status=ui_state(root,settings,game)
    if status['status']!='ready' or status.get('day_plan_id')!=request['day_plan_id']:
        return {'status':'not_dispatched','reason':'stale_or_unavailable_operator_day'}
    return execute(root,settings,game,{'op':'keeper_execute','day_plan_id':request['day_plan_id'],
                   'reason':'本机面板授权按已发布经营策略运行一个游戏日。','session':'local-operator-console',
                   'strategy_revision':request['strategy_revision'],'operating_policy':request['operating_policy']},operator=True,pace=request['pace'])


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config',type=Path,required=True)
    parser.add_argument('--control-root',type=Path,required=True)
    sub=parser.add_subparsers(dest='cmd',required=True)
    open_=sub.add_parser('arm-new')
    open_.add_argument('--name',required=True)
    open_.add_argument('--game-dir',type=Path,required=True)
    open_.add_argument('--days',type=int,default=1)
    open_.add_argument('--equipment-cap',type=int,default=0)
    open_.add_argument('--confirm-named-test',action='store_true',required=True)
    sub.add_parser('state')
    sub.add_parser('stop')
    args=parser.parse_args()
    if not args.control_root.is_absolute():
        parser.error('control root must be absolute')
    settings=Settings.load(args.config.resolve(strict=True))
    if args.cmd=='arm-new':
        result=arm(args.control_root,settings,args.game_dir,args.name,args.days,args.equipment_cap)
    elif args.cmd=='stop':
        result=stop(args.control_root)
    else:
        result=ui_state(args.control_root,settings,Game(settings))
    print(json.dumps(result,ensure_ascii=False,indent=2))

if __name__=='__main__':
    main()

