"""Historical DSH Bound ModelQA adapter; not used by the Skill MCP."""
import argparse
from pathlib import Path
import re
import sys

from pawnshop_mcp.settings import Settings
from pawnshop_mcp.shift import Audit, Review
from pawnshop_skill_mcp.native_actions import NativeShift as ModelShift, rect, reject

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from shopkeeper import arm, permit, read, scope_receipt, write

MODEL = read(Path(__file__).resolve().parents[1]/'reference'/'model-route.json')
RUN_NAME = re.compile(r'APIbridge-test-DSH-ModelQA-[a-f0-9]{10}\Z')
UUID = r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}'


def matches(value, pattern):
    return isinstance(value,str) and re.fullmatch(pattern,value)


def session(root,settings,game,request):
    p=permit(root)
    live=read(root/'model-live.json')
    scope=scope_receipt(root,p)
    owner=read(settings.index.parent/'water-attempts'/str(scope['slot_id'])/'dsh-owner.json')
    if (not RUN_NAME.fullmatch(p['name']) or owner!={'test_root':str(root),'scope':scope}
        or live.get('scope')!=scope or live.get('mode') not in ('probe','shift') or p['days']!=1):
        raise Review('invalid_model_live_permit')
    basic={'op','job','session_id'}
    expected=basic if request['op']=='model_live_observe' else basic|{'option_id','dispatch_id','call'}
    if set(request)!=expected:
        return reject('invalid_live_envelope')
    if not matches(request.get('job'),UUID) or not matches(request.get('session_id'),'session-'+UUID):
        raise Review('invalid_model_live_session')
    if (root/'STOP.json').exists() or (root/'pending').exists():
        return reject('model_live_frozen')
    claim={'job':request['job'],'session_id':request['session_id']}
    path=root/'model-job.json'
    try:
        write(path,claim)
    except FileExistsError:
        if read(path)!=claim:
            return reject('live_run_already_bound')
    op=request['op']
    dispatch=request.get('dispatch_id')
    base=root/'native-audit'
    if op=='model_live_observe':
        import uuid
        directory=base/f'observe-{uuid.uuid4().hex}'
    elif op=='model_live_act' and matches(dispatch,UUID):
        call=request.get('call',{})
        if (not isinstance(call,dict) or call.get('name')!='pawnshop_act' or call.get('multipleWrites') is not False
            or any(call.get(k)!=v for k,v in MODEL.items()) or not matches(call.get('id'),r'[\w.:/-]{1,180}')):
            return reject('model_tool_not_bound')
        directory=base/dispatch
    else:
        return reject('invalid_live_operation')
    directory.mkdir(parents=True,exist_ok=False)
    audit=Audit(directory)
    audit.log('model-binding',{'identity':scope,**claim,'dispatch_id':dispatch,'call':request.get('call'),'option':request.get('option_id')})
    head=ModelShift(game.client(),scope,audit,root,live['mode'])
    if op=='model_live_observe':
        result=head.project()[0]
        audit.log('model-observation',result)
        return result
    # Atomic inter-process reservation; a crash leaves it in place. A separate
    # exclusive audit directory permanently consumes each dispatch ID.
    lock=root/'pending'
    try:
        lock.mkdir()
    except FileExistsError:
        return reject('live_step_in_flight')
    completed=False
    try:
        write(lock/'intent.json',{'dispatch_id':dispatch,**claim})
        snapshot,options=head.project(preflight=True)
        key=request.get('option_id')
        option=options.get(key) if isinstance(key,str) else None
        if option is None:
            outcome=reject('option_changed_refresh')
        elif snapshot['day']!=1:
            outcome=reject('test_day_already_finished')
        else:
            outcome=head.dispatch(option)
        audit.log('model-outcome',outcome)
        completed=True
        return outcome
    finally:
        if completed:
            (lock/'intent.json').unlink()
            lock.rmdir()


if __name__=='__main__':
    parser=argparse.ArgumentParser(description='Create a new, normal Water Merchant test save; does not open shop.')
    for option in ('config','root','game','name'):
        parser.add_argument('--'+option,required=True)
    parser.add_argument('--mode',choices=['probe','shift'],required=True)
    parser.add_argument('--confirm-named-test',action='store_true',required=True)
    args=parser.parse_args()
    if not RUN_NAME.fullmatch(args.name) or not Path(args.root).is_absolute():
        parser.error('expected a unique absolute QA path and name APIbridge-test-DSH-ModelQA-<10 hex>')
    root=Path(args.root).resolve()
    result=arm(root,Settings.load(Path(args.config)),Path(args.game),args.name,1,0)
    write(root/'model-live.json',{'mode':args.mode,'scope':result['scope'],'format':1})
    print(rect(result))
