import assert from 'node:assert/strict'
import { spawn, spawnSync } from 'node:child_process'
import { randomUUID } from 'node:crypto'
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { dirname, isAbsolute, join } from 'node:path'
import { createInterface } from 'node:readline'
import { fileURLToPath } from 'node:url'

// Harness launcher only. It never chooses or issues a gameplay action.
const [harness,python,config,game,confirm,focus]=process.argv.slice(2)
assert((process.argv.length===7 || process.argv.length===8 && focus==='--focus-supplier') && [harness,python,config,game].every(x=>x&&isAbsolute(x)&&existsSync(x)) &&
  confirm==='--confirm-named-test',
  'Usage: node scripts/live-native-skill.mjs <Harness.exe> <Python.exe> <config.json> <game-directory> --confirm-named-test [--focus-supplier]')
const repo=fileURLToPath(new URL('../',import.meta.url)), tag=randomUUID().slice(0,12)
const profile=`pawnshop-native-live-${tag}`, work=join(repo,'.local',profile), control=join(work,'control'), overlay=join(work,'overlay.json')
const journalRoot=join(work,'sessions'), skillServer=join(repo,'bridge','skill_mcp.py')
const env={...process.env,ELECTRON_RUN_AS_NODE:'1'}
const cli=join(dirname(harness),'resources','app.asar','dsh','node_modules','@deepseek-ai','dsh-desktop-host','lib','cli.js')
const base=['--expose-internals',cli,'--profile',profile]
const py=(script,...args)=>spawnSync(python,['-I','-X','utf8',script,...args],{
  encoding:'utf8',windowsHide:true,timeout:90_000})
mkdirSync(work,{recursive:true})
const prepared=spawnSync(harness,[...base,'--from-default-profile','headless','--dump-config'],{
  cwd:work,env,encoding:'utf8',windowsHide:true,timeout:30_000,maxBuffer:8*1024*1024})
