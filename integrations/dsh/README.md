# 可选集成：在 DSH 中使用 `/pawnshop`

不安装 DSH 也可以玩。这里是 [通用 Skill + MCP](../../README.md) 的 DSH 适配，和 Codex、Claude Code 使用同一服务；只有本目录负责 DSH profile、模型路由、压缩和宿主复盘。

新实现放在 `codex/pawnshop-native-skill`，不替换原插件。`main` 上的提交 `ed75156`、标签 `plugin-v0.8.0-alpha.8` 以及原安装包 `.local/dsh-probably-stolen-0.8.0-alpha.8.tgz` 都保留。旧包 SHA-256：`ff4484c74c6dd4ed7e2e252191131a34d05fa20f1bcee6122e02e92741cb7807`。需要回看或重建原插件时从该标签取源，不从新分支重打旧版本包。

## 谁负责什么

| 层 | 职责 |
| --- | --- |
| **当前 DSH 普通聊天** | 用户发 `/pawnshop …`，宿主注入技能正文；模型在同一个会话评估每位顾客、报价、库存、开支与下一步。使用 **4Router → `deepseek-v4.1-flash`**（`4router / deepseek-v4.1-flash`），不是 DeepSeek 官方线路。没有专用 Agent，也没有另一套模型客户端。 |
| **文件 Skill** | `skills/pawnshop/SKILL.md` 是短版玩法和查阅路标：区分同名水，优先评估卖水客，利用开局来源和同批测量节约试纸，考虑食品/日用品周转，以及逐客收柜和关店检查。它只在用户显式调用时加载，不自动开始游戏。 |
| **知识层** | `pawnshop_skill_mcp/reference/water-field.json` 的规则卡、V1.2 策展摘录、历史实测与离线简中 Wiki 按需查询。攻略、历史价格、同批观察与当前原版报价的来源分别标记；规则卡不是整份 PDF 的全文替代。 |
| **本地 MCP** | `lookup` 查资料；`observe` 投影可见现场与当前选项；`act` 只执行模型选中的一项并核对原版回执。不替模型选瓶、出价、买卖、结算或重试，不开放通用游戏命令。 |

## 原版接口如何给模型看

- `observe`（以及 `act.next_observation`）默认返回 `compact-v1`：保留**本轮允许的全部原版选项**、实时报价、柜面货、同批水质证据、当前生产/试纸/设备状态；库存在原版可见时给索引和关键字段，不重复发送每件物品的长提示和图像元数据。查细节用 `observe(lease, observation_id, section="inventory"|"counter", item_ref=…)`；省略 `item_ref` 时一次至多 8 件，可用 `page` 翻页。`action_help`、`run_context` 也可按 `section` 单独查询。读取已发票据不会发新票、延长有效期或访问游戏；已过期/消费必须先重新观察。完整原版观察仍留在本地审计；独立核验器会比对模型收到的投影与按需读的详情。全部动作的效果、限制、核验和 APIbridge 操作名见 `pawnshop_skill_mcp/reference/native-actions.json`。
- `lookup(kind="section", query="api:stage_for_quote")` 是只读接口说明，不能取得操作票据。`api:tools` 解释三个 MCP 工具，`api:evidence` 说明可见证据，`api:scope` 区分当前 Skill 与原始桥接能力。看见选项才可执行，不为覆盖动作而营业。不向模型开放通用底层调用。
- `lookup(kind="section", query="guide-v1.2:index")` 从 V1.2（PDF 对应 Rev116）按页查开局、卖家/水管、处理工具、台式生产、顾客/预算、自动售水、配平和成长路线。页码与原始来源保留。攻略里的机型/配方/预期价不保证当前原版可用；不要把未投影的配方、自动转运、特殊议价或模组升级说成已接入。

## 图鉴价、付款前验货和卖家还价

