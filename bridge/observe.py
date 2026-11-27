"""DSH sidecar: one bounded JSON request and one JSON response; writes are routed only to the armed shopkeeper."""
import json
from importlib.resources import files
import re
import sqlite3
import sys
from pathlib import Path

TOPICS = {
    'shift': ('日初盘点与生产', '水商 盘点 试纸 净水器 展柜 水瓶 容量', 'WATER-01 WATER-02'),
    'restock': ('补货与成本', '水贩 原水 批发 滤材 水瓶打印机 补给', 'WATER-02 WATER-03'),
    'trade': ('逐客成交与续装', '顾客 购买 出售 预算 原瓶 真空瓶 报价', 'WATER-03 WATER-04 WATER-06'),
    'night': ('清柜夜结与房租', '柜台 清洁 夜间服务 账单 房租 账本', 'WATER-05 BUY-04'),
    'buyout': ('营业许可与现金买断', '营业许可 现金买断 房东 房契 产权 结局', 'BUY-03 BUY-06'),
}


BRIDGE_READS = {
    'heartbeat':('Bridge.heartbeat()', {}), 'capabilities':('capabilities.list', {}),
    **{r:('state.query', {'resource':r,'capture':'light'}) for r in ('run','finance','shop')},
    'business':('business.inspect', {}), 'trade':('trade.inspect', {}),
    'ledger':('shop.ledger', {}), 'showcase':('showcase.inspect', {}),
    'inventory':('state.query', {'resource':'items','limit':512}),
    'containers':('state.query', {'resource':'containers','limit':512}),
    'water_sample':('items.detail', {}),
}
META_READS = {'heartbeat','capabilities'}


def bridge_read(request, game, is_water_profile):
    resource = request.get('resource')
    if not isinstance(resource,str) or resource not in BRIDGE_READS:
        raise ValueError('invalid_bridge_resource')
    item_id=request.get('item_id')
    allowed={'op','resource','expected'}
    if resource=='water_sample':
        if not isinstance(item_id,str) or not re.fullmatch(r'instance:[0-9a-f]{32}:[0-9]{1,12}',item_id):
            raise ValueError('invalid_water_item_id')
        allowed.add('item_id')
    if set(request) - allowed:
        raise ValueError('invalid_bridge_request')
    expected = request.get('expected')
    if expected is not None and (resource in META_READS or not isinstance(expected,dict)
            or set(expected) != {'identity','day'} or type(expected.get('day')) is not int
            or not isinstance(expected.get('identity'),dict)
            or set(expected['identity']) != {'session_id','slot_id','run_id'}):
        raise ValueError('invalid_bridge_request')
    operation,args = BRIDGE_READS[resource]
    metadata = {'resource':resource,'operation':operation,'args':args,'advisory_only':True}
    if resource in META_READS:
        result = game.observe(resource)
        if resource == 'capabilities' and result.get('available'):
            # `clipped()` caps arrays at 12 for UI projections. Preserve the capability names instead.
            result = result | {'data':{k:[s[:100] for s in v[:256] if isinstance(s,str)] for k,v in result['data'].items()
                                       if isinstance(v,list)},'operations_execution_enabled_here':False}
        else:
            result = clipped(result)
        return metadata | result
    first = game.observe('run')
    if not first.get('available'):
        return metadata | {'available':False,'reason':first.get('reason')}
    if not is_water_profile(first.get('data',{})):
        return metadata | {'available':False,'reason':'outside_supported_water_profile'}
    scope, day = first.get('identity'),first['data'].get('day_counter')
    if (not scope or not scope.get('session_id') or not scope.get('run_id') or type(scope.get('slot_id')) is not int or type(day) is not int
            or expected is not None and (expected['identity'] != scope or expected['day'] != day)):
        return metadata | {'available':False,'reason':'bridge_round_scope_changed'}
    if resource=='water_sample':
        appearance=game.water_appearance(item_id)
        memory=game.water_memory(item_id)
        if any(row.get('identity')!=scope for row in (appearance,memory)):
            return metadata | {'available':False,'reason':'water_item_observation_unavailable_or_out_of_scope'}
        actual={'available':True,'identity':scope,'data':{'item_id':item_id,
                'appearance':appearance,'memory':memory,'is_current_purity_test':False}}
    else:
        actual = first if resource == 'run' else game.observe(resource)
    if not actual.get('available'):
        return metadata | {'available':False,'reason':actual.get('reason')}
    last = game.observe('run')
    heartbeat = game.observe('heartbeat')
    hb = heartbeat.get('data') or {}
    if (actual.get('identity') != scope or not last.get('available') or last.get('identity') != scope
            or last.get('data',{}).get('day_counter') != day or not hb.get('ready') or hb.get('native_dev_mode')
            or any(hb.get(key) != val for key,val in scope.items())):
        return metadata | {'available':False,'reason':'bridge_round_scope_changed'}
    return metadata | clipped(actual) | {'day':day,'scope_consistency':'same_run_and_day_not_atomic'}


