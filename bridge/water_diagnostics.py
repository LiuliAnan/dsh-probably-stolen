"""Normalize native AquaScan observations; never infer a grade from tint/components."""
from decimal import Decimal
import re

from pawnshop_mcp.shift import Review
from pawnshop_mcp.water_memory import read_item_water_memory
from pawnshop_mcp.water_route import grade, plain, reusable_raw

SCANNER='水质扫描仪'
SOURCE='active_native_water_scanner_UI'
GRADES=((Decimal('99.9'),'纯水'),(99,'优质水'),(98,'基础水'),(96,'幽灵水'),(90,'铁锈水'),(35,'沟渠水'))
PURCENT=re.compile(r'(?<![\d.,+-])(\d+(?:[.,]\d+)?)\s*%')


def aqua_sample(row, tool, item):
    seq=row.get('scan_sequence')
    if (not tool or not item or row.get('available') is not True or row.get('source')!=SOURCE
            or row.get('sample_mode')!='live_refresh' or row.get('tool_item_id')!=tool
            or row.get('item_id')!=item or type(seq) is not int or seq<=0):
        raise Review('aquascan_native_binding_unverified')
    text=plain(row.get('tested') or '')
    matches=PURCENT.findall(text)
    if len(matches)!=1:
        raise Review('aquascan_native_purity_not_unique')
    purity=Decimal(matches[0].replace(',','.'))
    tested=grade(PURCENT.sub('',text).translate(str.maketrans('()（）','    ')).strip())
    expected=next((label for lo,label in GRADES if purity>=lo),None)
    if tested is None or tested!=expected or purity>100:
        raise Review('aquascan_native_grade_and_purity_disagree')
    return {'method':'aquascan','source':SOURCE,'item_id':item,'tool_item_id':tool,
            'scan_sequence':seq,'grade':tested,'purity':str(purity),'label':grade(row.get('labelled') or '',labelled=True),
            'components':row.get('components') if isinstance(row.get('components'),list) else [],
            'current_measurement':True}


def same_lot(detail, item):
    strip=reusable_raw(detail,item)
    if strip:
        return strip
    memo=read_item_water_memory(detail,item)
    # Do not apply a rounded live scan to a remainder or a child after a pour.
    if not memo.get('available') or memo.get('split_count')!=0 or memo['evidence'].get('source')!=SOURCE:
        return None
    row=memo['evidence']
    try:
        sample=aqua_sample(row,row.get('tool_item_id'),item)
    except Review:
        return None
    return sample | {'historical':True,'current_measurement':False,'split_count':0}


def same_result(measured, remembered):
    if not remembered:
        return False
    if measured.get('method')=='aquascan':
        if remembered.get('method')!='aquascan':
            return False
        keys=('item_id','tool_item_id','scan_sequence','grade','purity')
    else:
        if remembered.get('method')=='aquascan':
            return False
        keys=('strip_id','scan_sequence','grade','purity')
    return all(measured.get(k) is not None and measured[k]==remembered.get(k) for k in keys)
