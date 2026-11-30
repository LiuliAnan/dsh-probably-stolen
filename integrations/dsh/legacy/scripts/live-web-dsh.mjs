import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { once } from 'node:events'
import { readFileSync } from 'node:fs'
import { isAbsolute, join } from 'node:path'

// Explicit live QA driver. One verified local operator click per authorized day.
const [harness, dshHome, control, name, rawDays, ...extra] = process.argv.slice(2)
const days=Number(rawDays)
assert(harness&&dshHome&&control&&[harness,dshHome,control].every(isAbsolute)&&!extra.length
  &&/^APIbridge-test-DSH-[A-Za-z0-9_-]+$/.test(name)&&Number.isInteger(days)&&days>=1&&days<=14,
  'usage: node scripts/live-web-dsh.mjs <Harness.exe> <isolated DSH_HOME> <armed control root> <exact test name> <maximum days>')
const permit=JSON.parse(readFileSync(join(control,'permit.json'),'utf8'))
assert.equal(permit.name,name)
const cli=join(harness,'..','resources','app.asar','dsh','node_modules','@deepseek-ai','dsh-desktop-host','lib','cli.js')
const child=spawn(harness,['--expose-internals',cli,'--profile','pawnshop','--host','127.0.0.1','--port','0','--no-open'],{
  env:{...process.env,DSH_HOME:dshHome,ELECTRON_RUN_AS_NODE:'1',PAWNSHOP_DSH_CONTROL:control,PAWNSHOP_DSH_DATA:join(control,'live-web.sqlite3')},
  windowsHide:true,stdio:['ignore','pipe','pipe'],
})
const sleep=ms=>new Promise(r=>setTimeout(r,ms))
let log='';child.stdout.on('data',x=>log+=x);child.stderr.on('data',x=>log+=x)
const ended=once(child,'close')
try {
  let root;const dl=Date.now()+25_000
  while(!root&&Date.now()<dl&&child.exitCode===null){await sleep(250);root=log.match(/http:\/\/127\.0\.0\.1:[1-9][0-9]*/)?.[0]}
  assert(root,log)
  const url=root+'/pawnshop-console/api'
  async function state(){
    const res=await fetch(url,{signal:AbortSignal.timeout(18_000)})
    assert.equal(res.status,200)
    const s=await res.json()
    assert.equal(s.keeper.ok,true,JSON.stringify(s.keeper));assert.equal(s.keeper.data.name,name)
    assert.deepEqual(s.keeper.data.identity,permit.scope)
    return s
  }
  for(let i=0;i<days;i++){
    let s=await state(); const bootUntil=Date.now()+90_000
    if(s.keeper.data.status==='workbench_not_ready')console.log(JSON.stringify({test:name,phase:'waiting_for_native_preopening_surface'}))
    while(s.keeper.data.status==='workbench_not_ready'&&Date.now()<bootUntil){await sleep(1400);s=await state()}
    const keeper=s.keeper.data
    if(keeper.status==='limit_reached')break
    assert.equal(keeper.status,'ready',JSON.stringify(keeper.last_result??keeper))
    assert.match(s.operator_start_ref,/^[0-9a-f]{64}$/)
    const day=keeper.next_day,pace=String(day)===process.env.PAWNSHOP_QA_WATCH_DAY?'watch':'fast'
    const res=await fetch(url+'?keeper_start=1',{method:'POST',headers:{'Content-Type':'application/json',Origin:root,'X-Pawnshop-Token':s.edit_token},
      body:JSON.stringify({start_ref:s.operator_start_ref,pace}),signal:AbortSignal.timeout(20_000)})
    assert.equal(res.status,202,await res.text())
    console.log(JSON.stringify({test:name,slot:permit.scope.slot_id,day,pace,phase:'operator_click',cash:keeper.cash,rent:keeper.rent}))
    let current;const due=Date.now()+760_000
    const witnessed=new Set()
    do{
      await sleep(pace==='watch'?750:2400);current=await state()
      const w=current.keeper.data.guest_watch
      if(w&&!witnessed.has(w.ends_at_ms)){
        witnessed.add(w.ends_at_ms); console.log(JSON.stringify({test:name,day,watch:w.phase,guest:w.name,decisions:w.decisions}))
      }
    }while(current.operator_job?.running&&Date.now()<due)
    if(pace==='watch')assert(witnessed.size>=2,'watch did not surface through running console')
    assert(!current.operator_job?.running,'day unresolved, do not rerun')
    const r=current.keeper.data.last_result
    console.log(JSON.stringify({test:name,day,status:r?.status,reason:r?.reason,last:current.keeper.data.last_dispatch,
      cash_after:r?.cash_after,sales:r?.realized_water_sales?.map(row=>({ml:row.amount_ml,grade:row.grade,price:row.native_receipt_price})),
      package_buys:r?.package_buys?.map(row=>({ml:row.capacity_ml,price:row.receipt.price})),night:r?.night_ui_total,
      field:r?.field_issues,overnight:r?.overnight,job:current.operator_job?.status}))
    assert.equal(r?.status,'shift_verified','game stopped, inspect the receipt; never resend this day')
    assert.equal(r.day_before,day);assert.equal(r.day_after,day+1)
  }
} finally {
  if(child.exitCode===null)child.kill()
  await ended
}