def read_request():
    buf = sys.stdin.buffer.read(32769)
    if len(buf) > 32768:
        raise ValueError('request_too_large')
    data = json.loads(buf)
    if not isinstance(data, dict):
        raise ValueError('invalid_payload')
    return data


def clipped(value, depth=0):
    if depth >= 7 and isinstance(value, (dict,list)):
        return {'projection_truncated':True}
    if isinstance(value, dict):
        data = {k:clipped(v,depth+1) for k,v in list(value.items())[:48]}
        if len(value)>48:
            data['projection_truncated'] = True
        return data
    if isinstance(value,list):
        return [clipped(v,depth+1) for v in value[:12]]+([{'projection_truncated':True}] if len(value)>12 else [])
    if isinstance(value,str) and len(value)>480:
        return value[:480]+'…[截断]'
    return value


def view(row, size=1150):
    return {k:row.get(k) for k in ('id','card_id','title','heading','source','sha256','line_start','line_end')} | {
        'excerpt':row.get('body','')[:size], 'excerpt_truncated':len(row.get('body',''))>size,
        'authority':'community_wiki_not_live_state'}


def handbook(topic):
    if topic=='buyout':
        body=(Path(__file__).resolve().parent.parent/'reference'/'buyout.md').read_text(encoding='utf-8-sig')
        return {'id':'handbook:buyout','authority':'maintained_route_reference_not_live',
                'source':'reference/buyout.md','body':body,'truncated':False}
    source = files('pawnshop_mcp').joinpath('water-merchant.prompt.md').read_text(encoding='utf-8-sig')
    # Local maintained playbook, not a native capability or authorization.
    sections = re.split(r'(?m)(?=^## \d\.)', source)
    chosen = { 'shift':(1,2,3), 'restock':(1,3,4), 'trade':(1,4), 'night':(1,5) }[topic]
    body = '\n'.join(sections[i].strip() for i in chosen if i < len(sections))
    return {'id':f'handbook:{topic}', 'authority':'maintained_route_reference_not_live',
            'source':'pawnshop_mcp/water-merchant.prompt.md', 'body':body[:12000], 'truncated':len(body)>12000}


def recent_audit(root, scope):
    from pawnshop_mcp.trace_store import TraceStore, identity
    matched = identity(scope)
    if not matched:
        return None
    store = TraceStore(root)
    found = [r for r in store.catalog().values() if r.kind=='water' and r.scope==matched]
    if not found:
        return None
    trace = store.timeline(max(found,key=lambda r:r.time).id)
    if not trace:
        return None
    relevant = [e for e in trace['events'] if e.get('kind') in ('action','receipt','effect','decision','customer','session')]
    return {'authority':'persisted_executor_audit_same_session_slot_run', 'stats':trace['stats'],
            'events':[clipped({k:r.get(k) for k in ('day','title','detail','status','outcome','request_id')}) for r in relevant[-8:]]}


