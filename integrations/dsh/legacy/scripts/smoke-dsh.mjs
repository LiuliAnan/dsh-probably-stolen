import assert from 'node:assert/strict'
import { once } from 'node:events'
import { createServer } from 'node:http'
import { spawn, spawnSync } from 'node:child_process'
import { join } from 'node:path'
import { mkdirSync,writeFileSync,existsSync,readFileSync } from 'node:fs'
import { randomUUID } from 'node:crypto'
import { DatabaseSync } from 'node:sqlite'

// Live DSH host, local scripted model and an offline game config. No model credentials or game mutations.
const [harness, python, originalConfig, ...extras]=process.argv.slice(2)
if(!harness||!python||!originalConfig||extras.length)throw Error('usage: node scripts/smoke-dsh.mjs <Harness.exe> <python.exe> <config.json>')
const root=process.cwd(), temp=join(root,'.local','smoke-'+randomUUID().slice(0,8)), db=join(temp,'audit.sqlite3')
mkdirSync(temp,{recursive:true})
const isolated=join(temp,'offline.json')
const env={...process.env,ELECTRON_RUN_AS_NODE:'1',DSH_HOME:join(temp,'dsh-home'),PAWNSHOP_DSH_PYTHON:python,
  PAWNSHOP_DSH_CONFIG:isolated,PAWNSHOP_DSH_CONTROL:join(temp,'disarmed'),PAWNSHOP_DSH_DATA:db,PAWNSHOP_FIXTURE_KEY:'local-test-not-a-credential'}
const py=spawnSync(python,['-I','-X','utf8','-c',
  'from pawnshop_mcp.settings import Settings;import json,sys;s=Settings.load(sys.argv[1]);print(json.dumps({"wiki":str(s.wiki),"index":str(s.index)}))',originalConfig],{encoding:'utf8'})
