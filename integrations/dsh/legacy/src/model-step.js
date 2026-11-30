import { randomUUID } from 'node:crypto'
import { readFileSync } from 'node:fs'

export const MODEL = Object.freeze(JSON.parse(readFileSync(new URL('../reference/model-route.json',import.meta.url),'utf8')))
const mutating='pawnshop_act'
const validRef=v=>typeof v==='string'&&/^[\w.:/-]{1,180}$/.test(v)
const jsonCopy=v=>structuredClone(v)
export const rejected=code=>({status:'rejected_no_dispatch',code})

// Session event envelopes are supplied by the host, never by tool arguments.
// Do not retain assistant content or reasoning in the shop audit.
export function modelCalls(event, model=MODEL){
  const data=event?.data, source=data?.message?.source
  if(event?.type!=='assistant/message'||source?.kind!=='model'||source.provider!==model.provider||source.model!==model.model
    ||!Array.isArray(data.message.content))return []
  const calls=data.message.content.filter(b=>b?.type==='tool-call')
  return calls.filter(b=>validRef(b.id)).map(b=>({id:b.id,name:b.name,turn:data.turn,step:data.step,
    provider:source.provider,model:source.model,multipleWrites:calls.filter(c=>c.name===mutating).length>1}))
}

// A model action consumes a current observation before dispatch. If a handler
// throws after reservation, absence of a receipt is not evidence of no effect.
export function stepChannel({backend, journal, clock=Date.now, ttlMs=90_000, maxCalls=36, makeId=randomUUID}){
  let status='active', latest=null, inFlight=false, observing=false, reads=0
  const usedCalls=new Set()
  const audit = row => journal({...row,at_ms:clock()})
  const count=()=>++reads<=maxCalls
  const idleWaiters=[]
  function whenWriteSettled(){return inFlight?new Promise(resolve=>idleWaiters.push(resolve)):Promise.resolve()}
  function pause(){ if(status==='active')status='paused'; latest=null }
  async function observe(surface,call){
    if(status!=='active'||inFlight||observing||!call||!count())return rejected('task_not_observable')
    // A newer observation invalidates the previous one even when it fails.
    latest=null
    observing=true
    let snapshot
    try{snapshot=await backend.observe(surface)}finally{observing=false}
    if(status!=='active'||inFlight||snapshot?.available!==true)return rejected('snapshot_not_available')
    const id=makeId()
    latest={id,expires:clock()+ttlMs,snapshot:jsonCopy(snapshot)}
    audit({event:'observed',tool_call:call,observation_id:id,surface})
    return {...snapshot,status:'observed',observation_id:id,observation_mode:backend.mode}
  }
  async function act(input,call){
    if(status!=='active'||inFlight||observing)return rejected('task_not_writable')
    if(!call||call.name!==mutating||call.multipleWrites||usedCalls.has(call.id))return rejected('model_action_not_bound')
    if(typeof input?.reason!=='string'||!input.reason.trim()||input.reason.length>240
       ||!input.action||typeof input.action!=='object'||Array.isArray(input.action))return rejected('invalid_public_reason')
    if(!latest||input.observation_id!==latest.id||latest.expires<=clock())return rejected('refresh_observation_required')
    if(!count()){pause();return rejected('call_limit_reached')}
    const ticket=latest, reason=input.reason.trim(), action=jsonCopy(input.action)
    latest=null;inFlight=true;usedCalls.add(call.id)
    const dispatch_id=makeId()
    try{
      // Synchronous durable intent before the backend is given the action.
      audit({event:'dispatch_intent',dispatch_id,observation_id:ticket.id,action,reason,tool_call:call})
      const result=await backend.act(ticket.snapshot,action,dispatch_id,call)
      if(!['verified','rejected_no_dispatch'].includes(result?.status))throw Error('unverified_receipt')
      if(result.status==='verified'&&(typeof result.receipt_id!=='string'||!result.receipt_id))throw Error('missing_receipt_id')
      audit({event:'dispatch_result',dispatch_id,result})
      return {...result,dispatch_id,observation_mode:backend.mode}
    }catch{
      status='needs_review'
      try{audit({event:'unresolved_dispatch',dispatch_id})}catch{}
      return {status:'unknown_after_dispatch',dispatch_id,code:'verify_receipt_do_not_retry'}
    }finally{inFlight=false;for(const done of idleWaiters.splice(0))done()}
  }
  return {observe,act,pause,whenWriteSettled,state:()=>({status,in_flight:inFlight})}
}

