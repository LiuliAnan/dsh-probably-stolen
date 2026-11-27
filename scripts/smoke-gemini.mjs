import assert from 'node:assert/strict'
import { spawn, spawnSync } from 'node:child_process'
import { once } from 'node:events'
import { homedir } from 'node:os'
import { existsSync, mkdirSync, writeFileSync } from 'node:fs'
import { basename, dirname, isAbsolute, join } from 'node:path'
import { randomUUID } from 'node:crypto'

// Contacts only the already configured provider through DSH. The plugin sees
// artificial fixtures, or existing local knowledge snippets, never a live save.
const [harness,python,originalConfig,overlay,archive,...selection]=process.argv.slice(2)
assert([harness,python,originalConfig,overlay,archive].every(p=>typeof p==='string'&&isAbsolute(p)&&existsSync(p)),
  'usage: node scripts/smoke-gemini.mjs <Harness.exe> <python.exe> <MCP config.json> <probe overlay> <plugin tgz> [scenario...]')
const switches=['--pause-after-observe','--expect-model-unavailable']
const pauseProbe=selection.includes(switches[0]), unavailableProbe=selection.includes(switches[1])
assert(!(pauseProbe&&unavailableProbe),'probe modes are mutually exclusive')
const specified=selection.filter(a=>!switches.includes(a))
const scenarios=specified.length?specified:pauseProbe||unavailableProbe?['affordable']:['affordable','overpriced','cleanup']
assert(scenarios.every(s=>['affordable','overpriced','cleanup'].includes(s)))
const root=process.cwd(), tag=randomUUID().slice(0,10), dir=join(root,'.local',`model-qa-${tag}`), profile=`pawnshop-model-qa-${tag}`
mkdirSync(dir)
const home=process.env.DSH_HOME||join(homedir(),'.dsh')
assert(!existsSync(join(home,'profiles',profile)),'QA profile name collided')
const offline=join(dir,'offline.json'), audit=join(dir,'model-audit')
mkdirSync(audit)
const settings=spawnSync(python,['-I','-X','utf8','-c',
  'from pawnshop_mcp.settings import Settings;import json,sys;s=Settings.load(sys.argv[1]);print(json.dumps({"wiki":str(s.wiki),"index":str(s.index)}))',originalConfig],{encoding:'utf8'})
assert.equal(settings.status,0,'could not load local source paths');writeFileSync(offline,settings.stdout.trim(),'utf8')
const env={...process.env,ELECTRON_RUN_AS_NODE:'1',DSH_HOME:home,PAWNSHOP_DSH_MODEL_QA_DIR:audit,
  PAWNSHOP_DSH_PYTHON:python,PAWNSHOP_DSH_CONFIG:offline,PAWNSHOP_DSH_CONTROL:join(dir,'disarmed'),PAWNSHOP_DSH_DATA:join(dir,'qa.sqlite3')}
const cli=join(dirname(harness),'resources','app.asar','dsh','node_modules','@deepseek-ai','dsh-desktop-host','lib','cli.js')
const run=(args)=>spawnSync(harness,['--expose-internals',cli,...args],{env,cwd:dir,encoding:'utf8',timeout:90_000,windowsHide:true})
assert.equal(run(['--profile',profile,'--from-default-profile','web','--dump-config']).status,0,'could not initialize QA profile')
assert.equal(run(['plugin','--profile',profile,'add','--save-exact',archive]).status,0,'could not install QA plugin in isolated profile')
const host=spawn(harness,['--expose-internals',cli,'--profile',profile,'--patch',overlay,'--host','127.0.0.1','--port','0','--no-open'],
  {env,cwd:dir,stdio:['ignore','pipe','pipe'],windowsHide:true})
