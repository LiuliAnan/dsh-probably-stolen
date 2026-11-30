from argparse import ArgumentParser
import json
from pathlib import Path
from pawnshop_mcp.bridge import Game
from pawnshop_mcp.settings import Settings

p=ArgumentParser(description='Normally exit only a reconciled, stopped, independently named model QA save.')
p.add_argument('config',type=Path);p.add_argument('root',type=Path)
p.add_argument('--confirm-only-qa-exit',action='store_true',required=True)
a=p.parse_args(); root=a.root
read=lambda path:json.loads(path.read_text(encoding='utf-8-sig'))
permit=read(root/'permit.json');live=read(root/'model-live.json');result=read(root/'dsh-result.json')
scope=permit['scope']
assert permit['name'].startswith('APIbridge-test-DSH-ModelQA-') and live['scope']==scope==read(root/'new-game'/'00006-confirmed-scope.json')
assert not result['running'] and (root/'STOP.json').is_file() and not (root/'pending').exists()
assert all(x['result']['status'] in ('verified','rejected_no_dispatch') for x in result['actions'])
for row in result['actions']:
    if row['result']['status']!='verified': continue
    r=row['result']; folder=root/'native-audit'/r['dispatch_id'];
    for postfix in ('receipt','effect'):
        file,=folder.glob(f'*-dispatch-{postfix}.json'); assert read(file)['request_id']==r['receipt_id']
b=Game(Settings.load(a.config)).client(); h=b.heartbeat()
assert Game.scope(h)==scope and h.get('mod_version')=='0.17.8' and h.get('ready') and not h.get('native_dev_mode')
with (root/'qa-exit-intent.json').open('x',encoding='utf-8') as f: json.dump({'scope':scope},f)
reply=b.call('application.quit',timeout=10)
with (root/'qa-exit-receipt.json').open('x',encoding='utf-8') as f: json.dump(reply,f,ensure_ascii=False,indent=2)
assert reply['operation']=='application.quit' and reply['session_id']==scope['session_id'] and reply['status']=='accepted'
print('Normal QA exit accepted:',scope['slot_id'])
