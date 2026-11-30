import { DatabaseSync } from 'node:sqlite'
import { mkdirSync, readFileSync } from 'node:fs'
import { dirname } from 'node:path'
import { randomUUID } from 'node:crypto'
import { DEFAULT_POLICY, operatingPolicy } from './policy.js'

export const GAME_GUIDE_LIMIT=20000
const builtinGuide=readFileSync(new URL('../reference/game-guide.md',import.meta.url),'utf8').trim()
if(!builtinGuide||builtinGuide.length>GAME_GUIDE_LIMIT)throw new Error('invalid_builtin_game_guide')
export const DEFAULT = Object.freeze({revision:0,created:null,
  goal:'在专用普通水商新档建立可持续现金流，不注资、不改档，最终用原版买断并验证房契与结局。',
  operating_policy:DEFAULT_POLICY,game_guide:builtinGuide,playbook:'先保租和必要夜费；先跑通可重复供给、真实成交和夜结，再扩张。未验证路径只当候选。',notes:''})
export const TOPICS = ['shift','restock','trade','night','buyout']
export function text(v,n,required=true) {
  if(typeof v!=='string'||v.length>n||v.includes('\0')||(required&&!v.trim()))throw new Error('invalid_text')
  return v.trim()
}
function json(v){return JSON.stringify(v)}
function decoded(row){return row ? {...row, ...(Object.hasOwn(row,'input')?{input:JSON.parse(row.input)}:{}), ...(Object.hasOwn(row,'report')?{report:JSON.parse(row.report)}:{})}: null}
const revisionWithGuide=r=>r?{...r,game_guide:r.game_guide??DEFAULT.game_guide,
  operating_policy:r.operating_policy?operatingPolicy(JSON.parse(r.operating_policy)):DEFAULT_POLICY}:DEFAULT
const now=()=>new Date().toISOString()

