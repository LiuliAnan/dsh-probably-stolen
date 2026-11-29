"""Read-only visual cue from the native water sprite, not a purity measurement."""
import re

SOURCE = 'native_visible_liquid_overlay'
SPRITE = re.compile(r'(?:mini|small|normal|large|xl|pitcher)_(blue|dark|red)_(?:10|25|50|75|100)(?:\(Clone\))?')
TINT = re.compile(r'#[0-9A-Fa-f]{6}')
SKIP = {'suspected_overlabel', 'discolored'}


def from_item_detail(detail, item_id, item_token=None):
    if (not isinstance(detail, dict) or detail.get('valid') is not True or detail.get('item_id') != item_id
            or (item_token is not None and detail.get('item_token') != item_token)):
        return {'available': False, 'reason': 'unbound_item_detail'}
    row = detail.get('water_appearance')
    if not isinstance(row, dict):
        return {'available': False, 'reason': 'native_water_appearance_not_supported'}
    if row.get('is_measurement') is not False or row.get('strip_used') is not False:
        return {'available': False, 'reason': 'invalid_visual_evidence'}
    if row.get('available') is False and row.get('reason') in {
            'not_supported_water_container', 'single_water_container_required', 'empty_container',
            'no_unambiguous_visible_liquid_sprite'}:
        return {'available': False, 'reason': row['reason']}
    sprite = row.get('sprite')
    match = SPRITE.fullmatch(sprite) if isinstance(sprite, str) else None
    tint, label = row.get('tint_rgb'), row.get('declared_label')
    assessment = row.get('assessment')
    if (row.get('available') is not True or row.get('source') != SOURCE or not match
            or match[1] != row.get('color_family') or not isinstance(tint, str) or not TINT.fullmatch(tint)
            or label is not None and (not isinstance(label, str) or not label)
            or (assessment != 'no_obvious_discoloration' if match[1] == 'blue' else assessment not in ('discolored', 'suspected_overlabel', 'ambiguous_dark_tint'))
            or assessment == 'ambiguous_dark_tint' and match[1] != 'dark'
            or assessment == 'suspected_overlabel' and not label):
        return {'available': False, 'reason': 'invalid_visual_evidence'}
    return {k:row[k] for k in ('available', 'source', 'sprite', 'color_family', 'tint_rgb', 'declared_label',
                               'assessment', 'is_measurement', 'strip_used')}
