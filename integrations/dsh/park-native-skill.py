"""Exit a fully reconciled, stopped native Skill QA save without playing another day."""
from argparse import ArgumentParser
import hashlib
import json
from pathlib import Path
from runpy import run_path

from pawnshop_mcp.bridge import Game
from pawnshop_mcp.settings import Settings

# Match only the original informational text confirmed in the stopped scene.
DISPLAY_NOTICE='当日营业开始后放入展示柜的物品，要到第二天才会生效。请在开店前布置好展示柜。'


def park_showcase_capacity(bridge,scope,root,report,verifier):
    [unknown]=report['unknown_or_unlinked']
    assert unknown['status']=='unknown_after_dispatch' and unknown['action']=='display_item'
    pending=verifier['read'](root/'pending'/'intent.json')
    rid=pending['dispatch_id']
    assert rid==unknown['dispatch_id'] and rid.startswith('act-') and len(rid)==36 and all(c in '0123456789abcdef' for c in rid[4:])
    assert pending['scope']==scope
    audit=root/'skill-audit'/rid
    single=verifier['single']
    sent,receipt=(single(audit,k) for k in ('dispatch-intent','dispatch-receipt'))
    assert single(audit,'skill-outcome')['status']=='unknown_after_dispatch'
    assert not list(audit.glob('*-dispatch-effect.json'))
    action=sent['args']; showcase=verifier['SHOWCASE']
    assert showcase['capacity_rejection'](scope,sent,receipt,action)
    assert unknown['decision']['observed']['selected']['item_ref']=='i-'+hashlib.sha256(action['item_id'].encode()).hexdigest()[:12]

    def read(op,args=None,status='completed'):
        reply=bridge.call(op,args or {},timeout=10)
        assert reply['operation']==op and reply['session_id']==scope['session_id'] and reply['status']==status
        return reply['data']

    before=unknown['decision']['observed']
    run=read('state.query',{'resource':'run','capture':'light'})
    trade=read('trade.inspect'); ledger=read('shop.ledger'); display=read('showcase.inspect')
    items=read('state.query',{'resource':'items','limit':2048})
    assert run['complete'] is True and run['data']['day_counter']==before['day']
    assert trade['store_state']==before['store_state'] and trade['customer_id'] is None and before['customer']['visit_ref'] is None
    assert ledger['cash_reconciled'] is True and ledger['unexplained_cash_delta']==0 and ledger['actual_cash']==trade['cash']==before['cash']
    assert items['complete'] is True and items['session_id']==scope['session_id']
    [item]=[r for r in items['data'] if r['item_id']==action['item_id']]
    assert item['container_id']==trade['containers']['stock'] and item['count']==1 and item['observation']['token']==action['item_token']
    assert display['container_id']==action['container_id'] and display['container']['content_complete'] is True
    assert action['item_id'] not in display['container']['members']
    preview=read('items.move.preview',{k:v for k,v in action.items() if k!='action'},status='rejected')
    assert preview==receipt['data']
    assert Game.scope(bridge.heartbeat())==scope
    with (root/'qa-exit-showcase-proof.json').open('x',encoding='utf-8') as f:
        json.dump({'day':before['day'],'cash':trade['cash'],'slot':scope['slot_id'],
                   'same_item_still_in_stock':True,'in_showcase':False,'cash_reconciled':True,
                   'original_rejection_matches_read_only_preview':True,'old_pending_preserved':True},f,indent=2)


