import test from 'node:test'
import assert from 'node:assert/strict'
import { mkdtempSync, readFileSync, rmSync } from 'node:fs'
import { join } from 'node:path'
import { tmpdir } from 'node:os'
import { createServer } from 'node:http'
import vm from 'node:vm'
import { createService, panelHandler, promptContext,gameGuidePrompt,toolDefinitions } from '../integrations/dsh/legacy/src/index.js'
import { DatabaseSync } from 'node:sqlite'
import { Store,DEFAULT,GAME_GUIDE_LIMIT } from '../integrations/dsh/legacy/src/store.js'

const config=(base=0)=>({base,goal:'跨会话保租、核验账本',notes:'向原版找报价',playbook:'先补试纸再扩产'})
const identity={session_id:'s1',slot_id:42,run_id:'game'}
const evidence={live:{available:true,identity,run:{day_counter:3}},rule_plan:{cash:600,status:'water_route_review'},
  rules:[{id:'WATER-02'}],sources:[{id:'wiki:30-44',excerpt:'水商可离线读攻略'}],knowledge_status:'retrieved'}
const unavailable={...evidence,live:{available:false,reason:'bridge_offline'},rule_plan:{status:'paused'}}
const descriptor={intent:'handoff',facts:'现金 600，暂未核实瓶量',alternatives:'先盘点，不先购买以保护租金',
  decision:'核对同一存档的试纸和自有空瓶',verification:'原版两个库存视图一致',source_ids:['wiki:30-44','WATER-02']}
const session=id=>({agent:{session:{id}}})
const fixture=(t,backend=async(r)=>({ok:true,data:r.op==='round'?structuredClone(evidence):r.op==='lookup'?{sources:[{id:'lookup:1-2',excerpt:'新查资料'}]}:{bridge:{online:false}}}))=>{
  const root=mkdtempSync(join(tmpdir(),'dsh-pawnshop-')), p=join(root,'db.sqlite')
  const service=createService({env:{DSH_HOME:root,PAWNSHOP_DSH_DATA:p},backend,allowLegacyFixture:true})
  t.after(()=>{service.dispose();rmSync(root,{recursive:true,force:true})})
  const defs=toolDefinitions(service)
  const f=async(name,args={},s='dsh1')=>JSON.parse(await defs.find(d=>d.name==='pawnshop_'+name).execute(args,session(s)))
  return {service,defs,f,p}
}

test('versioned revisions persist without mutating prior round input',async(t)=>{
  const {service,f,p}=fixture(t)
  const fresh=promptContext(service,session('dsh1'))
  assert.match(gameGuidePrompt(service,session('dsh1')),/operator:game-guide/)
  assert.doesNotMatch(fresh,/游戏总纲与操作提示词/)
  assert.match(fresh,/"previous_round":null/)
  assert.equal(promptContext(service,{}),'')
  const first=await f('round',{topic:'shift'})
  assert.equal(first.operator_strategy.game_guide,undefined)
  const guide='# 自定义总纲\n\n## 冷载验收\n- 验证房契与下一期租金。'
  const published=service.db.publish({...config(),game_guide:guide})
  assert.equal(published.revision,1)
  assert.equal(service.db.publish({...config(1),game_guide:guide}).revision,1)
  assert.equal(service.db.publish(config(1)).game_guide,guide)
  assert.throws(()=>service.db.publish({...config(1),game_guide:''}),/invalid_text/)
  assert.throws(()=>service.db.publish({...config(1),game_guide:'水'.repeat(GAME_GUIDE_LIMIT+1)}),/invalid_text/)
  assert.throws(()=>service.db.publish(config()),/revision_conflict/)
  assert.equal(service.db.versions().at(-1).revision,0)
  const reopened=new Store(p);assert.equal(reopened.latest().goal,config().goal);assert.equal(reopened.latest().game_guide,guide);reopened.close()
  assert.equal(service.db.detail(first.round_id).input.operator_strategy.revision,0)
  assert.match(promptContext(service,session('dsh1')), /跨会话保租/)
  assert.equal(service.db.detail(first.round_id).input.operator_strategy.game_guide,DEFAULT.game_guide)
  assert.doesNotMatch(gameGuidePrompt(service,session('dsh2')),/冷载验收/)
  assert.equal((await f('lookup',{kind:'section',query:'operator:game-guide'})).data.sources[0].body,guide)
  assert.doesNotMatch(promptContext(service,session('dsh2')),/自定义总纲/)
  assert.doesNotMatch(promptContext(service,session('dsh2')),new RegExp(first.round_id))
  const second=await f('round',{topic:'night'})
  const rollback=service.db.versions().at(-1)
  assert.equal(service.db.publish({...config(1),game_guide:rollback.game_guide}).revision,2)
  assert.equal(service.db.detail(second.round_id).input.operator_strategy.game_guide,guide)
})