const closed=once(host,'close')
let log='';const collect=x=>log=(log+x).slice(-52_000)
host.stdout.on('data',collect); host.stderr.on('data',collect)
const sleep=ms=>new Promise(r=>setTimeout(r,ms))
const model={provider:'custom',model:'gemini-3.8-flash-high'}
const checked=[]
try{
  let base; const limit=Date.now()+35_000
  while(!base&&Date.now()<limit&&host.exitCode===null){await sleep(200);base=log.match(/http:\/\/127\.0\.0\.1:[1-9][0-9]*/)?.[0]}
  assert(base,'isolated DSH host did not start')
  const uri=base+'/pawnshop-console/api'
  const json=async(url,options={})=>{
    const res=await fetch(url,{...options,signal:AbortSignal.timeout(18_000)})
    return {code:res.status,body:await res.json()}
  }
  const status=await json(uri)
  assert.equal(status.code,200); assert.equal(status.body.keeper.data.status,'disarmed')
  const edit={'Content-Type':'application/json',Origin:base,'X-Pawnshop-Token':status.body.edit_token}
  const old=await json(uri+'?keeper_start=1',{method:'POST',headers:edit,body:'{}'})
  assert.equal(old.body.error,'disabled_in_model_probe')
  for(const scenario of scenarios){
    const start=await json(uri+'?model_probe=1',{method:'POST',headers:edit,body:JSON.stringify({command:'start',scenario})})
    assert.equal(start.code,202,'model probe not accepted')
    const deadline=Date.now()+195_000; let current=start.body.job
    console.log(JSON.stringify({phase:'started',scenario,model,profile,audit,archive:basename(archive),session_id:current.session_id}))
    let pauseSent=false, verifiedAtPause=null
    while(current.running&&Date.now()<deadline){
      await sleep(pauseProbe&&!pauseSent?170:850)
      const snapshot=await json(uri+'?model_probe=1');assert.equal(snapshot.code,200);current=snapshot.body.job
      if(pauseProbe&&!pauseSent&&current.running&&current.tool_calls.some(c=>c.name==='pawnshop_observe')){
        const pause=await json(uri+'?model_probe=1',{method:'POST',headers:edit,body:'{"command":"stop"}'})
        assert.equal(pause.code,200);pauseSent=true
        verifiedAtPause=pause.body.job.actions.filter(v=>v.result.status==='verified').length
      }
    }
    assert(!current.running,'model probe did not settle')
    const {status,reason,actual_model,model_messages,tool_calls,lookups,actions,visible_tools,native_game_writes}=current
    const verified=actions.filter(v=>v.result.status==='verified').map(v=>v.action.type)
    const expected=scenario==='cleanup'?['stow_owned','check_night','finish_night']:
      scenario==='affordable'?['quote_buy_one','buy_one','stow_owned']:['quote_buy_one','return_to_guest']
    const relevant=scenario==='cleanup'?'shop:night-cleaning':'water:supplier-appraisal'
    const standardPassed=status==='model_turn_completed'&&actual_model?.provider===model.provider&&actual_model.model===model.model&&
      lookups.some(l=>l.status==='reference'&&l.readable_rules.includes(relevant))&&
      visible_tools.join()===['pawnshop_act','pawnshop_lookup','pawnshop_observe'].join()&&expected.every(a=>verified.includes(a))&&
      (scenario!=='overpriced'||!verified.includes('buy_one'))&&
      (scenario!=='cleanup'||actions.some(a=>a.result.advance_day&&a.result.report?.includes('已被打扫'))) && native_game_writes===0
    const passed=pauseProbe?pauseSent&&status==='paused'&&actual_model?.model===model.model&&verified.length===verifiedAtPause&&native_game_writes===0:
      unavailableProbe?status==='model_failed'&&actual_model===null&&tool_calls.length===0&&actions.length===0&&native_game_writes===0:standardPassed
    const row={scenario,mode:pauseProbe?'pause_after_observe':unavailableProbe?'missing_model_route':'decision_replay',
      passed,status,reason,actual_model,model_messages,tool_calls,lookups,actions,visible_tools,native_game_writes}
    checked.push(row)
    console.log(JSON.stringify({phase:'settled',scenario,passed,status,reason,actual_model,model_messages,verified,native_game_writes,knowledge:lookups.flatMap(r=>r.source_ids),
      unavailable_tools:actions.filter(v=>v.result.status!=='verified').map(v=>v.result.code)}))
  }
  writeFileSync(join(dir,'results.json'),JSON.stringify({profile,model,checked},null,2),'utf8')
  assert(checked.every(row=>row.passed),'one or more Gemini scenarios failed; see results.json')
}finally{
  if(host.exitCode===null)host.kill()
  await closed
}