def main(request, settings, game):
    from pawnshop_mcp.knowledge import Knowledge
    from pawnshop_mcp.policy import decide, is_water_profile, rules
    from pawnshop_mcp.route_knowledge import route_knowledge
    kb = Knowledge(settings.index)
    op = request.get('op')
    if op == 'bridge_read':
        return bridge_read(request,game,is_water_profile)
    if op in ('doctor','ping'):
        bridge = game.observe('heartbeat')
        raw = bridge.get('data') or {}
        safe = {k:raw.get(k) for k in ('online','ready','scene','slot_id','mod_version','game_version','observed_at_ms','native_dev_mode')}
        if op=='ping':
            return {'bridge':safe, 'reason':bridge.get('reason'),
                    'executor_audit':recent_audit(settings.index.parent,raw) if raw.get('ready') and not raw.get('native_dev_mode') else None}
        try:
            meta = kb.metadata()
            indexed = {'available':True,'stats':json.loads(meta['stats']),'schema':meta.get('schema'),'crawled':meta.get('crawled')}
        except (ValueError,KeyError,OSError,sqlite3.Error):
            indexed = {'available':False, 'reason':'missing_or_unreadable_index'}
        return {'bridge':safe, 'reason':bridge.get('reason'), 'wiki':indexed,
                'executor':'scoped_local_keeper', 'knowledge_pack':'water-field:1', 'backend':'pawnshop_mcp_read_capabilities'}
    topic = request.get('topic','shift')
    if topic not in TOPICS:
        raise ValueError('invalid_topic')
    title, default_query, expected = TOPICS[topic]
    if op == 'lookup':
        query = request.get('query','')
        if not isinstance(query,str) or len(query)>220:
            raise ValueError('invalid_query')
        from field_knowledge import field_lookup
        kind = request.get('kind')
        if kind == 'handbook':
            return {'sources':[handbook(topic)]}
        local = field_lookup(kind, query, topic)
        if kind == 'rules' or kind == 'section' and local:
            return {'sources':local}
        try:
            if kind == 'section':
                row = kb.get(query)
                return {'sources':[view(row,3500)] if row else []}
            return {'sources':(local+[view(r) for r in kb.search(query.strip() or default_query,5)])[:8]}
        except (ValueError,OSError,sqlite3.Error):
            return {'sources':local, 'knowledge_status':'field_pack_only' if local else 'unavailable'}
    if op != 'round':
        raise ValueError('unsupported_operation')
    question = request.get('query','')
    if not isinstance(question,str) or len(question)>220:
        raise ValueError('invalid_query')
    snapshot = game.route_snapshot()
    details, audit = {}, None
    if snapshot.get('available') and not is_water_profile(snapshot.get('run',{})):
        snapshot = {'available':False, 'reason':'outside_supported_water_profile'}
    if snapshot.get('available'):
        expected_scope = snapshot.get('identity')
        for name in ('shop','trade','inventory','ledger'):
            result = game.observe(name)
            if ((result.get('available') and result.get('identity')!=expected_scope)
                    or result.get('reason')=='observation_identity_changed'):
                snapshot, details = {'available':False,'reason':'observation_identity_changed'}, {}
                break
            details[name] = clipped(result['data']) if result.get('available') else {'available':False,'reason':result.get('reason')}
        if snapshot.get('available'):
            final = game.observe('run')
            if (not final.get('available') or final.get('identity')!=expected_scope or
                   final.get('data',{}).get('day_counter')!=snapshot['run'].get('day_counter')):
                snapshot, details = {'available':False,'reason':'observation_identity_or_day_changed'}, {}
            else:
                audit = recent_audit(settings.index.parent, expected_scope)
    plan = decide(snapshot)
    ids = list(dict.fromkeys(expected.split()+plan.get('suggestions',[])))
    pinned = route_knowledge(kb, ids)
    try:
        # The topic supplies stable anchors; the focal question adds new gameplay terms.
        found = (kb.search(question.strip(),3) if question.strip() else []) + kb.search(default_query,4)
        wiki_status = pinned['status']
    except (ValueError,OSError,sqlite3.Error):
        found, wiki_status = [], 'unavailable'
    sources = {}
    for row in pinned['excerpts'][:6]+found:
        source = view(row)
        sources.setdefault(source['id'],source)
    cards = [r for r in rules()['cards'] if r['id'] in ids]
    return {'topic_label':title, 'live':clipped(snapshot), 'visible_details_limited_non_atomic':details,
            'executor_audit':audit, 'rule_plan':plan, 'rules':cards, 'knowledge_status':wiki_status,
            'knowledge_missing':pinned.get('missing_sections',[]), 'sources':list(sources.values())}


if __name__=='__main__':
    try:
        request = read_request()
        from pawnshop_mcp.bridge import Game
        from pawnshop_mcp.settings import Settings
        file = Path(sys.argv[1])
        if not file.is_absolute() or not file.is_file():
            raise ValueError('config_not_found')
        settings = Settings.load(file)
        game = Game(settings)
        # -I omits the installed sidecar directory; permit only our own sibling imports.
        sys.path.insert(0,str(Path(__file__).resolve().parent))
        if request.get('op') in {'model_live_observe','model_live_act'}:
            from model_actions import session
            control=Path(sys.argv[2])
            if not control.is_absolute():
                raise ValueError('invalid_control_root')
            result=session(control.resolve(),settings,game,request)
        elif request.get('op') in {'keeper_state','keeper_execute','keeper_operator_day','keeper_stop'}:
            from shopkeeper import execute, operator_day, stop, ui_state
            control = Path(sys.argv[2])
            if not control.is_absolute():
                raise ValueError('invalid_control_root')
            if request['op']=='keeper_execute':
                result = execute(control,settings,game,request)
            elif request['op']=='keeper_operator_day':
                result=operator_day(control,settings,game,request)
            elif set(request)!={'op'}:
                raise ValueError('invalid_payload')
            elif request['op']=='keeper_stop':
                result = stop(control)
            else:
                result = ui_state(control,settings,game)
        else:
            result = main(request,settings,game)
        value = {'ok':True,'data':result}
    except ModuleNotFoundError:
        value = {'ok':False,'error':'backend_package_missing'}
    except (OSError, ValueError, UnicodeError, RuntimeError, sqlite3.Error, KeyError, RecursionError) as error:
        text = str(error)
        code = text if text in {'invalid_topic','invalid_query','invalid_payload','unsupported_operation','invalid_bridge_resource','invalid_bridge_request','config_not_found','request_too_large'} else 'backend_read_failed'
        value = {'ok':False,'error':code}
    print(json.dumps(value,ensure_ascii=False,allow_nan=False,separators=(',',':')))
