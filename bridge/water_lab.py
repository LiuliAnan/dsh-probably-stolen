"""Visible one-step water diagnostics. No choice of sample or testing policy."""
import re

from pawnshop_mcp.shift import Review


KIT='水质检测试剂盒'
STRIP='水质检测试纸'
USED_STRIP='水质检测试纸（已使用）'
STRIP_ACTIONS={'open_strip_kit','close_strip_kit','test_water_strip','close_strip_result'}
WATER_NAMES=('瓶装水','桶装水','水桶','水壶','水罐')


def is_water(label):
    return isinstance(label,str) and any(name in label for name in WATER_NAMES)


def sample_from_panel(row, tool, target):
    if (row.get('available') is not True or row.get('kind')!='water_strip'
            or row.get('tool_item_id')!=tool or row.get('item_id')!=target
            or row.get('source')!='actual_native_water_strip_panel'
            or row.get('sample_mode')!='single_use_strip_snapshot'
            or type(row.get('scan_sequence')) is not int or row['scan_sequence']<=0
            or not all(isinstance(row.get(k),str) and row[k].strip() for k in ('tested','purity_display'))
            or not re.search(r'(?<![\d.,-])(?:100(?:[.,]0+)?|[0-9]{1,2}(?:[.,][0-9]+)?)\s*%',row['purity_display'])):
        return None
    return {k:row[k] for k in ('source','sample_mode','scan_sequence','tested','labelled','purity_display') if k in row}


def strip_marked_used(data, tool):
    def original_title(row):
        line=((row or {}).get('text') or '').split('\n',1)[0]
        return re.sub(r'<[^>]*>','',line).strip()
    before,after=(data.get(key) or {} for key in ('source_before','source_after'))
    return (before.get('item_id')==after.get('item_id')==tool and before.get('count')==after.get('count')==1
            and original_title(before)==STRIP and original_title(after)==USED_STRIP)