test('pre-guide SQLite migrates in place without changing existing revisions or historical rounds',t=>{
  const root=mkdtempSync(join(tmpdir(),'dsh-pawnshop-legacy-')), path=join(root,'strategy.sqlite3')
  const legacy=new DatabaseSync(path)
  legacy.exec(`CREATE TABLE revisions(revision INTEGER PRIMARY KEY, created TEXT, goal TEXT, playbook TEXT, notes TEXT);
    INSERT INTO revisions VALUES (8,'old-date','legacy-goal','legacy-playbook','legacy-notes');
    CREATE TABLE rounds(id TEXT PRIMARY KEY, session TEXT, created TEXT, revision INTEGER, topic TEXT, input TEXT, report TEXT);`)
  legacy.prepare('INSERT INTO rounds VALUES(?,?,?,?,?,?,?)').run('old','session','old-date',8,'shift',
    JSON.stringify({operator_strategy:{revision:8,goal:'legacy-goal'}}),null)
  legacy.close()
  const store=new Store(path)
  t.after(()=>{store.close();rmSync(root,{recursive:true,force:true})})
  const migrated=store.latest()
  assert.equal(migrated.revision,8);assert.equal(migrated.goal,'legacy-goal');assert.equal(migrated.notes,'legacy-notes')
  assert.equal(migrated.game_guide,DEFAULT.game_guide)
  assert.equal(store.detail('old').input.operator_strategy.game_guide,undefined)
  const edited=store.publish({base:8,goal:migrated.goal,playbook:migrated.playbook,notes:migrated.notes,game_guide:'新版游戏说明'})
  assert.equal(edited.revision,9);assert.equal(store.versions().find(v=>v.revision===8).game_guide,DEFAULT.game_guide)
})

test('public decisions, source allowlist and scoped long-term note workflow',async(t)=>{
  const {service,f,defs}=fixture(t)
  assert.deepEqual(defs.map(t=>t.name),['pawnshop_keeper_state','pawnshop_keeper_execute','pawnshop_doctor','pawnshop_round','pawnshop_bridge_read','pawnshop_lookup','pawnshop_report','pawnshop_update_notes'])
  const round=defs.find(d=>d.name==='pawnshop_round')
  assert.equal(round.parameters.properties.topic.enum.length,5)
  assert.deepEqual(round.parameters.required,['topic'])
  const {round_id}=await f('round',{topic:'trade'})
  const looked=await f('lookup',{kind:'search',query:'顾客',round_id})
  assert.equal(looked.data.sources[0].id,'lookup:1-2')
  assert.equal((await f('report',{round_id,...descriptor,source_ids:['fake']})).error,'unknown_evidence_id')
  const good={round_id,...descriptor,source_ids:[...descriptor.source_ids,'lookup:1-2']}
  assert.equal((await f('report',good,'dsh2')).error,'round_not_current')
  const report=await f('report',good)
  assert.equal(report.execution,'not_dispatched')
  assert.equal(report.advisory_only,true)
  assert.equal((await f('report',good)).error,'round_already_reported')
  assert.equal((await f('lookup',{kind:'search',round_id})).error,'round_not_current')
  const note=await f('update_notes',{round_id,kind:'goal',note:'跑完整第二租期'})
  assert.equal(note.unverified_memory,true)
  assert.equal((await f('update_notes',{round_id,kind:'todo',note:'错误会话'},'dsh2')).ok,false)
  const next=await f('round',{topic:'night'})
  assert.match(promptContext(service,session('dsh1')),/第二租期/)
  assert.equal(next.dsh_memory[0].body,'跑完整第二租期')
  assert.equal(next.recent_advice_same_run[0].id,round_id)
  assert.equal(service.db.prior('dsh1',{...identity,slot_id:43}).length,0)
  assert.equal((await f('report',good)).error,'round_not_current')
})