- `lookup(scope="prices", query="香烟")` 或中英文全名查 270 件结构化图鉴价；`price:index` 是入口。柜台和库存有明确匹配才附 `catalog_base_price`。表中 0 也是有效值；图鉴价不是同件原版报价，赝品也不会按普通图鉴基础值推算售价。可用 `scripts/build-item-prices.py` 从离线 Wiki 的 `items-prices.md` 复现数据；RAG 重建也收录这些可精确追溯的表格行。
- 新接购买前的 `inspect_merchandise` 和关检查工具。当前原版放大镜必须能作用于这件可见卖家货。香烟有同件现场异常、唯一匹配的勾选项和可达按钮时，才开放 `confront_seller`。目前其他货类可读放大镜结果，但不提交未核实的原版对质选项；符合已观察样式不代表保真。
- `open_seller_bargain` 和 `request_seller_discount` 仅适用 SELL 界面、确切一件原版报价和已解锁的原版折扣按钮。普通折扣和验真对质是两种机制，都不自动付款。已派发但无法验证的请求不重做。对质或折扣尝试后，废弃该访次的旧单件价比较，重新看实际回执和新报价。
- `wholesale_comparison` 只显示原版整批价、付完剩余现金和同访次已见的单件实价，齐全才计算对比全买省多少，不替模型决定买不买。`opening_stock` 纳入可见批发余货；显示整批实付和已回款，不伪造单件进价。上架仍使用每件原版准入和成交回执。

## 本地 RAG：模型可以主动查

`lookup` 不变成独立 Agent。`search` 对普通问题融合全文和向量，`semantic` 只用向量，`section` 按确切 ID 查，`rules` 仍查现成规则卡。已知接口名保留精确匹配，不被相似文档替换。`scope` 可用 `all/guide/api/wiki/rules`；返回来源和 `retrieval`（向量/全文是否实际使用）以及每条的 `matched_by`。例：`lookup(kind="semantic", scope="api", query="钱还在设备里，怎么把它提到钱包")`。资料是知识，不是动作票据；`observe` 的实时状态和 `act` 的校验仍独立。

完成下文安装后，用同一个 Python 安装可选检索依赖并构建索引（从仓库根运行；将 PDF 和 API 源码路径换成本机路径）：

```powershell
& $py -m pip install '.[rag]'
& $py -I -X utf8 scripts/build-pawnshop-rag.py `
  --pdf 'E:/BaiduNetdiskDownload/【深空当铺正式版】究极一图流攻略：揭开水商的全部奥秘！（V1.2）.pdf' `
  --api-docs 'D:/AI-Workspace/probably-stolen-apibridge-0.17.7/docs' `
  --config $config
