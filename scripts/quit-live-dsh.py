"""Close only the last observed named QA game after a verified finished shift."""
from argparse import ArgumentParser
import json
from pathlib import Path

from pawnshop_mcp.bridge import Game
from pawnshop_mcp.settings import Settings


def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def write_once(path,row):
    with path.open('x',encoding='utf-8') as f:json.dump(row,f,ensure_ascii=False,indent=2)


def main():
    p=ArgumentParser(description=__doc__)
    p.add_argument('config',type=Path)
    p.add_argument('journal',type=Path)
    p.add_argument('--confirm-driver-ended',action='store_true',required=True)
    p.add_argument('--park-known-review',action='store_true',help='normally exit an isolated QA at a known review with all dispatches reconciled; never rerun the day')
    args=p.parse_args()
    root=args.journal
    permit=read(root/'permit.json'); scope=permit['scope']
    assert permit['name'].startswith('APIbridge-test-DSH-') and scope==read(root/'new-game'/'00006-confirmed-scope.json')
    parked=None
    for day in range(1,permit['days']+1):
        folder=root/f'day-{day}'
        result=read(folder/'result.json')
        if result['status']=='shift_verified':
            assert result['day_after']==day+1
            continue
        assert args.park_known_review and result['status']=='needs_review' and result['reason'] in (
            'wild_intro_network_unavailable_selected_or_water_trade_not_unlocked',
            'nightly_total_conflicts_or_would_consume_rent_reserve'), 'Unverified day: preserve the game and do not quit'
        assert not any((root/f'day-{later}').exists() for later in range(day+1,permit['days']+1))
        def records(suffix):
            rows=[read(p) for p in folder.glob('*-dispatch-'+suffix+'.json')]
            parsed={r['request_id']:r for r in rows}
            assert len(rows)==len(parsed)
            return parsed
        intended,replies,effects=(records(key) for key in ('intent','receipt','effect'))
        assert intended and intended.keys()==replies.keys()==effects.keys()
        for rid,op in intended.items():
            reply,check=replies[rid],effects[rid]
            assert op['identity']==scope and reply['session_id']==scope['session_id'] and check['observed'] is True
            assert reply['operation']==op['operation']==check['operation']
            assert reply['status'] in ('completed','invoked') and not op['operation'].startswith('network.')
            assert op['args'].get('action')!='end_day'
        parked=day
        break
    assert args.park_known_review==(parked is not None)
    game=Game(Settings.load(args.config)); bridge=game.client(); h=bridge.heartbeat()
    assert Game.scope(h)==scope and h.get('ready') is True and not h.get('native_dev_mode') and h.get('mod_version')=='0.17.8'
    assert not (root/'qa-exit-receipt.json').exists()
    write_once(root/'qa-exit-intent.json',{'operation':'application.quit','scope':scope,'parked_unverified_day':parked})
    reply=bridge.call('application.quit',timeout=10)
    write_once(root/'qa-exit-receipt.json',reply)
    assert reply['operation']=='application.quit' and reply['session_id']==scope['session_id'] and reply['status']=='accepted'
    print('Normal exit accepted for slot',scope['slot_id'],'; verify process actually ended.')


if __name__=='__main__':main()