// Deliberate dry-run adapter. Never imported by a native game dispatcher and
// never reads any save. The QA scenario is based on a recorded visit, not a
// claim about the actual quotes, purity, or outcomes of that visit.
export function waterFixture(scenario){
  if(!['affordable','overpriced','cleanup'].includes(scenario))throw Error('unknown_probe_scenario')
  let version=0, cash=338, staged=null, selected=false, newspaperStored=false, dismissed=false, ended=false
  const stored=new Set()
  const offers=[{item:'bottle-2l',ml:2000},{item:'bottle-750a',ml:750},{item:'bottle-750b',ml:750}]
    .map(r=>({...r,declared_grade:'基础水',color:'蓝色',measurement:null,owned:false}))
  const quote=(r)=>scenario==='affordable'?(r.ml===2000?34:12):(r.ml===2000?130:68)
  const noon=()=>scenario!=='cleanup'&&!dismissed
  function observe(surface){
    const common={available:true,version,cash,reserve:245,scenario,simulated:true}
    if(surface==='trade'&&noon())return {...common,surface,customer:'拾荒客',offers:offers.filter(r=>!r.owned).map(r=>
      ({...r,current_quote:staged===r.item?quote(r):null})),staged,
      assumed_resale_floor_per_750ml:29,purifier_has_power:false,
      can_dismiss:!staged, pending_owned:offers.filter(r=>r.owned&&!stored.has(r.item)).map(r=>r.item)}
    if(surface==='night'&&!noon())return {...common,surface,front_owned:newspaperStored?[]:[{item:'newspaper',name:'报纸'}],back_owned:[],
      entrance_report:'店门前垃圾和废料堆积，影响客流。',morning_report:ended?report():null,night_closed:ended,
      services:[{service:'janitorial',price:3,selected},{service:'required_base',price:11,selected:true}]}
    return {...common,surface,not_current_phase:true}
  }
  const report=()=>selected?'模拟：店面已被打扫干净，垃圾已清理。':'模拟：昨晚店面没有被打扫。'
  function act(snapshot,action,dispatch){
    if(ended)return rejected('fixture_day_closed')
    if(snapshot.version!==version)return rejected('fixture_stale_revision')
    const {type,item,expected_price,enabled}=action??{}
    const r=offers.find(r=>r.item===item&&!r.owned)
    if(!action||Object.keys(action).some(k=>!['type','item','expected_price','enabled'].includes(k)))return rejected('invalid_fixture_action')
    const keys=({quote_buy_one:['item'],buy_one:['item','expected_price'],return_to_guest:['item'],dismiss_guest:[],
      stow_owned:['item'],check_night:['enabled','expected_price'],finish_night:['expected_price']})[type]
    if(!keys||Object.keys(action).length!==keys.length+1||keys.some(k=>!Object.hasOwn(action,k)))return rejected('wrong_fixture_action_fields')
    if(type==='quote_buy_one'&&snapshot.surface==='trade'&&noon()&&r&&staged===null){staged=r.item}
    else if(type==='buy_one'&&snapshot.surface==='trade'&&noon()&&r&&staged===item&&quote(r)===expected_price&&cash-expected_price>=245){
      cash-=expected_price; r.owned=true; staged=null
    }else if(type==='return_to_guest'&&snapshot.surface==='trade'&&noon()&&r&&staged===item){staged=null}
    else if(type==='stow_owned'&&snapshot.surface==='trade'&&noon()&&!stored.has(item)&&offers.some(r=>r.owned&&r.item===item)){stored.add(item)}
    else if(type==='dismiss_guest'&&snapshot.surface==='trade'&&noon()&&!staged&&!offers.some(r=>r.owned&&!stored.has(r.item))){dismissed=true}
    else if(type==='stow_owned'&&snapshot.surface==='night'&&!noon()&&!newspaperStored&&item==='newspaper'){newspaperStored=true}
    else if(type==='check_night'&&snapshot.surface==='night'&&!noon()&&typeof enabled==='boolean'&&cash-14>=245&&expected_price===3){selected=enabled}
    else if(type==='finish_night'&&snapshot.surface==='night'&&!noon()&&newspaperStored&&expected_price===11+(selected?3:0)&&cash-expected_price>=245){
      cash-=expected_price;ended=true;version++
      return {status:'verified',receipt_id:`fixture:${dispatch}`,cash_after:cash,simulated:true,
        report:report(),advance_day:true}
    }else return rejected('fixture_precondition_rejected')
    version++
    return {status:'verified',receipt_id:`fixture:${dispatch}`,cash_after:cash,simulated:true,
      current_quote:type==='quote_buy_one'?quote(r):undefined,action:type}
  }
  return {mode:'fixture_no_game_writes',observe,act}
}
