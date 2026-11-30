import { readFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { join, isAbsolute } from 'node:path'
import { timingSafeEqual, randomBytes, createHmac } from 'node:crypto'
import { locate,createBackend } from './backend.js'
import { qaService } from './model-qa.js'
import { nativeQa } from './model-live.js'
import { Store,TOPICS,text,GAME_GUIDE_LIMIT } from './store.js'

const discipline=readFileSync(new URL('../reference/system.md',import.meta.url),'utf8').trim()
const bridgeGuide=readFileSync(new URL('../reference/apibridge.md',import.meta.url),'utf8').trim()
const BRIDGE_RESOURCES=['heartbeat','capabilities','run','finance','shop','business','trade','ledger','showcase','inventory','containers','water_sample']
const PATH='/pawnshop-console/api'
const idPattern=/^[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}$/i
const locateHome=(env)=>join(env.DSH_HOME||homedir(),...(env.DSH_HOME?[]:['.dsh']),'pawnshop')
const reportError=(e)=>({ok:false,error:/^[a-z_]{1,50}$/.test(e?.message)?e.message:'local_operation_failed'})
const output={schema:{type:'string'},render:(_args,value)=>[{type:'text',text:value}]}
const param=(description,maxLength=600)=>({type:'string',description,maxLength})
const choice=(values,description)=>({type:'string',enum:values,description})
const getSession=(agent)=>{
  const value=agent?.session?.id
  return typeof value==='string'&&value.length>0&&value.length<=256?value:null
}
const sessionOf=(exec)=>{
  const id=getSession(exec?.agent)
  if(!id)throw new Error('dsh_session_required')
  return id
}

function configuredPaths(env){
  const home=locateHome(env)
  let machine={}
  try {machine=JSON.parse(readFileSync(join(home,'backend.json'),'utf8').replace(/^\uFEFF/,''))||{}}
  catch(e){if(e?.code!=='ENOENT')throw new Error('invalid_backend_settings')}
  const paths=locate({...env, PAWNSHOP_DSH_CONFIG: env.PAWNSHOP_DSH_CONFIG||machine.config,
    PAWNSHOP_DSH_PYTHON: env.PAWNSHOP_DSH_PYTHON||machine.python})
  const data=env.PAWNSHOP_DSH_DATA||join(home,'strategy.sqlite3')
  if(!isAbsolute(data))throw new Error('invalid_data_location')
  const control=env.PAWNSHOP_DSH_CONTROL||join(home,'shopkeeper')
  if(!isAbsolute(control))throw new Error('invalid_control_location')
  return {...paths,data,control}
}

export function createService({env=process.env,backend,store,allowLegacyFixture=false}={}){
  const paths=configuredPaths(env)
  const db=store||new Store(paths.data)
  const modelQaDirectory=env.PAWNSHOP_DSH_MODEL_QA_DIR||null
  const liveQaDirectory=env.PAWNSHOP_DSH_MODEL_LIVE_DIR||null
  const liveScenario=env.PAWNSHOP_DSH_MODEL_LIVE_SCENARIO
  if(modelQaDirectory&&!isAbsolute(modelQaDirectory))throw Error('model_probe_path_invalid')
  if(liveQaDirectory&&(!isAbsolute(liveQaDirectory)||modelQaDirectory||backend||!['probe','shift'].includes(liveScenario)))throw Error('model_live_environment_invalid')
  const rawCall=backend||createBackend(paths)
  const allowLegacy=Boolean(allowLegacyFixture&&backend&&!modelQaDirectory&&!liveQaDirectory)
  const disabledReason=(modelQaDirectory||liveQaDirectory)?'disabled_in_model_probe':'legacy_autoplay_disabled'
  const call=allowLegacy?rawCall:(request,signal)=>request.op.startsWith('keeper_')&&request.op!=='keeper_state'
    ?Promise.resolve({ok:false,error:disabledReason}) :rawCall(request,signal)
  const active=new Set()
  let ping=null, expires=0, runningPing=null
  const cachedPing=()=>{
    if(Date.now()<expires&&ping)return Promise.resolve(ping)
    if(runningPing)return runningPing
    runningPing=call({op:'ping'}).then(r=>{ping=r;expires=Date.now()+4000;return r})
      .finally(()=>{runningPing=null})
    return runningPing
  }
  return {paths,db,call,active,cachedPing,token:randomBytes(32).toString('hex'),operatorJob:null,allowLegacy,disabledReason,modelQaDirectory,liveQaDirectory,liveScenario,modelQa:null,modelLive:null,dispose:()=>db.close()}
}

function definition(name,description,parameters,execute,{timeoutMs=25_000}={}){
  const properties=Object.fromEntries(Object.entries(parameters).map(([key,{optional,...schema}])=>[key,schema]))
  const required=Object.keys(parameters).filter(key=>!parameters[key].optional)
  return {name,description,parameters:{type:'object',properties,required,additionalProperties:false},output,timeoutMs,
    execute:async(args,exec)=>{
      try{
        const actual=args??{}
        if(typeof actual!=='object'||Array.isArray(actual)||Object.keys(actual).some(k=>!Object.hasOwn(properties,k))||
            required.some(k=>!Object.hasOwn(actual,k)))throw new Error('invalid_tool_arguments')
        return JSON.stringify(await execute(actual,exec))
      }catch(e){return JSON.stringify(reportError(e))}
    }}
}

function compactKeeper(result){
  if(!result.ok||!result.data)return result
  const {last_result,last_dispatch,audit_root,...state}=result.data
  const last=last_result?{
    day_after:last_result.day_after,cash_after:last_result.cash_after,status:last_result.status,
    reason:last_result.reason,overnight:last_result.overnight??null,
    sellable_water:(last_result.pending_batches??[]).slice(0,8).map(b=>({
      ml:b.amount_ml,grade:b.product?.grade,origin:b.origin,proof:b.product?.proof??'previous_verified_lot_not_live'})),
    realized_water_sales:(last_result.realized_water_sales??[]).slice(-8),
    field_issues:(last_result.field_issues??[]).slice(-4),production_pause:last_result.production_pause,
    raw_purchases:last_result.raw_purchases??[],strip_kit_buys:last_result.strip_kit_buys??[],water_strips_used:last_result.water_strips_used,water_aquascan_reads:last_result.water_aquascan_reads,staples:last_result.staples,
    afterhours:last_result.afterhours,vending_events:last_result.vending_events??[],vending_job:last_result.vending_job,
    recent_guest_decisions:last_result.recent_guest_decisions??[],
  }:null
  return {ok:true,data:{...state,last_verified_or_interrupted_day:last,last_dispatch,
    next_lookup:(last?.field_issues??[]).map(r=>r.rule_id).filter(Boolean)}}
}

export function toolDefinitions(service){
  const {db,call,active}=service
  const roundId=param('本会话 pawnshop_round 返回的轮号',36)
  const integer=(minimum,maximum,description)=>({type:'integer',minimum,maximum,description})
  return [
    definition('pawnshop_keeper_state','只读：当前许可、档与日、已发布经营策略和可追溯原版回执。每天决策前刷新。',{},
      async(_a,x)=>{
        const state=compactKeeper(await call({op:'keeper_state'},x?.signal))
        const {revision,operating_policy}=db.latest()
        return state.ok&&state.data?{...state,data:{...state.data,strategy_revision:revision,operating_policy}}:state
      }),
    ...(!service.allowLegacy?[]:[definition('pawnshop_keeper_execute','在获授权的专用档执行当前一天，强制采用与面板相同的已发布水商策略。无当日计划号或策略版本不匹配不派发。',{
      day_plan_id:param('最新 keeper_state 的该档当日计划号',32),
      strategy_revision:integer(0,Number.MAX_SAFE_INTEGER,'最新 keeper_state 的 strategy_revision；不能用聊天覆盖经营参数。'),
      reason:param('店主公开的一句话行动依据，引用当天现金或上次原版回执，不是思维链',450),
    },async(a,x)=>{
      const session=sessionOf(x)
      if(Object.keys(a).sort().join()!=='day_plan_id,reason,strategy_revision'||typeof a.day_plan_id!=='string'||!/^[a-f0-9]{32}$/.test(a.day_plan_id))
        throw new Error('invalid_keeper_order')
      const {revision,operating_policy}=db.latest()
      if(a.strategy_revision!==revision)throw new Error('stale_operating_strategy')
      return call({op:'keeper_execute',day_plan_id:a.day_plan_id,strategy_revision:revision,operating_policy,
        session,reason:text(a.reason,450)},x?.signal)
    },{timeoutMs:250_000})]),
    definition('pawnshop_doctor','只读自检：分开报告 APIbridge、存档就绪和 Wiki 索引。开始当铺任务前先查。',{},
      (_a,x)=>call({op:'doctor'},x?.signal)),
    definition('pawnshop_round','采集这一轮的玩家可见状态、当前目标、同档审计与有来源的攻略。不要把它当授权。',{
      topic:choice(TOPICS,'shift（日常）、restock（补货）、trade（成交）、night（夜结/租金）、buyout（买断）'),
      question:{...param('本轮重点或空',220),optional:true},
    },async(a,x)=>{
      const session=sessionOf(x)
      if(!TOPICS.includes(a.topic))throw new Error('invalid_topic')
      if(active.has(session))throw new Error('round_in_progress')
      active.add(session)
      try{
        const config=db.latest()
        const question=text(a.question??'',220,false)
        let r=await call({op:'round',topic:a.topic,query:question},x.signal)
        if(x.signal?.aborted)throw new Error('request_cancelled')
        if(!r.ok)r={data:{live:{available:false,reason:r.error},visible_details_limited_non_atomic:{},
          rule_plan:{status:'paused',reason:r.error},rules:[],sources:[],knowledge_status:'unavailable'}}
        const input={question,operator_strategy:config,game:r.data,extra_sources:[],
          dsh_memory:db.memories(session),recent_advice_same_run:db.prior(session,r.data.live?.identity)}
        const saved=db.start(session,a.topic,config,input)
        // The handbook is already in the system context; archive it with the round without echoing it as tool output.
        const {game_guide:_guide,...operator_strategy}=config
        return {ok:true, round_id:saved.id,at:saved.created,...input,operator_strategy,advisory_only:true}
      }finally{active.delete(session)}
    },{timeoutMs:75_000}),
    definition('pawnshop_bridge_read','实际调用一条白名单 APIbridge 只读资源，返回原版接口名与有限结果。没有写能力。可绑定本会话当前实况轮以供引用。',{
      resource:choice(BRIDGE_RESOURCES,'桥接读取：诊断 heartbeat/capabilities；其他为受支持水商档的原版状态'),
      round_id:{...roundId,optional:true},
      item_id:{...param('water_sample 必填：当前可见原版水容器的完整 item_id；其他资源不传',72),optional:true},
    },async(a,x)=>{
      const session=sessionOf(x)
      if(!BRIDGE_RESOURCES.includes(a.resource))throw new Error('invalid_bridge_resource')
      let expected
      if(Object.hasOwn(a,'round_id')){
        if(typeof a.round_id!=='string'||!idPattern.test(a.round_id)||['heartbeat','capabilities'].includes(a.resource))
          throw new Error('invalid_bridge_round')
        expected=db.bridgeScope(session,a.round_id)
      }
      const item=Object.hasOwn(a,'item_id')
      if(a.resource==='water_sample' ? !item || typeof a.item_id!=='string'||!/^instance:[0-9a-f]{32}:[0-9]{1,12}$/.test(a.item_id) : item)
        throw new Error('invalid_water_item_id')
      const r=await call({op:'bridge_read',resource:a.resource,...(expected?{expected}:{}),...(item?{item_id:a.item_id}:{})},x.signal)
      if(x.signal?.aborted)throw new Error('request_cancelled')
      if(expected&&r.ok&&r.data?.available===true){
        const read=db.addBridgeRead(session,a.round_id,r.data)
        return {...r,data:read}
      }
      return r
    },{timeoutMs:40_000}),
    definition('pawnshop_lookup','按需获取经营知识：rules 查可执行规则卡；search 查资料；section 按编号展开攻略或实测；handbook 查阶段手册。可绑定当前轮作引用。',{
      kind:choice(['rules','search','section','handbook'],'规则卡／搜索／来源编号／阶段手册'),
      topic:{...choice(TOPICS,'指定阶段；不传用日常'),optional:true},
      query:{...param('术语或段落 ID；手册可留空',220),optional:true},
      round_id:{...roundId,optional:true},
    },async(a,x)=>{
      if(!['rules','search','section','handbook'].includes(a.kind)||!TOPICS.includes(a.topic??'shift'))throw new Error('invalid_lookup')
      const query=text(a.query??'',220,false)
      const r=a.kind==='section'&&query==='operator:game-guide'
        ? {ok:true,data:{sources:[{id:'operator:game-guide',authority:'operator_playbook_not_live',revision:db.latest().revision,body:db.latest().game_guide}]}}
        : await call({op:'lookup',kind:a.kind,topic:a.topic??'shift',query},x.signal)
      if(r.ok&&a.round_id) db.addSources(sessionOf(x),a.round_id,r.data.sources)
      return r
    }),
    definition('pawnshop_report','保存可给玩家核验的决策摘要（不是思维链或实际动作）。每轮一次，随后向玩家用自然语言说明。',{
      round_id:roundId,intent:choice(['observe','pause','handoff'],'只查证 / 暂停 / 给专用执行器操作者的交接建议；不写入游戏'),
      facts:param('已见事实与明确未知项',750),alternatives:param('考虑的选项与关键取舍',950),
      decision:param('一个下一步：原版 APIbridge 观察或已知执行器操作名、当前前置、必要参数（未知不填）',600),verification:param('哪些原版后态才算完成',650),
      source_ids:{type:'array',items:{type:'string'},maxItems:10,description:'真正用到的本轮卡片/来源 ID，无则空数组'},
    },(a,x)=>({ok:true,...db.report(sessionOf(x),a)})),
    definition('pawnshop_update_notes','持久记录本 DSH 会话的长期目标、待办或待验证经验。不要当当前事实、不要放密码。',{
      round_id:roundId,kind:choice(['goal','todo','hypothesis'],'长期目标 / 续跑待办 / 未证实经验'),note:param('可跨轮复用的短笔记',640),
    },(a,x)=>({ok:true,unverified_memory:true,note:db.remember(sessionOf(x),a)})),
  ]
}

export function gameGuidePrompt(service,ctx){
  if(!getSession(ctx?.agent))return ''
  try{
    const strategy=service.db.latest()
    return `深空当铺｜经营资料 r${strategy.revision}。先读 keeper_state；细节用 lookup(kind=rules/search)，按来源编号用 section 展开。完整自定义总纲：section / operator:game-guide。不把资料当现场或授权。`
  }catch{return '深空当铺：游戏总纲暂不可读；仅在核对相关资料后作建议。'}
}

export function promptContext(service,ctx){
  const id=getSession(ctx?.agent)
  if(!id)return ''
  try{
    const r=service.db.last(id)
    const {revision,goal,playbook}=service.db.latest()
    const strategy={revision,advisory_goal:goal.slice(0,420),advisory_playbook_excerpt:playbook.slice(0,420)}
    const notes=r?service.db.memories(id).slice(0,2).map(({kind,body})=>({kind,body:body.slice(0,160)})):[]
    const previous=r?{round_id:r.id, previous_revision:r.revision, observed_at:r.created, topic:r.topic,
      last_visible_day:r.input.game.live?.run?.day_counter??null, last_cash:r.input.game.rule_plan?.cash??null,
      last_plan:r.input.game.rule_plan?.status, previous_advice:r.report?.decision??null}:null
    return `深空当铺｜会话动态输入（previous_round 如存在只是已记录的上一轮，不是新现场）\n${JSON.stringify({previous_round:previous,current_strategy:strategy,session_notes_unverified:notes})}`
  }catch{return '深空当铺：本地策略存储暂不可读；不要把历史计划当成实时判断。'}
}

const BODY_LIMIT=256*1024 // Account for JSON escaping and UTF-8, not just the UTF-16 editor character limit.
async function jsonBody(req){
  if(req.headers['content-type']!=='application/json'||req.headers['transfer-encoding'])throw new Error('json_body_required')
  const length=req.headers['content-length']
  if(!length||!/^\d{1,6}$/.test(length)||Number(length)>BODY_LIMIT)throw new Error('invalid_body_size')
  const chunks=[];let total=0
  for await(const chunk of req){total+=chunk.length;if(total>BODY_LIMIT)throw new Error('invalid_body_size');chunks.push(chunk)}
  const body=JSON.parse(Buffer.concat(chunks).toString('utf8'))
  if(!body||typeof body!=='object'||Array.isArray(body))throw new Error('invalid_payload')
  return body
}
const send=(res,status,value)=>{
  res.statusCode=status;res.setHeader('Content-Type','application/json; charset=utf-8')
  res.setHeader('Cache-Control','no-store');res.setHeader('X-Content-Type-Options','nosniff')
  res.end(JSON.stringify(value))
}
function isLocal(socket,host){
  return ['127.0.0.1','::1','::ffff:127.0.0.1'].includes(socket)&&
    /^(?:127\.0\.0\.1|localhost|\[::1\])(?::\d{1,5})?$/i.test(host??'')
}
function equal(a,b){const lhs=Buffer.from(a??'');const rhs=Buffer.from(b);return lhs.length===rhs.length&&timingSafeEqual(lhs,rhs)}
const scopeStartRef=(service,state,strategy)=>createHmac('sha256',service.token)
  .update(JSON.stringify([state.day_plan_id,state.identity,state.next_day,strategy.revision,strategy.operating_policy])).digest('hex')

async function startOperatorDay(service,body){
  const {start_ref,pace='fast'}=body
  if(Object.keys(body).some(k=>k!=='start_ref'&&k!=='pace')||!['fast','watch'].includes(pace)||typeof start_ref!=='string'||!/^[a-f0-9]{64}$/.test(start_ref))
    return {code:400,body:{error:'invalid_start_ref'}}
  if(service.operatorJob?.running) return {code:409,body:{error:'operator_day_already_running'}}
  const result=await service.call({op:'keeper_state'})
  const ready=result.ok&&result.data
  const strategy=service.db.latest()
  if(!ready||ready.status!=='ready'||typeof ready.day_plan_id!=='string'||!equal(start_ref,scopeStartRef(service,ready,strategy)))
    return {code:409,body:{error:'operator_day_changed'}}
  // Another button request may have completed the preflight while this awaited.
  if(service.operatorJob?.running) return {code:409,body:{error:'operator_day_already_running'}}
  const {revision:strategy_revision,operating_policy}=strategy
  const job={id:randomBytes(16).toString('hex'),running:true,started_at:new Date().toISOString(),
    identity:ready.identity,day:ready.next_day,status:'queued',pace}
  service.operatorJob=job
  // Don't bind a potentially long native day to the browser request lifecycle.
  // Per-day on-disk reservation remains authoritative after a server restart.
  void Promise.resolve().then(()=>service.call({op:'keeper_operator_day',day_plan_id:ready.day_plan_id,strategy_revision,operating_policy,pace}))
    .then(result=>{
      job.status=result.ok?(result.data?.status||'needs_review'):'needs_review'
      if(result.ok&&result.data?.reason)job.reason=result.data.reason
      else if(!result.ok)job.reason=result.error
    },()=>{job.status='needs_review';job.reason='check_last_receipt_do_not_retry'})
    .finally(()=>{job.running=false})
  return {code:202,body:{job:{...job}}}
}

export function panelHandler(service){
  return async(req,res)=>{
    const host=req.headers.host
    if(!isLocal(req.socket.remoteAddress,host))return send(res,403,{error:'console_loopback_only'})
    try{
      const url=new URL(req.url,`http://${host}`)
      if(url.origin!==`http://${host}`||url.pathname!==PATH)return send(res,404,{error:'not_found'})
      if(req.method==='POST'){
        const origin=req.headers.origin
        const proto=req.socket.encrypted?'https':'http'
        if(origin!==`${proto}://${host}`||typeof req.headers['x-pawnshop-token']!=='string'||
            !equal(req.headers['x-pawnshop-token'],service.token))return send(res,403,{error:'edit_origin_or_token_invalid'})
        if((url.searchParams.get('model_probe')==='1'||url.searchParams.get('model_live')==='1')&&url.searchParams.size===1){
          const qa=url.searchParams.has('model_live')?service.modelLive:service.modelQa
          if(!qa)return send(res,404,{error:'model_probe_unavailable'})
          const body=await jsonBody(req)
          if(body.command==='stop'&&Object.keys(body).length===1)return send(res,200,{job:qa.stop()})
          if(body.command!=='start'||Object.keys(body).sort().join()!=='command,scenario')return send(res,400,{error:'invalid_model_probe_order'})
          const result=qa.start(body.scenario)
          return send(res,result.code,result.body)
        }
        if(url.searchParams.get('keeper_start')==='1'&&url.searchParams.size===1){
          if(!service.allowLegacy)return send(res,409,{error:service.disabledReason})
          const result=await startOperatorDay(service,await jsonBody(req))
          return send(res,result.code,result.body)
        }
        if(url.searchParams.get('keeper_stop')==='1'&&url.searchParams.size===1){
          if(!service.allowLegacy)return send(res,409,{error:service.disabledReason})
          const result=await service.call({op:'keeper_stop'})
          return send(res,result.ok?200:503,result)
        }
        if(url.searchParams.size!==0)return send(res,400,{error:'unexpected_query'})
        return send(res,201,{strategy:service.db.publish(await jsonBody(req))})
      }
      if(req.method!=='GET')return send(res,405,{error:'method_not_allowed'})
      if(url.searchParams.get('model_live')==='1'&&url.searchParams.size===1)
        return service.modelLive?send(res,200,{job:service.modelLive.state()}):send(res,404,{error:'model_live_unavailable'})
      if(url.searchParams.get('model_probe')==='1'&&url.searchParams.size===1)
        return service.modelQa?send(res,200,{job:service.modelQa.state()}):send(res,404,{error:'model_probe_unavailable'})
      const id=url.searchParams.get('round')
      if(id){
        if(url.searchParams.size!==1||!idPattern.test(id))return send(res,400,{error:'round_id_invalid'})
        const round=service.db.detail(id)
        return send(res,round?200:404,round?{round,memory:service.db.memories(round.session)}:{error:'round_not_found'})
      }
      if(url.searchParams.has('rule')){
        const id=url.searchParams.get('rule')
        if(url.searchParams.size!==1||!/^water:[a-z-]{1,32}$/.test(id))return send(res,400,{error:'rule_id_invalid'})
        const result=await service.call({op:'lookup',kind:'section',topic:'shift',query:id})
        const card=result.data?.sources?.find(r=>r.id===id&&r.kind==='rule')
        return send(res,!result.ok?503:card?200:404,card?{card}:{error:result.error||'rule_not_found'})
      }
      if(url.searchParams.get('bridge_guide')==='1'&&url.searchParams.size===1)return send(res,200,{body:bridgeGuide})
      if(url.searchParams.get('versions')==='1'&&url.searchParams.size===1)return send(res,200,{versions:service.db.versions()})
      if(url.searchParams.size!==0)return send(res,400,{error:'unexpected_query'})
      // Snapshot before the async read. A job can finish while keeper_state
      // is still returning the previous day's journal; do not pair that old
      // journal with the new terminal status. Later polls get both terminal.
      const operator_job=service.operatorJob?{...service.operatorJob}:null
      const [bridge,keeper]=await Promise.all([service.cachedPing(),service.call({op:'keeper_state'})])
      const row=keeper.ok&&keeper.data
      const strategy=service.db.latest()
      const operator_start_ref=service.allowLegacy&&row?.status==='ready'&&typeof row.day_plan_id==='string'&&!operator_job?.running&&!service.operatorJob?.running
        ? scopeStartRef(service,row,strategy):null
      const publicKeeper=row?{...keeper,data:{...row}}:keeper
      if(row)delete publicKeeper.data.day_plan_id
      return send(res,200,{strategy,rounds:service.db.summaries(),
        bridge,keeper:publicKeeper,operator_start_ref,operator_job,
        model_probe:service.modelQa?.state()??null,model_live:service.modelLive?.state()??null,model_live_scenario:service.liveScenario??null,legacy_autoplay_available:service.allowLegacy,
        game_guide_limit:GAME_GUIDE_LIMIT,edit_token:service.token})
    }catch(e){
      const result=reportError(e)
      return send(res,e?.message==='revision_conflict'?409:(result.error==='local_operation_failed'?503:400),result)
    }
  }
}

export const inject=['tools','systemPrompt']
export function apply(ctx){
  const service=createService()
  ctx.on('dispose',()=>{service.modelQa?.stop();service.dispose()})
  ctx.provide('pawnshopPaths',service.paths)
  if(service.liveQaDirectory){
    ctx.inject(['agents'],scoped=>{
      service.modelLive=qaService(scoped,{directory:service.liveQaDirectory,cwd:service.liveQaDirectory,
        timeoutMs:service.liveScenario==='shift'?1800_000:240_000,
        native:nativeQa({control:service.paths.control,call:service.call,scenario:service.liveScenario}),
        lookup:(query,kind)=>service.call({op:'lookup',kind,topic:'shift',query})})
    })
  }else if(service.modelQaDirectory){
    ctx.inject(['agents'],scoped=>{
      service.modelQa=qaService(scoped,{directory:service.modelQaDirectory,cwd:service.modelQaDirectory,
        lookup:(query,kind)=>service.call({op:'lookup',kind,topic:'shift',query})})
    })
  }else{
    ctx.systemPrompt.section({name:'pawnshop:guard',order:9010,text:discipline,interpolate:false})
    // A system section is assembled once per turn; runtime-context snapshots may be appended repeatedly.
    ctx.systemPrompt.section({name:'pawnshop:game-guide',order:9011,text:c=>gameGuidePrompt(service,c),interpolate:false})
    ctx.systemPrompt.context({name:'pawnshop:round-context',order:9013,text:c=>promptContext(service,c),interpolate:false})
    for(const tool of toolDefinitions(service))ctx.tools.register(tool)
  }
  ctx.inject(['webServer'],scoped=>{
    scoped.effect(()=>scoped.webServer.register({kind:'exact',path:PATH,handler:panelHandler(service)}),'pawnshop: local console')
  })
}
