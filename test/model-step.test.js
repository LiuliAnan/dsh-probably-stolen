import assert from 'node:assert/strict'
import { test } from 'node:test'
import { mkdtempSync, rmSync } from 'node:fs'
import { join } from 'node:path'
import { tmpdir } from 'node:os'
import { createServer } from 'node:http'
import { once } from 'node:events'
import { createService, panelHandler, toolDefinitions } from '../integrations/dsh/legacy/src/index.js'
import { MODEL, modelCalls, stepChannel, waterFixture } from '../integrations/dsh/legacy/src/model-step.js'

const tool=(name,id='1',extra={})=>({...MODEL,name,id,turn:1,step:1,multipleWrites:false,...extra})
const read=(c,surface='trade',id='read')=>c.observe(surface,tool('pawnshop_observe',id))
const act=(c,obs,action,id='write',extra={})=>c.act({observation_id:obs.observation_id,action,reason:'当前原版报价符合测试条件'},tool('pawnshop_act',id,extra))
const fixture=(scenario,opts={})=>{
  const rows=[];const c=stepChannel({backend:waterFixture(scenario),journal:r=>rows.push(r),...opts})
  return {c,rows}
}
const takeQuote={type:'quote_buy_one',item:'bottle-750a'}

test('rejects model identity outside the bound DSH session and flags two writes in a single step',()=>{
  const ev={type:'assistant/message',data:{turn:2,step:5,message:{source:{kind:'model',...MODEL},content:[
    {type:'reasoning',text:'not copied'}, {type:'tool-call',id:'m1',name:'pawnshop_act'}, {type:'tool-call',id:'m2',name:'pawnshop_act'}]}}}
  const c=modelCalls(ev)
  assert.equal(c.length,2);assert.equal(c[0].multipleWrites,true)
  assert.deepEqual(Object.keys(c[0]).sort(),['id','model','multipleWrites','name','provider','step','turn'])
  ev.data.message.source.model='different';assert.deepEqual(modelCalls(ev),[])
})

test('unattributed, old and reused observations never dispatch; every verified result has one intent',async()=>{
  let t=500
  const {c,rows}=fixture('affordable',{clock:()=>t,ttlMs:15})
  const a=await read(c); t+=15
  assert.equal((await act(c,a,takeQuote)).code,'refresh_observation_required')
  const b=await read(c)
  assert.equal((await act(c,b,takeQuote,'not-written',{multipleWrites:true})).code,'model_action_not_bound')
  assert.equal((await c.act({observation_id:b.observation_id,action:takeQuote,reason:'测试'},null)).code,'model_action_not_bound')
  assert.equal((await act(c,b,takeQuote)).current_quote,12)
  assert.equal((await act(c,b,takeQuote,'different')).code,'refresh_observation_required')
  const obs=await read(c)
  assert.equal((await act(c,obs,{type:'buy_one',item:'bottle-750a',expected_price:12})).code,'model_action_not_bound')
  const result=await act(c,obs,{type:'buy_one',item:'bottle-750a',expected_price:12},'next-action')
  assert.equal(result.cash_after,326)
  assert(result.receipt_id.endsWith(result.dispatch_id))
  assert.equal(rows.filter(r=>r.event==='dispatch_intent').length,2)
  assert.equal(rows.filter(r=>r.event==='dispatch_result').length,2)
})

test('buy and clean occur only under separate named calls – quote/collection do not make another decision',async()=>{
  const {c}=fixture('cleanup'), night=()=>read(c,'night')
  const empty=await night();assert.equal(empty.services[0].selected,false);assert.equal(empty.front_owned[0].item,'newspaper')
  assert.equal((await act(c,empty,{type:'stow_owned',item:'newspaper'},'stow')).status,'verified')
  const after=await night();assert.deepEqual(after.front_owned,[]);assert.equal(after.services[0].selected,false)
  assert.equal((await act(c,after,{type:'check_night',enabled:true,expected_price:8},'fake-price')).status,'rejected_no_dispatch')
  assert.equal((await act(c,await night(),{type:'check_night',enabled:true,expected_price:3},'clean')).cash_after,338)
  const done=await act(c,await night(),{type:'finish_night',expected_price:14},'finish')
  assert.equal(done.advance_day,true);assert.equal(done.cash_after,324);assert.match(done.report,/已被打扫/)
  const confirm=await night();assert.match(confirm.morning_report,/已被打扫/)
  assert.equal((await act(c,confirm,{type:'finish_night',expected_price:14},'finish-again')).code,'fixture_day_closed')
})

test('pause during an in-flight action waits for its receipt and does not permit a second write',async()=>{
  let release,calls=0
  const {c,rows}=fixture('affordable',{backend:{mode:'fixture_no_game_writes',observe:()=>({available:true}),
    act:()=>{calls++;return new Promise(r=>release=r)}}})
  const before=await read(c), dispatched=act(c,before,takeQuote)
  c.pause();assert.deepEqual(c.state(),{status:'paused',in_flight:true})
  assert.equal((await act(c,before,takeQuote,'2')).status,'rejected_no_dispatch')
  release({status:'verified',receipt_id:'test-receipt'});assert.equal((await dispatched).receipt_id,'test-receipt')
  assert.equal(calls,1);assert.equal(rows.at(-1).event,'dispatch_result')
  assert.deepEqual(c.state(),{status:'paused',in_flight:false})
})

test('a missing receipt after a claimed dispatch freezes instead of retrying',async()=>{
  let calls=0
  const {c,rows}=fixture('cleanup',{backend:{mode:'fixture_no_game_writes',observe:()=>({available:true}),
    act:()=>{calls++;throw Error('lost reply')}}})
  const obs=await read(c,'night')
  assert.equal((await act(c,obs,{type:'stow_owned',item:'newspaper'})).status,'unknown_after_dispatch')
  assert.equal((await act(c,obs,{type:'stow_owned',item:'newspaper'},'retry')).code,'task_not_writable')
  assert.equal(c.state().status,'needs_review');assert.equal(calls,1);assert.equal(rows.at(-1).event,'unresolved_dispatch')
})

test('alpha is read-only by default: neither a chat tool nor the former panel can dispatch legacy autoplay',async t=>{
  const root=mkdtempSync(join(tmpdir(),'pawnshop-model-default-')), calls=[]
  const s=createService({env:{DSH_HOME:root},backend:async request=>{
    calls.push(request.op);return {ok:true,data:{status:'ready',day_plan_id:'a'.repeat(32),identity:{session_id:'shadow'}}}
  }})
  const host=createServer(panelHandler(s));host.listen(0,'127.0.0.1');await once(host,'listening')
  t.after(async()=>{await new Promise(r=>host.close(r));s.dispose();rmSync(root,{recursive:true,force:true})})
  assert(!toolDefinitions(s).some(t=>t.name==='pawnshop_keeper_execute'))
  const origin=`http://127.0.0.1:${host.address().port}`, url=origin+'/pawnshop-console/api'
  const state=await (await fetch(url)).json();assert.equal(state.operator_start_ref,null)
  const old=await fetch(url+'?keeper_start=1',{method:'POST',headers:{Origin:origin,'Content-Type':'application/json','X-Pawnshop-Token':state.edit_token},body:'{}'})
  assert.equal(old.status,409);assert.equal((await old.json()).error,'legacy_autoplay_disabled')
  assert.deepEqual(calls.sort(),['keeper_state','ping'])
})