assert.equal(prepared.status,0,'DSH could not prepare an isolated profile')
console.log(JSON.stringify({event:'prepared',work}))
let child, cancelled=false, timeout
function stop(){
  if(existsSync(join(control,'skill-grant.json'))){
    const result=py(skillServer,'stop','--root',control)
    if(result.status!==0) console.error('STOP could not be recorded; inspect the control directory before reusing the game.')
  }
}
for(const signal of ['SIGINT','SIGTERM']) process.once(signal,()=>{ cancelled=true; stop(); child?.kill() })
try {
  const arm=py(skillServer,'arm-new','--config',config,'--game',game,'--root',control,'--confirm-named-test')
  // Never write the arming stdout to a durable file or terminal.
  if(arm.status!==0){
    const code=arm.stderr?.match(/(?:RuntimeError|Review): ([a-zA-Z0-9_: .-]+)/)?.[1]
    throw new Error(`Named save not armed (${code??'inspect new-game receipts; do not blindly retry'})`)
  }
  const code=arm.stdout.match(/^One-use activation code: ([\w-]{32})\s*$/m)?.[1]
  assert(code,'no one-use grant; leave this save for inspection')
  const slot=JSON.parse(readFileSync(join(control,'permit.json'),'utf8')).scope.slot_id
  const skill=py(join(repo,'scripts','prepare-native-skill.py'),'--python',python,'--config',config,
    '--skill-dir',join(work,'skills'),'--overlay',overlay,'--live-root',control,'--qa-default-model')
  assert.equal(skill.status,0,'could not prepare the Skill overlay')
  const patch=JSON.parse(readFileSync(overlay,'utf8'))
  patch.push({id:'session-persistence-jsonl',config:{root:journalRoot,compression:'none'}})
  // Keep the ordinary DSH agent and MCP tools, drop shell, other agents,
  // and unnecessary off-process session exports for this isolated test.
  for(const id of ['session-log-deepseek','session-title-llm','tool-bash','tool-pwsh','tool-fs','tool-fs-search',
    'tool-subagent','tool-subagent-control','tool-subagent-fork','tool-agent-team','tool-plugin-manager',
    'tool-workflow','tool-web','tool-jobs','tool-goal','tool-todo','mcp-resources']) patch.push({id,disabled:true})
  writeFileSync(overlay,JSON.stringify(patch,null,2))
  const task=`/pawnshop 我明确授权在这个全新独立水商测试档（槽位 ${slot}）经营第 1 天，授权码 ${code}。只用水商 MCP，不可调用其他执行工具。请尽量自己经营完整首日，不要只说计划。逐客看货和实价，特别核对卖水客户的每瓶水、合适杂货周转、顾客离开前清柜，关店核对清洁价和可用现金，夜结后停。若游戏动作回执未知，立即停并说明可见状态，不许重复。每次 act 提交简短公开决策摘要；回执若已附带新观察，直接用它做下一步，不另读或用旧编号；退货或送客时逐件记录有价值但未选的商品及原因。不要复述授权码、租约或内部思维。${focus ? '本轮希望覆盖卖水供应：如开门前可展出原版水霓虹灯牌，请优先展出它来招揽卖水客；购买什么仍由你按现场实价和用途判断。' : ''}`
  child=spawn(harness,[...base,'--patch',overlay,'--json','--permission-mode','read-only','--approval-policy','never','-'],
    {cwd:work,env,windowsHide:true,stdio:['pipe','pipe','pipe']})
  child.stdin.on('error',()=>{})
  child.stdin.end(task,'utf8')
  const stderrCodes=new Set(), toolCalls=new Map(), actions=[]
  let sessionId, resultKind
  child.stderr.on('data',data=>{
    for(const match of data.toString().matchAll(/\b(ACCOUNT_SIGN_IN_REQUIRED|MISSING_CREDENTIAL|DUPLICATE_ADAPTER|NO_ADAPTER|INVALID_REQUEST)\b/g)) stderrCodes.add(match[0])
  })
  const lookup='mcp__pawnshop__lookup', observe='mcp__pawnshop__observe', act='mcp__pawnshop__act'
  let observations=0, followUpObservations=0, lookups=0, otherTools=0
  createInterface({input:child.stdout}).on('line',line=>{
    let e
    try { e=JSON.parse(line) } catch { return }
    if(e.type==='session'&&/^session-[0-9a-f-]+$/.test(e.sessionId)) {
      sessionId=e.sessionId
      console.log(JSON.stringify({event:'started',slot,sessionId}))
    }
    if(e.type==='tool_call') {
      toolCalls.set(e.callId,e.tool)
      if(![lookup,observe,act].includes(e.tool)) { otherTools++; console.error('Unexpected tool:', /^[a-z0-9_-]{1,100}$/i.test(e.tool) ? e.tool : 'unknown'); stop(); child.kill() }
    }
    if(e.type==='tool_result') {
      const tool=toolCalls.get(e.callId)
      if(tool===lookup) lookups++
      if(tool===observe) observations++
      if(tool!==act) return
      let r={}
      try { r=JSON.parse(e.result) } catch {}
      const identifier=x=>typeof x==='string' && /^[a-z0-9_-]{1,80}$/i.test(x) ? x : undefined
      const row={status:identifier(r.status)??identifier(e.status),kind:identifier(r.kind),code:identifier(r.code),dispatch:identifier(r.dispatch_id)}
      for(const key of ['day','cash','cash_before','cash_after','price']) if(Number.isInteger(r.after?.[key])) row[key]=r.after[key]
      if(r.next_observation?.status==='observed') followUpObservations++
      actions.push(row)
      console.log(JSON.stringify({event:'action',...row}))
    }
    if(e.type==='final') resultKind=e.reason?.kind
  })
  const outcome=await new Promise((resolve,reject)=>{
    timeout=setTimeout(()=>{ cancelled=true; stop(); child.kill() },20*60_000)
    child.once('error',reject)
    child.once('close',(code,signal)=>resolve({code,signal}))
  })
  const result={...outcome,slot,sessionId,resultKind,cancelled,lookups,observations,followUpObservations,otherTools,actions,
    finished:existsSync(join(control,'skill-finished.json')),pending:existsSync(join(control,'pending')),
    stderrCodes:[...stderrCodes]}
  writeFileSync(join(work,'result.json'),JSON.stringify(result,null,2)+'\n')
  console.log(JSON.stringify({event:'ended',...result,actions:actions.length}))
  if(result.code!==0||!result.finished||result.pending||otherTools) process.exitCode=1
} finally {
  clearTimeout(timeout)
  stop()
}
