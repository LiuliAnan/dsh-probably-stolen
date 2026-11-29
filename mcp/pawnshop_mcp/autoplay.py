"""Installed, operator-started water-merchant workflow. No LLM or editor required."""
import json
import sqlite3
from uuid import uuid4

from .bridge import Game
from .knowledge import INDEX_SCHEMA, Knowledge, build
from .named_run import create, verify_build
from .policy import WATER_CARDS
from .route_knowledge import route_knowledge
from .shift import Review
from .water_workflow import run


def water_run(settings, game_dir, expected, output, *, name=None, days=7,
              strict_customer_bottles=False, no_staple_trading=False, probe_vendor_purchase=False):
    # Check preconditions before any irreversible native dispatch. Index construction is local only.
    if type(days) is not int or not 1 <= days <= 7:
        raise ValueError('water_run_supports_1_to_7_days')
    name = name if name is not None else 'APIbridge-test-water-' + uuid4().hex[:12]
    if not (name.startswith('APIbridge-test-') and 17 <= len(name) <= 48):
        raise ValueError('requires_a_unique_APIbridge-test_name')
    verify_build(game_dir, expected)
    h = Game(settings).client().heartbeat()
    if not (h.get('scene') == 'EmporiumMenu' and h.get('mod_version') == '0.17.8'
            and not h.get('ready') and not h.get('stopped') and h.get('developer_enabled')
            and not h.get('native_dev_mode') and not h.get('load_menu_open') and not (h.get('load_dialog') or {}).get('open')
            and h.get('session_id')):
        raise Review('requires_idle_candidate_main_menu_no_run_loaded')
    out = (output if output is not None else settings.index.parent / 'water-runs' / name).resolve()
    if out.exists():
        raise FileExistsError(f'new_audit_directory_required: {out}')
    if out.is_relative_to(settings.wiki.resolve()) or out.is_relative_to(game_dir.resolve()):
        raise ValueError('audit_directory_must_be_outside_the_wiki_and_game_install')
    if not settings.index.exists():
        build(settings.wiki, settings.index)
    index = Knowledge(settings.index)
    if index.metadata().get('schema') != INDEX_SCHEMA or route_knowledge(index, WATER_CARDS)['status'] != 'retrieved':
        raise Review('water_route_knowledge_unavailable_or_stale; run pawnshop index')
    receipt = create(settings, name, out / 'new', game_dir, expected, profile='water-merchant')
    code = run(settings, receipt, game_dir, expected, out / 'run', days,
               allow_bottled_fallback=not strict_customer_bottles, allow_staple_trading=not no_staple_trading,
               probe_vendor_purchase=probe_vendor_purchase)
    path = out / 'run' / '00002-water-test-summary.json'
    summary = json.loads(path.read_text(encoding='utf-8'))
    last = summary['day_results'][-1]
    last_verified = next((r for r in reversed(summary['day_results']) if r['status']=='shift_verified'), {})
    result = {'status':'water_workflow_verified' if code == 0 else 'needs_review',
              'name':name, 'slot_id':json.loads(receipt.read_text(encoding='utf-8-sig'))['data']['slot_id'],
              'requested_days':days, 'verified_days':sum(r['status']=='shift_verified' for r in summary['day_results']),
              'counter_cleanup_verified':summary['counter_cleanup_verified'], 'ending_cash':last.get('cash_after'),
              'shop_day_after':last.get('day_after'), 'last_verified_cash':last_verified.get('cash_after'), 'rent_payments':summary['verified_rent_payments'],
              'audit':str(path), 'customer_refill_verified':summary['customer_refill_verified'],
              'staple_resale_verified':summary['staples_same_item_resale_verified'],
              'paid_vendor_purchase_verified':summary['paid_vendor_purchase_verified'],
              'sustainability_verified':summary['sustainability_verified'], 'game_completed':False}
    if code:
        result['reason'] = last.get('reason', 'required_water_sales_cleanup_or_rent_not_verified')
    return result


def command(settings, args):
    try:
        return water_run(settings, args.game_dir, args.expected_bridge_sha256, args.output, name=args.name,
                         days=args.days, strict_customer_bottles=args.strict_customer_bottles,
                         no_staple_trading=args.no_staple_trading, probe_vendor_purchase=args.probe_vendor_purchase)
    except (OSError, ValueError, RuntimeError, TimeoutError, sqlite3.Error, Review) as error:
        return {'status':'needs_review','reason':str(error), 'audit_root':str(args.output.resolve()) if args.output else
                str(settings.index.parent / 'water-runs'), 'game_completed':False, 'retry_automatically':False}