assert.equal(py.status,0,py.stderr);writeFileSync(isolated,py.stdout.trim(),'utf8')
const filename=join(harness,'..','resources','app.asar','dsh','node_modules','@deepseek-ai','dsh-desktop-host','lib','cli.js')
const run=(args)=>spawnSync(harness,['--expose-internals',filename,...args],{env,cwd:root,encoding:'utf8',timeout:90_000})
let setup=run(['--profile','pawnshop-smoke','--from-default-profile','headless','--dump-config']);assert.equal(setup.status,0,setup.stderr)
const pkg=JSON.parse(readFileSync(join(root,'package.json'),'utf8').replace(/^\uFEFF/,''))
const packagePath=join(root,'.local',`${pkg.name}-${pkg.version}.tgz`);assert(existsSync(packagePath),'npm pack into .local before smoke')
setup=run(['plugin','--profile','pawnshop-smoke','add','--save-exact',packagePath]);assert.equal(setup.status,0,setup.stderr||setup.stdout)
let phase=0,id,firstSource,err,lastRequests=[]
const server=createServer(async(req,res)=>{
  try{
    assert(req.url.endsWith('/chat/completions'),req.url)
    let body='';for await(const piece of req)body+=piece
    const request=JSON.parse(body)
    if(phase>=8 || !request.messages.some(m=>JSON.stringify(m).includes('水商经营纪律'))){
      // DSH can ask the provider for a title after the completed turn.
      const msg={id:'aux',object:'chat.completion.chunk',created:1,model:'pawnshop-fixture',choices:[{index:0,delta:{role:'assistant',content:'Pawnshop smoke'},finish_reason:'stop'}]}
      res.writeHead(200,{'Content-Type':'text/event-stream'});res.end('data: '+JSON.stringify(msg)+'\n\ndata: [DONE]\n\n');return
    }
    const last=request.messages.filter(m=>m.role==='tool').at(-1)
    assert.equal(request.model,'pawnshop-fixture')
    const names=request.tools?.map(t=>t.function.name)||[]
    let call,response
    const supplied=request.messages.map(m=>JSON.stringify(m)).join('\n')
    assert(!supplied.includes('11｜资料库索引与查证入口'),'full guide was injected into the model context')
    assert(!supplied.includes('APIbridge 操作表｜给模型的接口提示词'),'raw API map was injected')
    if(phase===0){
      assert(names.includes('pawnshop_bridge_read'));assert(!names.includes('action.execute'))
      assert(supplied.includes('previous_round')&&supplied.includes('经营资料 r0'))
      assert(names.includes('pawnshop_round'));assert(names.includes('pawnshop_update_notes'))
      assert(request.messages.some(m=>JSON.stringify(m).includes('水商经营纪律')))
      assert(names.includes('pawnshop_keeper_state')&&!names.includes('pawnshop_keeper_execute')&&names.includes('pawnshop_lookup'))
      call=['pawnshop_keeper_state',{}]
    }else{
      assert(last,JSON.stringify(request.messages.map(m=>m.role)))
      const raw=typeof last.content==='string'?last.content:last.content?.map(v=>v.text).join('')
      const result=JSON.parse(raw)
      assert.equal(result.ok,true,raw)
      if(phase===1){assert.equal(result.data.status,'disarmed');call=['pawnshop_lookup',{kind:'rules',query:'2.25 L 出水需要补药吗'}]}
      if(phase===2){
        const top=result.data.sources[0]
        assert.equal(top.id,'water:large-night');assert(top.references.includes('run366:D4'))
        call=['pawnshop_lookup',{kind:'section',query:'run366:D4'}]
      }
      if(phase===3){
        const sample=result.data.sources[0]
        assert.equal(sample.kind,'sample');assert.match(sample.excerpt,/99\.28/)
        call=['pawnshop_doctor',{}]
      }
      if(phase===4){
        assert.equal(result.data.wiki.available,true)
        call=['pawnshop_round',{topic:'restock',question:'试纸与补货'}]
      }
      if(phase===5){
        id=result.round_id;assert.equal(result.game.live.available,false);assert(result.game.sources.length>=3)
        assert(request.messages.some(m=>JSON.stringify(m).includes('会话动态输入')),'no dynamic prompt after round')
        firstSource=result.game.sources[0].id
        call=['pawnshop_report',{round_id:id,intent:'pause',facts:'原版桥未在线。',alternatives:'没有现场无法买，先读 Wiki。',
          decision:'回到匹配测试档后再确认试纸库存。',verification:'同一档的库存和状态可见。',source_ids:[firstSource]}]
      }
      if(phase===6){assert.equal(result.execution,'not_dispatched');call=['pawnshop_update_notes',{round_id:id,kind:'goal',note:'离线先查水商补货；第二租期保持试纸。'}]}
      if(phase===7){assert.equal(result.unverified_memory,true);assert(request.messages.some(m=>JSON.stringify(m).includes('第二租期保持试纸')));
        response='本轮只能做知识准备，未执行游戏操作。重新连上指定档后再核对试纸库存。'}
    }
    lastRequests.push({phase,tool:call?.[0]||null});phase++
    const chunk=(delta,finish_reason=null)=>({id:'fixture-'+phase,object:'chat.completion.chunk',created:1,model:'pawnshop-fixture',choices:[{index:0,delta,finish_reason}]})
    res.writeHead(200,{'Content-Type':'text/event-stream'});const emit=(v)=>res.write('data: '+JSON.stringify(v)+'\n\n')
    emit(chunk({role:'assistant'}));emit(chunk(call?{tool_calls:[{index:0,id:'call_fixture_'+phase,type:'function',function:{name:call[0],arguments:JSON.stringify(call[1])}}]}:{content:response}));
    emit(chunk({},call?'tool_calls':'stop'));res.end('data: [DONE]\n\n')
  }catch(e){err=e;res.writeHead(400,{'Content-Type':'application/json'});res.end(JSON.stringify({error:{message:'fixture assertion failed'}}))}
})
server.listen(0,'127.0.0.1');await once(server,'listening')
const patch=join(temp,'fixture.yml')
writeFileSync(patch,`- id: llm-pi-ai
  name: '@deepseek-ai/dsh-llm-pi-ai'
  config:
    providers:
      pawnshop-fixture:
        displayName: Local pawnshop fixture
        api: openai-completions
        baseURL: http://127.0.0.1:${server.address().port}/v1
        defaultInput: [text]
        models:
          - id: pawnshop-fixture
            name: Local pawnshop fixture
        apiKeyEnv: PAWNSHOP_FIXTURE_KEY
- id: agent-default-model
  name: '@deepseek-ai/dsh-agent-default-model'
  config:
    provider: pawnshop-fixture
    model: pawnshop-fixture
`,'utf8')
const proc=spawn(harness,['--expose-internals',filename,'--profile','pawnshop-smoke','--patch',patch,'--approval-policy','never','--json','Run the offline pawnshop fixture.'],{env,cwd:root,stdio:['ignore','pipe','pipe'],windowsHide:true})
let stdout='',stderr='';proc.stdout.on('data',x=>stdout+=x);proc.stderr.on('data',x=>stderr+=x)
const timer=setTimeout(()=>proc.kill(),90000)
const [code]=await once(proc,'close');clearTimeout(timer);server.close()
if(err){ console.error(stderr.slice(-6000)); throw err }
assert.equal(code,0,stderr)
assert.equal(phase,8,`${stderr}\n${stdout}`)
assert.match(stdout,/未执行游戏操作/)
const sqlite=new DatabaseSync(db,{readOnly:true})
const row=sqlite.prepare('SELECT input,report FROM rounds WHERE id=?').get(id)
assert.match(JSON.parse(row.input).operator_strategy.game_guide,/11｜资料库索引与查证入口/)
assert(JSON.parse(row.report).source_ids.includes(firstSource));assert.equal(sqlite.prepare('SELECT COUNT(*) n FROM memories').get().n,1)
console.log(JSON.stringify({actualDsh:true,model:'loopback fixture',offlineGame:true,tools:lastRequests,persisted:true,inputSources:JSON.parse(row.input).game.sources.length},null,2))
sqlite.close()
