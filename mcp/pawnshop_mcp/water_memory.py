"""The memory is historical native evidence, never a live purity sensor."""
import math


def read_item_water_memory(detail, item_id, item_token=None):
    if (not isinstance(detail, dict) or detail.get('valid') is not True or detail.get('item_id') != item_id
            or (item_token is not None and detail.get('item_token') != item_token)):
        return {'available': False, 'reason': 'unbound_item_detail'}
    row = detail.get('water_memory')
    if not isinstance(row, dict):
        return {'available': False, 'reason': 'native_water_memory_not_supported'}
    if row.get('available') is False and row.get('reason') in {
            'liquid_mutation_observation_unavailable', 'no_same_session_sample', 'liquid_changed_since_sample'}:
        knowledge = detail.get('knowledge')
        rows = knowledge.get('records') if isinstance(knowledge, dict) and knowledge.get('item_id') == item_id else None
        history, keys = [], set()
        for record in rows if isinstance(rows, list) else []:
            evidence = record.get('evidence') if isinstance(record, dict) else None
            if (not isinstance(evidence, dict) or evidence.get('source') not in
                    ('actual_native_water_strip_panel','active_native_water_scanner_UI')):
                continue
            key = tuple(str(evidence.get(k)) for k in ('source','tool_item_id','scan_sequence','tested','purity_display'))
            if key in keys:
                continue
            keys.add(key)
            history.append({k:evidence[k] for k in ('source','read_at_ms','tested','labelled','purity_display') if k in evidence})
        return {'available':False, 'reason':row['reason'], 'history_only':history, 'current_measurement':False}
    sample = row.get('evidence')
    splits, allowance = row.get('split_count'), row.get('rounding_allowance_pp')
    if (row.get('available') is not True or row.get('historical') is not True or row.get('current_measurement') is not False
            or row.get('scope') != 'same_observation_session_and_liquid_lot'
            or type(splits) is not int or splits < 0 or type(allowance) not in (int, float)
            or not 0 <= allowance <= 100 or not math.isfinite(allowance) or bool(splits) != bool(allowance)
            or not isinstance(sample, dict) or sample.get('item_id') != item_id or sample.get('available') is not True
            or not sample.get('tool_item_id') or type(sample.get('scan_sequence')) is not int or sample['scan_sequence']<=0
            or sample.get('source') not in ('actual_native_water_strip_panel','active_native_water_scanner_UI')):
        return {'available': False, 'reason': 'invalid_water_memory'}
    fields = ('available', 'item_id', 'tool_item_id', 'kind', 'tested', 'labelled', 'purity_display', 'sample_mode',
              'scan_sequence', 'source', 'read_at_ms')
    return {k:row[k] for k in ('available','historical','current_measurement','scope','split_count','rounding_allowance_pp')} | {
        'evidence':{k:sample[k] for k in fields if k in sample}}
