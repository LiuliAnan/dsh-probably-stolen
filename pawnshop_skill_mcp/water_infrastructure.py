"""Expose exact native single steps; no machine scheduling or spending policy."""
import re

from pawnshop_mcp.shift import Review
from pawnshop_mcp.water_memory import read_item_water_memory
from .production_options import item_args, target_args, optional_parse, volume

MACHINES = {
    '净水器':'purifier', '水瓶打印机':'bottle_printer', '自动售水机':'fountain',
    '水分收集器':'collector', '充能器':'charger', '充电器':'charger',
}
CHARGER_SLOTS = {'battery','batteries'}
SCANNERS = {'水质扫描仪', 'AquaScan'}
REPLENISHMENT = set(MACHINES) | SCANNERS | {'电流转换器','能量阵列','能量电池','能量电池（2型）','自充电能量电池',
                '水质检测试纸','水质检测试纸盒','水质检测试剂盒','滤水器','高级滤水器','芦苇滤芯','紫外线灯','净水药片'}
EQUIPMENT_ACTIONS = {'open_device','close_device','load_device','unload_device','print_bottle',
                     'toggle_converter','collect_fountain','scan_water','open_supply_box','close_supply_box',
                     'open_contact_card'}
NETWORK_ACTIONS = {'open_phone','close_phone','dial_contact','network_tab','network_select','network_purchase',
                   'network_close','network_browse','advance_network_dialogue','open_supply_box','close_supply_box','open_contact_card'}
FINANCE_CHOICE = re.compile(r'\[(支付租金|买下店铺)[（(]\s*(\d{1,3}(?:,\d{3})+|\d+)\s*(?:信用点)?[）)]\]')
PHONE_IDLE = re.compile(r'^(?:|待机|就绪|空闲|挂断|未通话|无通话|请选择联系人|拨号|Idle|Ready|Dial)$', re.I)


def unique(rows, predicate):
    found=[r for r in rows if predicate(r)]
    return found[0] if len(found)==1 else None


def whole_number(value):
    return type(value) is int and value>=0


def spending(ledger, key, delta, current_cash, before):
    return (whole_number(before.get(key)) and whole_number(ledger.get(key)) and
            ledger[key]==before[key]+delta and ledger.get('available') is True and
            ledger.get('actual_cash')==current_cash and ledger.get('cash_reconciled') is True and
            ledger.get('unexplained_cash_delta')==0)


def newer_payment(ledger, before, rows, pred):
    old,new=before.get(rows),ledger.get(rows)
    return (isinstance(old,list) and isinstance(new,list) and len(new)==len(old)+1 and
            new[:-1]==old and pred(new[-1]))


def action_for(clicks, item, kind):
    handle=item.get('handle','')
    if handle.startswith('item:'):
        return unique(clicks,lambda r:r['id']==kind+':'+handle.split(':',1)[1])


