"""Local exclusive grants for native named test saves; no model or host configuration."""
import json
import os
import re
import uuid

from pawnshop_mcp.bridge import Game
from pawnshop_mcp.named_run import create, verify_build
from pawnshop_mcp.shift import PROFILE, Review
from pawnshop_mcp.policy import WATER_PERKS

WATER_PROFILE = PROFILE | {'scenario_id': 'water_merchant', 'perk_ids': list(WATER_PERKS)}

BRIDGE_HASH = '84651b9f57b90407324205a6cc0df6b970e55057cc7095df34fd0844e0774958'
NAME = re.compile(r'APIbridge-test-[A-Za-z0-9_-]{1,46}\Z')
KEY = re.compile(r'[a-f0-9]{32}\Z')
MAX_DAYS = 14
OWNER_FILE = 'skill-owner.json'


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


def arm(root, settings, game, name, days, equipment_cap, *, owner_file=OWNER_FILE):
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
    write(lock/owner_file,{'test_root':str(root),'scope':p['scope']})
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
