"""Opt-in first-week retail acceptance on one genuine named fresh run receipt."""
import argparse
import json
from pathlib import Path

from pawnshop_mcp.settings import Settings
from pawnshop_mcp.shift import Review, run_shift
from acceptance.retail_journal import assess


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--config',type=Path,default=Path('config.json'))
    p.add_argument('--new-game-receipt',type=Path,required=True)
    p.add_argument('--game-dir',type=Path,required=True)
    p.add_argument('--expected-bridge-sha256',required=True)
    p.add_argument('--confirm-named-test-retail-week',action='store_true',required=True)
    p.add_argument('--days',type=int,choices=range(1,8),default=7)
    args = p.parse_args()
    settings = Settings.load(args.config)
    for day in range(1,args.days+1):
        try:
            result = run_shift(settings,args.new_game_receipt,args.game_dir,args.expected_bridge_sha256,
                               purchases=True,day=day,retail=True)
        except (Review, FileExistsError) as exc:
            print(json.dumps({'status':'needs_review','reason':str(exc)},ensure_ascii=False),flush=True)
            return 2
        print(json.dumps({k:result[k] for k in ('status','reason','day_before','day_after','cash_after','retail','audit')
                          if k in result},ensure_ascii=False),flush=True)
        if result.get('status')!='shift_verified':
            break
    summary = assess(Path(result['audit']).parent, day)
    print(json.dumps(summary,ensure_ascii=False,indent=2))
    return 0 if result['status']=='shift_verified' else 2


if __name__ == '__main__':
    raise SystemExit(main())
