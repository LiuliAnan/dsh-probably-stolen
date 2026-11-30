"""Compact MCP transport views of the same authoritative in-memory observation.

These are projections, not business rules or new observations. Missing detail is
never a negative finding; it remains available against the same live ticket.
"""
from copy import deepcopy
import json
import re

VIEW = 'compact-v1'
DETAIL_SECTIONS = ('inventory', 'counter', 'action_help', 'run_context')
ITEM_SECTIONS = ('inventory', 'counter')
PAGE_SIZE = 8


def wire_json(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def pick(row, fields):
    return {k:row[k] for k in fields if k in row}


def compact_item(item, *, inventory=False):
    if inventory:
        result=pick(item, ('item_ref','label','count','location','storage_group','showcase_placement',
                          'catalog_base_price','verified_purchase_cost','purchase_basis_state','water_processed_since_basis'))
    else:
        # Keep every counter item, exact quote, refusal, and typed/visible trade evidence.
        result={k:v for k,v in item.items() if k not in ('water_appearance','water_memory')}
    if isinstance(look:=item.get('water_appearance'),dict):
        result['water_appearance']=pick(look, ('available','declared_label','color_family','assessment','reason'))
    if isinstance(memory:=item.get('water_memory'),dict):
        summary=pick(memory, ('available','current_measurement','historical','history_only','split_count','reason'))
        if memory.get('available') and isinstance(sample:=memory.get('evidence'),dict):
            summary['evidence']=pick(sample, ('tested','labelled','purity_display','kind','sample_mode','source','scan_sequence'))
        result['water_memory']=summary
    return result


def render_observation(out):
    if out.get('status')!='observed':
        return out
    full=out['snapshot']
    snapshot={k:v for k,v in full.items() if k not in ('action_help','run_context')}
    for section in ITEM_SECTIONS:
        if section in full:
            snapshot[section]=[compact_item(i, inventory=section=='inventory') for i in full[section]]
    if isinstance(lab:=full.get('water_lab'),dict) and 'candidates' in lab:
        snapshot['water_lab']={**lab,'candidates':[compact_item(i) for i in lab['candidates']]}
    # No delta dependency: latest ticket always carries all current options and business facts.
    return {k:v for k,v in out.items() if k!='snapshot'}|{'view':VIEW,'snapshot':snapshot}


def render_action(out):
    if 'next_observation' in out:
        return out|{'next_observation':render_observation(out['next_observation'])}
    return out


def detail(snapshot, observation_id, section, item_ref, page):
    if (section not in DETAIL_SECTIONS or type(page) is not int or not 1<=page<=10_000
            or (item_ref is not None and not re.fullmatch(r'i-[a-f0-9]{12}',item_ref))):
        return {'status':'rejected_no_dispatch','code':'invalid_observation_detail'}
    if (section not in ITEM_SECTIONS and (item_ref is not None or page!=1)) or (item_ref is not None and page!=1):
        return {'status':'rejected_no_dispatch','code':'invalid_observation_detail'}
    result={'status':'observation_detail','observation_id':observation_id,'section':section}
    if section not in snapshot:
        return result|{'state':'not_visible_in_this_observation'}
    value=snapshot[section]
    if section not in ITEM_SECTIONS:
        return result|{'state':'visible','value':deepcopy(value)}
    if item_ref is not None:
        result['item_ref']=item_ref
        rows=[v for v in value if v.get('item_ref')==item_ref]
        return result|({'state':'visible','value':deepcopy(rows)} if rows else {'state':'not_visible_in_this_observation'})
    offset=(page-1)*PAGE_SIZE
    return result|{'state':'visible','page':page,'total':len(value),'has_more':offset+PAGE_SIZE<len(value),
                   'value':deepcopy(value[offset:offset+PAGE_SIZE])}