```

准备需要 `pdftotext` 和已经建好的离线 Wiki SQLite。构建读取指定 PDF 的正文页、选定 API 文档、离线 Wiki 和本仓库版本化规则卡；不会扫描实机日志、存档、授权目录或常用 DSH 会话。PDF 保留物理页码，图片/表格的关键结论仍以策展卡补充；API 文档保留文件及行号。构建首次才可下载固定提交的 **BGE-small-zh-v1.5** 权重；查询时用本机 CPU 对 512 维向量检索，不下载权重、不把查询发给嵌入服务。`lookup` 返回的摘录会进入当前 DSH 模型会话。

默认产物为 `.local/rag/index.sqlite`，权重在 `.local/rag-model/`；适配器在旧配置未指定路径时会复用现有缓存；新配置优先使用 `rag_index` / `rag_model_cache`。需要另指定路径时，构建参数为 `--index` / `--model-cache`，`serve` 对应 `--rag-index` / `--rag-model-cache`。源资料变化后重建；失败保留原索引。缺向量依赖或权重时，`search` 退回本地全文/原查询，`semantic` 明确返回不可用，不假装找到向量结果。

用下文同一个 smoke 命令末尾添加 `--rag` 可验证真实 DSH 模型根据自然描述调用语义检索，并引用返回的动作和攻略页；不观察或操作游戏。实机核验用 `start-native-skill.ps1 -ConfirmNamedTest -Days 1` 的独立档。可加 `-Focus rag` 定向验收一次真实问题的语义查阅。
`decision-review.json` 的 `retrieval_audit` 分开统计向量成功、混合／纯语义命中，并核对原版已验证动作的公开引用是否来自该动作发起前的命中。
仅有命中不能证明模型采用了资料；有引用也不能单独证明利润改善。 同一 smoke 命令也可加 `--turnover`，用真实 DSH 模型对六组离线场景检验试纸、询价、次日陈列、高档水购买前鉴别与不耗纸筛除无用途高风险水，无游戏动作。

## 安装与只读试用

在本仓库根目录（含 `pyproject.toml`）运行，需 Python 3.11+：

```powershell
python -m venv .venv
$repo = (Get-Location).Path
$py = Join-Path $repo '.venv/Scripts/python.exe'
$config = Join-Path $repo 'mcp/config.json'
& $py -m pip install .
if (-not (Test-Path -LiteralPath $config)) {
    Copy-Item -LiteralPath 'mcp/config.example.json' -Destination $config
}
```

`mcp/config.json` 只保存在本机。相对路径以这个文件所在的 `mcp/` 为准；如已克隆离线 Wiki 和 APIbridge 源码，请填各自的实际路径。没有 Wiki、索引、APIbridge 或正在运行的游戏，也能查询随仓库提供的规则卡和接口说明。实机还需另装游戏内 Mod，并按文档单独授权。

1. 用 `prepare-native-skill.py` 安装共用 Skill，生成的副本仅增加 DSH 的显式调用元数据。若安装目录已有不同版本，先备份旧文件或换一个独立目录；脚本不会覆盖。
2. 在 DSH 自带的设置中添加一个 **stdio MCP**，名称 `pawnshop`，工作目录为本仓库（`$repo` 的实际值）。Command 是 `$py` 的实际绝对路径。Args 逐项填入：`-I`、`-X`、`utf8`、`-m`、`pawnshop_skill_mcp.skill_mcp`、`serve`、`--config`、`$config` 的实际绝对路径。也可用 `integrations/dsh/prepare-native-skill.py` 生成 DSH `--patch` 用的配置和技能文件；它不会覆盖不同的 Skill 文件或已有 overlay。**两种 MCP 挂载方式任选一种**，不要重复注册同名服务器，不要把测试 overlay 当成常用配置覆盖。
3. 在普通聊天确认已选择 **4Router → `deepseek-v4.1-flash`**，输入 `/pawnshop 只查资料：什么时候该用试纸，什么时候可复用同批水质？`。未填 `--live-root` 时可查资料，不读写游戏，也不会新建存档。即使关闭游戏也能用。

隔离的端到端验收（在仓库根运行，需要本机 DSH 的 Headless profile 已注册 `4router / deepseek-v4.1-flash` 且有可用凭据）：

```powershell
node integrations/dsh/smoke-native-skill.mjs 'D:/dsh/DeepSeek Harness.exe' $py $config
```

只读和实机启动器都创建独立的 Headless profile，只读复用本机 Headless 配置，再用水商 overlay 固定 4Router、禁用官方模型适配器；缺少模型或调用失败不回退官方线路。不会修改常用 profile 或拷贝凭据。只读验收使用只有 Wiki 和索引路径的配置。通过条件是一个普通会话里有真实的 `/pawnshop` 技能注入记录、真实指定模型的回复、`lookup` 返回 `shop:night-cleaning`，且没有调用任何游戏工具。默认 `evidence.json` 只记录这些验收项；命令末尾加 `--api-guide` 可在同样的只读隔离模式验收 V1.2、单件报价字段、同批记忆和夜结接口，并额外导出公开答复供核对。不要分享原始会话日志或授权码。

## 上下文预算（隔离启动器）

- 只读和实机共用精简工具配置，避免把 Shell、子代理、工作流等通用工具定义一起送进模型；不会修改常用 DSH 配置。普通桌面聊天不会自动继承隔离启动器的工具和预算覆盖层，但 MCP 精简回执仍有效。
- 使用 DSH 原生 `compaction-basic`，只为 `4router / deepseek-v4.1-flash` 配置 7.5% 压力阈值（本机 100 万窗口约 7.5 万估算 token）、保留约 2.4 万 token 的原文尾部。按 DSH 步进自动触发，不固定在某个顾客或营业日；这是压缩触发门槛，不是总调用量或单请求保证。压缩摘要也只走 4Router。系统消息保留核心约束，摘要只能帮助延续上下文，不能代替当前报价、授权或票据。
- `evidence.json`（只读）和 `result.json`（实机）中的 `tokenUsage` 分开记录主模型回复和压缩摘要：调用数、单次峰值和普通输入、缓存读写、输出，另计压缩尝试、成功与失败。这里是 DSH 可见的 usage，不代替账单；失败请求缺少 usage 不代表零成本。

## 到柜信息与低质水采购的验收口径

- `guest_evidence` 只呈现当前玩家可读的意图、货品可见性与原版明示预算。预算空有状态和原因；关面板不会把前次额度当成实时。复盘按同一访次链接问候前和稳定面板，不把模型摘要「未知」写成原版永久不提供。普通回放可重导旧档报告。
- `supplier_water` 把逐件单价、批发总价、标签、同批实测、容量和便携工具耐久分别呈现。模型决定该瓶是原样售出、净化后售出、留作合适产线原料，还是不买并用已有来源。送客时要为每件可见实装水提交 `depends_on_price`、`water_basis` 和对应 `review_evidence` 的 `evidence_key`。按价格拒绝只能引用本件当前或同访次先前的原版单价；按独立事实拒绝要引用本件风险、可见库存、耐久缺口或当前无可见询价途径。Python 只核对事实与所属实例，不定利润阈值、不决定买卖。详细规则 ID：`water:raw-water-procurement`。
- 正常营业中用 `-Days 3 -Focus raw-water` 验收，既不预置新顾客/商品，也不强制买入。必要时补 `integrations/dsh/smoke-native-skill.mjs … --raw-water` 只读 DSH 场景，检验有利可图和原料过剩两种相反取舍。复盘分别标实付、处理耗用与同件实收，分装、加水或装设备后不把新成品的卖价硬算给原货；处理回执不等于试纸/扫描证明。

## 实机授权（必须使用独立测试档）

只接管新建的独立具名测试档，不接管旧档。默认为 1 天；本地操作员可在创建前用 `--days 2` 等明确授权（最多 7 天），会话不能自行延长。最后一个授权营业日的夜结后停在次晨。循环验收要先核验本轮原版回执和复盘；如需另开具名 QA 档，正常退出上一轮并等 `Probably Stolen` 进程结束，再运行下一轮启动命令。仅收到 `application.quit` accepted 时进程可能仍在关闭，不要抢先重启或切到已有存档。以下不是只读安装的一部分：

1. 操作者在原版主菜单运行 `pawnshop-mcp arm-new --config <本地配置> --game <游戏目录的绝对路径> --root <尚不存在的控制目录绝对路径> --confirm-named-test`。它会校验 APIbridge 构建并创建独立测试档，显示一次性授权码。请把控制目录放在 Git 忽略的私有目录。禁止把码写进配置、仓库或分享日志。
2. 只在受控 DSH profile 给 `serve` 添加 `--live-root <控制目录>`。在当前普通 DSH 对话发 `/pawnshop` 并明确要求开始、提供该次授权码。之后一项操作用一次最新观察票据。租约在 MCP 进程内存中；重启不会恢复。stdio MCP 不带 DSH 的可信会话或模型身份，授权码相当于本机持有者凭证，**不是**对会话 ID 的认证。不要并发把它交给多个聊天；授权和工具回执可能保留在 DSH 对话及模型请求中。
3. 用户说暂停时，模型不发下一动作。如需从模型外硬停，运行 `pawnshop-mcp stop --root <控制目录>`；已送达原版回调的动作无法撤回。核验夜结后停止，不开第二天。回执未知时冻结并保留凭据之外的审计证据，人工核对，不清锁重试。

展示柜上架会读取原版对单件与目标展示柜的准入、可放数量。明确放不下时仍保留库存信息，标为 `showcase_placement=native_blocked_for_current_layout`，但不提供该上架选项；整理或腾位后重新观察。没查到准入结果不等于放不下。若预检与实际搬运之间场景变化，仅在 0.17.8 给出匹配同操作、同请求、同物品和同会话的明确搬运前容量拒绝，且没有动作效果记录时，返回 `native_showcase_capacity_refresh` 供模型换方案。超时、缺回执、回执不一致及结果未知仍按原规则冻结。

## 决策复盘

每次 `act` 随工具调用提交简短的公开经营理由、未选方案和未知信息；有查攻略就填实际返回的来源 ID，退货或送客时可以用当前 `item_ref` 逐件说明原因。MCP 在调用原版之前保存这份摘要及**分开的现场证据**，包括现金、顾客、本次选项、原版单价、标签、外观和同批历史测量是否可用。当前单价与同一次接待此前见过的单价分列；两者都没有时，不把估值写成报价。即使原版没接到操作或回执未知，已写入的意图也保留。旧版没有这些数据的动作标为缺失，不补编理由。

这里记录的是模型主动给出的可核对说明，**不是内部思维链**，也不是自动认可判断正确。例：模型说「无价差」但现场从未出现该件单价，复盘应判定为**未询价**，不能把模型文字当作事实。短观察编号每步只用一次。核验成功的非终止动作、原版状态改变导致未下发的动作，最多附带一次只读 `next_observation`；直接用这份新观察，只有提示 `observe_with_lease` 时才手动刷新。若读失败，原版已核验回执仍然有效，不重发原操作。暂停、夜结和未知回执不发新票据。

开店前若 `opening_stock` 列出仍持有的已核验单件采购，模型提交 `opening_plan`：主推品类、一件重点回款库存、时点和具体条件。原版预览没读到与无人来不相同；营业开始后不再改变当天队列。缺计划或引用不存在的实例时，在原版派发和消耗观察票之前返回 `opening_plan_required_or_invalid`，允许模型补齐，不自动选货。复盘把开店前的展示清单、预览状态和模型的回款安排分开；只有同件原版成交才确认回款。

卖家实例另有 `visible_trade_evidence`（可见提示估值、可用同批原版读数和分装追溯），与 `price_evidence`（当前、同访次历史、未询价）分开。公开拒单理由只写经营判断，不必重复数值；报告分别列出模型说法和原版证据。不新增基于自由文字的送客限制，也不改变未知回执的冻结规则。

### 避免误把成交额当利润

柜台每个 `item_ref` 都单列 `price_evidence`，区分当前原版实价、同一顾客此前实价和未询价；同款另件不会继承价格。对于本会话有核验采购回执的该件库存，另显示 `verified_purchase_cost`，有买方实价时提供 `quoted_less_purchase_cost`。这只是直接买卖价差，没有扣加工、试纸等费用；不设 Python 强制收购价或售价。 `working_capital` 按有回执且尚未匹配转售的采购提供合计占款，既不是库存估值，也不设强制采购上限。整轮报表另外分列采购支出、销售实收、未匹配转售的采购占款，以及能用同件回执配对的已实现差额。批发整批单独计入，分装或混批后原料来源账待确认，不按同瓶采购成本直接计利润。期初库存成本未知时，销售实收不计为可核验毛利。

## 当前范围

适配器已接通可见顾客、逐件询价与收售、展示柜、收柜和夜间服务的单步入口。试纸由模型分别选择开盒、用一张检测某个可用的确切实例、关原版读数和关盒；开盒只点清可见耗材，不主动检测。用量由原版工具提示从「未用」到「已使用」的变化与实测面板证明；没有原版同批绑定就不把旧结果当新测。颜色、标签、实测与历史同批证据分别报告。没有开放自动改签或任意工具调用。

新动作覆盖自有容器接满、排空、分装、便携净水器、同批实测匹配标签、完整可见的整批采购，以及显式授权内的次晨确认。当顾客已到柜而议价暂关、且原版允许整理时，也可调整自有水的规格后继续接待。每个动作独立核验；耐久掉了不代表成品纯度已验证，批发总价也不会平摊成虚构单件利润。成品变更原批次后，不以原采购价直接计算卖出毛差。只支持玩家可见、原版判定可达的工具和容器；水管由游戏确定来源，不从攻略填入纯度。本分支另接入水瓶打印及取回、台式净水器与水分收集器装卸、能量电池与转换器、充能器、扫描仪检测、供货补货识别、自动售水机装填/实收、人脉与周租/现金买断。营业与电源仍由模型选择；夜间机器只能随正常夜结运行，台式机保持同一件水，需次日确认效果。买断若成功停在原版结局，不伪造晨报；不接按揭、通用购买或跨授权续跑。不把只过夹具、接口历史记录或未自然触发的机会写成实机通过。见 [真机记录](../../docs/history/NATIVE-SKILL-LIVE.zh-CN.md)。

### 实机复测入口

以下是原验收机路径。使用仓库内的 MCP 安装时，请为 PowerShell 脚本显式传入 `-Python $py -Config $config`，并按需指定 `-Harness` 与 `-Game`；Node 入口同样需要填写本机的实际路径。

一条命令启动新的 DSH 普通会话和具名 QA 档。游戏未开时启动原版（检测到对应的 Steam 安装和已运行客户端时走正常 Steam 启动），并只读等待主菜单；若已打开旧档或载档对话框，拒绝启动经营而不替用户退出（不改常用 DSH 配置、不加载旧档）：

```powershell
& 'D:/AI-Workspace/dsh-probably-stolen/integrations/dsh/start-native-skill.ps1' -ConfirmNamedTest -Days 2
```

默认是整套营业验收配置，省略 `-Days` 则只授权一天。`-Days 2 -Focus turnover` 可在独立档检验卖水先询价再用纸，以及小额杂货从询价、入库到后续出售的周转；不会预置顾客或强买。可加 `-Focus negotiation-quality` 定向观察自然顾客下的当客分装与付款前试纸；独立复盘只把同访次、同实例和原版明示预算连起来，不把关店后的实验或付款后终检冒充采购前验货。脚本没有经营代理，不提供强制策略；成功启动后会话中的 DeepSeek 根据观察逐步操作。

只在游戏停在原版主菜单、确定接受另建测试档时运行。脚本仅负责开隔离 DSH 会话、授权和收集证据；不替模型交易或决定关门。`--focus-supplier` 建议优先展出水霓虹灯牌、覆盖供货顾客；`--focus-retail` 建议用可出售的开局库存引流、验证销售回款。`--focus-display-notice` 专门复测营业中补陈列引发的原版说明与夜结；`--focus-counter-occlusion` 关注自然出现的多件供货与议价板遮挡。`--focus-water-strip` 验证开局候选的单次检测和同批记忆，`--focus-strip-supplier` 观察能否给自然卖水顾客的合适候选做一次测量。测试重点互斥，都不强制具体交易或生成顾客。

```powershell
node integrations/dsh/live-native-skill.mjs 'D:/dsh/DeepSeek Harness.exe' `
  'D:/AI-Workspace/dsh-probably-stolen/.venv/Scripts/python.exe' `
  'D:/AI-Workspace/dsh-probably-stolen/mcp/config.json' `
  'E:/SteamLibrary/steamapps/common/Probably Stolen' --confirm-named-test --focus-supplier
```