def main():
    parser=ArgumentParser(description=__doc__)
    parser.add_argument('config',type=Path)
    parser.add_argument('work',type=Path)
    parser.add_argument('--confirm-only-qa-exit',action='store_true',required=True)
    known=parser.add_mutually_exclusive_group()
    known.add_argument('--park-known-display-notice',action='store_true',help='exit before night only if the known informational display modal is confirmed')
    known.add_argument('--park-known-counter-occlusion',action='store_true',help='exit the stopped visit only after proving prior tablet occlusion prevented an exact single trade')
    known.add_argument('--park-known-strip-kit',action='store_true',help='exit an audited pre-opening round blocked only by the exact strip-kit close control')
    known.add_argument('--park-malformed-model-response',action='store_true',help='exit an audited DSH malformed-response stop without resuming the original shift')
    known.add_argument('--park-known-showcase-capacity',action='store_true',help='exit an audited frozen QA slot after independently proving the exact pre-move capacity rejection')
    args=parser.parse_args()
    verifier=run_path(str(Path(__file__).with_name('verify-native-skill.py')))
    report=verifier['summarize'](args.work)
    root=args.work/'control'
    permit=verifier['read'](root/'permit.json')
    scope=permit['scope']
    assert permit['name'].startswith(('APIbridge-test-Skill-', 'APIbridge-test-DSH-Skill-')) and 1<=permit['days']<=7
    assert report['slot']==scope['slot_id']
    if not args.park_known_showcase_capacity:
        assert not report['pending'] and not report['unknown_or_unlinked']
    errors=report['tool_errors_by_kind']
    # Only completed, reconciled mornings may park after verified read-only lookup timeouts
    # or the exact old argument-validation error (before entering the MCP act handler).
    safe_errors={'act':report['verified_pre_dispatch_schema_errors'],
                 'lookup':report['retrieval_audit']['errors'].get('timeout',0)}
    assert not errors or (report['finished'] and errors=={k:v for k,v in safe_errors.items() if v})
    review=None
    if args.park_known_display_notice:
        assert not report['finished'] and report['actions'][-1]['action']=='close_shop'
        review='display_notice'
    elif args.park_known_counter_occlusion:
        assert not report['finished'] and report['actions']
        review='counter_occlusion'
    elif args.park_known_strip_kit:
        assert not report['finished'] and report['actions'][-1]['action']=='close_strip_result'
        assert sum(row['action']=='test_water_strip' for row in report['actions'])==1
        assert any(row.get('action')=='close_strip_kit' and row['code']=='option_changed_refresh' for row in report['no_dispatch'])
        review='strip_kit_close'
    elif args.park_known_showcase_capacity:
        assert not report['finished'] and report['pending']
        review='showcase_capacity'
    elif args.park_malformed_model_response:
        assert not report['finished'] and report['actions'] and report['terminal_error_code']=='MALFORMED_RESPONSE'
        assert verifier['read'](args.work/'result.json')['resultKind']=='error'
        review='malformed_model_response'
    else:
        assert report['finished'] and (root/'skill-finished.json').is_file()
    bridge=Game(Settings.load(args.config)).client()
    h=bridge.heartbeat()
    assert Game.scope(h)==scope and h.get('ready') is True and not h.get('native_dev_mode') and h.get('mod_version')=='0.17.8'
    if not review:
        run=bridge.call('state.query',{'resource':'run','capture':'light'},timeout=10)['data']['data']
        report_live=bridge.call('shop.report',timeout=10)['data']
        assert run['day_counter']==permit['days']+1 and report_live.get('night_report_open') is True
        assert report_live['cash']==report['night']['cash']
    if args.park_known_display_notice:
        visible=bridge.call('state.query',{'resource':'texts'},timeout=10)['data']
        assert visible.get('complete') is True and any(row.get('source')=='currently_rendered_text' and
            row.get('text')==DISPLAY_NOTICE for row in visible['data'])
    if review=='showcase_capacity':
        park_showcase_capacity(bridge,scope,root,report,verifier)
    if review=='malformed_model_response':
        run=bridge.call('state.query',{'resource':'run','capture':'light'},timeout=10)['data']['data']
        ledger=bridge.call('shop.ledger',timeout=10)['data']
        assert run['day_counter']==1 and ledger.get('cash_reconciled') is True
        last=report['actions'][-1]
        assert ledger['actual_cash']==last.get('cash',last.get('cash_after',last['decision']['observed']['cash']))
    if review=='strip_kit_close':
        trade=bridge.call('trade.inspect',timeout=10)['data']
        run=bridge.call('state.query',{'resource':'run','capture':'light'},timeout=10)['data']['data']
        assert run['day_counter']==1 and trade['store_state']==2 and not trade['customer_id'] and trade['cash']==report['actions'][-1]['cash']
        [action]=[r for r in report['actions'] if r['action']=='open_strip_kit']
        opened=verifier['single'](root/'skill-audit'/action['dispatch_id'],'dispatch-intent')
        kit=opened['args']['item_id']
        view=bridge.call('state.query',{'resource':'windows'},timeout=10)['data']
        windows=[r for r in view['data']['entries'] if r.get('open') is True and r.get('owner_item_ids')==[kit]]
        assert view.get('complete') is True and len(windows)==1 and windows[0].get('can_close') is True
    if review=='counter_occlusion':
        trade=bridge.call('trade.inspect',timeout=10)['data']
        assert trade['store_state']==1 and trade['arrived'] is True and trade['customer_id']
        visit='v-'+hashlib.sha256(trade['customer_id'].encode()).hexdigest()[:12]
        assert visit==report['actions'][-1]['visit_ref']
        def blocked_purchase(row):
            ready,neg=row['readiness'],row.get('negotiation',{}).get('primary',{})
            return (row['customer'].get('visit_ref')==visit and ready['negotiation_open'] and not ready['counter_goods_complete']
                    and neg.get('available') is True and neg.get('label')=='购买1物品'
                    and not any(o['kind']=='buy_one' for o in row['options']))
        evidence=[verifier['read'](p)['snapshot'] for p in (root/'skill-audit').glob('observe-*/*-skill-observation.json')]
        assert any(blocked_purchase(row) for row in evidence), 'no same-visit occlusion that blocked a visible single purchase'
    with (root/'qa-exit-intent.json').open('x',encoding='utf-8') as f:
        json.dump({'operation':'application.quit','scope':scope,'parked_at_known_review':review},f)
    reply=bridge.call('application.quit',timeout=10)
    with (root/'qa-exit-receipt.json').open('x',encoding='utf-8') as f:
        json.dump(reply,f,ensure_ascii=False,indent=2)
    assert reply['operation']=='application.quit' and reply['status']=='accepted' and reply['session_id']==scope['session_id']
    print('Normal exit accepted for slot',scope['slot_id'])


if __name__=='__main__':
    main()
