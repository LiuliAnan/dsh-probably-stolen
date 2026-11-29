import argparse
import json
from pathlib import Path

from .bridge import Game, Resource
from .evidence import verify
from .knowledge import Knowledge, build
from .policy import decide, rules
from .settings import Settings


def main():
    parser = argparse.ArgumentParser(prog='pawnshop')
    parser.add_argument('--config')
    sub = parser.add_subparsers(dest='command', required=True)
    for cmd in ('index','metadata','plan','rules'):
        sub.add_parser(cmd)
    search = sub.add_parser('search')
    search.add_argument('query')
    search.add_argument('--limit',type=int,default=5)
    observe = sub.add_parser('observe')
    observe.add_argument('resource',choices=[r.value for r in Resource])
    evidence = sub.add_parser('verify-evidence')
    evidence.add_argument('file',type=Path)
    terminal = sub.add_parser('terminal-probe')
    terminal.add_argument('--duplicate-receipt', required=True, type=Path)
    terminal.add_argument('--fork-receipt', required=True, type=Path)
    terminal.add_argument('--game-dir', required=True, type=Path)
    terminal.add_argument('--expected-bridge-sha256', required=True)
    terminal.add_argument('--confirm-named-test-buyout', required=True, action='store_true')
    shift = sub.add_parser('shift-probe')
    shift.add_argument('--new-game-receipt', required=True, type=Path)
    shift.add_argument('--game-dir', required=True, type=Path)
    shift.add_argument('--expected-bridge-sha256', required=True)
    shift.add_argument('--confirm-named-test-shift', required=True, action='store_true')
    shift.add_argument('--allow-staple-purchases', action='store_true')
    shift.add_argument('--retail', action='store_true', help='stock the showcase before opening and use verified retail quotes')
    shift.add_argument('--day', type=int, choices=range(1,8), default=1)
    water = sub.add_parser('water-run', help='create a new named water-merchant save and run up to seven game days')
    water.add_argument('--game-dir', required=True, type=Path)
    water.add_argument('--expected-bridge-sha256', required=True)
    water.add_argument('--confirm-new-test', required=True, action='store_true')
    water.add_argument('--name', help='unique APIbridge-test-* name; generated if omitted')
    water.add_argument('--output', type=Path, help='new audit directory; defaults beside the Wiki index')
    water.add_argument('--days', type=int, choices=range(1,8), default=7)
    water.add_argument('--strict-customer-bottles', action='store_true',
                       help='skip sales to customers with a potential refill rather than use the bottled fallback')
    water.add_argument('--no-staple-trading', action='store_true', help='disable capped general goods trades')
    water.add_argument('--probe-vendor-purchase', action='store_true', help='explicitly permit a capped experimental purchase')
    args = parser.parse_args()
    settings = Settings.load(args.config)
    if args.command == 'index':
        result = build(settings.wiki, settings.index)
    elif args.command == 'metadata':
        result = Knowledge(settings.index).metadata()
    elif args.command == 'search':
        result = Knowledge(settings.index).search(args.query, args.limit)
    elif args.command == 'observe':
        result = Game(settings).observe(args.resource)
    elif args.command == 'plan':
        result = decide(Game(settings).route_snapshot())
    elif args.command == 'verify-evidence':
        result = verify(json.loads(args.file.read_text(encoding='utf-8-sig')))
    elif args.command == 'water-run':
        from .autoplay import command
        result = command(settings, args)
    elif args.command == 'shift-probe':
        from .shift import Review, run_shift
        try:
            result = run_shift(settings,args.new_game_receipt,args.game_dir,args.expected_bridge_sha256,
                               purchases=args.allow_staple_purchases,day=args.day,retail=args.retail)
        except (Review, FileExistsError) as ex:
            result = {'status':'needs_review','reason':str(ex)}
    elif args.command == 'terminal-probe':
        from .terminal import probe
        result = probe(settings,args.duplicate_receipt,args.fork_receipt,args.game_dir,args.expected_bridge_sha256)
    else:
        result = rules()
    print(json.dumps(result,ensure_ascii=False,indent=2))
    if isinstance(result,dict) and (result.get('status') == 'needs_review' or result.get('available') is False):
        return 2
    return 0

if __name__ == '__main__':
    raise SystemExit(main())