若轮次已结束且复核没有未知回执，`integrations/dsh/park-native-skill.py <配置> <work> --confirm-only-qa-exit` 可正常退出该独立档以准备复测；它不会加载存档或开始次日。若在夜结前停于已知的「展示次日生效」提示，可加 `--park-known-display-notice`；若停在已证实遮挡了前柜可见性的同一访次，可用 `--park-known-counter-occlusion`；若停在经审计的开店前试纸盒关闭故障，可用 `--park-known-strip-kit`。若 DSH 持久日志确认为 `MALFORMED_RESPONSE`、已派发操作全部对齐且原版现金可对账，可用 `--park-malformed-model-response` 正常退出独立档。这不重发操作、不恢复租约、也不把该轮标成完成。

启动器停派后尝试独立复核并自动导出 `decision-review.json` / `decision-review.md`。要手动重验，用 `integrations/dsh/verify-native-skill.py <脚本输出的 work 目录>` 复核：普通会话的模型来源必须与当轮 `overlay.json` 一致，最新观察中的选项、执行参数、原版回执和核验效果也必须能对应上。旧轮次按原启动 overlay 核验，不套用当前模型。不要把私有 `sessions/` 或 `control/` 当报告分享；可用 `--summary <新 JSON 文件>` 和 `--markdown <新 Markdown 文件>` 输出脱敏的复盘（可同时使用）；用 `--protected-saves <哈希清单>` 一并核对保护档。Markdown 适合读逐件放弃原因和操作时间线，JSON 含决策覆盖率、护栏拒绝与原版回执 ID。DSH 命令行上的长结果只是可能被截断的预览；以完整会话日志和原版审计为准，不用预览计算成交数。

