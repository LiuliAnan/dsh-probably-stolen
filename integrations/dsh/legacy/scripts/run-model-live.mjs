import assert from 'node:assert/strict'
import { spawn, spawnSync } from 'node:child_process'
import { once } from 'node:events'
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { dirname, isAbsolute, join } from 'node:path'
import { MODEL } from '../src/model-step.js'

const [harness,python,config,archive,control]=process.argv.slice(2)
assert([harness,python,config,archive,control].every(p=>p&&isAbsolute(p)&&existsSync(p)))
assert(!existsSync(join(control,'STOP.json'))&&!existsSync(join(control,'model-job.json')))
const permit=JSON.parse(readFileSync(join(control,'permit.json'),'utf8'))
const tag=permit.name.match(/^APIbridge-test-DSH-ModelQA-([a-f0-9]{10})$/)?.[1]
assert(tag,'not a named QA save')
const {mode:scenario}=JSON.parse(readFileSync(join(control,'model-live.json'),'utf8'))
assert(['probe','shift'].includes(scenario))
const audit=join(control,'dsh-audit');mkdirSync(audit)
const profile=`pawnshop-model-live-${tag}`
const home=process.env.DSH_HOME||join(homedir(),'.dsh')
assert(!existsSync(join(home,'profiles',profile)))
const env={...process.env,ELECTRON_RUN_AS_NODE:'1',DSH_HOME:home,PAWNSHOP_DSH_MODEL_QA_DIR:'',
  PAWNSHOP_DSH_MODEL_LIVE_DIR:audit,PAWNSHOP_DSH_MODEL_LIVE_SCENARIO:scenario,
  PAWNSHOP_DSH_PYTHON:python,PAWNSHOP_DSH_CONFIG:config,PAWNSHOP_DSH_CONTROL:control,PAWNSHOP_DSH_DATA:join(control,'qa.sqlite3')}
const cli=join(dirname(harness),'resources','app.asar','dsh','node_modules','@deepseek-ai','dsh-desktop-host','lib','cli.js')
const run=args=>spawnSync(harness,['--expose-internals',cli,...args],{env,cwd:control,encoding:'utf8',timeout:90_000,windowsHide:true})
assert.equal(run(['--profile',profile,'--from-default-profile','web','--dump-config']).status,0,'QA profile init failed')
assert.equal(run(['plugin','--profile',profile,'add','--save-exact',archive]).status,0,'QA plugin install failed')
const host=spawn(harness,['--expose-internals',cli,'--profile',profile,'--host','127.0.0.1','--port','0','--no-open'],
  {env,cwd:control,stdio:['ignore','pipe','pipe'],windowsHide:true})
const closed=once(host,'close')
let log='';const collect=x=>log=(log+x).slice(-52000)
host.stdout.on('data',collect);host.stderr.on('data',collect)
const sleep=ms=>new Promise(r=>setTimeout(r,ms))
let active=false
try{
  let base;const deadline=Date.now()+35_000
  while(!base&&Date.now()<deadline&&host.exitCode===null){await sleep(200);base=log.match(/http:\/\/127\.0\.0\.1:[1-9][0-9]*/)?.[0]}
  assert(base,'isolated DSH host did not start')
  const uri=base+'/pawnshop-console/api'
  const json=async(query='',options={})=>{
    const res=await fetch(uri+query,{...options,signal:AbortSignal.timeout(25_000)})
    return {code:res.status,body:await res.json()}
  }
  const status=await json();assert.equal(status.code,200)
  const headers={'Content-Type':'application/json',Origin:base,'X-Pawnshop-Token':status.body.edit_token}
  const set=(query,data)=>json(query,{method:'POST',headers,body:JSON.stringify(data)})
  assert.equal((await set('?keeper_start=1',{})).code,409,'legacy access enabled')
  assert.equal((await json('?model_probe=1')).code,404,'fixture route enabled')
  const started=await set('?model_live=1',{command:'start',scenario})
  assert.equal(started.code,202,'live QA request failed')
  active=true
  let current=started.body.job, count=0
  console.log(JSON.stringify({scenario,phase:'started',profile,session_id:current.session_id,control,slot:permit.scope.slot_id}))
  const limit=Date.now()+(scenario==='probe'?365_000:1935_000)
  while(current.running&&Date.now()<limit){
    await sleep(1100)
    current=(await json('?model_live=1')).body.job
    for(const step of current.actions.slice(count))console.log(JSON.stringify({phase:'action',...step}))
    count=current.actions.length
  }
  assert(!current.running,'live job did not settle in time')
  active=false
  writeFileSync(join(control,'dsh-result.json'),JSON.stringify(current,null,2),{flag:'wx',flush:true})
  console.log(JSON.stringify({scenario,status:current.status,reason:current.reason,model:current.actual_model,verified:current.verified_native_steps}))
  assert.equal(current.status,'model_turn_completed')
  assert.deepEqual(current.actual_model,MODEL)
  assert.deepEqual(current.visible_tools,['pawnshop_act','pawnshop_lookup','pawnshop_observe'])
  const steps=current.actions.filter(r=>r.result.status==='verified').map(r=>r.result)
  if(scenario==='probe'){
    assert.deepEqual(steps.map(x=>x.native_operation),['shop.ledger.start','shop.control','shop.control'])
    assert.equal(steps[1].after.store_state,1)
    assert(steps[2].after.customer_id,'first customer not verified')
  }else assert(steps.some(r=>r.after?.day===2&&r.after.night_report?.length),'full-day objective not verified')
}finally{
  // Freeze before host exit. The native sidecar is never killed by model cancellation.
  try{writeFileSync(join(control,'STOP.json'),JSON.stringify({operator_stop:true,runner_ended:true}),{flag:'wx',flush:true})}
  catch(e){if(e.code!=='EEXIST')throw e}
  if(active)console.error('Live job interrupted; inspect pending and native-audit, do not retry.')
  host.kill();await closed
}
