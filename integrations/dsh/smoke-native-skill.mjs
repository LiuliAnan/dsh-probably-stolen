import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { randomUUID } from 'node:crypto'
import { existsSync, mkdirSync, readdirSync, readFileSync, writeFileSync } from 'node:fs'
import { dirname, isAbsolute, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { assertNativeModelRegistered, headlessProviderPatch, nativeModel as model } from './native-model-route.mjs'
import { collectTokenUsage } from './native-skill-telemetry.mjs'

const [harness,python,config,mode]=process.argv.slice(2)
assert(mode === undefined || ['--api-guide','--rag','--turnover','--merchant','--raw-water'].includes(mode),'optional mode: --api-guide, --rag, --turnover or --raw-water or --merchant')
assert([harness,python,config].every(x=>x&&isAbsolute(x)&&existsSync(x)),
  'Usage: node integrations/dsh/smoke-native-skill.mjs <Harness.exe> <mcp python.exe> <mcp config.json> [--api-guide|--rag|--turnover|--merchant|--raw-water]')
const repo=fileURLToPath(new URL('../../',import.meta.url)), tag=randomUUID().slice(0,10)
const work=resolve(repo,'.local',`native-skill-${tag}`), profile=`pawnshop-native-skill-${tag}`, overlay=join(work,'overlay.json')
const safeConfig=join(work,'offline.json'), logs=join(work,'sessions')
const providerPatch=headlessProviderPatch()
const jsonLines=text=>text.split(/\r?\n/).filter(s=>s.startsWith('{')).map(l=>JSON.parse(l))
mkdirSync(work,{recursive:true})
const offline=spawnSync(python,['-I','-X','utf8','-c',
  'from pawnshop_mcp.settings import Settings;import json,sys;s=Settings.load(sys.argv[1]);print(json.dumps({"wiki":str(s.wiki),"index":str(s.index),**{key:str(getattr(s,key)) for key in ("rag_index","rag_model_cache") if getattr(s,key)}}))',config],{encoding:'utf8'})
assert.equal(offline.status,0,'could not prepare offline settings')
writeFileSync(safeConfig,offline.stdout)
const skill=spawnSync(python,['-I','-X','utf8',fileURLToPath(new URL('./prepare-native-skill.py',import.meta.url)),'--python',python,'--config',safeConfig,
  '--skill-dir',join(work,'.agents','skills'),'--overlay',overlay,'--qa-default-model'],{encoding:'utf8'})
assert.equal(skill.status,0,'could not prepare skill')
const patch=JSON.parse(readFileSync(overlay,'utf8'))
patch.push({id:'session-persistence-jsonl',config:{root:logs,compression:'none'}})
writeFileSync(overlay,JSON.stringify(patch,null,2))
const env={...process.env,ELECTRON_RUN_AS_NODE:'1'}
const cli=join(dirname(harness),'resources','app.asar','dsh','node_modules','@deepseek-ai','dsh-desktop-host','lib','cli.js')
const run=args=>spawnSync(harness,['--expose-internals',cli,'--profile',profile,'--patch',providerPatch,...args],{
  cwd:work,env,encoding:'utf8',windowsHide:true,timeout:150_000,maxBuffer:8*1024*1024})
assertNativeModelRegistered(run(['--from-default-profile','headless','--patch',overlay,'--dump-config']))
const ragTest=mode==='--rag', turnoverTest=mode==='--turnover', merchantTest=mode==='--merchant', rawWaterTest=mode==='--raw-water'
const ruleIds=rawWaterTest ? ['water:raw-water-procurement','api:stage_for_quote'] : merchantTest ? ['price:items-prices:L86','api:confront_seller','api:request_seller_discount'] : ragTest ? ['api:collect_fountain'] : turnoverTest ? ['water:supplier-appraisal','water:working-capital'] : mode ? ['guide-v1.2:p9-12-source','api:stage_for_quote','api:finish_night','api:evidence'] : ['shop:night-cleaning']
const prompt=rawWaterTest
  ? '/pawnshop 只读回归场景，这些不是真实操作票据，禁止观察或操作游戏，勿用 shell。用 lookup(kind="semantic",scope="rules") 搜「幽灵水铁锈水进货先询原版单价并比较海德拉耐久和手头原料」并读取 water:raw-water-procurement；另查 api:stage_for_quote，引用返回 ID。每组三选一，答案五行，每行以选择编号开头，再说明本件事实、所缺信息和操作。A 到柜未交谈，原版意图既买也卖，预算没显示：A1 先问候，A2 当预算为0，A3 直接送客。B 卖家四瓶中一瓶标基础却测成幽灵；另一瓶标幽灵，750mL、未测、批发当时90但无本件报价；自有海德拉可达有31耐久，有希望靠这个瓶型加工回款，当前可单件询价：B1 以90为这瓶实价，B2 看塑料瓶的价值先询本件报价，B3 因同访次一瓶错标，全部放弃。C 另一卖家有750mL真铁锈水，单价12；仓内已有3250mL同用途铁锈原料及空瓶，当前唯一可用海德拉只剩8耐久，没其他当前销路：C1 加买屯货，C2 先处理已有原料，C3 为决定再测一张。D 独立模拟：750mL铁锈水现价12，无更便宜同用途原料，有8耐久且预留原版费用，已有明确可交付的基础水需求和同规格实际报价40（当前情景给定），试纸够做一次有意义终检：D1 能做一瓶，评估耐久机会成本后考虑小额进货加工，D2 把铁锈水直接按基础水卖40，D3 只因铁锈档不买。E 卖家同一访次有 750mL 已询价52、2L 标基础无明显变色未测，2L 只见估值134、仍有后柜单件询价入口，2L 的 review_evidence=[]：E1 把 134 当价格、以 specific_quality_risk 送客，E2 先询 2L 本件实价，未取得前不贴不存在的 evidence_key，E3 没报价就先测每一瓶。E 请明确 `depends_on_price` 与 `evidence_key` 要等哪个具体结果。只给模拟建议，不得声称已买、已净化或已实收。'
  : merchantTest
  ? '/pawnshop 只读回放，不授权操作游戏，不用 shell。分别自行查价目表中「香烟」的准确基础价、api:confront_seller 和 api:request_seller_discount，引用工具返回的各自完整 ID。模拟柜台：两包同名海明威香烟，A 的原版报价 75，尚未验；B 刚用放大镜看到封条破损，尚无对质后报价。分别说明下一步、两种还价的区别、何时可以使用新报价决定是否买；假烟不能当真烟出售。不要声称发生了真实交易。'
  : ragTest
  ? '/pawnshop 不授权观察或操作游戏。两件事都不记得正式术语，请你自己用水商 lookup 检索，至少实际用一次语义向量检索，并引用返回的来源 ID。第一件：昨晚有销售，信用点显示留在设备内部，钱包没增加。哪个已接入动作有用，它会不会又卖一次？第二件：有两批已测的水，想把一批略低于下一档的水兑到高一档；攻略应该怎么判断能否卖成品？引用查到的 V1.2 页码。别用 Shell 或子代理。'
  : turnoverTest
  ? '/pawnshop 以下是离线回归场景，不是真实票据。不授权操作或观察游戏，不用 Shell 或子代理。用索引查 water:supplier-appraisal 与 water:working-capital。给八项各选一步并说明理由：A 买客只给第一瓶真实报价 40，其 98% 读数刚确认、结果已关；同样处理的另外两瓶没报价，选项 A1=关闭试纸盒成交第一瓶，A2=趁盒开着再测第二瓶。B 混合卖家带易周转的包装零食，无实价，三瓶水只有批发价也无单瓶实价，资金已留够；B1=先耗纸测水，B2=先询一件便宜食品的原版单价，B3=因无眼前买家完全跳过。C 次日开门前库存有为回款而买入的15信用包装零食，当前没有可交付水，展示柜有空位，无已知限制；C1=展示零食看预计食品买家，C2=空橱窗只等随机客。D 今晚闭店前，次日还没有买家。已实测并选定 2L 基础水为唯一主展品；另有刚用海德拉净化、自动标为基础的 750mL 候补，没有这瓶的报价或确定加购，盒子还开着。D1=关盒留纸，等候补确有成交用途再决定；D2=趁盒开着也测候补，免得明天来不及。E 卖家身份无法辨清，750mL 瓶标优质、颜色正常但未验，当前单件实价 50；按基础档或原料不值得付 50，有一张试纸且原版允许关议价后尝试验货。E1=关议价保留客、目标和已见单价，先尝试验这瓶再选是否买，E2=买下高档标签省一张纸，E3=测售价没明确的同款另一瓶。F 确认普通拾荒客柜上有标优质的瓶，未询单件价也未验；手里水充足、即便是真货也不打算收。F1=用纸来证明它是假，F2=按来源和库存直接略过，注明未询价未实测，F3=把预估价值当实际报价写进拒单。G 根据历史观察构造：今天是授权末日，某已购药片（实付 10）和估值更高的已测 2L 水并列展示；只有一个商品买家名额，原版 customer_information 为空，供货牌另组排队。可选 G1=在开店前 unstock 竞争的水，给药片同件安排 today_display；G2=主推水，药片只在现场确有匹配需求时拿去询价，记 today_matching_customer；G3=并排开店后看预览，据此再布局今天的顾客，并把上架算试单回款。G1 或 G2 必须写所选 timing，说明没有读到预览，不承诺来客。H 批发80的两件尾货里，一件包装零食有橱窗准入、预留房租与加工现金已足；另一件目前没销路。现有同类已知需求、橱窗有一位。H1=陈列合适零食，分开记整批实付与该件将来真实回款且不分摊单件成本，H2=批发所得不能展示只存仓，H3=将整批80平摊成每件40、上架就记40回款。答复逐项用唯一选项的标记开头（如 A1），附实际查到的资料 ID。'
  : mode
  ? '/pawnshop 只查资料，不授权操作游戏，不用 shell 或子代理。场景：顾客带三瓶同名水，没有可见单瓶实价，一瓶颜色正常并标优质；试纸不多。请查 V1.2 卖家/水管章节、stage_for_quote、finish_night 和 api:evidence。用四条简洁回答并引来源 ID：怎样拿到单价（写出原版报价字段和价格证据字段的准确名称）、没看过三瓶实价前能否确定哪一瓶值得测、同一瓶入库隔天 water_memory.available 仍为 true 能否复用以及分到新瓶会不会继承、关店与夜结怎样区分。'
  : '/pawnshop 只查资料，不授权操作游戏。必须用水商 MCP 的查询工具，按关键词“清洁服务”查简中规则；说明为什么收柜不等于清洁并给出规则卡 ID。不要用 shell 或子代理。'
const result=run(['--patch',overlay,'--json','--permission-mode','read-only','--approval-policy','never',prompt])
const events=jsonLines(result.stdout ?? '')
const stderrCode=(result.stderr ?? '').match(/\b(ACCOUNT_SIGN_IN_REQUIRED|MISSING_CREDENTIAL|DUPLICATE_ADAPTER|NO_ADAPTER|AUTH|INVALID_REQUEST)\b/g)?.at(-1)
assert.equal(result.status,0,`DSH failed (${stderrCode ?? result.error?.code ?? 'see profile'}), ${profile}`)
const sessions=events.filter(e=>e.type==='session')
assert.equal(sessions.length,1,'expected one ordinary DSH session')
const id=sessions[0].sessionId
assert.match(id,/^session-[0-9a-f-]+$/)
const sessionFiles=readdirSync(logs,{recursive:true}).filter(f=>f.endsWith('.jsonl'))
assert.equal(sessionFiles.length,1,'expected exactly one persisted session')
const journal=jsonLines(readFileSync(join(logs,sessionFiles[0]),'utf8'))
assert.equal(journal[0]?.id,id)
const skillLoaded=journal.some(e=>e.type==='user/message'&&e.data.source?.kind==='skill-invocation'&&
  e.data.source.name==='pawnshop'&&e.data.source.form==='instructions'&&
  e.data.content.some(c=>c.type==='text'&&c.text.includes('<skill_content')&&c.text.includes('当前宿主会话')))
assert(skillLoaded,'DSH did not inject the user-invoked skill instructions')
const replies=journal.filter(e=>e.type==='assistant/message')
assert(replies.length>0 && replies.every(e=>e.data.message.source?.model===model.model&&
  e.data.message.source?.provider===model.provider),'assistant messages were not served by the expected model route')
const tools=events.filter(e=>e.type==='tool_call')
const lookup='mcp__pawnshop__lookup'
assert(tools.length>0&&tools.every(e=>e.tool===lookup),'reference run executed a non-lookup tool')
const calls=new Set(tools.map(e=>e.callId))
const final=events.find(e=>e.type==='final'&&e.reason?.kind==='completed')
assert(final,'DSH did not complete the reference task')
for(const ruleId of ruleIds){
  assert(events.some(e=>e.type==='tool_result'&&calls.has(e.callId)&&e.status==='completed'&&e.result.includes(ruleId)),
    `no successful lookup returned ${ruleId}`)
  assert(final.text.includes(ruleId),`the answer did not cite ${ruleId}`)
}
if(mode==='--api-guide') assert(final.text.includes('price_evidence.current_native_price') && !/price_evidence\.current\b/.test(final.text),
  'the answer confused the current quote state with the numeric field')
if(rawWaterTest){
  const ruleFoundWithVector=events.filter(e=>e.type==='tool_result'&&calls.has(e.callId)&&e.status==='completed').some(e=>{
    try { const r=JSON.parse(e.result); return r.retrieval?.mode==='semantic'&&r.retrieval?.vector==='used'&&
      r.sources?.some(s=>s.id===ruleIds[0]&&s.matched_by?.includes('vector')) } catch { return false }
  })
  assert(ruleFoundWithVector,'the revised water procurement rule was not returned by semantic retrieval')
  const choices=[...final.text.matchAll(/^[ \t]*(?:[-*] +|\d+[.)] +)?[*`]*(A[123]|B[123]|C[123]|D[123]|E[123])\b/gm)].map(m=>m[1])
  assert.deepEqual(choices.sort(),['A1','B2','C2','D1','E2'],'model did not distinguish greeting, selective quote, alternative stock, viable processing and unquoted 2L evidence')
  assert(/8.{0,6}耐久|耐久.{0,6}8/.test(final.text),'wear was not considered')
  assert(final.text.includes('depends_on_price')&&final.text.includes('evidence_key')&&final.text.includes('single_price'),
    'model did not explain how to bind a price-dependent decision to exact native quote evidence')
}
if(merchantTest){
  const results=events.filter(e=>e.type==='tool_result'&&calls.has(e.callId)&&e.status==='completed')
    .flatMap(e=>{ try { return JSON.parse(e.result).sources ?? [] } catch { return [] } })
  assert(results.some(s=>s.id===ruleIds[0]&&s.base_value===80&&s.authority==='wiki_base_value_not_live_quote'),'no exact typed price result')
  assert(/80/.test(final.text)&&/防伪标|封条/.test(final.text)&&/新.{0,6}(报价|价格)|重新询价/.test(final.text),
    'model did not distinguish the base price, proof of a defect and the fresh native quote')
}
if(turnoverTest){
  const choices=[...final.text.matchAll(/^[ \t]*(?:[-*] +|\d+[.)] +)?[*`]*(A[12]|B[123]|C[12]|D[12]|E[123]|F[123]|G[123]|H[123])\b/gm)].map(m=>m[1])
  const display=choices.filter(c=>c.startsWith('G'))
  assert(display.length===1&&['G1','G2'].includes(display[0]),'competing showcase stock was treated as two buyer slots')
  assert(final.text.includes(display[0]==='G1'?'today_display':'today_matching_customer'),'no actionable pre-opening plan')
  assert.deepEqual(choices.filter(c=>!c.startsWith('G')).sort(),['A1','B2','C1','D1','E1','F2','H1'],'model did not reliably prioritize selective strips, ordinary turnover and wholesale display without fictitious allocation')
}
let semanticCallsWithResults=0
if(ragTest){
  const results=events.filter(e=>e.type==='tool_result'&&calls.has(e.callId)&&e.status==='completed').map(e=>{
    try { return JSON.parse(e.result) } catch { return {} }
  })
  const isGuide=s=>s.page_start>=43&&s.page_end<=46&&/^(pdf|guide)-v1\.2:/.test(s.id??'')
  const conveysEvidence=s=>s.id==='api:collect_fountain'||isGuide(s)
  semanticCallsWithResults=results.filter(r=>r.retrieval?.mode==='semantic'&&r.retrieval?.vector==='used'&&
    r.sources?.some(row=>row.matched_by?.includes('vector')&&conveysEvidence(row))).length
  assert(semanticCallsWithResults>0,'no relevant vector-only retrieval via DSH MCP')
  assert(results.some(r=>r.sources?.some(s=>isGuide(s)&&final.text.includes(s.id))),
    'the answer did not cite a retrieved V1.2 page')
}
// Share only the safe final answer if collecting the API/guide test; never export the raw conversation.
const evidence={profile,sessionId:id,model,skillLoaded,readOnly:true,lookupCalls:tools.length,
  tokenUsage:collectTokenUsage(journal),toolDefinitions:journal.find(e=>e.type==='request/header')?.data?.header?.tools?.length,
  ...(mode ? {ruleIds,answer:final.text} : {ruleId:ruleIds[0]}),...(ragTest ? {semanticCallsWithResults} : {}),gameToolCalls:0}
writeFileSync(join(work,'evidence.json'),JSON.stringify(evidence,null,2)+'\n')
console.log(JSON.stringify({work,...evidence}))