export class Store {
  constructor(path){
    mkdirSync(dirname(path),{recursive:true})
    this.db=new DatabaseSync(path)
    this.db.exec(`PRAGMA busy_timeout=5000; PRAGMA journal_mode=WAL;
      CREATE TABLE IF NOT EXISTS revisions(revision INTEGER PRIMARY KEY, created TEXT, goal TEXT, playbook TEXT, notes TEXT, game_guide TEXT);
      CREATE TABLE IF NOT EXISTS rounds(id TEXT PRIMARY KEY, session TEXT, created TEXT, revision INTEGER,
           topic TEXT, input TEXT, report TEXT);
      CREATE INDEX IF NOT EXISTS rounds_session ON rounds(session);
      CREATE TABLE IF NOT EXISTS memories(id TEXT PRIMARY KEY, session TEXT, round_id TEXT, created TEXT, kind TEXT, body TEXT);
      CREATE INDEX IF NOT EXISTS memory_session ON memories(session);`)
    this.transaction(()=>{
      const columns=this.db.prepare('PRAGMA table_info(revisions)').all().map(c=>c.name)
      if(!columns.includes('game_guide'))this.db.exec('ALTER TABLE revisions ADD COLUMN game_guide TEXT')
      if(!columns.includes('operating_policy'))this.db.exec('ALTER TABLE revisions ADD COLUMN operating_policy TEXT')
    })
  }
  transaction(fn){this.db.exec('BEGIN IMMEDIATE'); try{const r=fn();this.db.exec('COMMIT');return r}catch(e){this.db.exec('ROLLBACK');throw e}}
  latest(){return revisionWithGuide(this.db.prepare('SELECT * FROM revisions ORDER BY revision DESC LIMIT 1').get())}
  versions(){return [...this.db.prepare('SELECT * FROM revisions ORDER BY revision DESC LIMIT 24').all().map(revisionWithGuide),DEFAULT]}
  publish(data){
    const keys=Object.keys(data).filter(k=>!['game_guide','operating_policy'].includes(k)).sort().join()
    if(keys!=='base,goal,notes,playbook'||!Number.isSafeInteger(data.base))throw new Error('invalid_revision')
    const goal=text(data.goal,1500), playbook=text(data.playbook,8000,false), notes=text(data.notes,6000,false)
    return this.transaction(()=>{
      const current=this.latest()
      if(data.base!==current.revision)throw new Error('revision_conflict')
      const guide=Object.hasOwn(data,'game_guide')?text(data.game_guide,GAME_GUIDE_LIMIT):current.game_guide
      const policy=Object.hasOwn(data,'operating_policy')?operatingPolicy(data.operating_policy):current.operating_policy
      if(current.goal===goal&&current.playbook===playbook&&current.notes===notes&&current.game_guide===guide
        &&json(current.operating_policy)===json(policy))return current
      this.db.prepare('INSERT INTO revisions(revision,created,goal,playbook,notes,game_guide,operating_policy) VALUES(?,?,?,?,?,?,?)')
        .run(current.revision+1,now(),goal,playbook,notes,guide,json(policy))
      return this.latest()
    })
  }
  round(session,id){return decoded(this.db.prepare('SELECT * FROM rounds WHERE session=? AND id=?').get(session,id))}
  last(session){return decoded(this.db.prepare('SELECT * FROM rounds WHERE session=? ORDER BY rowid DESC LIMIT 1').get(session))}
  detail(id){return decoded(this.db.prepare('SELECT * FROM rounds WHERE id=?').get(id))}
  summaries(){return this.db.prepare(`SELECT id,created,revision,topic,session,report IS NOT NULL AS reported, length(input) AS input_size,
    (SELECT COUNT(*) FROM memories WHERE memories.session=rounds.session) AS notes_size FROM rounds ORDER BY rowid DESC LIMIT 25`).all()}
  prior(session,scope){
    if(!scope?.session_id||!scope?.run_id||!Number.isInteger(scope.slot_id))return []
    return this.db.prepare('SELECT id,created,input,report FROM rounds WHERE session=? AND report IS NOT NULL ORDER BY rowid DESC LIMIT 15')
      .all(session).map(decoded).filter(r=>{
        const id=r.input?.game?.live?.identity
        return id?.session_id===scope.session_id&&id?.run_id===scope.run_id&&id?.slot_id===scope.slot_id
      }).slice(0,4).map(r=>({id:r.id,at:r.created,advisory_only:true,decision:r.report.decision}))
  }
  start(session,topic,config,input){
    const id=randomUUID()
    this.db.prepare('INSERT INTO rounds VALUES(?,?,?,?,?,?,NULL)').run(id,session,now(),config.revision,topic,json(input))
    return this.round(session,id)
  }
  addSources(session,id,sources){
    return this.transaction(()=>{
      const r=this.round(session,id)
      if(!r||r.report||this.last(session)?.id!==id)throw new Error('round_not_current')
      const seen=new Map([...r.input.extra_sources,...sources].map(s=>[s.id,s]))
      if(seen.size>20)throw new Error('round_source_limit')
      r.input.extra_sources=[...seen.values()]
      this.db.prepare('UPDATE rounds SET input=? WHERE id=?').run(json(r.input),id)
      return r.input.extra_sources
    })
  }
  bridgeScope(session,id){
    const r=this.last(session)
    if(r?.id!==id||r.report)throw new Error('round_not_current')
    if(Date.now()-Date.parse(r.created)>180000||r.revision!==this.latest().revision)throw new Error('fresh_round_required')
    const live=r.input.game.live, source=live?.identity, day=live?.run?.day_counter
    if(live?.available!==true||!source?.session_id||!source?.run_id||!Number.isInteger(source.slot_id)||!Number.isInteger(day))
      throw new Error('no_live_evidence_for_bridge_read')
    if((r.input.bridge_reads??[]).length>=6)throw new Error('bridge_read_limit')
    return {identity:{session_id:source.session_id,slot_id:source.slot_id,run_id:source.run_id},day}
  }
  addBridgeRead(session,id,data){
    return this.transaction(()=>{
      const scope=this.bridgeScope(session,id)
      if(data.day!==scope.day||Object.entries(scope.identity).some(([k,v])=>data.identity?.[k]!==v))
        throw new Error('bridge_round_scope_changed')
      const r=this.round(session,id)
      const read={...data,id:'bridge:'+randomUUID(),at:now()}
      r.input.bridge_reads=[...(r.input.bridge_reads??[]),read]
      this.db.prepare('UPDATE rounds SET input=? WHERE id=?').run(json(r.input),id)
      return read
    })
  }
  report(session,args){
    return this.transaction(()=>{
      const r=this.round(session,args.round_id)
      if(!r||this.last(session)?.id!==r.id)throw new Error('round_not_current')
      if(r.report)throw new Error('round_already_reported')
      const ids=new Set([...r.input.game.sources,...r.input.game.rules,...r.input.extra_sources,...(r.input.bridge_reads??[])].map(s=>s.id))
      if(!Array.isArray(args.source_ids)||args.source_ids.length>10||args.source_ids.some(id=>!ids.has(id)))throw new Error('unknown_evidence_id')
      const state=r.input.game.rule_plan?.status
      const paused=r.input.game.live?.available!==true||['paused','outside_profile'].includes(state)
      if(!['observe','pause','handoff'].includes(args.intent)||(paused&&args.intent==='handoff'))throw new Error('no_live_evidence_for_handoff')
      if(args.intent==='handoff'&&(Date.now()-Date.parse(r.created)>180000||r.revision!==this.latest().revision))throw new Error('fresh_round_required')
      const result={intent:args.intent, facts:text(args.facts,750), alternatives:text(args.alternatives,950),
        decision:text(args.decision,600), verification:text(args.verification,650), source_ids:[...new Set(args.source_ids)],
        advisory_only:true, execution:'not_dispatched', at:now()}
      this.db.prepare('UPDATE rounds SET report=? WHERE id=?').run(json(result),r.id)
      return result
    })
  }
  memories(session){return this.db.prepare('SELECT id,round_id,created,kind,body FROM memories WHERE session=? ORDER BY rowid DESC LIMIT 10').all(session)}
  remember(session,args){
    return this.transaction(()=>{
      if(!this.round(session,args.round_id))throw new Error('round_not_found')
      if(!['goal','todo','hypothesis'].includes(args.kind))throw new Error('invalid_memory_kind')
      const body=text(args.note,640), note={id:randomUUID(),round_id:args.round_id,kind:args.kind,body,created:now()}
      const dup=this.memories(session).find(n=>n.kind===args.kind&&n.body===body)
      if(dup)return dup
      this.db.prepare('INSERT INTO memories VALUES (?,?,?,?,?,?)').run(note.id,session,note.round_id,note.created,note.kind,note.body)
      return note
    })
  }
  close(){this.db.close()}
}
