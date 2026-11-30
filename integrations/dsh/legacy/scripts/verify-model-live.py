"""Verify the model-to-vanilla audit chain without touching the game."""
import argparse
import hashlib
import json
from pathlib import Path


def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def single(directory,suffix,optional=False):
    paths=list(directory.glob('*-'+suffix+'.json'))
    if not paths and optional:
        return None
    path,=paths
    return read(path)


def summarize(root, expected_model):
    permit=read(root/'permit.json')
    result=read(root/'dsh-result.json')
    assert result['mode']=='native_named_qa' and not result['running']
    assert result['actual_model']==expected_model
    assert result['visible_tools']==['pawnshop_act','pawnshop_lookup','pawnshop_observe']
    assert (root/'STOP.json').exists()
    assert permit['scope']==read(root/'model-live.json')['scope']==read(root/'new-game'/'00006-confirmed-scope.json')
    session=result['session_id']
    journal=[json.loads(line) for line in (root/'dsh-audit'/(result['id']+'.jsonl')).read_text(encoding='utf-8').splitlines()]
    intents={r['dispatch_id']:r for r in journal if r['event']=='dispatch_intent'}
    assert len(intents)==sum(r['event']=='dispatch_intent' for r in journal)
    outcomes={r['dispatch_id']:r['result'] for r in journal if r['event']=='dispatch_result'}
    observations={r['observation_id']:r['tool_call'] for r in journal if r['event']=='observed'}
    mutations=[]
    refusals=[]
    for row in result['actions']:
        r=row['result']; ds=r.get('dispatch_id')
        if r['status']!='verified':
            refusals.append({'status':r['status'],'code':r.get('code'),'dispatch_id':ds})
            continue
        intent=intents[ds]
        model=intent['tool_call']
        observed=observations[intent['observation_id']]
        assert observed['id']!=model['id'] and observed['step']<model['step']
        assert model['id']==row['tool_call_id'] and model['provider']==result['actual_model']['provider'] and model['model']==result['actual_model']['model']
        assert outcomes[ds]['receipt_id']==r['receipt_id']
        directory=root/'native-audit'/ds
        binding=single(directory,'model-binding')
        nr=single(directory,'dispatch-receipt')
        ni=single(directory,'dispatch-intent')
        effect=single(directory,'dispatch-effect')
        scope=permit['scope']
        assert binding['call']==model and binding['job']==result['id'] and binding['session_id']==session
        assert binding['option']==intent['action']['option_id'] and binding['dispatch_id']==ds and binding['identity']==scope
        assert ni['request_id']==nr['request_id']==effect['request_id']==r['receipt_id']
        assert nr['operation']==ni['operation']==effect['operation']==r['native_operation']
        assert ni['identity']==scope and nr['session_id']==scope['session_id'] and effect['observed'] is True
        assert nr['request']['args']==ni['args']
        action=ni['args'].get('action',r.get('kind',ni['operation']))
        mutations.append({'action':action,'reason':intent['reason'],'operation':ni['operation'],
                          'native_request':r['receipt_id'],'tool_call':row['tool_call_id'],'after':r.get('after')})
    assert len(mutations)==result['verified_native_steps']
    assert len({x['native_request'] for x in mutations})==len(mutations)
    days=[x['after'] for x in mutations if x.get('after') and x['after'].get('day')==2 and x['after'].get('night_report')]
    return {'name':permit['name'],'slot':permit['scope']['slot_id'],'mode':result['scenario'],'model':result['actual_model'],
            'status':result['status'],'verified_steps':len(mutations),'pending_dispatch':(root/'pending').exists(),
            'lookups':result['lookups'],'full_day_verified':bool(days),'after_night':days[-1] if days else None,
            'actions':mutations,'nonverified':refusals}


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('root',type=Path)
    p.add_argument('--protected-saves',type=Path)
    p.add_argument('--report',type=Path)
    p.add_argument('--historical-gemini',action='store_true',help='Verify old alpha.5/6 Gemini test evidence')
    args=p.parse_args()
    model={'provider':'custom','model':'gemini-3.8-flash-high'} if args.historical_gemini else read(Path(__file__).resolve().parents[1]/'reference'/'model-route.json')
    out=summarize(args.root,model)
    if args.protected_saves:
        out['protected_saves']=[{'slot_file':Path(r['Path']).name,
            'unchanged':hashlib.sha256(Path(r['Path']).read_bytes()).hexdigest().upper()==r['Hash'].upper()}
            for r in read(args.protected_saves)]
        assert all(x['unchanged'] for x in out['protected_saves'])
    if args.report:
        with args.report.open('x',encoding='utf-8') as f: json.dump(out,f,ensure_ascii=False,indent=2)
    print(json.dumps({k:v for k,v in out.items() if k!='actions'},ensure_ascii=False,indent=2))
