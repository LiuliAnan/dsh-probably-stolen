// The CLI tool_result field is a display preview and may truncate large MCP results.
// Reconcile the saved run against the private DSH journal, emitting only allowlisted fields.
import { readdirSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { isDeepStrictEqual } from 'node:util'

const names={lookup:'mcp__pawnshop__lookup',observe:'mcp__pawnshop__observe',act:'mcp__pawnshop__act'}
const allowed=new Set(Object.values(names))
const identifier=x=>typeof x==='string' && /^[a-z0-9_-]{1,80}$/i.test(x) ? x : undefined
const statuses=new Set(['verified','rejected_no_dispatch','unknown_after_dispatch'])

export function actionProjection(value){
  if(!statuses.has(value?.status)) return null
  const row={status:value.status,kind:identifier(value.kind),code:identifier(value.code),dispatch:identifier(value.dispatch_id)}
  for(const k of ['day','cash','cash_before','cash_after','price']) if(Number.isInteger(value.after?.[k])) row[k]=value.after[k]
  return row
}

function parse(value){
  try { return JSON.parse(value) } catch { throw new Error('native_skill_journal_invalid_json') }
}

const usageFields=['inputTokens','cacheReadTokens','cacheWriteTokens','outputTokens','totalTokens']

export function collectTokenUsage(events){
  const bucket=()=>({requestsWithUsage:0,peakInputTokens:0,...Object.fromEntries(usageFields.map(k=>[k,0]))})
  const reply=bucket(), compaction=bucket()
  let compactionAttempts=0,compactionSummaries=0,compactionFailures=0
  for(const e of events){
    if(e.type==='compaction/start') compactionAttempts++
    if(e.type==='compaction/end' && e.data?.error) compactionFailures++
    if(e.type!=='assistant/message' && e.type!=='compaction/summary') continue
    const isSummary=e.type==='compaction/summary', target=isSummary?compaction:reply
    if(isSummary) compactionSummaries++
    const u=e.data?.usage
    if(!u || !usageFields.some(k=>Number.isSafeInteger(u[k])&&u[k]>=0)) continue
    target.requestsWithUsage++
    const count=k=>Number.isSafeInteger(u[k])&&u[k]>=0?u[k]:0
    for(const k of usageFields) target[k]+=count(k)
    target.peakInputTokens=Math.max(target.peakInputTokens,count('inputTokens')+count('cacheReadTokens')+count('cacheWriteTokens'))
  }
  return {reply,compaction,compactionAttempts,compactionSummaries,compactionFailures}
}

export function collectTelemetry(journal,sessionId){
  const events=journal.split(/\r?\n/).filter(line=>line.trim()).map(parse)
  if(!sessionId || events[0]?.id!==sessionId || events[0].delegationDepth!==0) throw new Error('native_skill_journal_identity_mismatch')
  const calls=new Map(), priorResults=new Map()
  let previous, compactedResults=0
  let observations=0, detailReads=0, followUpObservations=0, lookups=0, otherTools=0, terminalErrorCode
  const actions=[]
  for(const e of events){
    const adjacent=previous; previous=e
    if(e.type==='turn/end'){
      const reason=e.data?.reason
      terminalErrorCode=reason?.kind==='error' ? (reason.error?.code==='MALFORMED_RESPONSE' ? 'MALFORMED_RESPONSE' : 'HOST_ERROR_UNCLASSIFIED') : undefined
    }
    if(e.type==='assistant/message'){
      for(const b of e.data?.message?.content??[]){
        if(typeof b.id!=='string' || typeof b.name!=='string') continue
        if(calls.has(b.id)) throw new Error('native_skill_journal_duplicate_call')
        calls.set(b.id,b.name)
        if(!allowed.has(b.name)) otherTools++
      }
    }
    if(e.type!=='tool/result') continue
    const m=e.data?.message, tool=calls.get(m?.toolCallId)
    if(!allowed.has(tool)) throw new Error('native_skill_journal_unattributed_result')
    if(priorResults.has(m.toolCallId)) {
      const original=priorResults.get(m.toolCallId), seq=original.seq
      const {content:_, ...binding}=m, {content:__, ...prior}=original.data.message
      const range={start:seq,end:seq}
      if(original.surfaceOp!=='append' || !Number.isInteger(seq) || !(e.seq>seq) ||
         !isDeepStrictEqual(e.surfaceOp,{op:'replace',startSeq:seq,endSeq:seq}) ||
         !isDeepStrictEqual(e.sourceEventSeqs,[seq]) || adjacent?.type!=='compaction/prune' ||
         adjacent.seq!==e.seq-1 || !isDeepStrictEqual(adjacent.data?.shadowedRange,range) ||
         !isDeepStrictEqual(adjacent.data?.shadowedSeqs,[seq]) || original.data.turn!==e.data.turn ||
         original.data.step!==e.data.step || !isDeepStrictEqual(binding,prior))
        throw new Error('native_skill_journal_duplicate_result')
      compactedResults++
      continue // DSH shortened a historical display message; no new tool call or receipt.
    }
    if(e.surfaceOp?.op==='replace') throw new Error('native_skill_journal_duplicate_result')
    priorResults.set(m.toolCallId,e)
    if(tool===names.lookup) lookups++
    if(tool===names.observe) {
      let result
      try { result=JSON.parse(m.content?.[0]?.text) } catch { /* count the original observation call */ }
      if(result?.status==='observation_detail') detailReads++
      else observations++
    }
    if(tool!==names.act) continue
    if(m.isError){actions.push({status:'tool_error'}); continue}
    const text=m.content?.[0]?.text
    if(typeof text==='string' && text.startsWith('{') && text.includes('\n\n[...]\n\n') &&
       /\n\n\(Omitted [1-9][0-9]{0,7} bytes\. Full formatted result stored at: [^\r\n]+\. Use read with offset[^\r\n]+ or grep this path to search within it\.\)$/.test(text))
      throw new Error('native_skill_journal_clipped_action') // independent verifier must reconcile; do not read the embedded path
    const out=parse(text), row=actionProjection(out)
    if(!row) throw new Error('native_skill_journal_unrecognized_action_result')
    actions.push(row)
    if(out.next_observation?.status==='observed') followUpObservations++
  }
  return {observations,detailReads,followUpObservations,lookups,otherTools,actions,terminalErrorCode,compactedResults,tokenUsage:collectTokenUsage(events)}
}

export function collectSessionTelemetry(root,sessionId){
  const files=readdirSync(root,{recursive:true,withFileTypes:true}).filter(e=>e.isFile() && e.name.endsWith('.jsonl'))
  if(files.length!==1) throw new Error('native_skill_journal_missing_or_ambiguous')
  return collectTelemetry(readFileSync(join(files[0].parentPath,files[0].name),'utf8'),sessionId)
}
