import assert from 'node:assert/strict'
import { test } from 'node:test'
import { collectTelemetry } from '../scripts/native-skill-telemetry.mjs'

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


test('malformed DSH reply is separated from native actions without printing provider details',()=>{
  const payload=JSON.stringify({status:'verified',kind:'close_trade',dispatch_id:'act-fake'})
  const error={type:'turn/end',data:{reason:{kind:'error',error:{code:'MALFORMED_RESPONSE',message:'PRIVATE'}}}}
  const result=collectTelemetry(journal(payload)+'\n'+JSON.stringify(error),'session-x')
  assert.equal(result.terminalErrorCode,'MALFORMED_RESPONSE')
  assert.equal(result.actions.length,1)
  assert(!JSON.stringify(result).includes('PRIVATE'))
})
