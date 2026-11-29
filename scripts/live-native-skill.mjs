import assert from 'node:assert/strict'
import { spawn, spawnSync } from 'node:child_process'
import { randomUUID } from 'node:crypto'
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { dirname, isAbsolute, join } from 'node:path'
import { createInterface } from 'node:readline'
import { fileURLToPath } from 'node:url'
import { actionProjection, collectSessionTelemetry } from './native-skill-telemetry.mjs'

// Harness launcher only. It never chooses or issues a gameplay action.
const [harness,python,config,game,confirm,...modes]=process.argv.slice(2)
const dayMode=modes.find(x=>x.startsWith('--days='))
const dayLimit=dayMode?Number(dayMode.slice(7)):1
const focus=modes.find(x=>!x.startsWith('--days='))
const focusPrompts={
  '--focus-merchant':'本轮实机验收图鉴查价、进货验真和批发。先查看自有工具和已解锁按钮。若自然来客出售有可能周转的杂货，主动用 lookup(scope="prices") 查这件物品，再区分图鉴基础值与单件实价。对有明确买入可能的香烟，若有放大镜和原版动作，付款前验这件；只在确凿同件证据和原版按钮都有时对质，并复查新标签和报价。否则如有合适交易且已解锁普通折扣，可考虑小幅议价并复核反馈；不冒险凑动作、不给未验品按正品溢价。对有批发价值的货，核整批相对单件或少量优选多付多少、付款后现金和余货回款机会；若买下整批，次日评估用可准入的余货占商品橱窗或等合适买家。优先用同件真实成交核回款，而不是只追求上架。没遇到工具、来客或合适货如实记录。保留原版现金、顾客、商品来源，不注入测试货，不操作其它存档。',
  '--focus-raw-water':'本次验收幽灵水和低质水的实际营业机会。开门前若有原版入口，考虑同时用水成品引买家、水灯牌招卖家。来客到柜后交谈，明确买/卖、可见货和明示预算。自然卖家有幽灵水或铁锈水时，优先单件询一个价钱能影响选择的候选；比较真实进价、瓶型与已有原料/耐久、可能回款路径，自主决定是否买。若真的值得买，尽可能把这件货在授权内加工或转卖，使用原版独立核验，不靠预置货或强买。如果没有这样的候选，照常用自有原水做有实际销路的一小批。不要以加工、标签或估值冒充实收。仍要收柜、清洁、夜结。',
  '--focus-turnover':'本轮验收早期资金周转，商品招买家与灯牌找货源分别计划。来混合卖家时优先给有机会周转的一件食品或日用品询单价；有合理销路才小额试单，不因眼前无买家就一律拒收。付过钱还没卖的试单，次日开门前比较它和水争同一买家名额；选杂货时先布置能让它占位，选水时给杂货安排真实的备选回款窗口，不能把并排上架算已安排。预览不可见只按规则推断；开店后不再改当天来客。来卖水的逐瓶按本件原版单价及用途筛选；只用试纸解决能改变成交的读数。没遇到机会不硬凑，不预置顾客，不动非测试档。',
  '--focus-rag':'本轮还要验证原版现场能否查到资料。遇到第一个确实影响当前选择、但不知道资料 ID 的问题时，用 lookup 的 kind=semantic 以自然语言主动查询一次。结果不相关才换混合查询或查精确接口；只在实际采用时填入 decision.sources。不为验收制造顾客、交易或浪费耗材；以原版实况和正常夜结为准。',
  '--focus-network-entry':'本轮验收经营准备中的电话/人脉。优先用现有原版入口验证能否打开店内电话、查看已知联系人和可达的人脉报价；有需要才读自有王尔德名片。遇到原版限制就停止尝试，照常经营。入手何种能兑现的水商补货/供电由你依据当天现金、前置和租金储备选择，不为了验按钮买无用服务；没有合适项目就退出。已开的人脉页和电话在开店前关好。不得为触发测试预设顾客、加钱或更换存档，仍要空柜关店和晨报核账。',
  '--focus-infrastructure':'本轮验收设备对水商的实际用途。先用 lookup 查水瓶打印、充电及净水。先做开局打印小批次，不先开没有业务需求的电话和档案箱；若有原版水瓶打印机及电量，结合销路补一个合适规格，核对新瓶和实际耗电后取回；有已经确认不值得零售的原水时，可在值得回收容器的情况下排水再装可用原料（不倒好水，不浪费试纸）。选货、加工、盈亏取舍仍由你决定。如自然遇到退休水商，先比较原版台式机单件实价和打印机里可取回的那节余电；有资金、原水和今晚可用电时，可在关店前准备一次正常夜净化。授权最后一晚不等于续局资产没价值。扫描仪等只在自然出现且合理时入手，不能用开发准备。先确定买家真正收水再动耗材。每晚正常收柜、清洁并核账，没出现机会如实说明。',
  '--focus-business-cycle':'本轮验收合理营业而非动作打卡。开业前查看开局商品、原料、可达设备、资金和展示引来的客户，尽量形成先回款再扩大进货的循环。有可用设备时自行考虑一小批原料分装净化、终检、正确贴标、陈列和出售；缺条件时用现成可售品，不盲买设备。开局原料有攻略线索，不为了知道同批已知信息浪费试纸。每轮需处理自然来的卖家和买家、清柜，核实原版账目和夜间清洁。',

  '--focus-negotiation-quality':'本轮关注预算匹配与先验后买，仍以真实营业收益为准。开门前先盘点自有水和小规格空瓶，若已有能交付的水，优先陈列一件成品和供货牌以同时吸引自然水买家与卖水客；否则先评估少量便携加工能否做出可售水，不用原料代替成品引流，也不强占杂货展示位。本轮保留至少一个能当场分装的空瓶候选（若原本就有），不把所有空瓶先灌满。如买家当前预算或需求不适合整瓶，而自有较高档水能分出可交付的小规格，先记下原报价，关议价但不要送客，在同一次访次按原版可用入口操作，再核对小瓶实际原价和利润，是否成交由你决定。对自然卖家逐瓶看实价；按低一档就不值现价且检测确会改变取舍时，优先报价后、付钱前测该瓶。无条件不硬凑或重复用纸；可回款的食物和日用品照常考虑，收柜清洁后如实报告做到与未做到的部分。',
  '--focus-business-supplier':'这轮交叉验收供货与回款。开店前可同时比较一个真能交付的水产品与供货霓虹牌，分别影响哪组顾客；这是水龙头的独立档交叉验收：在有合适自有空瓶及原版入口时，实际用水龙头接满一批可周转的原料，具体选瓶、是否检测或加工由你判断。不倒掉已可卖的好水。逐瓶看自然卖水客的实价、有用水量和风险；一张试纸留给最可能改变决策的候选或确实准备出售的成品。若真有批发，比较整批成本和单件报价，不硬凑批发或盲买设备。仍应收柜、清洁、原版核账，没遇到机会如实报告。',
  '--focus-supplier':'本轮希望覆盖卖水供应：如开门前可展出原版水霓虹灯牌，请优先展出它来招揽卖水客；购买什么仍由你按现场实价和用途判断。',
  '--focus-retail':'本轮目标是验证回款：如有适合出售的开局库存，优先用商品展示吸引买家，而不是只展供货招牌；实际卖什么由你按买家的需求、可见质量和原版买方出价决定。对无明确销路的额外库存控制规模；有合理回款路径时也不要一律拒收。',
  '--focus-display-notice':'本次另需复现原版营业中补陈列的说明：正常接待并处理报价，所有顾客接待完后、关店前，从可用选项中选合适的自有商品补一次展示；如果原版出现已识别的说明 “当天上架明天生效”，确认后仍要继续原版清洁及夜结。商品和交易仍由你决定。',
  '--focus-water-strip':'这是独立档的试纸验收：请在开店前比较可见标签、同批记忆与未来净水或销售用途，然后在确有工具与候选的情况下自主选择一件对决策有参考价值的水，实际只测一次。优先考虑不宜单凭标签定价的原料。关读数、关盒，核对同件历史样本，继续接客、空柜清洁和夜结；不要让验收成为重复检测其他水的理由。',
  '--focus-strip-supplier':'本轮关注自然来的卖水顾客。开店前如有水霓虹灯牌可展示招揽水源。先询有可能买的具体水瓶实价，价格和用途完全不合适就不测；有一件标签不够可信、实测会改变买或不买时，在不送客的情况下关议价，然后用至多一张试纸测这件顾客的水。关闭面板和盒子，按本来经营判断处理该件。不为这次测试额外采购试纸盒。没有合适卖水客或样本就如实报告，不用开局库存凑测试。',
  '--focus-counter-occlusion':'本轮关注天然出现的多件供货：完整观察后，优先给一种有可能周转的商品做单件询价。如果议价板遮挡前柜，仍看原版明确的单件报价和可用买卖选项，值不值得成交由你决定；关面板后再完整清点、收柜和送客。没有这种客人就照常营业和夜结，不要为制造遮挡反复操作。',
}
assert(modes.length===Number(Boolean(dayMode))+Number(Boolean(focus)) && (!focus||Object.hasOwn(focusPrompts,focus)) &&
  (!dayMode||/^--days=[1-7]$/.test(dayMode)) && [harness,python,config,game].every(x=>x&&isAbsolute(x)&&existsSync(x)) && confirm==='--confirm-named-test',
  `Usage: node scripts/live-native-skill.mjs <Harness.exe> <Python.exe> <config.json> <game-directory> --confirm-named-test [--days=1..7] [${Object.keys(focusPrompts).join('|')}]`)
