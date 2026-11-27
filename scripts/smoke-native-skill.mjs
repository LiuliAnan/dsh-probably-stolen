import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { randomUUID } from 'node:crypto'
import { existsSync, mkdirSync, readdirSync, readFileSync, writeFileSync } from 'node:fs'
import { dirname, isAbsolute, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const [harness,python,config]=process.argv.slice(2)
assert([harness,python,config].every(x=>x&&isAbsolute(x)&&existsSync(x)),
  'Usage: node scripts/smoke-native-skill.mjs <Harness.exe> <mcp python.exe> <mcp config.json>')
const repo=fileURLToPath(new URL('../',import.meta.url)), tag=randomUUID().slice(0,10)
const work=resolve(repo,'.local',`native-skill-${tag}`), profile=`pawnshop-native-skill-${tag}`, overlay=join(work,'overlay.json')
const safeConfig=join(work,'offline.json'), logs=join(work,'sessions')
const model=JSON.parse(readFileSync(join(repo,'reference','model-route.json'),'utf8'))
const jsonLines=text=>text.split(/\r?\n/).filter(s=>s.startsWith('{')).map(l=>JSON.parse(l))
mkdirSync(work,{recursive:true})
const offline=spawnSync(python,['-I','-X','utf8','-c',
  'from pawnshop_mcp.settings import Settings;import json,sys;s=Settings.load(sys.argv[1]);print(json.dumps({"wiki":str(s.wiki),"index":str(s.index)}))',config],{encoding:'utf8'})
assert.equal(offline.status,0,'could not prepare offline settings')
writeFileSync(safeConfig,offline.stdout)
const skill=spawnSync(python,['-I','-X','utf8',join(repo,'scripts','prepare-native-skill.py'),'--python',python,'--config',safeConfig,
  '--skill-dir',join(work,'.agents','skills'),'--overlay',overlay,'--qa-default-model'],{encoding:'utf8'})
assert.equal(skill.status,0,'could not prepare skill')
const patch=JSON.parse(readFileSync(overlay,'utf8'))
patch.push({id:'session-persistence-jsonl',config:{root:logs,compression:'none'}},
  {id:'session-title-llm',disabled:true})
writeFileSync(overlay,JSON.stringify(patch,null,2))
const env={...process.env,ELECTRON_RUN_AS_NODE:'1'}
const cli=join(dirname(harness),'resources','app.asar','dsh','node_modules','@deepseek-ai','dsh-desktop-host','lib','cli.js')
const run=args=>spawnSync(harness,['--expose-internals',cli,'--profile',profile,...args],{
  cwd:work,env,encoding:'utf8',windowsHide:true,timeout:150_000,maxBuffer:8*1024*1024})
assert.equal(run(['--from-default-profile','headless','--dump-config']).status,0,'could not create isolated ordinary DSH headless profile')
const result=run(['--patch',overlay,'--json','--permission-mode','read-only','--approval-policy','never',
  '/pawnshop 只查资料，不授权操作游戏。必须用水商 MCP 的查询工具，按关键词“清洁服务”查简中规则；说明为什么收柜不等于清洁并给出规则卡 ID。不要用 shell 或子代理。'])
const events=jsonLines(result.stdout ?? '')
const stderrCode=(result.stderr ?? '').match(/\b(ACCOUNT_SIGN_IN_REQUIRED|MISSING_CREDENTIAL|DUPLICATE_ADAPTER|NO_ADAPTER|AUTH|INVALID_REQUEST)\b/g)?.at(-1)
assert.equal(result.status,0,`DSH failed (${stderrCode ?? result.error?.code ?? 'see profile'}), ${profile}`)
const sessions=events.filter(e=>e.type==='session')
assert.equal(sessions.length,1,'expected one ordinary DSH session')
const id=sessions[0].sessionId
assert.match(id,/^session-[0-9a-f-]+$/)
const sessionFiles=readdirSync(logs,{recursive:true}).filter(f=>f.endsWith('.jsonl'))
assert.equal(sessionFiles.length,1,'expected exactly one persisted session')
const journal=jsonLines(readFileSync(join(logs,sessionFiles[0]),'utf8'))
assert.equal(journal[0]?.id,id)
const skillLoaded=journal.some(e=>e.type==='user/message'&&e.data.source?.kind==='skill-invocation'&&
  e.data.source.name==='pawnshop'&&e.data.source.form==='instructions'&&
  e.data.content.some(c=>c.type==='text'&&c.text.includes('<skill_content')&&c.text.includes('当前 DSH 会话')))
assert(skillLoaded,'DSH did not inject the user-invoked skill instructions')
const replies=journal.filter(e=>e.type==='assistant/message')
assert(replies.length>0 && replies.every(e=>e.data.message.source?.model===model.model&&
  e.data.message.source?.provider===model.provider),'assistant messages were not served by the expected model route')
const tools=events.filter(e=>e.type==='tool_call')
const lookup='mcp__pawnshop__lookup', ruleId='shop:night-cleaning'
assert(tools.length>0&&tools.every(e=>e.tool===lookup),'reference run executed a non-lookup tool')
const calls=new Set(tools.map(e=>e.callId))
const hasRule=events.some(e=>e.type==='tool_result'&&calls.has(e.callId)&&e.status==='completed'&&e.result.includes(ruleId))
assert(hasRule,'no successful lookup returned the cleaning rule')
assert(events.some(e=>e.type==='final'&&e.reason?.kind==='completed'&&e.text.includes(ruleId)),
  'the answer did not cite the looked-up rule')
// Keep shareable evidence separate from DSH's own local conversation history.
const evidence={profile,sessionId:id,model,skillLoaded,readOnly:true,lookupCalls:tools.length,ruleId,gameToolCalls:0}
writeFileSync(join(work,'evidence.json'),JSON.stringify(evidence,null,2)+'\n')
console.log(JSON.stringify({work,...evidence}))
