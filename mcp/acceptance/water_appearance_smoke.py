"""Run the appearance and sample-memory smoke in a freshly created named test slot."""
import argparse
import json
from pathlib import Path

from pawnshop_mcp.bridge import Game
from pawnshop_mcp.settings import Settings
from pawnshop_mcp.shift import Audit
from pawnshop_mcp.water_route import KIT, LABELER, PURIFIER, WaterShift, durability, label_option


def verify(game, receipt_path):
    bridge = game.client()
    hb = bridge.heartbeat()
    receipt = json.loads(receipt_path.read_text(encoding='utf-8'))
    saved = receipt['data']
    if (receipt.get('status') != 'completed' or saved.get('verified') is not True
            or not saved.get('name', '').startswith('APIbridge-test-water-visual-')
            or saved['selection']['scenario_id'] != 'water_merchant' or saved['slot_id'] != hb.get('slot_id')
            or hb.get('session_id') != receipt.get('session_id') or not hb.get('ready') or hb.get('native_dev_mode')):
        raise RuntimeError('Fresh named water appearance test scope required')
    output = receipt_path.parent / 'visual'
    output.mkdir(exist_ok=False)
    audit = Audit(output)
    shift = WaterShift(bridge, Game.scope(hb), audit)
    trade = shift.wait(lambda: (t if (t:=shift.trade())['containers'].get('stock') else None),
                       'water_appearance_stock_not_yet_available')
    stock, cash = trade['containers']['stock'], trade['cash']
    kit = shift.named(KIT)
    before = shift.count_fresh_strips(kit, stock)
    raw_sources, empties = [], []
    inventory = game.observe('inventory')
    for row in inventory['data']['data']:
        if row['label'] not in ('瓶装水（大）', '桶装水', '瓶装水（标准）') or row['container_id'] != stock:
            continue
        ident = row['item_id']
        appearance = game.water_appearance(ident, row['observation']['token'])
        audit.log('opening-water-appearance', appearance)
        if row['label'] == '瓶装水（大）' and appearance.get('declared_label') == '幽灵水':
            raw_sources.append(ident)
        if row['label'] == '瓶装水（标准）' and appearance.get('reason') == 'empty_container':
            empties.append(ident)
    assert len(raw_sources) == len(empties) == 1 and before == 10
    source, ident = raw_sources[0], empties[0]
    first_sample = shift.scan(source, kit)
    memory_before = game.water_memory(source)
    audit.log('water-memory-before-pour', memory_before)
    assert memory_before['available'] and memory_before['split_count'] == 0, memory_before
    assert shift.pour(source, ident) == 750
    memory_after = game.water_memory(source)
    audit.log('water-memory-after-pour', memory_after)
    assert memory_after['available'] and memory_after['split_count'] == 1, memory_after
    assert memory_after['evidence']['tool_item_id'] == first_sample['strip_id'], memory_after
    assert game.water_memory(ident)['reason'] == 'no_same_session_sample'
    shift.scan(ident, kit)
    assert game.water_memory(ident)['available'] is True
    raw = game.water_appearance(ident)
    audit.log('raw-water-appearance', raw)
    assert raw['assessment'] == 'discolored' and raw['declared_label'] == '幽灵水', raw

    def quote():
        row = shift.read('labels.inspect', {'item_id':ident})
        return row if row.get('item_id') == ident and row.get('quote_id') else None

    shift.apply(shift.named(LABELER)['item_id'], ident, quote)
    q = quote()
    category, index = label_option(q, '基础水')
    old = shift.info(ident)
    shift.change('labels.set', {'item_id':ident,'quote_id':q['quote_id'],'category':category,'index':index},
                 lambda:shift.info(ident) != old)
    shift.change('labels.close', {}, lambda:shift.visible(ident) is not None)
    mismatch = game.water_appearance(ident)
    audit.log('suspected-overlabel', mismatch)
    assert (mismatch['assessment'] == 'suspected_overlabel' and mismatch['declared_label'] == '基础水'
            and mismatch['tint_rgb'] == raw['tint_rgb'] and mismatch['is_measurement'] is False), mismatch
    label_only = game.water_memory(ident)
    audit.log('water-memory-after-label', label_only)
    assert label_only['available'] and label_only['split_count'] == 0, label_only
    purifier = shift.named(PURIFIER)['item_id']
    left, total = durability(shift.info(purifier))
    shift.apply(purifier, ident, lambda:durability(shift.info(purifier)) == (left-8, total))
    finished = game.water_appearance(ident)
    changed = game.water_memory(ident)
    audit.log('water-memory-after-purifier', changed)
    assert changed['reason'] == 'liquid_changed_since_sample', changed
    audit.log('after-purifier-color', finished)
    assert finished['assessment'] in ('no_obvious_discoloration','ambiguous_dark_tint'), finished
    after = shift.count_fresh_strips(kit, stock)
    assert before == 10 and after == 8 and shift.trade()['cash'] == cash
    summary = {'slot_id':hb['slot_id'],'strips_before':before,'strips_after':after,'cash_unchanged':True,
               'raw':raw,'mismatch':mismatch,'after_purifier':finished,
               'memory_after_pour':memory_after,'memory_after_purifier':changed}
    audit.log('visual-smoke-summary', summary)
    return summary


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('--config', type=Path, default=Path('config.json'))
    p.add_argument('--receipt', type=Path, required=True)
    p.add_argument('--confirm-named-test', action='store_true', required=True)
    args = p.parse_args()
    print(json.dumps(verify(Game(Settings.load(args.config)), args.receipt), ensure_ascii=False, indent=2))
