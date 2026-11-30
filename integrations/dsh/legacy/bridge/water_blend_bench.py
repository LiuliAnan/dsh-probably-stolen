"""Read-only water merchant blending bench. No game connection or action dispatch.

Model: top up an already scanned bottle of fine water from a scanned basic lot
with a 5 mL pipette or a 25 mL cylinder. This is a projection, never a label.
"""
from argparse import ArgumentParser
from decimal import Decimal, InvalidOperation, localcontext
import json

DISPLAY_MARGIN_PP = Decimal('0.01')
FINE_TARGET_PP = Decimal('99.05')


def purity_input(value):
    if not isinstance(value, str):
        raise ValueError('pass native displayed purity as a decimal string, without %')
    try:
        v = Decimal(value)
    except InvalidOperation as exc:
        raise ValueError('invalid displayed purity') from exc
    if not v.is_finite() or not 0 <= v <= 100 or v.as_tuple().exponent < -2:
        raise ValueError('expected 0..100 with at most two decimal places')
    return v


def blend_plan(*, fine_ml, fine_capacity_ml, fine_display, basic_ml, basic_display, measure_ml=25,
               max_cycles=12, reserve_basic_ml=0):
    if (any(type(n) is not int for n in (fine_ml, fine_capacity_ml, basic_ml, measure_ml, max_cycles, reserve_basic_ml))
            or not 0 < fine_ml <= fine_capacity_ml <= 3000 or not 0 < basic_ml <= 3000
            or measure_ml not in (5, 25) or not 1 <= max_cycles <= 100 or not 0 <= reserve_basic_ml <= basic_ml):
        raise ValueError('invalid volume, native 5/25 mL measure, cycle cap or basic reserve')
    fine, basic = purity_input(fine_display), purity_input(basic_display)
    base = {'executable': False, 'target_pp': str(FINE_TARGET_PP), 'margin_pp_per_input': str(DISPLAY_MARGIN_PP),
            'add_ml': 0, 'projection_only': True}
    if not 99 <= fine < Decimal('99.9') or not 98 <= basic < 99:
        return base | {'reason': 'requires_fine_and_basic_not_pure_or_ungraded'}
    fine_low, basic_low = fine - DISPLAY_MARGIN_PP, basic - DISPLAY_MARGIN_PP
    if fine_low <= FINE_TARGET_PP:
        return base | {'reason': 'fine_lot_has_no_safe_blending_headroom'}
    # Integer comparisons in percentage-hundredths × mL avoid rounding a
    # barely unsafe result up to the target. A measured step is a two-action cycle.
    headroom = int((fine_low - FINE_TARGET_PP)*100)*fine_ml
    deficit = int((FINE_TARGET_PP - basic_low)*100)
    limits = {'purity': headroom//deficit, 'package': fine_capacity_ml-fine_ml,
              'basic_after_reserve': basic_ml-reserve_basic_ml, 'work': max_cycles*measure_ml}
    upper = min(limits.values())
    cycles = upper//measure_ml
    limiting = [key for key, value in limits.items() if value == upper]
    if cycles == 0:
        return base | {'reason': 'no_complete_safe_measure', 'limiting': limiting}
    add = cycles*measure_ml
    with localcontext() as ctx:
        ctx.prec = 28
        from decimal import ROUND_DOWN
        low = ((fine_low*fine_ml + basic_low*add)/(fine_ml+add)).quantize(Decimal('0.001'), rounding=ROUND_DOWN)
    return base | {'reason': 'candidate_requires_native_volume_checks_and_postmix_scan', 'add_ml': add,
                   'measure_ml': measure_ml, 'cycles': cycles, 'transfers': cycles*2,
                   'fine_after_ml': fine_ml + add, 'basic_after_ml': basic_ml - add,
                   'projected_low_pp': str(low), 'limiting': limiting}


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument('--fine-ml', type=int, required=True)
    p.add_argument('--fine-capacity-ml', type=int, required=True)
    p.add_argument('--fine-display', required=True)
    p.add_argument('--basic-ml', type=int, required=True)
    p.add_argument('--basic-display', required=True)
    p.add_argument('--measure-ml', type=int, choices=(5,25), default=25)
    p.add_argument('--max-cycles', type=int, default=12)
    p.add_argument('--reserve-basic-ml', type=int, default=0)
    try:
        print(json.dumps(blend_plan(**vars(p.parse_args())), ensure_ascii=False))
    except ValueError as exc:
        p.error(str(exc))


if __name__ == '__main__':
    main()