const repo=fileURLToPath(new URL('../',import.meta.url)), tag=randomUUID().slice(0,12)
const profile=`pawnshop-native-live-${tag}`, work=join(repo,'.local',profile), control=join(work,'control'), overlay=join(work,'overlay.json')
const journalRoot=join(work,'sessions'), skillServer=join(repo,'bridge','skill_mcp.py')
const env={...process.env,ELECTRON_RUN_AS_NODE:'1'}
const cli=join(dirname(harness),'resources','app.asar','dsh','node_modules','@deepseek-ai','dsh-desktop-host','lib','cli.js')
const base=['--expose-internals',cli,'--profile',profile]
const py=(script,...args)=>spawnSync(python,['-I','-X','utf8',script,...args],{
  encoding:'utf8',windowsHide:true,timeout:90_000})
mkdirSync(work,{recursive:true})
let child, cancelled=false, timeout
function stop(){
  if(existsSync(join(control,'skill-grant.json'))){
    const result=py(skillServer,'stop','--root',control)
    if(result.status!==0) console.error('STOP could not be recorded; inspect the control directory before reusing the game.')
  }
}
for(const signal of ['SIGINT','SIGTERM']) process.once(signal,()=>{ cancelled=true; stop(); child?.kill() })
try {
  const ready=py(skillServer,'await-menu','--config',config)
  if(ready.status!==0) {
    const code=ready.stderr?.trim()
    const diagnostic=['active_or_stopped_game_session','main_menu_version_config_or_dialog_blocked',
      'main_menu_not_observed_before_timeout'].includes(code)?code:'main_menu_check_failed'
    throw new Error(`No verified idle game main menu (${diagnostic}). Existing saves and dialogs were left unchanged.`)
  }
  const prepared=spawnSync(harness,[...base,'--from-default-profile','headless','--dump-config'],{
    cwd:work,env,encoding:'utf8',windowsHide:true,timeout:30_000,maxBuffer:8*1024*1024})
  assert.equal(prepared.status,0,'DSH could not prepare an isolated profile')
  console.log(JSON.stringify({event:'prepared',work}))
  const arm=py(skillServer,'arm-new','--config',config,'--game',game,'--root',control,'--confirm-named-test','--days',String(dayLimit))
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
  const task=`/pawnshop 我明确授权在这个全新独立水商测试档（槽位 ${slot}）经营第 1 天至第 ${dayLimit} 天（含），授权码 ${code}。只用水商 MCP，不可调用其他执行工具。请尽量自己经营完整授权营业期，不要只说计划。逐客看货和实价，特别核对卖水客户的每瓶水、合适杂货周转、顾客离开前清柜，关店核对清洁价和可用现金。${dayLimit>1?'中途各晚核账后，只用当前可用的 ack_morning_report 进入下一天；':''}授权最后一晚停在次晨报告。若游戏动作回执未知，立即停并说明可见状态，不许重复。每次 act 提交简短公开决策摘要；回执若已附带新观察，直接用它做下一步，不另读或用旧编号；退货或送客时逐件记录有价值但未选的商品及原因。不要复述授权码、租约或内部思维。${focus ? '验收重点只说明遇到机会时多核验哪一环，不替代正常经营。准备开门时，分别决定如何招买家回款与如何找卖家供货；如果有可交付的商品或低成本可以准备一件，不要只挂供货灯牌就开门。' + focusPrompts[focus] : ''}`
  child=spawn(harness,[...base,'--patch',overlay,'--json','--permission-mode','read-only','--approval-policy','never','-'],
    {cwd:work,env,windowsHide:true,stdio:['pipe','pipe','pipe']})
  child.stdin.on('error',()=>{})
  child.stdin.end(task,'utf8')
  const stderrCodes=new Set(), toolCalls=new Map()
  let sessionId, resultKind
  child.stderr.on('data',data=>{
    for(const match of data.toString().matchAll(/\b(ACCOUNT_SIGN_IN_REQUIRED|MISSING_CREDENTIAL|DUPLICATE_ADAPTER|NO_ADAPTER|INVALID_REQUEST)\b/g)) stderrCodes.add(match[0])
  })
  const lookup='mcp__pawnshop__lookup', observe='mcp__pawnshop__observe', act='mcp__pawnshop__act'
  let otherTools=0, previewOmissions=0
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
      if(tool!==act) return
      let row
      try { row=actionProjection(JSON.parse(e.result)) } catch {}
      if(!row){previewOmissions++; row={status:'journal_pending'}}
      console.log(JSON.stringify({event:'action',...row}))
    }
    if(e.type==='final') resultKind=e.reason?.kind
  })
  const outcome=await new Promise((resolve,reject)=>{
    timeout=setTimeout(()=>{ cancelled=true; stop(); child.kill() },(12+8*dayLimit)*60_000)
    child.once('error',reject)
    child.once('close',(code,signal)=>resolve({code,signal}))
  })
  let telemetry, telemetryError
  try { telemetry=collectSessionTelemetry(journalRoot,sessionId) }
  catch(e){telemetryError=/^native_skill_journal_[a-z_]+$/.test(e.message)?e.message:'native_skill_journal_unavailable'}
  const result={...outcome,slot,sessionId,resultKind,cancelled,dayLimit,focus:focus??null,
    ...telemetry, otherTools:Math.max(otherTools,telemetry?.otherTools??0),
    telemetrySource:telemetry?'dsh_persisted_journal':undefined,telemetryError,previewOmissions,
    finished:existsSync(join(control,'skill-finished.json')),ending:existsSync(join(control,'skill-ending.json'))?'buyout':null,pending:existsSync(join(control,'pending')),
    stderrCodes:[...stderrCodes]}
  writeFileSync(join(work,'result.json'),JSON.stringify(result,null,2)+'\n')
  console.log(JSON.stringify({event:'ended',...result,actions:result.actions?.length}))
  stop()
  const report={summary:join(work,'decision-review.json'),markdown:join(work,'decision-review.md')}
  const checked=py(join(repo,'scripts','verify-native-skill.py'),work,'--summary',report.summary,'--markdown',report.markdown)
  if(checked.status===0) console.log(JSON.stringify({event:'public_review_exported',...report}))
  else console.error('Public review could not be independently verified; keep the stopped QA save for inspection.')
  const verifiedClip=telemetryError==='native_skill_journal_clipped_action' && checked.status===0
  if(result.code!==0||(!result.finished&&!result.ending)||result.pending||result.otherTools||(telemetryError&&!verifiedClip)||checked.status!==0) process.exitCode=1
} finally {
  clearTimeout(timeout)
  stop()
}
