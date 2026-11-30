import assert from 'node:assert/strict'
import { test } from 'node:test'
import { collectTelemetry, collectTokenUsage } from '../integrations/dsh/native-skill-telemetry.mjs'

const route='mcp__pawnshop__act'
function journal(payload,{name=route}={}){
  return [
    {type:'session',id:'session-x',delegationDepth:0},
    {type:'assistant/message',data:{message:{content:[{id:'t1',name,arguments:'PRIVATE'}]}}},
    {type:'tool/result',data:{message:{toolCallId:'t1',content:[{text:payload}]}}},
  ].map(x=>JSON.stringify(x)).join('\n')
}

test('native telemetry reads the durable result after CLI preview size and exports no snapshot',()=>{
  const result=JSON.stringify({status:'verified',kind:'close_trade',dispatch_id:'act-fake',
    next_observation:{status:'observed',snapshot:{opaque:'PRIVATE'.repeat(5000)}}})
  assert.throws(()=>JSON.parse(result.slice(0,10_000)))
  const tally=collectTelemetry(journal(result),'session-x')
  assert.equal(tally.followUpObservations,1)
  assert.deepEqual(tally.actions.map(x=>[x.status,x.kind,x.dispatch]),[['verified','close_trade','act-fake']])
  assert(!JSON.stringify(tally).includes('PRIVATE'))
})

test('bad native journal content produces an identifier, not any diagnostic data from the private message',()=>{
  assert.throws(()=>collectTelemetry(journal('{PRIVATE'), 'session-x'),{message:'native_skill_journal_invalid_json'})
  assert.throws(()=>collectTelemetry(journal('{}',{name:'tool-other'}), 'session-x'),{message:'native_skill_journal_unattributed_result'})
})


test('a recognizable DSH middle clip requires external reconciliation, not a second action',()=>{
  const payload='{\n  "status": "verified",\n\n[...]\n\n'+
    '}\n\n(Omitted 1234 bytes. Full formatted result stored at: Z:/private/never-read.txt. Use read with offset/limit or grep this path to search within it.)'
  assert.throws(()=>collectTelemetry(journal(payload),'session-x'),{message:'native_skill_journal_clipped_action'})
  assert.throws(()=>collectTelemetry(journal(payload.replace('Omitted','changed')),'session-x'),{message:'native_skill_journal_invalid_json'})
})

test('malformed DSH reply is separated from native actions without printing provider details',()=>{
  const payload=JSON.stringify({status:'verified',kind:'close_trade',dispatch_id:'act-fake'})
  const error={type:'turn/end',data:{reason:{kind:'error',error:{code:'MALFORMED_RESPONSE',message:'PRIVATE'}}}}
  const result=collectTelemetry(journal(payload)+'\n'+JSON.stringify(error),'session-x')
  assert.equal(result.terminalErrorCode,'MALFORMED_RESPONSE')
  assert.equal(result.actions.length,1)
  assert(!JSON.stringify(result).includes('PRIVATE'))
})

test('compaction replacements point to their original result and cannot create a second action',()=>{
  const payload=JSON.stringify({status:'verified',kind:'print_bottle',dispatch_id:'act-1'})
  const rows=journal(payload).split('\n').map(JSON.parse)
  const original=rows.at(-1)
  Object.assign(original,{seq:31,surfaceOp:'append',sourceEventSeqs:[30]})
  Object.assign(original.data,{turn:1,step:2})
  Object.assign(original.data.message,{id:'m1',role:'tool',source:{kind:'mcp'},isError:false})
  const prune={type:'compaction/prune',seq:50,data:{shadowedRange:{start:31,end:31},shadowedSeqs:[31],shadowedTokenCount:500}}
  const replacement=structuredClone(original)
  Object.assign(replacement,{seq:51,surfaceOp:{op:'replace',startSeq:31,endSeq:31},sourceEventSeqs:[31]})
  replacement.data.message.content=[{text:'short display only'}]
  const collect=extra=>collectTelemetry([...rows,...extra].map(x=>JSON.stringify(x)).join('\n'),'session-x')
  const trusted=collect([prune,replacement])
  assert.equal(trusted.compactedResults,1)
  assert.equal(trusted.actions.length,1)
  assert.equal(trusted.actions[0].kind,'print_bottle')
  assert.throws(()=>collect([replacement]),{message:'native_skill_journal_duplicate_result'})
  replacement.data.message.id='inadmissible_other_message'
  assert.throws(()=>collect([prune,replacement]),{message:'native_skill_journal_duplicate_result'})
})

test('counts normal input and cache separately from DSH compaction summaries',()=>{
  const out=collectTokenUsage([
    {type:'assistant/message',data:{usage:{inputTokens:100,cacheReadTokens:400,cacheWriteTokens:500,outputTokens:90,totalTokens:1090}}},
    {type:'assistant/message',data:{usage:{inputTokens:100,cacheReadTokens:150,outputTokens:30,totalTokens:280}}},
    {type:'assistant/message',data:{message:{content:[{text:'PRIVATE'}]}}},
    {type:'compaction/start'},
    {type:'compaction/end',data:{error:'PRIVATE'}},
    {type:'compaction/start'},
    {type:'compaction/summary',data:{usage:{inputTokens:42,outputTokens:20,totalTokens:62},summary:'PRIVATE'}},
    {type:'compaction/end'},
  ])
  assert.equal(out.reply.requestsWithUsage,2)
  assert.equal(out.reply.peakInputTokens,1000)
  assert.equal(out.reply.cacheReadTokens,550)
  assert.equal(out.compactionAttempts,2)
  assert.equal(out.compactionSummaries,1)
  assert.equal(out.compactionFailures,1)
  assert.equal(out.compaction.totalTokens,62)
  assert(!JSON.stringify(out).includes('PRIVATE'))
})