class WaterLab:
    water_lab_enabled=False
    strip_binding=None
    used_strips=frozenset()

    def lab_windows(self, kit):
        rows=self.state('windows')['data']['entries']
        return [row for row in rows if row.get('open') is True and kit in row.get('owner_item_ids',[])]

    def water_lab(self, public, add, trade, cash, actions, item_ref, *, can_open, preflight):
        if self.strip_binding:
            tool,target,ref=self.strip_binding
            binding={'tool_item_id':tool,'item_id':target}
            native=self.read('tools.read',binding)
            if native.get('available') is True:
                public['water_lab']={'state':'strip_result','active':True,'item_ref':ref,
                    'sample':sample_from_panel(native,tool,target)}
                def closed_result():
                    if self.read('tools.read',binding).get('available') is False and self.trade()['cash']==cash:
                        return {'strip_panel_closed':True,'cash':cash}
                add('close_strip_result','关闭这份原版试纸读数（不改标签）','tools.close',{'kind':'water_strip'},
                    closed_result,{'item_ref':ref})
                return True
        if not trade.get('containers',{}).get('stock'):
            return False
        store=trade['containers']['stock']
        rows=self.state('items')['data']
        kits=[r for r in rows if r.get('container_id')==store and r.get('label')==KIT and r.get('count')==1]
        if not kits:
            return False
        # A close is always explicit, and must remain possible if this window occludes the counter.
        opened=[(kit,row) for kit in kits for row in self.lab_windows(kit['item_id'])]
        if not opened:
            if can_open:
                for kit in kits:
                    iid,tok=kit['item_id'],kit.get('observation',{}).get('token')
                    if not tok:
                        continue
                    def open_proof(iid=iid):
                        if len(self.lab_windows(iid))==1 and self.trade()['cash']==cash:
                            return {'strip_kit_open':True,'cash':cash}
                    add('open_strip_kit','打开自有水质检测试剂盒（不使用试纸）','storage.open',
                        {'item_id':iid,'item_token':tok,'open':True},open_proof,{'item_ref':item_ref(kit),'item':KIT})
            return False
        if len(opened)!=1:
            public['water_lab']={'state':'ambiguous_kit_windows','active':True}
            return True
        kit,window=opened[0]
        iid,window_id=kit['item_id'],window.get('id')
        exact_owner=window.get('owner_item_ids')==[iid]
        lab=public['water_lab']={'state':'kit_open','active':True,'kit_ref':item_ref(kit),'fresh_strips':None}
        click=[row for row in actions['data'] if row.get('input')=='click' and row['id'].startswith('window_close:')
               and row['id'] in window.get('actions',[])]
        if exact_owner and window_id and window.get('can_close') is True and len(click)==1:
            def close_proof():
                if not self.lab_windows(iid) and self.trade()['cash']==cash:
                    return {'strip_kit_open':False,'cash':cash}
            add('close_strip_kit','关闭当前自有试纸盒','action.execute',
                {'action_id':click[0]['id'],'expected_state_version':actions['state_version']},close_proof,
                {'item_ref':item_ref(kit),'item':KIT},
                control_binding={'owner_item_id':iid,'window_id':window_id,'button_label':click[0]['label']})
        containers=window.get('container_ids') or []
        if not window_id or len(containers)!=1 or not exact_owner:
            return True
        container=containers[0]
        observed=[r for r in rows if r.get('container_id')==container and r.get('window_id')==window_id]
        area=next((r for r in self.state('containers')['data']
                   if r.get('container_id')==container and r.get('window_id')==window_id),{})
        if (area.get('content_complete') is not True or not isinstance(area.get('members'),list)
                or sorted(area['members'])!=sorted(r['item_id'] for r in observed)):
            return True
        fresh=[r for r in observed if r.get('label')==STRIP and r['item_id'] not in self.used_strips]
        if any(r.get('count')!=1 for r in fresh):
            return True
        lab['fresh_strips']=len(fresh)
        if not can_open or not fresh:
            return True
        # Strips in this box are interchangeable; a candidate explicitly names the unit
        # behind its one-strip cost. No sample is selected or measured here.
        strip=fresh[0]
        tool,tool_token=strip['item_id'],strip.get('observation',{}).get('token')
        if not tool_token:
            return True
        counter={g['item_id']:g for g in trade['goods'] if g.get('item_id') and g.get('side') in ('front','back')}
        lab['candidates']=[]
        for r in rows:
            if (r.get('count')!=1 or not is_water(r.get('label'))
                    or r.get('container_id')!=store and r.get('item_id') not in counter):
                continue
            target,token=r['item_id'],r.get('observation',{}).get('token')
            if not token:
                continue
            args={'item_id':tool,'item_token':tool_token,'target_item_id':target,'target_item_token':token}
            try:
                native=self.read('items.targets',args)
            except Review as error:
                if str(error)!='cannot_read:items.targets':
                    raise
                continue # a disappeared candidate makes no change and cannot hide the close control
            if (native.get('source_item_id')!=tool or native.get('target_item_id')!=target
                    or not any(native.get(f'{k}_may') is True and native.get(f'{k}_can') is True for k in ('native','behaviour'))):
                continue
            ref=item_ref(r)
            detail={'item':r['label'],'item_ref':ref,'strip_ref':item_ref(strip),'strip_cost':1}
            if not preflight:
                listed=self.describe_item(counter.get(target,r))
                lab['candidates'].append({**listed,'item_ref':ref,'strip_cost':1})
            def tested(target=target,ref=ref):
                evidence=self.read('tools.read',{'tool_item_id':tool,'item_id':target})
                sample=sample_from_panel(evidence,tool,target)
                if sample and self.trade()['cash']==cash:
                    return {'water_strip_sample':sample,'item_ref':ref,'strip_ref':item_ref(strip),
                            'strips_used':1,'cash':cash}
            add('test_water_strip','消耗一张新试纸检测：'+r['label'],'items.use',args,tested,detail)
        return True
