"""Create one explicitly selected native test fixture; never retry the same dispatch."""
import argparse
from pathlib import Path
import time
import uuid

from pawnshop_mcp.bridge import Game
from pawnshop_mcp.settings import Settings
from pawnshop_mcp.shift import Audit, PROFILE
from pawnshop_mcp.terminal import REV13, SHA, sha
from pawnshop_mcp.water_route import WATER_PERKS


EXPECTED_WATER_COSTS = {'saving': 1, 'working_pipes': 2}
TEST_PROFILES = ('apprentice', 'water-merchant')


def new_selection(catalog, profile):
    if profile not in TEST_PROFILES:
        raise ValueError('unknown named test profile')
    scenario = 'water_merchant' if profile == 'water-merchant' else 'apprentice'
    perks = list(WATER_PERKS) if profile == 'water-merchant' else []

    def unique(field, key, value):
        entries = catalog.get(field)
        if not isinstance(entries, list) or any(not isinstance(row, dict) for row in entries):
            raise RuntimeError(f'invalid_native_new_game_catalog:{field}')
        rows = [row for row in entries if row.get(key) == value]
        if len(rows) != 1:
            raise RuntimeError(f'native_new_game_option_missing_or_ambiguous:{value}')
        return rows[0]

    if unique('scenarios', 'scenario_id', scenario).get('available') is not True:
        raise RuntimeError(f'native_scenario_not_available:{scenario}')
    unique('difficulties', 'difficulty_id', 'normal')
    if perks:
        if catalog.get('first_run_perks_locked') is not False:
            raise RuntimeError('native_starting_perks_locked_or_unknown')
        rows = [unique('perks', 'perk_id', perk) for perk in perks]
        for row in rows:
            conflicts = row.get('incompatible_perk_ids')
            if (type(row.get('point_cost')) is not int or row['point_cost'] != EXPECTED_WATER_COSTS[row['perk_id']]
                    or type(row.get('slot_delta')) is not int or row['slot_delta'] != 0
                    or not isinstance(conflicts, list) or any(not isinstance(i, str) for i in conflicts)
                    or set(conflicts).intersection(perks)):
                raise RuntimeError('native_water_perk_rules_differ_from_reviewed_profile')
        points, slots = (catalog.get(k) for k in ('max_perk_points', 'base_perk_slots'))
        if type(points) is not int or type(slots) is not int or sum(r['point_cost'] for r in rows)>points or len(rows)>slots:
            raise RuntimeError('native_water_perk_budget_or_slots_not_confirmed')
    return PROFILE | {'scenario_id': scenario, 'perk_ids': perks}


def verify_build(game_dir, expected_bridge):
    expected_bridge = expected_bridge.lower()
    if (not SHA.fullmatch(expected_bridge) or
            sha(game_dir / 'Probably Stolen_Data' / 'Managed' / 'Assembly-CSharp.dll') != REV13 or
            sha(game_dir / 'Mods' / 'APIbridge' / 'APIbridge.dll') != expected_bridge):
        raise RuntimeError('game or installed bridge build mismatch')


def create(settings, name, out, game_dir, expected_bridge, *, profile='apprentice'):
    if not (name.startswith('APIbridge-test-') and 17 <= len(name) <= 48):
        raise ValueError('requires a dedicated APIbridge-test-* name (at most 48 characters)')
    verify_build(game_dir, expected_bridge)
    b = Game(settings).client()
    h = b.heartbeat()
    def menu():
        now = b.heartbeat()
        return (now.get('session_id') == h.get('session_id') and now.get('scene') == 'EmporiumMenu'
                and now.get('mod_version') == '0.17.8' and not now.get('ready') and not now.get('stopped')
                and now.get('developer_enabled') and not now.get('native_dev_mode')
                and not now.get('load_menu_open') and not (now.get('load_dialog') or {}).get('open'))
    if not menu():
        raise RuntimeError('requires idle candidate main menu, no run loaded')
    out.mkdir(parents=True, exist_ok=False)
    audit = Audit(out)
    audit.log('menu-identity', h)
    listing = b.call('saves.list', timeout=8)
    audit.log('slots-before', listing)
    if listing.get('status') != 'completed' or listing.get('session_id') != h['session_id'] or not menu():
        raise RuntimeError('save inventory not available in original main menu')
    names = listing['data'].get('slots', listing['data'].get('entries'))
    if not isinstance(names, list) or any(s.get('name') == name or s.get('custom_name') == name for s in names):
        raise RuntimeError('save list shape or duplicate test name')
    options = b.call('saves.new_options', timeout=8)
    audit.log('options', options)
    d = options.get('data', {})
    if (options.get('status') != 'completed' or options.get('session_id') != h['session_id'] or not menu()
            or not isinstance(d.get('options_token'), str) or not d['options_token']):
        raise RuntimeError('native new-game options and token not confirmed')
    selection = new_selection(d, profile)
    args = {'name':name, 'options_token':d['options_token'], 'scenario_id':selection['scenario_id'],
            'perk_ids':selection['perk_ids'], 'difficulty_id':selection['difficulty_id'], 'confirm':True}
    rid = uuid.uuid4().hex
    audit.log('new-intent', {'operation':'saves.new_test', 'request_id':rid, 'args':args})
    created = b.call('saves.new_test', args, request_id=rid, timeout=65)
    audit.log('new-receipt', created)
    row = created.get('data', {})
    if (created.get('status') != 'completed' or created.get('session_id') != h['session_id']
            or created.get('request_id') != rid or row.get('verified') is not True or row.get('name') != name
            or row.get('selection') != selection or type(row.get('slot_id')) is not int):
        raise RuntimeError(f'creation not verified; retain {rid}, do not reissue')
    # Save creation completes ahead of the next heartbeat; allow only readback.
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        ready = b.heartbeat()
        if ready.get('session_id') != h['session_id'] or ready.get('stopped') or ready.get('native_dev_mode'):
            break
        if ready.get('ready') and ready.get('slot_id') == row['slot_id'] and ready.get('run_id'):
            audit.log('confirmed-scope', Game.scope(ready))
            return out / '00005-new-receipt.json'
        time.sleep(.15)
    raise RuntimeError(f'creation receipt completed but active scope is not ready; retain {rid}, do not reissue')


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--config', type=Path, default=Path('config.json'))
    p.add_argument('--name', required=True)
    p.add_argument('--profile', choices=TEST_PROFILES, default='apprentice')
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--game-dir', type=Path, required=True)
    p.add_argument('--expected-bridge-sha256', required=True)
    p.add_argument('--confirm-named-test', required=True, action='store_true')
    args = p.parse_args()
    print(create(Settings.load(args.config), args.name, args.output, args.game_dir, args.expected_bridge_sha256, profile=args.profile))


if __name__ == '__main__':
    main()
