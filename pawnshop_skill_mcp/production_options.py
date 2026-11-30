"""Model-selectable native water operations. No grade inference or choice of recipe/target."""
import re

from pawnshop_mcp.shift import Review
from pawnshop_mcp.visible_water import durability, volume, plain, grade
from pawnshop_mcp.water_memory import read_item_water_memory


PURIFIER='海德拉科技微型净水器'
LABELER='标签打印机'
FIXTURES={'水龙头':'fill_water','排水口':'drain_water'}


def item_args(item):
    return {'item_id':item['item_id'],'item_token':item['observation']['token']}


def target_args(source,target):
    return item_args(source)|{'target_'+k:v for k,v in item_args(target).items()}


def optional_parse(parse,text):
    try:
        return parse(text) if isinstance(text,str) else None
    except Review:
        return None


class ProductionOptions:
    production_enabled=False
    label_binding=None

    def native_detail(self,args):
        try:
            result=self.read('items.detail',args)
        except Review as error:
            if str(error)!='cannot_read:items.detail':
                raise
            return {}
        if result.get('valid') is True and result.get('item_id')==args['item_id'] and (
            'item_token' not in args or result.get('item_token')==args['item_token']):
            return result
        return {}

    def detail_for_projection(self,args,details=None):
        if details is None:
            return self.native_detail(args)
        key=(args['item_id'],args['item_token'])
        if key not in details:
            details[key]=self.native_detail(args)
        return details[key]

    def native_target(self,args):
        try:
            evidence=self.read('items.targets',args)
        except Review as error:
            if str(error)!='cannot_read:items.targets':
                raise
            return False
        return any(evidence.get(k+'_may') is True and evidence.get(k+'_can') is True for k in ('native','behaviour'))

    def label_quote(self,iid):
        try:
            q=self.read('labels.inspect',{'item_id':iid})
        except Review as error:
            if str(error)!='cannot_read:labels.inspect':
                raise
            return None
        return q if q.get('item_id')==iid and q.get('kind')=='condition_labels' and q.get('quote_id') else None

    def label_panel(self,public,add,cash):
        if not self.label_binding:
            return False
        iid,ref,tested=self.label_binding
        q=self.label_quote(iid)
        public['label_panel']={'item_ref':ref,'visible_rows':q.get('rows',[]) if q else [],'tested_grade':tested}
        if not q:
            return True
        args={'item_id':iid}
        choices=[]
        for row in q['rows']:
            labels=[grade(re.sub(r'\s*[（(]价值[：:]\s*[+-]?\d+%[）)]$', '', plain(text)),labelled=True)
                    for text in row.get('options',[])]
            if len({x for x in labels if x})>=3:
                choices.append((row,labels))
        if len(choices)==1:
            row,labels=choices[0]
            category=row['category']
            for index,printed in enumerate(labels):
                if not printed or labels.count(printed)!=1 or row.get('selected')==index:
                    continue
                def labelled(index=index,printed=printed):
                    latest=self.label_quote(iid)
                    text=self.native_detail(args).get('text','')
                    if (latest and any(r.get('category')==category and r.get('selected')==index for r in latest['rows'])
                        and text and any(grade(line,labelled=True)==printed for line in plain(text).splitlines()
                                         if line.strip().startswith('[标签]')) and self.trade()['cash']==cash):
                        return {'item_ref':ref,'labelled_grade':printed,'cash':cash}
                add('set_water_label','选择该原版标签：'+printed,'labels.set',
                    args|{'quote_id':q['quote_id'],'category':category,'index':index},labelled,
                    {'item_ref':ref,'tested_grade':tested,'printed_grade':printed,'matches_same_batch':tested==printed})
        def closed():
            if not self.label_quote(iid) and self.trade()['cash']==cash:
                return {'item_ref':ref,'label_panel_closed':True,'cash':cash}
        add('close_label_panel','关闭标签打印机','labels.close',{},closed,{'item_ref':ref})
        return True

    def production_options(self,public,add,trade,cash,ref,*,view=None,details=None):
        stock=trade.get('containers',{}).get('stock')
        if not stock:
            return
        view=view or self.state('items')
        rows=[i for i in view['data'] if i.get('count')==1 and i.get('observation',{}).get('token')]
        local=[i for i in rows if i.get('container_id')==stock]
        tools=[r for r in local if r.get('label') in (PURIFIER,LABELER)]
        fixtures=[r for r in rows if r.get('label') in FIXTURES]
        vessels=[]
        for item in local:
            # Only propose operations for native, visibly measured volumes; no conversion
            # from sprite fill bands or nominal bottle family size to an exact quantity.
            if not any(x in item['label'] for x in ('水','瓶','壶','桶','量筒')) or item['label'] in (PURIFIER,LABELER):
                continue
            detail=self.detail_for_projection(item_args(item),details)
            reading=optional_parse(volume,detail.get('text'))
            if reading:
                vessels.append((item,reading,detail))
        tool_readings={r['item_id']:optional_parse(durability,self.detail_for_projection(item_args(r),details).get('text'))
                       for r in tools if r['label']==PURIFIER}
        public['production']={'vessels':[{'item_ref':ref(r),'label':r['label'],'ml':v[0],'capacity_ml':v[1]} for r,v,_ in vessels],
            'tools':[{'item_ref':ref(r),'label':r['label'],'durability':tool_readings.get(r['item_id'])} for r in tools],
            'visible_fixtures':list(dict.fromkeys(r['label'] for r in fixtures))}
        def current(iid,parser):
            return optional_parse(parser,self.native_detail({'item_id':iid}).get('text'))
        for item,(ml,capacity),detail in vessels:
            iid=item['item_id']; facts={'item_ref':ref(item),'item':item['label'],'volume_ml':ml,'capacity_ml':capacity}
            for fix in fixtures:
                kind=FIXTURES[fix['label']]; fill=kind=='fill_water'; result=capacity if fill else 0
                if sum(r['label']==fix['label'] for r in fixtures)!=1 or ml==result or not self.native_target(target_args(item,fix)):
                    continue
                def plumbed(iid=iid,result=result,capacity=capacity):
                    if current(iid,volume)==(result,capacity) and self.trade()['cash']==cash:
                        return {'volume_ml':result,'capacity_ml':capacity,'cash':cash}
                add(kind,('用水龙头接满：' if fill else '经排水口倒空（不可回收）：')+item['label'],
                    'water.fill' if fill else 'water.drain', item_args(item)|{'expected_state_version':view['state_version']},
                    plumbed,facts|{'after_ml':result},control_binding={'item_id':iid,'fixture_id':fix['item_id']})
            if not ml:
                continue
            for dest,(used,cap),_ in vessels:
                if dest==item or used==cap or not self.native_target(target_args(item,dest)):
                    continue
                tid=dest['item_id']; delta=min(ml,cap-used)
                def poured(iid=iid,tid=tid,ml=ml,capacity=capacity,used=used,cap=cap,delta=delta):
                    if (current(iid,volume)==(ml-delta,capacity) and current(tid,volume)==(used+delta,cap) and self.trade()['cash']==cash):
                        return {'transferred_ml':delta,'source_after_ml':ml-delta,'target_after_ml':used+delta,'cash':cash}
                add('pour_water','倾倒：'+item['label']+' → '+dest['label'],'items.use',target_args(item,dest),poured,
                    facts|{'target_ref':ref(dest),'transferred_ml':delta,'target_before_ml':used,'mixes_with_existing_liquid':used>0})
            memo=read_item_water_memory(detail,iid,item_args(item)['item_token'])
            tested=memo.get('evidence',{}).get('tested') if memo.get('available') else None
            tested=grade(tested or '')
            for tool in tools:
                tid=tool['item_id']; args=target_args(tool,item)
                if tool['label']==PURIFIER:
                    wear=tool_readings[tid]; cost=(ml+99)//100
                    if not wear or wear[0]<cost or not self.native_target(args):
                        continue
                    def purified(iid=iid,tid=tid,wear=wear,cost=cost,ml=ml,capacity=capacity):
                        if (current(tid,durability)==(wear[0]-cost,wear[1]) and current(iid,volume)==(ml,capacity)
                            and self.trade()['cash']==cash):
                            return {'durability_used':cost,'volume_ml':ml,'cash':cash,'post_process_grade_verified':False}
                    add('purify_water','用便携净水器处理：'+item['label'],'items.use',args,purified,
                        facts|{'tool_ref':ref(tool),'durability_cost':cost,'durability_before':wear[0]})
                elif tested and self.native_target(args):
                    def opened(iid=iid):
                        if self.label_quote(iid) and self.trade()['cash']==cash:
                            return {'label_panel_open':True,'cash':cash}
                    add('open_label_panel','打开该件水的标签打印面板：'+item['label'],'items.use',args,opened,
                        facts|{'tool_ref':ref(tool),'tested_grade':tested})