test('targeted bridge reads are read-only and bind only to their open, matching round',async(t)=>{
  const inputs=[]
  const {service,f}=fixture(t,async r=>{
    inputs.push(r)
    if(r.op==='round')return {ok:true,data:structuredClone(evidence)}
    if(r.resource==='capabilities')return {ok:true,data:{available:false,operation:'capabilities.list'}}
    return {ok:true,data:{resource:r.resource,available:true,operation:'trade.inspect',args:{},identity,
      day:r.resource==='trade'?3:4,data:{customer_id:'customer-a',cash:600}}}
  })
  const {round_id}=await f('round',{topic:'trade'})
  assert.equal((await f('bridge_read',{resource:'action.execute'})).error,'invalid_bridge_resource')
  assert.equal((await f('bridge_read',{resource:'trade',operation:'trade.sell'})).error,'invalid_tool_arguments')
  assert.equal((await f('bridge_read',{resource:'heartbeat',round_id})).error,'invalid_bridge_round')
  assert.equal((await f('bridge_read',{resource:'trade',round_id},'dsh2')).error,'round_not_current')
  assert.equal((await f('bridge_read',{resource:'capabilities'})).data.operation,'capabilities.list')
  assert.equal((await f('bridge_read',{resource:'shop',round_id})).error,'bridge_round_scope_changed')
  const read=await f('bridge_read',{resource:'trade',round_id})
  assert.deepEqual(inputs.at(-1),{op:'bridge_read',resource:'trade',expected:{identity,day:3}})
  assert.equal(read.ok,true);assert.match(read.data.id,/^bridge:/);assert.equal(read.data.operation,'trade.inspect')
  assert.deepEqual(service.db.detail(round_id).input.bridge_reads,[read.data])
  assert.equal((await f('report',{...descriptor,round_id,source_ids:[read.data.id]})).ok,true)
  assert.equal((await f('bridge_read',{resource:'trade',round_id})).error,'round_not_current')
})

test('offline retains knowledge but rejects operational handoff',async(t)=>{
  const {f}=fixture(t,async()=>({ok:true,data:structuredClone(unavailable)}))
  const {round_id,game}=await f('round',{topic:'shift'})
  assert.equal(game.sources.length,1)
  assert.equal((await f('bridge_read',{resource:'trade',round_id})).error,'no_live_evidence_for_bridge_read')
  assert.equal((await f('report',{round_id,...descriptor})).error,'no_live_evidence_for_handoff')
  assert.equal((await f('report',{round_id,...descriptor,intent:'pause'})).ok,true)
})

