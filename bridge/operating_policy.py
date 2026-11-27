import json
from pathlib import Path

DEFAULT = json.loads((Path(__file__).resolve().parent.parent/'reference'/'operating-policy.json').read_text(encoding='utf-8'))
BOUNDS = {
    'version': (1, 1), 'basic_per_100ml': (1, 100), 'fine_per_100ml': (1, 100), 'pure_per_100ml': (1, 100),
    'basic_surplus_per_100ml': (1, 100), 'basic_liquidity_buffer': (0, 400), 'minimum_contribution': (1, 200), 'processing_per_100ml': (1, 30), 'estimated_strip_cost': (1, 50),
    'estimated_night_energy': (1, 50), 'equipment_cap': (0, 400), 'raw_daily_cap': (0, 30), 'staple_offer_cap': (0, 20),
}
GRADE_FLOOR = {'基础水': 'basic_per_100ml', '优质水': 'fine_per_100ml', '纯水': 'pure_per_100ml'}
RAW_GRADES = frozenset(('铁锈水', '幽灵水'))
OWN_RAW = frozenset(('starter', 'starter_reserve', 'starter_bucket', 'native_faucet', 'starter_leftover'))


def validate(policy):
    if (not isinstance(policy, dict) or policy.keys() != BOUNDS.keys()
            or any(type(policy[k]) is not int or not lo <= policy[k] <= hi for k, (lo, hi) in BOUNDS.items())
            or not policy['basic_per_100ml'] <= policy['basic_surplus_per_100ml'] <= policy['fine_per_100ml'] <= policy['pure_per_100ml']):
        raise ValueError('invalid_operating_policy')
    return {k:policy[k] for k in BOUNDS}


def per_volume(amount, rate):
    return (amount*rate+99)//100


def sale_economics(policy, batch, package_cost, quote, *, unreserved_cash, aged_rotation=False):
    """Direct-cost estimate, not net profit. Unknown acquisition provenance fails closed."""
    volume = batch['amount_ml']
    grade = batch['product'].get('grade')
    origin = batch.get('origin')
    raw = batch.get('raw') or {}
    acquired = raw.get('origin') == 'paid_raw_bottle'
    paid = raw.get('purchase_price') if acquired else 0
    sample_cost_count = raw.get('procurement_strips',0) if acquired else 0
    test_count=batch.get('strips_used')
    sample=batch['product']
    scanner_proof=(sample.get('method')=='aquascan' and sample.get('source')=='active_native_water_scanner_UI'
                   and sample.get('item_id') is not None and sample['item_id']==batch.get('final_id')
                   and bool(sample.get('tool_item_id')) and type(sample.get('scan_sequence')) is int and sample['scan_sequence']>0)
    if (grade not in GRADE_FLOOR or type(package_cost) is not int or type(volume) is not int or not 0 < volume <= 2000
            or type(paid) is not int or type(sample_cost_count) is not int or not 0 <= sample_cost_count <= 1
            or type(test_count) is not int or test_count < 0 or (test_count == 0 and not scanner_proof)
            or origin not in OWN_RAW and not (origin == 'overnight' and raw.get('origin') in OWN_RAW | {'paid_raw_bottle'})
            or acquired and (paid <= 0 or origin != 'overnight' or raw.get('purchased_ml') != volume)):
        return {'allowed':False,'reason':'water_cost_provenance_unavailable'}
    # A paid lot includes its original container; do not charge that package twice.
    inputs = {'acquired_water_and_container_paid':paid, 'package_opportunity_estimate':0 if acquired else package_cost,
              'processing_estimate':per_volume(volume,policy['processing_per_100ml']),
              'test_estimate':(test_count+sample_cost_count)*policy['estimated_strip_cost'],
              'energy_estimate':policy['estimated_night_energy'] if origin=='overnight' else 0}
    cost = sum(inputs.values())
    cash_mode = 'premium'
    if grade=='基础水':
        cash_mode=('basic_liquidity' if unreserved_cash<policy['basic_liquidity_buffer'] else
                   'basic_aged_rotation' if aged_rotation else 'basic_regular')
    rate=policy['basic_surplus_per_100ml'] if cash_mode=='basic_regular' else policy[GRADE_FLOOR[grade]]
    floor = per_volume(volume,rate)
    required = max(floor,cost+policy['minimum_contribution'])
    why = ('water_quote_missing' if type(quote) is not int or quote<=0 else 'water_quote_below_grade_floor' if quote<floor
           else 'water_quote_below_cost_and_contribution' if quote<required else 'water_quote_meets_operating_policy')
    return {'allowed':why=='water_quote_meets_operating_policy','reason':why,'grade_floor':floor,'minimum_quote':required,
            'direct_cost_estimate':cost,'direct_cost_inputs':inputs,'floor_mode':cash_mode,'unreserved_cash':unreserved_cash,'contribution_estimate':quote-cost if type(quote) is int else None}


def lowest_affordable_quote(policy, batch):
    """Optimistic lower bound: cheap liquidity floor, zero packaging. Never an offer."""
    return sale_economics(policy,batch,0,None,unreserved_cash=0,aged_rotation=True).get('minimum_quote')