定向验收（仍经同一个 DSH 普通会话决定和执行）：

```powershell
& 'D:/AI-Workspace/dsh-probably-stolen/integrations/dsh/start-native-skill.ps1' -ConfirmNamedTest -Days 3 -Focus infrastructure
& 'D:/AI-Workspace/dsh-probably-stolen/integrations/dsh/start-native-skill.ps1' -ConfirmNamedTest -Days 1 -Focus network-entry
```

- 不同时运行两条命令。先退出前一个已核对测试档，且原版停在主菜单或未启动。`infrastructure` 覆盖初期打印、供货及第 3 天首次有机会购台式机，`network-entry` 查可达电话和菜单；定向只是给模型目标，不替它选择实际交易。第 7 天首周租只能在明确 `-Days 7` 且原版房东实际来访时验收。普通难度现金买断约需 12,000 信用点，非首周自然可以保证；不开发注资、不自动续授权。
- `verify-native-skill.py` 独立对照原版请求和账本。打印须新瓶与耗电/电费；扫描须实测样本和该确切实例；装卸须原版准入及同一件落位；售水机钱包实收、机器池余额、人脉恩惠/现金、周租、产权分别记。跨夜看同一容器/电池/设备的前后原版状态，不把“有电”写成“已排出成品”。
- 供货补货指当前来客的正常采购和原版人脉效果，暂不接夜间外出商店；能量阵列提供原版邻接读数，本次不开放自动改网格。买断后保留原版结局，不能用晨报规则伪造成功。
