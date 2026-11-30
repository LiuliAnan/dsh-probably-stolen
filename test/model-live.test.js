import assert from 'node:assert/strict'
import { test } from 'node:test'
import { mkdtempSync, readFileSync, rmdirSync, unlinkSync } from 'node:fs'
import { join } from 'node:path'
import { tmpdir } from 'node:os'
import { nativeQa } from '../integrations/dsh/legacy/src/model-live.js'
import { MODEL, stepChannel } from '../integrations/dsh/legacy/src/model-step.js'

const option_id='a-01234567890123456789'
const observed={available:true,options:[{option_id,kind:'open_shop'}]}
const modelCall={...MODEL,id:'model-call-1',name:'pawnshop_act',multipleWrites:false}

test('native adapter sends only previously observed opaque options with server-side task/tool attribution',async t=>{
  const control=mkdtempSync(join(tmpdir(),'pawnshop-live-test-'))
  t.after(()=>{unlinkSync(join(control,'STOP.json'));rmdirSync(control)})
  const requests=[]
  const qa=nativeQa({control,scenario:'probe',call:async r=>{
    requests.push(r)
    return {ok:true,data:r.op==='model_live_observe'?observed:{status:'verified',receipt_id:'native-request-id'}}
  }})
  const adapter=qa.backend('server-job-id','server-session-id')
  assert.equal((await adapter.observe('night')).status,'rejected_no_dispatch')
  assert.deepEqual(await adapter.observe('shop'),observed)
  assert.equal((await adapter.act(observed,{option_id:'unseen'},'dispatch-id',modelCall)).status,'rejected_no_dispatch')
  assert.equal((await adapter.act(observed,{option_id,operation:'saves.load'},'dispatch-id',modelCall)).status,'rejected_no_dispatch')
  assert.equal((await adapter.act(observed,{option_id},'dispatch-id',modelCall)).receipt_id,'native-request-id')
  assert.deepEqual(requests,[{op:'model_live_observe',job:'server-job-id',session_id:'server-session-id'},
    {op:'model_live_act',job:'server-job-id',session_id:'server-session-id',option_id,dispatch_id:'dispatch-id',call:modelCall}])
  qa.stop();qa.stop()
  assert.equal(JSON.parse(readFileSync(join(control,'STOP.json'),'utf8')).operator_stop,true)
  assert.equal((await adapter.act(observed,{option_id},'dispatch-after-stop',modelCall)).code,'operator_paused')
  assert.equal(requests.length,2)
})

test('paused channel waits until native result has been captured, including unresolved outcomes',async ()=>{
  const rows=[];let release
  const c=stepChannel({backend:{mode:'native_named_qa',observe:()=>observed,act:()=>new Promise((_,reject)=>{release=reject})},journal:r=>rows.push(r)})
  const o=await c.observe('shop',{...modelCall,name:'pawnshop_observe'})
  const pending=c.act({observation_id:o.observation_id,action:{option_id},reason:'验证开店'},modelCall)
  c.pause();let settled=false;const wait=c.whenWriteSettled().then(()=>{settled=true})
  await Promise.resolve();assert.equal(settled,false)
  release(Error('lost native receipt'));await wait
  assert.equal((await pending).status,'unknown_after_dispatch')
  assert.equal(c.state().status,'needs_review');assert.equal(rows.at(-1).event,'unresolved_dispatch')
})

// Model events here are a synthetic DSH envelope; native interaction is mocked.
test('post-receipt refresh gives the model a new read ticket without executing another action',async t=>{
  const {qaService}=await import('../integrations/dsh/legacy/src/model-qa.js')
  const {EventEmitter}=await import('node:events')
  const {readdirSync}=await import('node:fs')
  const dir=mkdtempSync(join(tmpdir(),'pawnshop-live-job-'))
  t.after(()=>{for(const name of readdirSync(dir))unlinkSync(join(dir,name));rmdirSync(dir)})
  const events=new EventEmitter(), tools=new Map(), observations=[]
  const ctx={on(name,fn){events.on(name,fn);return ()=>events.off(name,fn)},agents:{async create({sessionId,setup}){
    const session={id:sessionId}
    const agent={session, model:{current:()=>MODEL},cancel(){}, followup(){},async whenIdle(){
      async function tap(name,args,step){
        const callId='bound-'+step
        events.emit('session/event',session,{type:'assistant/message',data:{turn:1,step,message:{source:{kind:'model',...MODEL},
          content:[{type:'tool-call',id:callId,name}]}}})
        return JSON.parse(await tools.get(name).execute(args,{callId,agent}))
      }
      const first=await tap('pawnshop_observe',{surface:'shop'},1)
      const one=await tap('pawnshop_act',{observation_id:first.observation_id,action:{option_id},reason:'打开原版店面'},2)
      assert.equal(one.status,'verified');assert.notEqual(one.next_observation.observation_id,first.observation_id)
      const two=await tap('pawnshop_act',{observation_id:one.next_observation.observation_id,action:{option_id},reason:'结算夜间服务'},3)
      assert.equal(two.status,'verified');assert.equal(two.next_observation,undefined)
      events.emit('session/event',session,{type:'turn/end',data:{reason:{kind:'completed'}}})
    }}
    setup({tools:{restrict(){},register(tool){tools.set(tool.name,tool)},view(){return {visible:tools}}}},agent)
    return {agent,dispose:async()=>{}}
  }}}
  let writes=0;let stopped=0
  const worker=qaService(ctx,{directory:dir,cwd:dir,lookup:async()=>({ok:true}),native:{scenario:'shift',prompt:'test only',stop:()=>stopped++,
    backend:()=>({mode:'native_named_qa',observe:()=>{observations.push(writes);return observed},act:()=>{
      writes++;return {status:'verified',receipt_id:`native-fixture-${writes}`,kind:writes===1?'open_shop':'finish_night',
        after:writes===1?{store_state:1}:{day:2,night_report:['fixture']}}
    }})}})
  assert.equal(worker.start('shift').code,202)
  for(let i=0;i<50&&worker.state().running;i++)await new Promise(r=>setTimeout(r,10))
  assert.equal(worker.state().status,'model_turn_completed')
  assert.equal(worker.state().acceptance,true)
  assert.deepEqual(observations,[0,1]);assert.equal(writes,2);assert.equal(stopped,1)
  assert.equal(worker.start('shift').code,409)
})