def diagnostic_liquidity_quote(policy,batch,econ,quote,*,free_cash,refill_budget):
    """A single, still-profitable premium lot can fund exhausted diagnostics.

    Caller must prove zero owned strips, no scanner, a remaining production
    horizon and a verified native buyer. No permission to lower grade or risk rent.
    """
    if (batch['origin']!='overnight' or batch['product'].get('grade')!='优质水'
            or batch.get('amount_ml')!=750 or econ.get('reason')!='water_quote_below_grade_floor'
            or type(quote) is not int or not 0<refill_budget<=40
            or not free_cash<refill_budget<=free_cash+quote):
        return econ
    floor=per_volume(batch['amount_ml'],policy['basic_surplus_per_100ml'])
    minimum=max(floor,econ['direct_cost_estimate']+2*policy['minimum_contribution'])
    if quote<minimum:
        return econ
    return econ | {'allowed':True,'reason':'premium_quote_funds_exhausted_water_diagnostics',
                   'floor_mode':'premium_diagnostic_liquidity','grade_floor':floor,'minimum_quote':minimum,
                   'full_premium_floor':econ['grade_floor'],'refill_budget':refill_budget,
                   'protected_cash_unchanged':True}


def can_rotate_aged_basic(batch, day, already_used):
    """One aging exception/day, only after two distinct native declines on this lot."""
    return (not already_used and batch['product']['grade']=='基础水' and day-batch['day']>=2
            and len({d for d in batch.get('profitable_basic_hold_days',[]) if type(d) is int and batch['day']<=d<day})>=2)


def remember_profitable_hold(policy, batch, quote, evidence, day):
    # Do not age into accepting quotes below the positive-contribution or
    # working-capital floor. Repeat attempts the same day count only once.
    if (evidence.get('floor_mode')!='basic_regular' or evidence.get('reason')!='water_quote_below_grade_floor'
            or quote<per_volume(batch['amount_ml'],policy['basic_per_100ml'])
            or evidence['contribution_estimate']<policy['minimum_contribution']):
        return
    past=batch.get('profitable_basic_hold_days',[])
    batch['profitable_basic_hold_days']=sorted(set([*past,day]))[-4:]


def raw_budget(policy, *, volume, cash, reserve, spent, sample_needed):
    # Value this raw at the lower of a basic-water fallback and the premium goal;
    # a candidate never needs a forecasted premium sale to justify buying.
    fallback = volume*policy['basic_per_100ml']//100
    processing = per_volume(volume,policy['processing_per_100ml'])+policy['estimated_night_energy']
    tests = (1+int(sample_needed))*policy['estimated_strip_cost']
    return max(0,min(policy['raw_daily_cap']-spent,cash-reserve,fallback-processing-tests-policy['minimum_contribution']))


def raw_screen(*, volume, capacity, appearance, sample, supply_ready, free_source, holding, strips, daily_remaining):
    if type(volume) is not int or capacity not in (750,2000) or not 750<=volume<=min(capacity,1500):
        return 'raw_volume_outside_verified_processing_range'
    if holding:
        return 'raw_existing_lot_pending'
    if not supply_ready:
        return 'raw_no_verified_processing_capacity'
    if free_source:
        return 'raw_owned_or_verified_supply_covers_batch'
    if daily_remaining<=0:
        return 'raw_daily_budget_exhausted'
    if not appearance.get('available') or appearance.get('assessment')=='suspected_overlabel' or appearance.get('color_family')=='red':
        return 'raw_visual_unavailable_or_suspect'
    if sample and sample.get('grade') not in RAW_GRADES:
        return 'raw_same_lot_grade_outside_supported_route'
    if strips is not None and strips < (1 if sample else 2):
        return 'raw_preserve_final_test_strip'
    return 'raw_request_native_quote'


def strip_restock_budget(policy, *, cash, reserve, strips, days_left, outcomes=(), daily_usage=(), scanner=False):
    """Budget for a normal player facing a closed box, not an item-content lookup."""
    from math import ceil
    if scanner:
        return {'cap':0,'reason':'strip_scanner_already_owned'}
    if cash <= reserve:
        return {'cap':0,'reason':'strip_kit_reserve_protected'}
    if strips > 3:
        return {'cap':0,'reason':'strip_supply_above_reorder_point'}
    if days_left <= 0:
        return {'cap':0,'reason':'strip_no_further_authorized_shift'}
    # Avoid reading anything about this seller's box other than the visible quote.
    # Eight is the *maximum risk budget in paper-price units* before learning,
    # not an expected drop, a minimum count or a claim about this item.
    horizon=min(days_left,7)
    uses=list(daily_usage)[-5:]
    rate=max(1,min(3,sum(uses)/len(uses))) if uses else 1
    needed=max(0,ceil(rate*horizon)+2-strips)
    if not needed:
        return {'cap':0,'reason':'strip_stock_covers_remaining_shifts'}
    results=[r['new_kit_strips'] for r in outcomes[-2:] if type(r.get('new_kit_strips')) is int]
    trial_units=8 if not results else max(2,min(10, min(results)))
    # A small continuity premium is only for the first sample or for the last
    # usable strip; retained empirical losses reduce the subsequent stake.
    continuity=2 if not results or strips<=1 else 0
    # The last strip is a continuation buffer, not a reason to delay buying
    # until production is already blocked. This changes only the appraisal;
    # actual supply and the cash reserve remain exactly as observed.
    preserve_last=int(strips==1 and horizon>=3)
    unit_cap=min(trial_units,needed+continuity+preserve_last)
    cap=min(cash-reserve,40,unit_cap*policy['estimated_strip_cost'])
    raw_need=max(0,ceil(rate*horizon)-strips)
    return {'cap':cap,'reason':None,'risk_basis':'bounded_first_box' if not results else 'prior_owned_boxes_only',
            'lookahead_days':horizon,'estimated_daily_use':round(rate,2),'expected_shortage':raw_need,
            'target_refill_units':needed,'prior_opened_box_yields':results,'purchase_risk_units_cap':unit_cap}
