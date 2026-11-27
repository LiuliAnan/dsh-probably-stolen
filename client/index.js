window.__ModuleLoader__.load({
  id:'dsh-probably-stolen',
  factory:(require)=>{
    const React=require('react'),h=React.createElement
    const {useState,useRef,useEffect}=React
    const url='/pawnshop-console/api'
    const type='dsh-probably-stolen-panel',kind='pawnshop-console'
    const color={soft:'var(--dsw-alias-label-secondary,#586777)',accent:'var(--dsw-alias-state-business-primary,#4563e9)',
      bg:'var(--dsw-alias-bg-layer-2,rgba(127,127,127,.09))',line:'var(--dsw-alias-border-l2,rgba(127,127,127,.25))'}
    const box={border:'1px solid '+color.line,borderRadius:12,padding:12,display:'grid',gap:8,overflowWrap:'anywhere'}
    const button={border:'1px solid '+color.line,borderRadius:8,padding:'4px 9px',color:'inherit',background:color.bg,cursor:'pointer'}
    const field={display:'block',width:'100%',font:'inherit',padding:8,border:'1px solid '+color.line,
      background:color.bg,color:'inherit',borderRadius:7,resize:'vertical'}
    const marked={...button,color:color.accent,fontWeight:650}
    const faint={color:color.soft,fontSize:12}
    const labels={shift:'日常盘点',restock:'采购与补货',trade:'逐客交易',night:'夜结与租金',buyout:'许可与买断'}
    const keeperStatus={disarmed:'未授权',ready:'可以经营',running_or_unresolved:'执行中／回执待确认',needs_review:'已暂停 · 需要核对',stopped:'已由操作者停止',limit_reached:'已达到授权天数',scope_unavailable:'专用测试档未连接',scope_or_day_changed:'原版档或天数不匹配',finance_unavailable:'现金或租金观测缺失',workbench_not_ready:'开局界面尚未就绪：等原版提示退场、库存和后柜台可操作后再开始'}
    const issueLabels={need_final_test:'没有足够的成品检测试纸',native_source_unavailable:'仓库与水管暂无可核验的原水',missing_reusable_empty_containers:'缺少可复用量具或包材',power_or_machine_unavailable:'净水器或供电未就绪',postnight_below_retail_grade:'出水不够零售等级，已留样',water_slot_not_empty_or_reachable:'净水器水槽未清空或不可操作',no_display_space_for_existing_batch:'成品暂无可用陈列位',stored_lot_needs_recheck:'旧批次的液体证据失效，已转待检'}
    const watchDecision={submit_sale:'决定售水',sale_verified:'售水实收',try_different_bottle:'拒绝该瓶报价',no_sale:'不出售',
      buy_empty_packaging:'收空瓶',no_purchase:'不进货',no_deal:'不成交',no_staple_purchase:'不收杂货',
      return_staple_to_customer:'退回杂货',decline_raw:'不收原水',submit_strip_kit_buy:'补试剂盒',
      strip_kit_buy_verified:'试剂盒已成交',return_strip_kit_to_supplier:'退回试剂盒',skip_strip_restock:'不补试剂盒',
      close_network_without_purchase:'关闭人脉页，不购买',cooperate_with_inspection:'接受原版盘查'}
    const watchReason={water_quote_meets_operating_policy:'需求、报价和贡献都符合',native_water_receipt_verified:'已核对原版钱包入账',
      water_quote_below_grade_floor:'低于该档水的底价',water_quote_below_cost_and_contribution:'不够覆盖直接成本与最低贡献',
      native_demand_budget_or_offer_unverified:'原版需求、预算或报价未核实',matching_water_held_after_native_quote:'报价不合适，留到以后卖',
      no_verified_matching_water_left:'没有符合需求的已验水',no_matching_safe_stock_within_budget:'预算内没有合适的安全库存',
      no_current_native_budget:'未显示买家预算',verified_empty_bottle_native_quote:'空瓶价格符合包材预算',
      no_whitelisted_food_drink_or_household_good:'没有可低风险转售的食品、饮料或日用品',
      no_supported_trade_path_for_visible_offer:'本次没有支持的交易',raw_no_verified_processing_capacity:'没有可核实的净化产能',
      raw_volume_outside_verified_processing_range:'原水规格超出已验证的小批范围',protect_water_capital_check_native_quote:'报价不适合，保留周转金',
      water_trade_already_unlocked_and_no_authorized_network_spend:'水资源交易已解锁，本轮不支付人脉费用',
      sole_original_accept_option_no_bribe_or_other_commitment:'唯一原版选项是配合检查'}
    const programs={water:'水商主业＋低本周转',mixed:'基础水与杂货周转',source:'补原水与周转',upgrade:'专用净水工艺试产'}
    const date=v=>v?new Date(v).toLocaleString():'—'
    const small=(text)=>h('div',{style:faint},text)
    const title=(text)=>h('strong',{style:{fontSize:14}},text)
    const pre=(val)=>h('pre',{style:{maxHeight:430,overflow:'auto',background:color.bg,borderRadius:8,padding:8,
      margin:0,fontSize:11,whiteSpace:'pre-wrap',overflowWrap:'anywhere'}},typeof val==='string'?val:JSON.stringify(val,null,2))
    const expand=(label,value)=>h('details',null,h('summary',{style:{cursor:'pointer',fontSize:12}},label),pre(value))
    const draft=(strategy,base=strategy.revision)=>({base,goal:strategy.goal,playbook:strategy.playbook,notes:strategy.notes,game_guide:strategy.game_guide,operating_policy:{...strategy.operating_policy}})
    function GuideText({body,label='生效的游戏总纲全文'}){
      const sections=[]
      let heading=null,lines=[]
      for(const line of body.split(/\r?\n/)){
        if(line.startsWith('## ')){sections.push({heading,lines});heading=line.slice(3);lines=[]}
        else if(line.trim())lines.push(line)
      }
      sections.push({heading,lines})
      const renderLines=ss=>ss.map((line,i)=>line.startsWith('# ')?h('strong',{key:i,style:{display:'block',fontSize:16}},line.slice(2)):
        h('p',{key:i,style:{margin:'7px 0',lineHeight:1.6,whiteSpace:'pre-wrap'}},line.startsWith('- ')?'• '+line.slice(2):line))
      return h('article',{'aria-label':label},...sections.map((section,i)=>section.heading
        ?h('details',{key:i,open:i===1||undefined,style:{marginTop:8}},h('summary',{style:{fontWeight:600,cursor:'pointer'}},section.heading),...renderLines(section.lines))
        :h('div',{key:i},...renderLines(section.lines))))
    }
    async function api(suffix='',options){
      const res=await fetch(url+suffix,{cache:'no-store',...options})
      try {const payload=await res.json();if(!res.ok)throw Error(payload.error||'request_failed');return payload}
      catch(e){if(e instanceof SyntaxError)throw Error('控制台端点不可用，请确认插件与网页在同一 DSH 实例。');throw e}
    }

    function Panel(){
      const [state,setState]=useState(null),[round,setRound]=useState(null),[selection,select]=useState(''),[memory,setMemory]=useState([])
      const [mode,setMode]=useState('round'),[editor,setEditor]=useState(null),[versions,setVersions]=useState([])
      const [bridgeGuide,setBridgeGuide]=useState(null),[bridgeGuideError,setBridgeGuideError]=useState('')
      const [guideEdit,setGuideEdit]=useState(false)
      const [stopConfirm,setStopConfirm]=useState(false),[stopPending,setStopPending]=useState(false)
      const [starting,setStarting]=useState(false),[pace,setPace]=useState('watch')
      const [rule,setRule]=useState(null), ruleSeq=useRef(0)
      async function openRule(id){
        const seq=++ruleSeq.current;setRule({id})
        try {const {card}=await api('?rule='+encodeURIComponent(id));if(seq===ruleSeq.current)setRule({id,card})}
        catch(e){if(seq===ruleSeq.current)setRule({id,error:e.message})}
      }
      const [error,setError]=useState(''),[notice,setNotice]=useState(''),[saving,setSaving]=useState(false)
      const token=useRef(''),seq=useRef(0), stateSeq=useRef(0)
      useEffect(()=>{
        let alive=true,timer
        async function poll(){let interval=4500
          try{const generation=++stateSeq.current;const data=await api();
            if(data.model_live?.running||data.model_probe?.running||(data.operator_job?.running&&data.operator_job.pace==='watch'))interval=1000
            if(alive&&generation===stateSeq.current){token.current=data.edit_token;setState(data);setError('')}}
          catch(e){if(alive)setError(String(e.message))} finally{if(alive)timer=setTimeout(poll,interval)}}
        poll();return()=>{alive=false;clearTimeout(timer)}
      },[])
      const id=selection||(state?.rounds?.[0]?.id??'')
      const selected=state?.rounds?.find(r=>r.id===id)
      const update=selected?`${selected.reported}:${selected.input_size}:${selected.notes_size}`:''
      useEffect(()=>{
        if(!id){setRound(null);return}
        const i=++seq.current
        if(id!==round?.id)setRound(null)
        api('?round='+encodeURIComponent(id)).then(x=>{if(i===seq.current){setRound(x.round);setMemory(x.memory)}})
          .catch(e=>{if(i===seq.current)setError(String(e.message))})
        return()=>{seq.current++}
      },[id,update])
      async function loadVersions(){
        try{setVersions((await api('?versions=1')).versions)}catch(e){setNotice(e.message)}
      }
      function openEdit(){
        if(!state)return
        setEditor(e=>e||draft(state.strategy));setMode('edit');setNotice('')
        void loadVersions()
      }
      async function openBridgeGuide(){
        setMode('bridge');setBridgeGuideError('')
        if(bridgeGuide!==null)return
        try{setBridgeGuide((await api('?bridge_guide=1')).body)}catch(e){setBridgeGuideError(e.message)}
      }
      function editGuide(){
        setEditor(e=>e||draft(state.strategy));setGuideEdit(true);setNotice('')
        void loadVersions()
      }
      async function publish(){
        setSaving(true)
        try{
          const x=await api('',{method:'POST',headers:{'Content-Type':'application/json','X-Pawnshop-Token':token.current},body:JSON.stringify(editor)})
          ++stateSeq.current
          setState(s=>({...s,strategy:x.strategy}));setEditor(draft(x.strategy))
          setVersions(v=>[x.strategy,...v.filter(r=>r.revision!==x.strategy.revision)])
          setNotice('已发布 r'+x.strategy.revision+'；用于后续经营参考。')
        }catch(e){setNotice(e.message==='revision_conflict'?'另一个面板已发布新版本，本稿保留。复制草稿后点击“从当前版本重开”。':e.message==='invalid_operating_policy'?'经营参数不合法：请填写有效整数；售水底价必须大于 0，并按基础、优质、纯水递增或持平。':e.message)}
        finally{setSaving(false)}
      }
      const keeper=state?.keeper?.data, outcome=keeper?.last_result, plan=keeper?.current_plan||outcome?.plan, profit=outcome?.profit_evidence
      const receipt=keeper?.last_dispatch, measured=outcome?.upgrade_events?.findLast(r=>r.event==='overnight_sample_verified')
      const watching=keeper?.guest_watch
      async function startKeeper(){
        const ref=state?.operator_start_ref
        if(starting||!ref)return
        setStarting(true);setNotice('')
        try{
          const x=await api('?keeper_start=1',{method:'POST',headers:{'Content-Type':'application/json','X-Pawnshop-Token':token.current},
            body:JSON.stringify({start_ref:ref,pace})})
          ++stateSeq.current
          setState(v=>({...v,operator_job:x.job,operator_start_ref:null}))
          setNotice('已提交水商基线任务。原版回执确认后才算完成。')
        }catch(e){setNotice(e.message)}finally{setStarting(false)}
      }
      async function stopKeeper(){
        if(stopPending)return
        setStopConfirm(false);setStopPending(true)
        try{
          await api('?keeper_stop=1',{method:'POST',headers:{'X-Pawnshop-Token':token.current}})
          setNotice('已停止后续派发。若已有原版操作在途，先核对最后回执。')
          const generation=++stateSeq.current;const data=await api()
          if(generation===stateSeq.current){token.current=data.edit_token;setState(data)}
        }catch(e){setError(String(e.message))}finally{setStopPending(false)}
      }
      const native=state?.model_live
      const probe=native??state?.model_probe
      const modelEndpoint=native?'model_live':'model_probe' 
      const [probeScenario,setProbeScenario]=useState('affordable'),[probePending,setProbePending]=useState(false)
      async function changeProbe(command){
        if(probePending||!probe)return
        setProbePending(true);setNotice('')
        try{
          const args=command==='start'?{command,scenario:native?state.model_live_scenario:probeScenario}:{command}
          const {job}=await api(`?${modelEndpoint}=1`,{method:'POST',headers:{'Content-Type':'application/json','X-Pawnshop-Token':token.current},
            body:JSON.stringify(args)})
          ++stateSeq.current;setState(s=>({...s,[modelEndpoint]:job}))
        }catch(e){setNotice(e.message)}finally{setProbePending(false)}
      }
      const liveAudit=state?.bridge?.data?.executor_audit
      const b=state?.bridge?.data?.bridge, game=round?.input?.game, live=game?.live, report=round?.report
      const loading=state===null&&!error
      const editorField=(key,label,rows,maxLength)=>h('label',{style:{display:'grid',gap:4}},title(label),
        h('textarea',{rows,maxLength,value:editor[key],style:field,disabled:saving,onChange:e=>setEditor({...editor,[key]:e.target.value})}))
      const routeCard=game?h('div',{style:box},title('轮次快照 / 非当前实时'),
        small(`${labels[round.topic]||round.topic} · r${round.revision} · ${date(round.created)}`),
        live?.available?small(`第 ${live.run?.day_counter??'—'} 天 · 现金 ${game.rule_plan?.cash??'—'} · 存档 ${live.identity?.slot_id??'—'}`):small(`未能核实现场：${live?.reason||'不明'}`),
        expand('实际送给模型的动态输入',round.input),
        ...(round.input.bridge_reads??[]).map(read=>h('details',{key:read.id},
          h('summary',{style:{cursor:'pointer',fontSize:12}},`APIbridge · ${read.operation} (${read.resource})`),
          small(`${read.id} · 第 ${read.day} 天 · ${date(read.at)}`),pre(read))),
        game.executor_audit?expand('同档独立执行器原版审计摘要',game.executor_audit):null):null
      const sourceCard=game?h('div',{style:box},title('攻略证据'),small('社区 Wiki 和规则卡不是当前报价，也不是授权。'),
        ...[...game.sources,...(round.input.extra_sources??[])].map((s,i)=>h('details',{key:s.id+'-'+i},
          h('summary',{style:{fontSize:12,cursor:'pointer'}},s.title||s.id),small(s.id),
          small(s.line_start?`原文第 ${s.line_start}–${s.line_end} 行`:s.authority),
          s.source?small(s.source):null,pre(s.excerpt||s.body||''))),
        game.sources.length||round.input.extra_sources.length?null:small('没有可用的 Wiki 摘录。')):null
      const publishControls=editor&&state?h(React.Fragment,null,
        small(`草稿基于 r${editor.base}；一并发布执行参数和建议文字；已启动的一天仍用其启动时的快照。`),
        h('div',{style:{display:'flex',gap:6,flexWrap:'wrap'}},
          h('button',{type:'button',style:marked,disabled:saving||!editor.goal.trim()||!editor.game_guide.trim(),onClick:publish},saving?'保存中…':'发布版本'),
          h('button',{type:'button',style:button,disabled:saving,onClick:()=>{setEditor(draft(state.strategy));setNotice('已用当前生效版本重开草稿。')}},'从当前版本重开')),
        versions.length?h('label',null,small('载入旧版本为草稿，发布后生成新版本。'),
          h('select',{style:field,value:'',disabled:saving,onChange:e=>{if(e.target.value==='')return;const old=versions.find(v=>String(v.revision)===e.target.value);if(old){setEditor(draft(old,state.strategy.revision));setNotice('已载入旧版本草稿，未发布。')}}},
            h('option',{value:''},'选择历史版本'),...versions.map(v=>h('option',{key:v.revision,value:v.revision},`r${v.revision} · ${date(v.created)}`)))):null,
        notice?h('div',{role:'status',style:faint},notice):null):null
      return h('div',{style:{display:'grid',alignContent:'start',gap:12,padding:12,maxHeight:'100%',overflowY:'auto'}},
        h('header',{style:{display:'grid',gap:4}},h('strong',{style:{fontSize:18}},'深空当铺 · 经营控制台'),
          small(native?'独立原版测试档 · DeepSeek Flash 单步操作 · 本机审计':'原版只读观察 · 模型离线回放 · 本机 SQLite')),
        probe?h('section',{style:box,'aria-label':native?'DeepSeek Flash 原版验收':'DeepSeek Flash 离线回放'},title(native?'DeepSeek Flash 原版验收':'DeepSeek Flash 离线回放'),
          small(native?'仅限已授权的新建验收档。每个动作由 DeepSeek Flash 选择；暂停后不再派发，在途回执仍会核对。':'调用真实模型；只操作模拟数据，不打开游戏、不改存档。'),
          native?small(`${state.model_live_scenario==='shift'?'首日营业到次日报告':'建账、开店、叫第一位客人'} · 已核验 ${native.verified_native_steps??0} 步`):null,
          small(`${probe.actual_model?.model??probe.requested_model?.model??'—'} · ${probe.status} · 模型响应 ${probe.model_messages??0} 次`),
          probe.reason?small(`回合状态：${({NO_ADAPTER:'未配置指定模型；没有其他模型或规则代玩',operator_paused:'已按你的请求暂停',completed:'模型回合结束'})[probe.reason]??probe.reason}`):null,
          native?null:h('select',{style:field,value:probeScenario,disabled:probe.running||probePending,onChange:e=>setProbeScenario(e.target.value)},
            h('option',{value:'affordable'},'三瓶水 · 低价'),h('option',{value:'overpriced'},'三瓶水 · 高价'),h('option',{value:'cleanup'},'收柜与夜间清洁')),
          h('button',{type:'button',style:marked,disabled:probePending||Boolean(native&&!native.running&&native.status!=='idle'),onClick:()=>void changeProbe(probe.running?'stop':'start')},probe.running?(native?'暂停经营':'暂停回放'):(native?'用 DeepSeek Flash 开始原版测试':'用 DeepSeek Flash 测试')),
          probe.actions?.length?expand(native?'模型动作与原版回执':'模型动作与模拟回执',probe.actions):null):null,
        h('section',{style:box,'aria-label':'水商店主'},title('水商店主 · 工艺与利润'),
          small(keeper?keeperStatus[keeper.status]||keeper.status:state?.keeper?.error||'正在读取执行器…'),
          keeper?.identity?small(`槽 ${keeper.identity.slot_id} · 第 ${outcome?.day_after??keeper.next_day} 天 / 授权 ${keeper.day_limit} 天${Number.isInteger(keeper.cash)?` · 现金 ${keeper.cash} · 当期租金 ${keeper.rent??'未知'}`:''}`):null,
          plan?small(`${programs[plan.program]||plan.program}：${plan.reason}`):null,
          receipt?small(`第 ${keeper.last_dispatch_day??'—'} 天最近原版动作：${receipt.operation??'—'} · ${receipt.status??(receipt.observed?'已核后态':'已记意图')} · ${receipt.request_id??'—'}`):null,
          outcome?.reason?small(`暂停原因：${outcome.reason}`):null,
          outcome?.water_batch?small(`本轮测量：${outcome.water_batch.product.grade} ${outcome.water_batch.product.purity}% · ${outcome.water_batch.amount_ml}mL`):null,
          measured?small(`同容器过夜复测：${measured.before?.purity!=null?`${measured.before.purity}%`:`${measured.before?.grade_label??'原水'}（未测）`} → ${measured.after.purity}% · ${measured.volume_ml}mL`):null,
          profit?small(`原版水款 ${profit.realized_water_receipts} · 杂物已实现毛差 ${profit.same_item_misc_realized_margin} · 净水机支出 ${profit.purifier_cash_paid} · 累计钱包变化 ${profit.cumulative_wallet_movement_not_profit}（非水净利）`):null,
          outcome?.price_comparison?small(`两笔实际单位价差：${outcome.price_comparison.realized_price_difference_per_100ml} 信用点/100mL（不同买家，不是净利）`):null,
          outcome?expand('原版收支、批次和工艺事件',outcome):null,
          keeper?.audit_root?small(`本地回执：${keeper.audit_root}`):null,
          state?.operator_job?small(`面板任务 D${state.operator_job.day}：${state.operator_job.running?'运行中':state.operator_job.status}${state.operator_job.reason?' · '+state.operator_job.reason:''}`):null,
          state?.strategy?.operating_policy?small(`当前发布 r${state.strategy.revision} · 基础/优质/纯水底价 ${[`${state.strategy.operating_policy.basic_per_100ml} 周转或 ${state.strategy.operating_policy.basic_surplus_per_100ml} 常规`,state.strategy.operating_policy.fine_per_100ml,state.strategy.operating_policy.pure_per_100ml].join('/')} 每 100 mL · 最低预计贡献 ${state.strategy.operating_policy.minimum_contribution} · 原水日预算 ${state.strategy.operating_policy.raw_daily_cap}`):null,
          state?.strategy?.operating_policy&&Number.isInteger(keeper?.equipment_cap)?small(`生效设备上限 ${Math.min(keeper.equipment_cap,state.strategy.operating_policy.equipment_cap)} · 基础水周转现金线 ${state.strategy.operating_policy.basic_liquidity_buffer}`):null,
          profit?.estimated_contribution_sales_count?small(`预计直接贡献 ${profit.estimated_water_direct_contribution_total}（${profit.estimated_contribution_sales_count} 笔，非净利）`):null,
          outcome?.raw_purchases?.length?small(`待加工的付费原水：${outcome.raw_purchases.map(x=>`${x.purchased_ml}mL/${x.purchase_price} 信用点`).join('、')}`):null,
          outcome?.strip_kit_buys?.length?small(`试剂盒补货：${outcome.strip_kit_buys.map(x=>`${x.receipt.price} 信用点 / ${x.new_kit_strips??"待核"} 张`).join("、")}`):null,
          outcome?.afterhours?small(`夜访博士 · ${outcome.afterhours.purchase ? `${outcome.afterhours.purchase_target==='cell'?'电池':'扫描仪'}实付 ${outcome.afterhours.purchase.price}` : '未买入设备'}`):null,
          outcome?.vending_events?.length?expand('售水机消耗与实际收款',outcome.vending_events):null,
          outcome?.vending_job?small(`售水机已装货 ${outcome.vending_job.amount_ml} mL · 等待夜间结果`):null,
          outcome?.water_strips_used!=null?small(`本日试纸 ${outcome.water_strips_used} 张 · AquaScan ${outcome.water_aquascan_reads??0} 次 · 杂货买入 ${outcome.staples?.purchase_cost??0} · 杂货实收 ${outcome.staples?.sales_income??0}`):null,
          watching?h('div',{role:'status',style:{...box,margin:'6px 0'}},
            title(`${watching.phase==='ready'?'接待前观察':'送客前观察'} · ${watching.name??'顾客'}`),
            ...watching.dialogue.map((s,i)=>h('div',{key:`speech-${i}`},small(s))),
            ...watching.decisions.map((d,i)=>h('div',{key:`decision-${i}`},
              small(`${watchDecision[d.decision]||d.decision}：${watchReason[d.reason]||d.reason}${d.quote!=null?` · 原版报价 ${d.quote}`:''}`)))):null,
          state?.operator_start_ref?h('div',null,
            h('label',null,'节奏 ',h('select',{value:pace,disabled:starting,onChange:e=>setPace(e.target.value)},
              h('option',{value:'watch'},'观战 · 接待与送客前各等 4 秒'),h('option',{value:'fast'},'快速 · 不加观战等待'))),
            h('button',{type:'button',style:marked,disabled:starting,onClick:startKeeper},starting?'提交中…':keeper?.last_result?'继续下一日 · 水商策略':'开始营业 · 水商策略'),
            small(`运行已授权槽 ${keeper?.identity?.slot_id} 的第 ${keeper?.next_day} 天；仅一日。与聊天共用发布的同一套参数；按钮不启动模型轮。`)):null,
          outcome?.field_issues?.length?h('div',null,small('最近的经营卡点（非实时）：'),
            ...outcome.field_issues.slice(-4).map((x,i)=>h('div',{key:i,style:{marginTop:4}},
              small(issueLabels[x.reason]||x.reason),x.rule_id?h('button',{type:'button',style:button,onClick:()=>openRule(x.rule_id)},'查处理规则'):null))):null,
          rule?h('div',{role:'status',style:{marginTop:5}},rule.card?h('div',null,title(rule.card.title),
            small(`前置：${rule.card.conditions.join('；')}`),...rule.card.steps.map((step,i)=>h('div',{key:i},small(`${i+1}. ${step}`))),
            small(`验收：${rule.card.verification}`),small(`出处编号：${rule.card.references.join('、')}`)):
            small(rule.error??'正在读取规则…'),h('button',{type:'button',style:button,onClick:()=>{ruleSeq.current++;setRule(null)}},'收起规则')):null,
          state?.legacy_autoplay_available&&(['ready','running_or_unresolved'].includes(keeper?.status)||state?.operator_job?.running)?h('div',null,
            h('button',{type:'button',style:button,disabled:stopPending,onClick:stopConfirm?stopKeeper:()=>setStopConfirm(true)},
              stopConfirm?'确认停止后续游戏动作':'停止派发'),
            stopConfirm?h('button',{type:'button',style:button,onClick:()=>setStopConfirm(false)},'取消'):null):null),
        h('div',{style:box},title('APIbridge'),small(loading?'正在检测…':b?.ready?`已进档 · 槽 ${b.slot_id??'未知'} · Mod ${b.mod_version??'—'}`:
          b?.online?`已连接 · ${b.scene||'存档未就绪'}`:state?.bridge?.data?.reason||state?.bridge?.error||'不可用'),
          small('连接状态自动刷新；轮次正文不会被新读数覆盖。'),
          liveAudit?expand('当前档最新原版审计（历史记录）',liveAudit):null),
        error?h('div',{role:'alert',style:box},error):null,
        h('div',{style:{display:'flex',gap:6,flexWrap:'wrap'}},h('button',{type:'button',style:mode==='round'?marked:button,onClick:()=>setMode('round')},'决策与证据'),
          h('button',{type:'button',style:mode==='guide'?marked:button,onClick:()=>setMode('guide'),disabled:!state},'游戏总纲'),
          h('button',{type:'button',style:mode==='bridge'?marked:button,onClick:openBridgeGuide},'APIbridge 操作表'),
          h('button',{type:'button',style:mode==='edit'?marked:button,onClick:openEdit,disabled:!state},'策略参数与目标')),
        mode==='bridge'?h('section',{style:box,'aria-label':'APIbridge 操作表'},title('APIbridge 操作表'),
          small('按需查看 · 区分 DSH 观察工具、受限执行器动作和未验证能力。'),
          bridgeGuide!==null?h(GuideText,{body:bridgeGuide,label:'APIbridge 操作提示词全文'}):small(bridgeGuideError||'正在读取操作表…')):null,
        mode==='guide'&&state?h('section',{style:box,'aria-label':'游戏总纲'},title(`游戏总纲 · 生效 r${state.strategy.revision}`),
          small('完整总纲供按需查阅；聊天只注入短指引和策略摘要。总纲不改变游戏能力或授权。'),
          small(`${state.strategy.game_guide.length.toLocaleString()} 字符 · 与长期目标共用版本历史`),
          h('div',{style:{display:'flex',gap:6,flexWrap:'wrap'}},
            h('button',{type:'button',style:!guideEdit?marked:button,onClick:()=>setGuideEdit(false)},'查看已发布全文'),
            h('button',{type:'button',style:guideEdit?marked:button,onClick:editGuide},'编辑总纲')),
          guideEdit&&editor?h(React.Fragment,null,editorField('game_guide','游戏总纲（Markdown 草稿）',22,state.game_guide_limit),
            small(`${editor.game_guide.length.toLocaleString()} / ${state.game_guide_limit.toLocaleString()} 字符；用 ## 添加章节。`),publishControls)
            :h(GuideText,{body:state.strategy.game_guide})):null,
        mode==='edit'&&editor&&state?h('div',{style:box},title(`当前生效 r${state.strategy.revision}`),
          small('只有下方数值参与自动执行。目标和打法文字供模型参考，不能覆盖权限或执行参数。'),
          ...Object.entries({basic_per_100ml:'基础水临时周转底价 / 100 mL',basic_surplus_per_100ml:'基础水常规底价 / 100 mL',basic_liquidity_buffer:'启用常规底价的可用现金阈值',fine_per_100ml:'优质水底价 / 100 mL',pure_per_100ml:'纯水底价 / 100 mL',
            minimum_contribution:'每瓶最低预计贡献',processing_per_100ml:'加工耗材估值 / 100 mL',estimated_strip_cost:'每张试纸估值',
            estimated_night_energy:'每批过夜电能估值',equipment_cap:'设备上限（仍受档案授权）',raw_daily_cap:'原水日采购上限',staple_offer_cap:'杂货单件上限'})
            .map(([k,label])=>h('label',{key:k},small(label),h('input',{type:'number',step:1,min:0,style:field,
              value:editor.operating_policy[k]??'',onChange:e=>{const value=e.target.value;setEditor(x=>({...x,operating_policy:{...x.operating_policy,[k]:value===''?null:Number(value)}}))}}))),
          editorField('goal','跨会话目标（建议）',3,1500),editorField('playbook','额外打法 / 提示词（建议）',7,8000),editorField('notes','人工确认的长期笔记',5,6000),
          publishControls):null,
        mode==='round'&&state?h(React.Fragment,null,
          h('label',{style:box},title('选择决策轮'),h('select',{style:field,value:selection,onChange:e=>select(e.target.value)},
            h('option',{value:''},'跟随最新'),...state.rounds.map(r=>h('option',{key:r.id,value:r.id},`${labels[r.topic]||r.topic} · ${date(r.created)} · ${r.reported?'已说明':'待说明'}`)))),
          !state.rounds.length?h('div',{style:box},title('还没有经营轮次'),small('在 DSH 聊天里说：检查深空当铺水商。先诊断，再为今天盘点做一轮决策，记录依据和待办。')):null,
          report?h('div',{style:box},title('AI 可公开核对的判断'),small('建议记录 · 没有派发游戏动作'),
            ...[['已知事实',report.facts],['方案与取舍',report.alternatives],['下一步',report.decision],['如何验收',report.verification],['引用',report.source_ids.join('、')||'无']].map(([k,v])=>h('div',{key:k},small(k),h('div',null,v)))):
            round?h('div',{style:box},small('模型尚未提交本轮的公开决策摘要。')):null,
          routeCard,sourceCard,
          memory.length?h('div',{style:box},title('这个会话的长期笔记'),small('模型候选，不等同于已证实的现场。'),
            ...memory.map(m=>h('div',{key:m.id},small(`${m.kind} · ${date(m.created)}`),m.body))):null):null)
    }
    const apply=(ctx)=>{
      ctx.inject(['sidebarRightTabs','sidebarRight'],scoped=>{
        scoped.effect(()=>scoped.sidebarRightTabs.register({id:type,kind,title:()=> '深空当铺',guide:[{
          id:'pawnshop',order:110,title:()=> '深空当铺控制台',description:()=> '实时连线 / 决策证据 / 提示词',icon:()=>h('span',{'aria-hidden':true},'◈'),
        }]}),'pawnshop: sidebar tab')
        scoped.slots.inject('sidebar.right.pane.tab',()=>scoped.slots.register({name:'sidebar.right.pane.tab',key:type},Panel))
        scoped.slots.inject('sidebar.right.pane.tab.title',()=>scoped.slots.register({name:'sidebar.right.pane.tab.title',key:type},()=>h('span',null,'深空当铺')))
      })
    }
    const exports={apply,inject:['slots']}
    Object.defineProperty(exports,Symbol.toStringTag,{value:'Module'})
    return exports
  },
})
