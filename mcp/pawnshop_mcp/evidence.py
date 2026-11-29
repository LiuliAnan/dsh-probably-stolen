"""Strict offline verification of a manually collected or exported evidence bundle.

This validates claims against supplied observations, not the authenticity of an input file.
"""
import re
SHA = re.compile(r'^[a-fA-F0-9]{64}$')
REQ = re.compile(r'^[a-f0-9]{32}$')

def verify(bundle):
    checks = {}
    identity = bundle.get('identity') or {}
    before, after = bundle.get('before') or {}, bundle.get('after') or {}
    action = bundle.get('action') or {}
    native = bundle.get('native') or {}
    kind = bundle.get('kind')
    checks['known_checkpoint'] = kind in ('cash_buyout','business_permit','rent')
    checks['pinned_artifacts'] = all(isinstance(bundle.get(n),str) and SHA.fullmatch(bundle[n]) is not None
                                     for n in ('game_sha256','bridge_sha256'))
    checks['one_bound_run'] = (all(identity.get(k) is not None and identity.get(k) != ''
                                   for k in ('session_id','slot_id','run_id'))
                               and identity == before.get('identity') == after.get('identity') == action.get('identity')
                               and type(before.get('day')) is int and before['day'] > 0 and before['day'] == after.get('day'))
    checks['current_native_action'] = (isinstance(action.get('request_id'),str) and REQ.fullmatch(action['request_id']) is not None
                                        and action.get('kind') == kind and action.get('reachable') is True
                                        and action.get('receipt_status') in ('invoked','completed') and action.get('count') == 1)
    a,b,price = before.get('cash'),after.get('cash'),action.get('price')
    checks['exact_cash_debit'] = (all(type(v) is int and v >= 0 for v in (a,b,price)) and price > 0 and a-b == price)
    if kind == 'cash_buyout':
        checks['cash_buyout_context'] = (native.get('visitor_role') == 'landlord' and before.get('mortgage_active') is False
                                         and before.get('property_buy_price') == price)
        checks['native_entitlement_changed'] = before.get('property_paid') is False and after.get('property_paid') is True
        checks['owned_deed_observed'] = (isinstance(native.get('document_id'),str) and bool(native['document_id'].strip())
                              and native.get('document_kind') == 'property_deed' and native.get('document_owned') is True)
        checks['native_ending'] = native.get('ending') == 'buyout' and native.get('ending_observed') is True
    elif kind == 'business_permit':
        checks['permit_context'] = native.get('visitor_role') == 'trade_board_official'
        checks['native_entitlement_changed'] = before.get('business_permit') is False and after.get('business_permit') is True
        checks['new_business_permit'] = (isinstance(native.get('new_document_id'),str) and bool(native['new_document_id'].strip())
                                        and native.get('document_kind') == 'business_permit')
    elif kind == 'rent':
        rent1,rent2 = before.get('rent') or {}, after.get('rent') or {}
        checks['rent_context'] = native.get('visitor_role') == 'landlord' and rent1.get('current_total') == price
        checks['rent_reset'] = (rent2.get('arrears') == 0 and type(rent1.get('cycle_days_remaining')) is int
                                and type(rent2.get('cycle_days_remaining')) is int
                                and rent2['cycle_days_remaining'] > rent1['cycle_days_remaining'])
        checks['rent_ledger_once'] = (type(before.get('rent_cost')) is int and type(after.get('rent_cost')) is int
                                      and after['rent_cost']-before['rent_cost'] == price
                                      and native.get('matching_transaction_count') == 1)
    missing = [key for key, passed in checks.items() if not passed]
    return {'status':'needs_review' if missing else 'evidence_consistent', 'kind':kind, 'checks':checks,
            'not_proven':missing, 'scope':'validates supplied observations only; never claims an authentic live run'}