class WaterInfrastructure:
    equipment_enabled=False
    scanner_binding=None
    card_binding=None
    phone_session=False
    phone_unavailable_day=None

    def machine(self, iid, role):
        return self.read('vending.inspect' if role=='fountain' else 'machines.inspect',{'item_id':iid})

    @staticmethod
    def bound_scan(value, iid, tool):
        if (value.get('available') is True and value.get('source')=='active_native_water_scanner_UI' and
                value.get('item_id')==iid and value.get('tool_item_id')==tool and
                isinstance(value.get('tested'),str) and value['tested'].strip() and
                whole_number(value.get('scan_sequence')) and value['scan_sequence']>0):
            return {k:value[k] for k in ('tested','labelled','components','components_text','precision','scan_sequence') if k in value}

    def scanner_reading(self, iid, tool):
        try:
            value=self.read('water.inspect',{'item_id':iid})
        except Review as error:
            if str(error)!='cannot_read:water.inspect':
                raise
            return None  # the scanner can cover the item's original window
        return self.bound_scan(value,iid,tool)

    def scan_record(self, iid, tool):
        observed=self.read('knowledge.read',{'item_id':iid})
        if observed.get('item_id')==iid and observed.get('present') is True:
            row=unique(observed.get('records',[]),lambda r:r.get('kind')=='water' and
                       r.get('source')=='historical_actual_tool_result' and r.get('validity')=='no_observed_change')
            if row:
                return self.bound_scan(row.get('evidence',{}),iid,tool)

    def scanner_panel(self, public, add, cash):
        if not self.scanner_binding:
            return False
        iid,tool,ref=self.scanner_binding
        exact=self.scanner_reading(iid,tool)
        public['scanner']={'item_ref':ref,'reading':exact,'active':True,
                           'reading_available':bool(exact)}
        def closed():
            if not self.scanner_reading(iid,tool) and self.trade()['cash']==cash:
                return {'scanner_closed':True,'cash':cash}
        add('close_scanner','关闭扫描仪面板（保留该件样本记录）','water.close',{},closed,{'item_ref':ref})
        return True

    def add_scans(self, public, add, trade, view, ref, details):
        if self.preflight_kind not in (None,'scan_water'):
            return
        cash=trade['cash']
        rows=view['data']
        tools=[r for r in rows if r.get('label') in SCANNERS and r.get('item_token',r.get('observation',{}).get('token'))]
        for tool in tools:
            tid=tool['item_id']
            for item in rows:
                if item['item_id']==tid or not any(s in item['label'] for s in ('水','瓶','壶','桶','量筒')) or not item.get('observation',{}).get('token'):
                    continue
                facts=optional_parse(volume,self.detail_for_projection(item_args(item),details).get('text'))
                args=target_args(tool,item)
                if not facts or facts[0]<=0 or not self.native_target(args):
                    continue
                iid=item['item_id']
                def verified(iid=iid,tid=tid):
                    val=self.scanner_reading(iid,tid); origin='native_live_readback'
                    if val is None:
                        val=self.scan_record(iid,tid)
                        origin='matching_native_sample_record'  # dispatch also requires exact same live native receipt
                    if val and self.trade()['cash']==cash:
                        return {'reading':val,'reading_verification':origin,'cash':cash}
                add('scan_water','用水质扫描仪检测这件液体：'+item['label'],'items.use',args,verified,
                    {'item_ref':ref(item),'tool_ref':ref(tool),'item':item['label'],'volume_ml':facts[0],'strip_used':False})

    def equipment_options(self, public, add, click, clicks, trade, view, ref, details):
        if self.preflight_kind is not None and self.preflight_kind not in EQUIPMENT_ACTIONS:
            return
        cash=trade['cash']; stock=trade['containers'].get('stock')
        visible={r['item_id']:r for r in view['data']}
        owned={r['item_id']:r for r in self.state('stored_items')['data']
               if r.get('source')=='live_owned_native_storage_graph' or r.get('container_id')==stock or
               r.get('item_id') in visible and not any(g['item_id']==r['item_id'] and g.get('owned') is not True for g in trade['goods'])}
        machines=[]
        aliases={k:ref(r) for k,r in owned.items()}
        for iid,row in owned.items():
            role=MACHINES.get(row['label'])
            if not role:
                continue
            m=self.machine(iid,role)
            if m.get('item_id')!=iid:
                raise Review('original_device_identity_mismatch')
            src=m.get('power_source') or {}
            data={'device_ref':ref(row),'device':row['label'],'device_role':role}
            slots=[{'role':s['role'],'accessible':s.get('action_exposed') is True,
                    'complete':s.get('content_complete') is True,
                    'members':[{'item_ref':aliases.get(i),'label':owned.get(i,{}).get('label')} for i in s['members']]}
                   for s in m.get('containers',[])]
            state={**data,'open':m.get('window_open'),'slots':slots,'energy_kj':src.get('energy_kj'),
                   'store_power_on':m.get('store_power_on'),'native_hint':m.get('text'),'conditions':m.get('condition_checks',[]),
                   'visible_status':m.get('displayed_status',[]),'stored_cash':m.get('cash_stored')}
            machines.append(state)
            native=visible.get(iid)
            if not m.get('window_open'):
                open_action=action_for(clicks,native,'item_open') if native else None
                if (role!='fountain' and open_action or role=='fountain' and
                        unique(clicks,lambda r:r['id'].startswith('vending_fountain:')) and
                        sum(r['label']==row['label'] for r in owned.values())==1):
                    def opened(iid=iid,role=role):
                        if self.machine(iid,role).get('window_open') is True and self.trade()['cash']==cash:
                            return {'device_open':True,'cash':cash}
                    if role=='fountain':
                        add('open_device','打开设备：'+row['label'],'vending.open',{'item_id':iid},opened,data)
                    else:
                        add('open_device','打开设备：'+row['label'],'storage.open',item_args(native)|{'open':True},opened,data)
                continue
            containers=m.get('containers',[])
            if native and action_for(clicks,native,'item_open') and role!='fountain':
                def closed(iid=iid,role=role):
                    if self.machine(iid,role).get('window_open') is False and self.trade()['cash']==cash:
                        return {'device_open':False,'cash':cash}
                add('close_device','关闭设备：'+row['label'],'storage.open',item_args(native)|{'open':False},closed,data)
            else:
                # Resolve the actual window through the exposed member/container relation, not title alone.
                windows={visible[i].get('window_id') for s in containers for i in s['members'] if i in visible}
                if not windows or None in windows:
                    cv=self.state('containers')['data']
                    windows={v.get('window_id') for v in cv if v.get('container_id') in {s['container_id'] for s in containers}}
                windows.discard(None)
                if len(windows)==1:
                    wid=next(iter(windows))
                    w=self.state('windows')['data']
                    target=unique(w.get('entries',[]),lambda v:v['id']==wid and iid in v.get('owner_item_ids',[]))
                    enabled=set(target.get('actions',[])) if target else set()
                    control=unique(clicks,lambda x:x['id'] in enabled and x['id'].startswith('window_close:'))
                    if control:
                        def closed(iid=iid,role=role):
                            if self.machine(iid,role).get('window_open') is False and self.trade()['cash']==cash:
                                return {'device_open':False,'cash':cash}
                        click('close_device','关闭设备：'+row['label'],control,closed,data)
            self.device_moves(add,trade,ref,visible,owned,containers,data,details=details)
            if role=='bottle_printer':
                self.printer_options(click,clicks,iid,m,data,cash)
            if (role=='fountain' and whole_number(m.get('cash_stored')) and m['cash_stored']>0 and
                    unique(m.get('controls',[]),lambda r:r.get('available') is True)):
                before=self.read('shop.ledger'); money=m['cash_stored']
                if before.get('actual_cash')==cash and before.get('cash_reconciled') is True:
                    def collected(iid=iid,money=money,before=before):
                        ledger=self.read('shop.ledger')
                        if (spending(ledger,'vending_collected_income',money,cash+money,before) and
                                self.machine(iid,'fountain').get('cash_stored')==0 and
                                newer_payment(ledger,before,'vending_collections',lambda r:r.get('item_id')==iid and r.get('collected')==money)):
                            return {'collected':money,'cash_before':cash,'cash_after':cash+money,'stored_cash_after':0}
                    add('collect_fountain','收取已售水余额（不是再次卖水）','vending.collect',{'item_id':iid},collected,data|{'collectable':money})
        public['devices']=machines
        visible_power=[]
        for iid,item in visible.items():
            if iid not in owned or not item.get('observation',{}).get('token'):
                continue
            if item['label']=='能量阵列' or '能量电池' in item['label'] or item['label']=='电流转换器':
                query=self.read('power.inspect',item_args(item))
                visible_power.append({'item_ref':ref(item),'item':item['label'],**{k:query[k] for k in (
                    'energy_kj','capacity_kj','on','credits_per_kj','blackout','night_service_active') if k in query},
                    **({'native_adjacent_items':[{'item_ref':aliases[a['item_id']],
                         'chargeable':bool(a.get('has_rechargeable_machine_slot') or a.get('power_source'))}
                        for a in query['adjacent_items'] if a.get('item_id') in aliases]} if 'adjacent_items' in query else {})})
            if item['label']=='电流转换器':
                button=action_for(clicks,item,'item_inspect')
                if not button:
                    continue
                p=query; on=p.get('on')
                if type(on) is not bool:
                    continue
                def toggled(iid=iid,on=on):
                    now=self.read('power.inspect',{'item_id':iid})
                    if now.get('on') is (not on) and self.trade()['cash']==cash:
                        return {'converter_on':not on,'cash':cash}
                add('toggle_converter',('关闭' if on else '开启')+'电流转换器','items.toggle',item_args(item),toggled,
                    {'item_ref':ref(item),'on_before':on,'credits_per_kj':p.get('credits_per_kj'),
                     'blackout':p.get('blackout'),'night_service_active':p.get('night_service_active')})
        if visible_power:
            public['visible_power']=visible_power
        self.supply_boxes(add,clicks,visible,owned,ref,cash)

    def device_moves(self, add, trade, ref, visible, owned, containers, data, *, details=None):
        if self.preflight_kind not in (None,'load_device','unload_device'):
            return
        stock=trade['containers'].get('stock'); cash=trade['cash']
        if not stock:
            return
        slots=[s for s in containers if s.get('content_complete') is True and s.get('action_exposed') is True]
        for slot in slots:
            cid=slot['container_id']; role=slot['role']; members=slot['members']
            if role not in {'power','module','modules','container','water_container','output','base_water','hq_water','pure_water'} | CHARGER_SLOTS:
                continue
            # Scope candidates to the physically open stock and exact machine parts. No static quality approval.
            rows=[r for r in visible.values() if r['item_id'] in owned and r.get('observation',{}).get('token') and r.get('count')==1 and
                  (r['item_id'] in members or r.get('container_id')==stock and role!='output' and (
                      role=='power' and ('能量电池' in r['label'] or r['label']=='电流转换器') or
                      role in CHARGER_SLOTS and '能量电池' in r['label'] or
                      role in ('module','modules') and any(x in r['label'] for x in ('滤','紫外线','模块','模组')) or
                      role in ('container','water_container','base_water','hq_water','pure_water') and any(x in r['label'] for x in ('水','瓶','壶','桶','量筒'))))]
            for item in rows:
                iid=item['item_id']; unload=iid in members; dest=stock if unload else cid
                if self.preflight_kind not in (None,'unload_device' if unload else 'load_device'):
                    continue
                args=item_args(item)|{'count':1,'container_id':dest}
                admission=self.read('storage.accepts',{'item_id':iid,'count':1,'container_id':dest})
                if (admission.get('item_id')!=iid or admission.get('container_id')!=dest or
                        admission.get('native_admission') is not True or admission.get('placement_available') is not True):
                    continue
                try:
                    preview=self.read('items.move.preview',args)
                except Review as error:
                    if str(error)=='cannot_read:items.move.preview':
                        continue  # pure query; closed/covered, no write was sent
                    raise
                if (preview.get('available') is not True or preview.get('item_id')!=iid or
                        preview.get('container_id')!=dest or preview.get('count')!=1 or preview.get('stack_target_id') is not None):
                    continue
                extra=data|{'slot_role':role,'item_ref':ref(item),'item':item['label'],'native_slot_admission':True}
                if '能量电池' in item['label'] or item['label']=='电流转换器':
                    p=self.read('power.inspect',item_args(item))
                    extra.update({k:p[k] for k in ('energy_kj','capacity_kj','on','credits_per_kj','night_service_active') if k in p})
                elif role in ('container','water_container','base_water','hq_water','pure_water','output'):
                    detail=self.detail_for_projection(item_args(item),details)
                    readings=optional_parse(volume,detail.get('text'))
                    if readings:
                        extra.update(volume_ml=readings[0],capacity_ml=readings[1])
                        sample=read_item_water_memory(detail,iid,item_args(item)['item_token'])
                        if sample.get('available') is True:
                            extra['same_batch_tested']=sample.get('evidence',{}).get('tested')
                def relocated(iid=iid,dest=dest,item_reference=ref(item)):
                    if (any(v['item_id']==iid and v.get('container_id')==dest and v.get('count')==1
                            for v in self.state('stored_items')['data']) and self.trade()['cash']==cash):
                        return {'item_ref':item_reference,'cash':cash,'exact_instance_relocated':True}
                add('unload_device' if unload else 'load_device',('取回仓库：' if unload else '装入 '+role+'：')+item['label'],
                    'items.move',args,relocated,extra)

    def printer_options(self, click, clicks, iid, machine, data, cash):
        outputs=[s for s in machine.get('containers',[]) if s['role']=='output' and s.get('content_complete') is True]
        source=machine.get('power_source') or {}
        if len(outputs)!=1 or outputs[0]['members'] or not source.get('item_id'):
            return
        energy=source.get('energy_kj'); converter=source.get('on') is True
        if not (whole_number(energy) and energy>0 or converter and source.get('night_service_active') is True and source.get('blackout') is False):
            return
        cid=outputs[0]['container_id']
        before=self.read('shop.ledger') if converter else None
        if converter and not (before.get('cash_reconciled') is True and before.get('actual_cash')==cash):
            return
        for control in machine.get('controls',[]):
            text=control.get('text','')
            if control.get('available') is not True or control.get('disabled') is not False or control.get('requires_hold') is not False or '瓶' not in text:
                continue
            row=unique(clicks,lambda a:a['id']==control['action_id'] and a['id'].startswith('machine_button:'))
            if not row:
                continue
            def produced():
                now=self.machine(iid,'bottle_printer')
                out=unique(now.get('containers',[]),lambda s:s['container_id']==cid and s.get('content_complete') is True)
                if not out or len(out['members'])!=1:
                    return
                created=out['members'][0]
                r=unique(self.state('stored_items')['data'],lambda s:s['item_id']==created and s.get('container_id')==cid)
                current=self.trade()['cash']; power=now.get('power_source') or {}; after=power.get('energy_kj')
                if not r or r.get('count')!=1 or '瓶' not in r['label'] or power.get('item_id')!=source['item_id']:
                    return
                v=optional_parse(volume,self.native_detail({'item_id':created}).get('text'))
                if not v or v[0]!=0:
                    return
                if converter:
                    paid=cash-current
                    if paid<=0 or not spending(self.read('shop.ledger'),'daytime_converter_cost',paid,current,before):
                        return
                    used=None
                elif current==cash and whole_number(after) and after<energy:
                    paid=0; used=energy-after
                else:
                    return
                return {'product':r['label'],'product_ref':self.item_reference(r),'capacity_ml':v[1],
                        'energy_used_kj':used,'converter_cash_paid':paid,'cash_after':current}
            click('print_bottle',text,row,produced,data|{'native_button':text,'energy_kj':energy,'converter':converter},rebind=True)

    def contact_card_window(self):
        by_window={}
        for r in self.state('texts')['data']:
            wid=r.get('window_id')
            if wid and r.get('source')=='currently_rendered_text':
                by_window.setdefault(wid,set()).add(r.get('text','').strip())
        card=unique(list(by_window),lambda wid:{'乔·王尔德','随时为您效劳。'} <= by_window[wid])
        return card

    def supply_boxes(self, add, clicks, visible, owned, ref, cash, *, phone_open=False):
        def window_for(iid):
            return any(w.get('open') is True and iid in w.get('owner_item_ids',[])
                       for w in self.state('windows')['data']['entries'])
        for row in visible.values():
            iid=row['item_id']; label=row['label']
            if iid not in owned or label!='档案箱' or not action_for(clicks,row,'item_open'):
                continue
            # Do not send a machine inspection to a normal box.
            want=not window_for(iid)
            def toggled(iid=iid,want=want):
                if window_for(iid) is want and self.trade()['cash']==cash:
                    return {'supply_box_open':want,'cash':cash}
            add('open_supply_box' if want else 'close_supply_box',('打开' if want else '关闭')+label,
                'storage.open',item_args(row)|{'open':want},toggled,{'item_ref':ref(row),'item':label})
        if not (phone_open or any(r['id'].startswith('phone:') for r in clicks)) or self.card_binding and self.contact_card_window():
            return
        cards=[row for row in visible.values() if row['item_id'] in owned and row['label']=='名片（乔·王尔德）' and
               action_for(clicks,row,'item_activate')]
        if not cards or self.contact_card_window():
            return
        for row in cards:
            def opened():
                if self.contact_card_window() and self.trade()['cash']==cash:
                    return {'native_card_visible':True,'cash':cash}
            add('open_contact_card','阅读乔·王尔德原版名片','items.activate',item_args(row),opened,{'item_ref':ref(row)})


    def network_options(self, public, add, click, clicks, cash, *, can_start):
        if self.preflight_kind not in (None,*NETWORK_ACTIONS,*EQUIPMENT_ACTIONS):
            return False
        browse=unique(clicks,lambda r:r['id'].startswith('button:') and r['label']=='[浏览王尔德的服务]')
        if browse:
            def browsed():
                if self.read('network.inspect').get('available') is True and self.trade()['cash']==cash:
                    return {'network_open':True,'cash':cash}
            click('network_browse',browse['label'],browse,browsed,rebind=True)
            return True
        net=self.read('network.inspect')
        phone=net.get('phone',{}); quote=net.get('quote') or {}; selected=net.get('selected',{})
        if net.get('available') is True:
            tab=net.get('tab_index'); favor=net.get('favor')
            public['network']={k:net[k] for k in ('tab_index','tabs','upgrades','selected','cash','favor') if k in net}
            def now():
                return self.read('network.inspect')
            def closed():
                if now().get('available') is False and self.trade()['cash']==cash:
                    return {'network_open':False,'cash':cash}
            add('network_close','关闭人脉菜单（不付款）','network.close',{},closed)
            for entry in net.get('tabs',[]):
                idx=entry.get('index')
                if not whole_number(idx) or idx==tab:
                    continue
                def switched(idx=idx):
                    if now().get('tab_index')==idx and self.trade()['cash']==cash:
                        return {'tab_index':idx,'cash':cash}
                add('network_tab','查看人脉类别：'+entry['label'],'network.tab',{'index':idx},switched,{'tab_index':idx})
            for entry in net.get('upgrades',[]):
                uid=entry['upgrade_id']; qid=net.get('quote_id')
                public_entry={k:entry.get(k) for k in ('title','upgrade_id','cost','prerequisites_met','ready','unlocked','cooldown_remaining')}
                price=entry.get('cost')
                if not (qid and quote.get('upgrade_id')==uid and selected.get('upgrade_id')==uid):
                    def quoted(uid=uid,price=price):
                        checked=now()
                        if (checked.get('selected',{}).get('upgrade_id')==uid and checked.get('quote_id') and
                                (checked.get('quote') or {}).get('cost')==price and checked.get('cash')==cash and checked.get('favor')==favor):
                            return {'upgrade_id':uid,'quote_ready':True,'cash':cash}
                    add('network_select','查看人脉详情及当前报价（不付款）：'+entry['title'],
                        'network.select',{'upgrade_id':uid},quoted,public_entry)
                    continue
                if (net.get('cash')!=cash or quote.get('cash')!=cash or quote.get('favor')!=favor or quote.get('cost')!=price or
                        not whole_number(price) or not whole_number(favor) or selected.get('can_purchase') is not True or
                        any(entry.get(k) is not True or quote.get(k) is not True for k in ('prerequisites_met','ready')) or
                        entry.get('unlocked') is not False or quote.get('unlocked') is not False or price>cash+favor):
                    continue
                paid=max(0,price-favor); favor_paid=min(favor,price); prev=self.read('shop.ledger')
                if not spending(prev,'network_cash_cost',0,cash,prev):
                    continue
                def purchased(uid=uid,paid=paid,favor_paid=favor_paid,prev=prev,qid=qid):
                    l=self.read('shop.ledger'); after=now()
                    if (spending(l,'network_cash_cost',paid,cash-paid,prev) and
                        newer_payment(l,prev,'network_payments',lambda p:p.get('quote_id')==qid and p.get('upgrade_id')==uid and
                            p.get('cash_spent')==paid and p.get('favor_spent')==favor_paid and p.get('verified') is True and
                            p.get('official_unlock_event_observed') is True and (p.get('unlocked') is True or p.get('cooldown_remaining',0)>0)) and
                        (after.get('available') is False or after.get('favor')==favor-favor_paid)):
                        return {'upgrade_id':uid,'cash_paid':paid,'favor_paid':favor_paid,'cash_after':cash-paid,'official_unlock_verified':True}
                add('network_purchase','确认原版人脉付款：'+entry['title'],'network.purchase',{'upgrade_id':uid,'quote_id':qid},purchased,
                    public_entry|{'cash_paid':paid,'favor_paid':favor_paid})
            return True
        public['phone']={'open':phone.get('open'),'status':phone.get('status_text'),'number_display':phone.get('number_display'),
                         'contacts':[{'title':r['title'],'number':r['number'],'status':r.get('status')} for r in phone.get('contacts',[])]}
        if getattr(self,'contact_call_pending',False):
            advance=unique(clicks,lambda r:r['id'].startswith('advance:'))
            if advance:
                def advanced():
                    current=self.state('actions')['data']
                    if self.trade()['cash']==cash and (not any(r['id']==advance['id'] for r in current) or any(
                            r['label']=='[浏览王尔德的服务]' for r in current)):
                        return {'native_phone_dialogue_progressed':True,'cash':cash}
                click('advance_network_dialogue',advance['label'],advance,advanced)
            elif can_start and phone.get('open') is True and PHONE_IDLE.fullmatch((phone.get('status_text') or '').strip()):
                def cancelled():
                    if self.read('network.inspect').get('phone',{}).get('open') is False and self.trade()['cash']==cash:
                        return {'phone_open':False,'cash':cash}
                add('close_phone','关闭已回到待机的电话','network.phone',{'open':False},cancelled)
            return True
        if phone.get('open') is True:
            idle=(self.phone_session or bool(PHONE_IDLE.fullmatch((phone.get('status_text') or '').strip())))
            if can_start and idle:
                have={r['number'] for r in phone.get('contacts',[]) if r.get('number')==8376}
                if not have and not (self.card_binding and self.contact_card_window()):
                    visible={r['item_id']:r for r in self.state('items')['data']}
                    # Actual owned contact relations, never a number merely mentioned by a guest.
                    stored=self.state('stored_items')['data']
                    dossier_ids={r['item_id'] for r in stored if r['label']=='档案箱'}
                    owned_slots={r['container_id'] for r in self.state('stored_containers')['data']
                                 if set(r.get('owner_item_ids',[])) & dossier_ids}
                    local={r['item_id']:r for r in stored if r['item_id'] in dossier_ids or r.get('container_id') in owned_slots}
                    self.supply_boxes(add,clicks,visible,local,self.item_reference,cash,phone_open=True)
                for number in sorted(have|({8376} if self.card_binding else set())):
                    contact=unique(phone.get('contacts',[]),lambda r:r['number']==number)
                    args={'number':number}
                    if number==8376 and self.card_binding and self.contact_card_window():
                        iid=self.card_binding
                        item=next((r for r in self.state('items')['data'] if r['item_id']==iid and r.get('observation',{}).get('token')),None)
                        if item:
                            args|={'card_'+k:v for k,v in item_args(item).items()}
                    if not contact and 'card_item_id' not in args:
                        continue
                    def called(number=number):
                        after=self.read('network.inspect'); p=after.get('phone',{})
                        if self.trade()['cash']==cash and (after.get('available') is True or
                                (p.get('status_text')!=phone.get('status_text') or p.get('number_display')!=phone.get('number_display'))):
                            return {'dialled':number,'cash':cash,'call_effect':'native_phone_display_changed_not_purchase'}
                    add('dial_contact','电话联系：'+(contact['title'] if contact else '乔·王尔德（已打开原版名片）'),
                        'network.dial',args,called,{'number':number})
            if can_start and not getattr(self,'contact_call_pending',False):
                def closed():
                    if self.read('network.inspect').get('phone',{}).get('open') is False and self.trade()['cash']==cash:
                        return {'phone_open':False,'cash':cash}
                add('close_phone','关闭电话','network.phone',{'open':False},closed)
            return True
        visible_phone=any(r['id'].startswith('phone:') for r in clicks)
        confirmed_card=self.card_binding and self.contact_card_window()
        # The fixed original phone API can also determine reachability itself. The named
        # contact already in owned storage supplies context even if the world raycast action
        # is omitted by an overlay. A verified native pre-callback refusal disables this path for the day.
        card_owned=False
        if can_start and not (visible_phone or confirmed_card) and public.get('day')!=self.phone_unavailable_day:
            card_owned=any(r['label']=='名片（乔·王尔德）' and r.get('source')=='live_owned_native_storage_graph'
                           for r in self.state('stored_items')['data'])
        if can_start and (visible_phone or confirmed_card or card_owned):
            def opened():
                if self.read('network.inspect').get('phone',{}).get('open') is True and self.trade()['cash']==cash:
                    return {'phone_open':True,'cash':cash}
            add('open_phone','打开店内电话','network.phone',{'open':True},opened,
                {'entry_evidence':'native_world_control' if visible_phone else 'owned_native_contact_card'})
        return False

    def finance_choice(self, click, row, business, t):
        label=row['label']; match=FINANCE_CHOICE.fullmatch(re.sub(r'<[^>]+>', '', label).replace('\ue000',''))
        if not match:
            # Never let a malformed or changed price/button quietly fall back to a generic dialogue write.
            return any(term in label for term in ('支付租金','买下店铺'))
        verb,value=match.groups(); price=int(value.replace(',',''))
        rent_payment=verb=='支付租金'; kind='pay_rent' if rent_payment else 'buy_property'
        if not t.get('customer_id') or '房东' not in (t.get('customer_name') or '') or not t.get('arrived') or not t.get('greeting_started'):
            return True
        if self.preflight_kind not in (None,kind):
            return True
        cash=t['cash']; o=business.get('obligations',{}); r=o.get('rent',{})
        expected=r.get('current_total') if rent_payment and r.get('active') is True else o.get('property_buy_price') if not rent_payment else None
        if not 0<price<=cash or price!=expected or o.get('property_paid') is not False or o.get('paying_mortgage') is not False:
            return True
        key,mode=('rent_cost','rent_payment') if rent_payment else ('property_purchase_cost','property_purchase')
        before=self.read('shop.ledger')
        if not spending(before,key,0,cash,before):
            return True
        day=before.get('current_day')
        def paid():
            l=self.read('shop.ledger'); new=self.state('finance',True)['data']
            if (new.get('cash')!=cash-price or l.get('current_day')!=day or not spending(l,key,price,cash-price,before) or
                not newer_payment(l,before,'transactions',lambda p:p.get('mode')==mode and p.get('verified') is True and
                    p.get('day')==day and p.get('price')==price and p.get('cash_before')==cash and p.get('cash_after')==cash-price)):
                return
            b=self.read('business.inspect'); current_rent=b.get('obligations',{}).get('rent',{})
            if rent_payment:
                if current_rent.get('arrears')!=0 or current_rent.get('calendar_notice_counter')!=7 or new.get('property_paid') is not False:
                    return
                return {'day':day,'cash_before':cash,'cash_after':cash-price,'rent_paid':price,'arrears_after':0}
            ending=b.get('ending',{})
            if (new.get('property_paid') is True and new.get('mortgage_active') is False and current_rent.get('active') is False and
                    ending.get('visible') is True and ending.get('id')=='buyout'):
                return {'day':day,'cash_before':cash,'cash_after':cash-price,'property_paid':True,'property_cost':price,'ending_id':'buyout'}
        click(kind,label,row,paid,{'price':price,'payee':t['customer_name'],'obligation_day':day},rebind=True)
        return True

    def night_devices(self, refs=None):
        """No overnight write: snapshot original accessories/energy before and after sleep."""
        stored=self.state('stored_items')['data']
        if refs is None:
            refs={r['item_id']:MACHINES[r['label']] for r in stored if MACHINES.get(r['label']) in
                  ('purifier','collector','fountain','charger')}
        by_id={r['item_id']:r for r in stored}; result={}
        for iid,role in refs.items():
            if iid not in by_id:
                continue  # possibly moved or stolen; not a production effect
            m=self.machine(iid,role)
            if m.get('item_id')!=iid:
                continue
            src=m.get('power_source') or {}; slots={}; readings={}; batteries={}
            for s in m.get('containers',[]):
                if s.get('content_complete') is not True or s['role'] not in {'water_container','container','base_water','hq_water','pure_water'} | CHARGER_SLOTS:
                    continue
                slots.setdefault(s['role'],[]).extend(s['members'])
                for member in s['members']:
                    if s['role'] in CHARGER_SLOTS:
                        batteries[member]=self.read('power.inspect',{'item_id':member}).get('energy_kj')
                    elif member in by_id and by_id[member].get('action_exposed') is True:
                        v=optional_parse(volume,self.native_detail({'item_id':member}).get('text'))
                        if v:
                            readings[member]=v[0]
            result[iid]={'role':role,'label':by_id[iid]['label'],'energy_kj':src.get('energy_kj'),
                         'source_id':src.get('item_id'),'cash_stored':m.get('cash_stored'),
                         'slots':slots,'ml':readings,'battery_kj':batteries,
                         'visible_status':m.get('displayed_status',[])}
        return result

    def compare_night_devices(self, previous, current):
        def readings(rows, diff):
            return [{'item_ref':self.item_reference({'item_id':k}),'before':rows[k],'after':diff[k]}
                    for k in rows.keys() & diff.keys() if whole_number(rows[k]) and whole_number(diff[k]) and rows[k]!=diff[k]]
        result=[]
        for iid,a in previous.items():
            b=current.get(iid)
            row={'device_ref':self.item_reference({'item_id':iid}),'role':a['role'],'label':a['label']}
            if not b:
                result.append(row|{'device_seen_after':False})
                continue
            e0,e1=a['energy_kj'],b['energy_kj']
            if a['source_id'] and a['source_id']==b['source_id'] and whole_number(e0) and whole_number(e1):
                row.update(energy_before_kj=e0,energy_after_kj=e1)
            balance,end=a['cash_stored'],b['cash_stored']
            if whole_number(balance) and whole_number(end):
                row.update(stored_cash_before=balance,stored_cash_after=end,stored_cash_delta=end-balance)
            refs=lambda slots: sorted({self.item_reference({'item_id':k}) for role,ids in slots.items() if role not in CHARGER_SLOTS for k in ids})
            row.update(water_volume_changes=readings(a['ml'],b['ml']),battery_changes=readings(a['battery_kj'],b['battery_kj']),
                       water_items_before=refs(a['slots']),water_items_after=refs(b['slots']),
                       native_status_after=b.get('visible_status',[]),
                       water_slot_members_unchanged=a['slots']==b['slots'])
            result.append(row)
        return result