test('console is loopback only: same origin plus token for local writes',async(t)=>{
  const {service,f}=fixture(t)
  const {round_id}=await f('round',{topic:'restock'})
  const server=createServer(panelHandler(service))
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve))
  t.after(()=>new Promise(resolve=>server.close(resolve)))
  const base=`http://127.0.0.1:${server.address().port}`, url=base+'/pawnshop-console/api'
  const r=await fetch(url);const s=await r.json()
  assert.equal(r.status,200);assert.equal(s.rounds[0].id,round_id)
  assert.equal((await fetch(url+'?round='+round_id)).status,200)
  const bridgeGuide=await (await fetch(url+'?bridge_guide=1')).json()
  assert.match(bridgeGuide.body,/pawnshop_bridge_read/)
  assert.match(bridgeGuide.body,/trade\.buy/)
  assert.equal((await fetch(url+'?round='+encodeURIComponent('../../x'))).status,400)
  assert.equal(s.game_guide_limit,GAME_GUIDE_LIMIT)
  assert.equal(s.strategy.game_guide,DEFAULT.game_guide)
  const fullGuide='水'.repeat(GAME_GUIDE_LIMIT)
  const body=JSON.stringify({...config(),game_guide:fullGuide,playbook:'法'.repeat(8000)})
  assert(Buffer.byteLength(body,'utf8')>65536)
  for(const headers of [{'Origin':'https://other.test','X-Pawnshop-Token':s.edit_token},{'Origin':base}]){
    assert.equal((await fetch(url,{method:'POST',headers:{'Content-Type':'application/json',...headers},body})).status,403)
  }
  const post=()=>fetch(url,{method:'POST',headers:{'Content-Type':'application/json','Origin':base,'X-Pawnshop-Token':s.edit_token},body})
  const updated=await post()
  assert.equal(updated.status,201)
  assert.equal((await updated.json()).strategy.game_guide,fullGuide)
  assert.equal((await post()).status,409)
  assert.equal((await (await fetch(url+'?versions=1')).json()).versions[0].revision,1)
})

test('console opens only the requested water rule as read-only knowledge',async(t)=>{
  const requests=[]
  const {service}=fixture(t,async req=>{
    requests.push(req)
    return {ok:true,data:{sources:[{id:req.query,kind:'rule',title:'测试规则'}]}}
  })
  const server=createServer(panelHandler(service))
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve))
  t.after(()=>new Promise(resolve=>server.close(resolve)))
  const url=`http://127.0.0.1:${server.address().port}/pawnshop-console/api?rule=`
  const good=await fetch(url+'water:small-night')
  assert.equal(good.status,200)
  assert.equal((await good.json()).card.id,'water:small-night')
  assert.equal((await fetch(url+'../../not-a-rule')).status,400)
  assert.deepEqual(requests,[{op:'lookup',kind:'section',topic:'shift',query:'water:small-night'}])
})

test('DSH web client registers actual sidebar slots',()=>{
  const file=readFileSync(new URL('../integrations/dsh/legacy/client/index.js',import.meta.url),'utf8')
  let spec,tab;const names=[]
  vm.runInNewContext(file,{window:{__ModuleLoader__:{load:v=>spec=v}}})
  assert.equal(spec.id,'dsh-probably-stolen')
  const client=spec.factory(()=>({createElement:()=>null}))
  const scoped={effect:cb=>cb(),sidebarRightTabs:{register:r=>{tab=r}},slots:{inject:(_n,cb)=>cb(),register:({name})=>names.push(name)}}
  client.apply({inject:(_k,fn)=>fn(scoped)})
  assert.equal(tab.guide[0].title(),'深空当铺控制台')
  assert.equal(names.join(), 'sidebar.right.pane.tab,sidebar.right.pane.tab.title')
})


