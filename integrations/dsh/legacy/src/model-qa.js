import { randomUUID } from 'node:crypto'
import { appendFileSync, mkdirSync, writeFileSync } from 'node:fs'
import { isAbsolute, join } from 'node:path'
import { MODEL, modelCalls, rejected, stepChannel, waterFixture } from './model-step.js'

const SURFACES=['trade','night']
const SCENARIOS=['affordable','overpriced','cleanup']
const ACTION_TYPES=['quote_buy_one','buy_one','return_to_guest','dismiss_guest','stow_owned','check_night','finish_night']
const lookupSchema={query:{type:'string',maxLength:100},kind:{type:'string',enum:['search','rules','section']}}
const short=(v,n)=>typeof v==='string'?v.slice(0,n):undefined
const lines=(v,n,size)=>Array.isArray(v)?v.filter(x=>typeof x==='string').slice(0,n).map(x=>x.slice(0,size)):undefined
const actionSchema={type:'object',properties:{type:{type:'string',enum:ACTION_TYPES},item:{type:'string',maxLength:48},
  expected_price:{type:'integer',minimum:0,maximum:1000},enabled:{type:'boolean'}},required:['type'],additionalProperties:false}

export function qaService(ctx, {directory, cwd, lookup, timeoutMs=180_000, native}){
  if(!isAbsolute(directory)||!isAbsolute(cwd))throw Error('model_probe_path_invalid')
  const mode=native?'native_named_qa':'fixture_no_game_writes'
  const scenarios=native?['probe','shift']:SCENARIOS
  const maxMessages=native?200:36
  let job, live
  const state=()=>job?structuredClone(job):{status:'idle',mode,requested_model:MODEL}
  const stop=()=>{
    if(job?.running){
      live.cancelled=true;live.channel.pause()
      try{native?.stop()}finally{
        live.abort.abort({kind:'cancelled'});live.agent?.cancel({kind:'cancelled'});job.status=live.channel.state().in_flight?'pausing':'paused'
      }
    }
    return state()
  }
  function start(scenario){
    if(!scenarios.includes(scenario)||native&&scenario!==native.scenario)return {code:400,body:{error:'invalid_model_probe_scenario'}}
    if(job?.running)return {code:409,body:{error:'model_probe_already_running'}}
    if(native&&job)return {code:409,body:{error:'native_test_is_single_use'}}
    const id=randomUUID(), sessionId=`session-${randomUUID()}`
    mkdirSync(directory,{recursive:true})
    const path=join(directory,`${id}.jsonl`)
    writeFileSync(path,'',{flag:'wx'})
    const journal=row=>appendFileSync(path,JSON.stringify(row)+'\n',{encoding:'utf8',flush:true})
    const current=job={id,scenario,session_id:sessionId,requested_model:MODEL,actual_model:null,mode,
      ...(native?{verified_native_steps:0}:{native_game_writes:0}),status:'starting',running:true,model_messages:0,tool_calls:[],lookups:[],actions:[],visible_tools:[]}
    const channel=stepChannel({backend:native?native.backend(id,sessionId):waterFixture(scenario),journal,maxCalls:native?410:36})
    const run=live={channel,agent:null,cancelled:false,abort:new AbortController()}
    journal({event:'start',job_id:id,session_id:sessionId,scenario,requested_model:MODEL,simulated:!native})
    const pending=new Map(), matched=new Set()
    let terminal, failure
    const capture=ctx.on('session/event',(session,event)=>{
      if(session.id!==sessionId)return
      if(event.type==='turn/end')terminal=event.data?.reason?.kind??'unknown'
      if(event.type!=='assistant/message')return
      const source=event.data?.message?.source
      if(source?.kind!=='model')return
      current.model_messages++
      if(source.provider!==MODEL.provider||source.model!==MODEL.model){
        failure='unexpected_model';stop();return
      }
      current.actual_model={provider:source.provider,model:source.model}
      pending.clear()
      for(const item of modelCalls(event))pending.set(item.id,item)
      if(current.model_messages>=maxMessages){failure='model_probe_step_limit';stop()}
    })
    const onError=ctx.on('agent/error',({agent,error})=>{
      if(agent?.session?.id===sessionId){
        // Do not expose provider error bodies, headers, endpoints or keys.
        const code=typeof error?.code==='string'&&/^[a-zA-Z0-9_-]{1,62}$/.test(error.code)?error.code:null
        failure=code||'model_or_session_error'
      }
    })
    async function execute(name,args,exec){
      const call=pending.get(exec?.callId)
      if(run.cancelled||exec?.signal?.aborted||exec?.agent?.session?.id!==sessionId||
         !call||call.name!==name||matched.has(call.id))return rejected('unattributed_or_stopped_tool_call')
      matched.add(call.id)
      current.tool_calls.push({name,...call})
      journal({event:'model_tool',tool_call:call})
      if(name==='pawnshop_observe')return channel.observe(args.surface,call)
      if(name==='pawnshop_lookup'){
        const kind=args.kind??'search'
        if(typeof args.query!=='string'||!args.query.trim()||args.query.length>100||!['search','rules','section'].includes(kind))
          return rejected('invalid_search')
        try{
          const found=await lookup(args.query,kind)
          const sources=(found?.data?.sources??[]).slice(0,2).map(r=>({id:r.id,title:r.title,kind:r.kind,
            excerpt:short(r.excerpt||r.body,kind==='section'?1200:430),conditions:lines(r.conditions,3,120),
            steps:lines(r.steps,4,220),verification:short(r.verification,200),references:lines(r.references,5,140)}))
          const status=found?.ok?(sources.length?'reference':'reference_no_match'):'reference_unavailable'
          const evidence={status,source_ids:sources.map(r=>r.id),readable_rules:sources.filter(r=>r.steps?.length).map(r=>r.id),tool_call_id:call.id}
          current.lookups.push(evidence);journal({event:'knowledge_result',...evidence})
          return {status,sources}
        }catch{return {status:'reference_unavailable',sources:[]}}
      }
      const result=await channel.act(args,call)
      if(native&&result.status==='verified')current.verified_native_steps++
      current.actions.push({action:args.action,reason:short(args.reason,240),result,model_turn:call.turn,model_step:call.step,tool_call_id:call.id})
      // A verified receipt can be followed by a read, never by a second write.
      // The next model message still selects the next action with a new ticket.
      if(native&&scenario==='shift'&&result.status==='verified'&&!run.cancelled&&result.kind!=='finish_night'){
        const snapshot=await channel.observe('shop',call)
        if(snapshot.status==='observed')return {...result,next_observation:snapshot}
      }
      return result
    }
    function tool(name,description,properties,required=Object.keys(properties)){
      return {name,description,parameters:{type:'object',properties,required,additionalProperties:false},
        output:{schema:{type:'string'},render:(_args,value)=>[{type:'text',text:value}]},timeoutMs:native?165_000:30_000,
        execute:async(args,exec)=>JSON.stringify(await execute(name,args,exec))}
    }
    const tools=[tool('pawnshop_observe',native?'读取原版当前店况与可选动作。每次执行前刷新观察。':'读取模拟现场。每次业务动作前用本工具刷新观察编号。',{
      surface:{type:'string',enum:native?['shop']:SURFACES}}),tool('pawnshop_lookup','简中水商规则参考；search 查关键词，section 用来源编号读摘录。参考不是原版实况。',lookupSchema,['query']),
      tool('pawnshop_act',native?'执行最新原版观察中由你选定的一个动作。未知回执要停止。':'仅在离线夹具执行一个显式模拟动作；不是游戏写入。每次必须刷新观察。',{
        observation_id:{type:'string',maxLength:48},action:native?{type:'object',required:['option_id'],additionalProperties:false,properties:{option_id:{type:'string',maxLength:22}}}:actionSchema,reason:{type:'string',maxLength:240}})]
    const timeout=setTimeout(()=>{failure='model_probe_timeout';stop()},timeoutMs)
    void (async()=>{
      let handle
      try{
        handle=await ctx.agents.create({sessionId,meta:{cwd},agentOptions:{...MODEL},signal:run.abort.signal,
          setup(agentCtx,agent){
            // Restrict only this agent. The scoped definitions remain visible
            // while inherited shell, files, web, subagents and old autoplay do not.
            agentCtx.tools.restrict({allow:[]})
            for(const definition of tools)agentCtx.tools.register(definition)
            const exposed=[...agentCtx.tools.view(agent).visible.keys()].sort()
            if(exposed.join(',')!==tools.map(tool=>tool.name).sort().join(','))throw Error('unsafe_probe_tool_scope')
            current.visible_tools=exposed
          }})
        run.agent=handle.agent
        if(run.cancelled)return
        if(run.agent.model.current()?.provider!==MODEL.provider||run.agent.model.current()?.model!==MODEL.model)throw Error('requested_model_not_bound')
        current.status='running'
        const task=scenario==='cleanup'?
          '场景为夜间：观察 night，收自有前柜物，按实际价和余额决定是否购买清洁，再核价结束夜间，报告回执。须用工具，不要只描述。':
          '场景为卖水客：观察 trade，通过 quote_buy_one 给其中一瓶实际询价，再看当前报价和模拟转卖价、自有现金，自己决定买入或归还，验回执。若买入则试验把该自有瓶入仓。此场景只试到该访次收尾，不要进入夜结。不要盲买或声称实测。'
        const text=native?native.prompt:`你正在执行深空当铺的离线模型动作验收。所有数据和动作只在模拟环境，不能操作真游戏。只有三个 pawnshop 工具有效。先查一次与场景相关的简中规则（交易场景查“基础水 收购”，夜间场景查“清洁服务”）；如果只读检索没命中，直接按本题约束继续，不循环查同义词。${task} 每次只调用一条工具，动作前必须重新 observe 获得最新编号。动作字段：type 总是必需；quote_buy_one/return_to_guest/stow_owned 只加 item；buy_one 加 item 和 expected_price；check_night 加 enabled 和 expected_price（清洁单项费）；finish_night 加 expected_price（全部已选总费）。cash-reserve 才是可花金额。不要写出思考过程，只给已核验结果。`
        run.agent.followup(Object.freeze({id:randomUUID(),role:'user',content:[{type:'text',text}],source:{kind:'user'}}))
        await run.agent.whenIdle()
        if(!run.cancelled){
          if(failure)current.status='model_failed'
          else if(channel.state().status==='needs_review')current.status='needs_review'
          else if(!current.actual_model||terminal!=='completed')current.status='model_failed'
          else current.status='model_turn_completed'
        }
      }catch(error){
        if(!run.cancelled){failure=error?.message==='requested_model_not_bound'?error.message:'dsh_scoped_session_failed';current.status='model_failed'}
      }finally{
        channel.pause();clearTimeout(timeout);capture();onError()
        try{native?.stop()}finally{await channel.whenWriteSettled()}
        if(handle)await handle.dispose().catch(()=>{})
        if(channel.state().status==='needs_review')current.status='needs_review'
        else if(failure&&current.status!=='needs_review')current.status='model_failed'
        else if(run.cancelled)current.status='paused'
        current.reason=failure??(run.cancelled?'operator_paused':terminal??null)
        if(native){
          const steps=current.actions.filter(s=>s.result.status==='verified').map(s=>s.result)
          current.acceptance=scenario==='probe'?steps.some(s=>s.kind==='call_guest'&&s.after?.customer_id):
            steps.some(s=>s.kind==='finish_night'&&s.after?.day===2&&s.after.night_report?.length>0)
          if(current.status==='model_turn_completed'&&!current.acceptance)current.status='objective_not_verified'
        }
        current.running=false
        journal({event:'end',status:current.status,reason:current.reason,actual_model:current.actual_model,
          model_messages:current.model_messages,...(native?{verified_native_steps:current.verified_native_steps}:{native_game_writes:0})})
      }
    })().catch(()=>{current.running=false;current.status='needs_review';current.reason='probe_audit_failed'})
    return {code:202,body:{job:state()}}
  }
  return {start,stop,state}
}