test('armed console starts exactly one latest day; local clicks do not expose raw plan IDs',async(t)=>{
  const events=[]
  let day=3,didFinish
  const {service,f}=fixture(t,async req=>{
    events.push(req)
    if(req.op==='keeper_state')return {ok:true,data:{status:'ready',identity,next_day:day,day_plan_id:String(day).repeat(32)}}
    if(req.op==='keeper_operator_day')return new Promise(res=>{didFinish=res})
    if(req.op==='keeper_stop')return {ok:true,data:{status:'stopped'}}
    return {ok:true,data:{}}
  })
  const server=createServer(panelHandler(service))
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve))
  t.after(()=>new Promise(resolve=>server.close(resolve)))
  const origin=`http://127.0.0.1:${server.address().port}`, url=origin+'/pawnshop-console/api'
  const first=await (await fetch(url)).json()
  assert.equal(first.keeper.data.day_plan_id,undefined)
  assert.match(first.operator_start_ref,/^[0-9a-f]{64}$/)
  const post=(ref,token=first.edit_token,pace='watch')=>fetch(url+'?keeper_start=1',{method:'POST',headers:{'Content-Type':'application/json',Origin:origin,'X-Pawnshop-Token':token},body:JSON.stringify({start_ref:ref,pace})})
  assert.equal((await post(first.operator_start_ref,'invalid')).status,403)
  day=4
  assert.equal((await post(first.operator_start_ref)).status,409)
  const beforeEdit=await (await fetch(url)).json()
  const policy={...DEFAULT.operating_policy,basic_per_100ml:6,raw_daily_cap:12}
  assert.throws(()=>service.db.publish({...config(),operating_policy:{...policy,basic_per_100ml:0}}),/invalid_operating_policy/)
  assert.equal(service.db.publish({...config(),operating_policy:policy}).revision,1)
  assert.equal((await post(beforeEdit.operator_start_ref)).status,409)
  const stale=await f('keeper_execute',{day_plan_id:'4'.repeat(32),strategy_revision:0,reason:'不应发送旧策略'})
  assert.equal(stale.ok,false)
  assert.equal((await f('keeper_state')).data.strategy_revision,1)
  assert.deepEqual((await f('keeper_state')).data.operating_policy,policy)
  const fresh=await (await fetch(url)).json()
  assert.equal((await post(fresh.operator_start_ref,first.edit_token,'inject')).status,400)
  const responses=await Promise.all([post(fresh.operator_start_ref),post(fresh.operator_start_ref)])
  assert.deepEqual(responses.map(x=>x.status).sort(),[202,409])
  const stop=await fetch(url+'?keeper_stop=1',{method:'POST',headers:{Origin:origin,'X-Pawnshop-Token':first.edit_token}})
  assert.equal(stop.status,200)
  const sent=events.filter(r=>r.op==='keeper_operator_day');assert.equal(sent.length,1);assert.equal(sent[0].day_plan_id,'4'.repeat(32))
  const active=await (await fetch(url)).json()
  assert.equal(active.operator_start_ref,null)
  assert.equal(active.operator_job.pace,'watch');assert.equal(sent[0].pace,'watch')
  didFinish({ok:true,data:{status:'needs_review',reason:'operator_stopped_check_last_native_receipt'}})
  await new Promise(resolve=>setImmediate(resolve))
  assert.equal((await (await fetch(url)).json()).operator_job.status,'needs_review')
  const tool=await f('keeper_execute',{day_plan_id:'4'.repeat(32),strategy_revision:1,reason:'测试水商模式参数'})
  assert.equal(tool.ok,true)
  assert.deepEqual(events.at(-1).operating_policy,sent[0].operating_policy)
  assert.equal(sent[0].strategy_revision,1)
  assert.deepEqual(sent[0].operating_policy,policy)
  assert.equal(events.filter(r=>r.op==='keeper_execute').length,1)
  assert(events.at(-1).operating_policy.basic_per_100ml>0)
})


test('panel does not report a completed operator day with the previous day result',async(t)=>{
  let held, entered
  const sampled=new Promise(resolve=>{entered=resolve})
  const {service}=fixture(t,async req=>{
    if(req.op==='keeper_state')return new Promise(resolve=>{held=resolve;entered()})
    return {ok:true,data:{}}
  })
  service.operatorJob={id:'job-7',day:7,running:true,status:'queued'}
  const server=createServer(panelHandler(service))
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve))
  t.after(()=>new Promise(resolve=>server.close(resolve)))
  const url=`http://127.0.0.1:${server.address().port}/pawnshop-console/api`
  const old=fetch(url)
  await sampled
  Object.assign(service.operatorJob,{running:false,status:'shift_verified'})
  held({ok:true,data:{status:'running_or_unresolved',identity,next_day:7,last_result:{status:'shift_verified',day_before:6,day_after:7}}})
  const result=await (await old).json()
  assert.equal(result.keeper.data.last_result.day_before,6)
  assert.equal(result.operator_job.running,true)
  assert.equal(result.operator_start_ref,null)
})
