# 深空当铺：DSH 原生 `/pawnshop`

新实现放在 `codex/pawnshop-native-skill`，不替换原插件。`main` 上的提交 `ed75156`、标签 `plugin-v0.8.0-alpha.8` 以及原安装包 `.local/dsh-probably-stolen-0.8.0-alpha.8.tgz` 都保留。旧包 SHA-256：`ff4484c74c6dd4ed7e2e252191131a34d05fa20f1bcee6122e02e92741cb7807`。需要回看或重建原插件时从该标签取源，不从新分支重打旧版本包。

## 谁负责什么

| 层 | 职责 |
| --- | --- |
| **当前 DSH 普通聊天** | 用户发 `/pawnshop …`，宿主注入技能正文；模型在同一个会话评估每位顾客、报价、库存、开支与下一步。建议选择 `DeepSeek-V4.1-Flash`（`deepseek-account / deepseek-flash`）。没有专用 Agent，也没有另一套模型客户端。 |
| **文件 Skill** | `native-skill/pawnshop/SKILL.md` 是短版玩法和查阅路标：区分同名水，优先评估卖水客，利用开局来源和同批测量节约试纸，考虑食品/日用品周转，以及逐客收柜和关店检查。它只在用户显式调用时加载，不自动开始游戏。 |
| **知识层** | `reference/water-field.json` 的规则卡、V1.2 策展摘录、历史实测与离线简中 Wiki 按需查询。攻略、历史价格、同批观察与当前原版报价的来源分别标记；规则卡不是整份 PDF 的全文替代。 |
| **本地 MCP** | `lookup` 查资料；`observe` 投影可见现场与当前选项；`act` 只执行模型选中的一项并核对原版回执。不替模型选瓶、出价、买卖、结算或重试，不开放通用游戏命令。 |

## 安装与只读试用

1. 复制 `native-skill/pawnshop/SKILL.md` 到 `$DSH_HOME/skills/pawnshop/SKILL.md`（未设置 `$DSH_HOME` 时为 `~/.dsh/skills`）。也可放进当前仓库的 `.agents/skills/pawnshop/SKILL.md`，只在该仓库的聊天发现。
2. 在 DSH 自带的设置中添加一个 **stdio MCP**，名称 `pawnshop`，工作目录为本仓库。Command 是能导入 `mcp` 和 `pawnshop_mcp` 的 Python，例如 `D:/AI-Workspace/probably-stolen-mcp/.venv/Scripts/python.exe`。Args 逐项填入：`-I`、`-X`、`utf8`、`D:/AI-Workspace/dsh-probably-stolen/bridge/skill_mcp.py`、`serve`、`--config`、`D:/AI-Workspace/probably-stolen-mcp/config.json`。也可用 `scripts/prepare-native-skill.py` 生成 DSH `--patch` 用的配置和技能文件；它不会覆盖不同的 Skill 文件或已有 overlay。**两种 MCP 挂载方式任选一种**，不要重复注册同名服务器，不要把测试 overlay 当成常用配置覆盖。
3. 在普通聊天选择模型，输入 `/pawnshop 只查资料：什么时候该用试纸，什么时候可复用同批水质？`。未填 `--live-root` 时可查资料，不读写游戏，也不会新建存档。即使关闭游戏也能用。

隔离的端到端验收（在仓库根运行，需要 DSH 账号已可使用指定模型）：

```powershell
node scripts/smoke-native-skill.mjs 'D:/dsh/DeepSeek Harness.exe' `
  'D:/AI-Workspace/probably-stolen-mcp/.venv/Scripts/python.exe' `
  'D:/AI-Workspace/probably-stolen-mcp/config.json'
```

验收创建独立的 Headless profile，不改常用 profile；使用只有 Wiki 和索引路径的配置。通过条件是一个普通会话里有真实的 `/pawnshop` 技能注入记录、真实指定模型的回复、`lookup` 返回 `shop:night-cleaning`，且没有调用任何游戏工具。`evidence.json` 只记录这些验收项；不要分享原始会话日志或授权码。

## 实机授权（必须使用独立测试档）

只接管新建的独立具名测试档，不接管旧档。默认为 1 天；本地操作员可在创建前用 `--days 2` 等明确授权（最多 7 天），会话不能自行延长。最后一个授权营业日的夜结后停在次晨。以下不是只读安装的一部分：

1. 操作者在原版主菜单运行 `skill_mcp.py arm-new --config <本地配置> --game <游戏目录的绝对路径> --root <尚不存在的控制目录绝对路径> --confirm-named-test`。它会校验 APIbridge 构建并创建独立测试档，显示一次性授权码。请把控制目录放在 Git 忽略的私有目录。禁止把码写进配置、仓库或分享日志。
2. 只在受控 DSH profile 给 `serve` 添加 `--live-root <控制目录>`。在当前普通 DSH 对话发 `/pawnshop` 并明确要求开始、提供该次授权码。之后一项操作用一次最新观察票据。租约在 MCP 进程内存中；重启不会恢复。stdio MCP 不带 DSH 的可信会话或模型身份，授权码相当于本机持有者凭证，**不是**对会话 ID 的认证。不要并发把它交给多个聊天；授权和工具回执可能保留在 DSH 对话及模型请求中。
3. 用户说暂停时，模型不发下一动作。如需从模型外硬停，运行 `skill_mcp.py stop --root <控制目录>`；已送达原版回调的动作无法撤回。核验夜结后停止，不开第二天。回执未知时冻结并保留凭据之外的审计证据，人工核对，不清锁重试。

## 决策复盘

每次 `act` 随工具调用提交简短的公开经营理由、未选方案和未知信息；有查攻略就填实际返回的来源 ID，退货或送客时可以用当前 `item_ref` 逐件说明原因。MCP 在调用原版之前保存这份摘要及**分开的现场证据**，包括现金、顾客、本次选项、原版单价、标签、外观和同批历史测量是否可用。当前单价与同一次接待此前见过的单价分列；两者都没有时，不把估值写成报价。即使原版没接到操作或回执未知，已写入的意图也保留。旧版没有这些数据的动作标为缺失，不补编理由。

这里记录的是模型主动给出的可核对说明，**不是内部思维链**，也不是自动认可判断正确。例：模型说「无价差」但现场从未出现该件单价，复盘应判定为**未询价**，不能把模型文字当作事实。短观察编号每步只用一次。核验成功的非终止动作、原版状态改变导致未下发的动作，最多附带一次只读 `next_observation`；直接用这份新观察，只有提示 `observe_with_lease` 时才手动刷新。若读失败，原版已核验回执仍然有效，不重发原操作。暂停、夜结和未知回执不发新票据。

### 避免误把成交额当利润

柜台每个 `item_ref` 都单列 `price_evidence`，区分当前原版实价、同一顾客此前实价和未询价；同款另件不会继承价格。对于本会话有核验采购回执的该件库存，另显示 `verified_purchase_cost`，有买方实价时提供 `quoted_less_purchase_cost`。这只是直接买卖价差，没有扣加工、试纸等费用；不设 Python 强制收购价或售价。 `working_capital` 按有回执且尚未匹配转售的采购提供合计占款，既不是库存估值，也不设强制采购上限。整轮报表另外分列采购支出、销售实收、未匹配转售的采购占款，以及能用同件回执配对的已实现差额。批发整批单独计入，分装或混批后原料来源账待确认，不按同瓶采购成本直接计利润。期初库存成本未知时，销售实收不计为可核验毛利。

## 当前范围

适配器已接通可见顾客、逐件询价与收售、展示柜、收柜和夜间服务的单步入口。试纸由模型分别选择开盒、用一张检测某个可用的确切实例、关原版读数和关盒；开盒只点清可见耗材，不主动检测。用量由原版工具提示从「未用」到「已使用」的变化与实测面板证明；没有原版同批绑定就不把旧结果当新测。颜色、标签、实测与历史同批证据分别报告。没有开放自动改签或任意工具调用。

新动作覆盖自有容器接满、排空、分装、便携净水器、同批实测匹配标签、完整可见的整批采购，以及显式授权内的次晨确认。当顾客已到柜而议价暂关、且原版允许整理时，也可调整自有水的规格后继续接待。每个动作独立核验；耐久掉了不代表成品纯度已验证，批发总价也不会平摊成虚构单件利润。成品变更原批次后，不以原采购价直接计算卖出毛差。只支持玩家可见、原版判定可达的工具和容器；水管由游戏确定来源，不从攻略填入纯度。本分支另接入水瓶打印及取回、台式净水器与水分收集器装卸、能量电池与转换器、充能器、扫描仪检测、供货补货识别、自动售水机装填/实收、人脉与周租/现金买断。营业与电源仍由模型选择；夜间机器只能随正常夜结运行，台式机保持同一件水，需次日确认效果。买断若成功停在原版结局，不伪造晨报；不接按揭、通用购买或跨授权续跑。不把只过夹具、接口历史记录或未自然触发的机会写成实机通过。见 [真机记录](NATIVE-SKILL-LIVE.zh-CN.md)。

### 实机复测入口

一条命令启动新的 DSH 普通会话和具名 QA 档。游戏未开时启动原版（检测到对应的 Steam 安装和已运行客户端时走正常 Steam 启动），并只读等待主菜单；若已打开旧档或载档对话框，拒绝启动经营而不替用户退出（不改常用 DSH 配置、不加载旧档）：

```powershell
& 'D:/AI-Workspace/dsh-probably-stolen/scripts/start-native-skill.ps1' -ConfirmNamedTest -Days 2
```

默认是整套营业验收配置，省略 `-Days` 则只授权一天。可加 `-Focus negotiation-quality` 定向观察自然顾客下的当客分装与付款前试纸；独立复盘只把同访次、同实例和原版明示预算连起来，不把关店后的实验或付款后终检冒充采购前验货。脚本没有经营代理，不提供强制策略；成功启动后会话中的 DeepSeek 根据观察逐步操作。

只在游戏停在原版主菜单、确定接受另建测试档时运行。脚本仅负责开隔离 DSH 会话、授权和收集证据；不替模型交易或决定关门。`--focus-supplier` 建议优先展出水霓虹灯牌、覆盖供货顾客；`--focus-retail` 建议用可出售的开局库存引流、验证销售回款。`--focus-display-notice` 专门复测营业中补陈列引发的原版说明与夜结；`--focus-counter-occlusion` 关注自然出现的多件供货与议价板遮挡。`--focus-water-strip` 验证开局候选的单次检测和同批记忆，`--focus-strip-supplier` 观察能否给自然卖水顾客的合适候选做一次测量。测试重点互斥，都不强制具体交易或生成顾客。

```powershell
node scripts/live-native-skill.mjs 'D:/dsh/DeepSeek Harness.exe' `
  'D:/AI-Workspace/probably-stolen-mcp/.venv/Scripts/python.exe' `
  'D:/AI-Workspace/probably-stolen-mcp/config.json' `
  'E:/SteamLibrary/steamapps/common/Probably Stolen' --confirm-named-test --focus-supplier
```

若轮次已结束且复核没有未知回执，`scripts/park-native-skill.py <配置> <work> --confirm-only-qa-exit` 可正常退出该独立档以准备复测；它不会加载存档或开始次日。若在夜结前停于已知的「展示次日生效」提示，可加 `--park-known-display-notice`；若停在已证实遮挡了前柜可见性的同一访次，可用 `--park-known-counter-occlusion`；若停在经审计的开店前试纸盒关闭故障，可用 `--park-known-strip-kit`。若 DSH 持久日志确认为 `MALFORMED_RESPONSE`、已派发操作全部对齐且原版现金可对账，可用 `--park-malformed-model-response` 正常退出独立档。这不重发操作、不恢复租约、也不把该轮标成完成。

启动器停派后尝试独立复核并自动导出 `decision-review.json` / `decision-review.md`。要手动重验，用 `scripts/verify-native-skill.py <脚本输出的 work 目录>` 复核：普通会话的模型来源、最新观察中的选项、执行参数、原版回执和核验效果必须能对应上。不要把私有 `sessions/` 或 `control/` 当报告分享；可用 `--summary <新 JSON 文件>` 和 `--markdown <新 Markdown 文件>` 输出脱敏的复盘（可同时使用）；用 `--protected-saves <哈希清单>` 一并核对保护档。Markdown 适合读逐件放弃原因和操作时间线，JSON 含决策覆盖率、护栏拒绝与原版回执 ID。DSH 命令行上的长结果只是可能被截断的预览；以完整会话日志和原版审计为准，不用预览计算成交数。

定向验收（仍经同一个 DSH 普通会话决定和执行）：

```powershell
& 'D:/AI-Workspace/dsh-probably-stolen/scripts/start-native-skill.ps1' -ConfirmNamedTest -Days 3 -Focus infrastructure
& 'D:/AI-Workspace/dsh-probably-stolen/scripts/start-native-skill.ps1' -ConfirmNamedTest -Days 1 -Focus network-entry
```

- 不同时运行两条命令。先退出前一个已核对测试档，且原版停在主菜单或未启动。`infrastructure` 覆盖初期打印、供货及第 3 天首次有机会购台式机，`network-entry` 查可达电话和菜单；定向只是给模型目标，不替它选择实际交易。第 7 天首周租只能在明确 `-Days 7` 且原版房东实际来访时验收。普通难度现金买断约需 12,000 信用点，非首周自然可以保证；不开发注资、不自动续授权。
- `verify-native-skill.py` 独立对照原版请求和账本。打印须新瓶与耗电/电费；扫描须实测样本和该确切实例；装卸须原版准入及同一件落位；售水机钱包实收、机器池余额、人脉恩惠/现金、周租、产权分别记。跨夜看同一容器/电池/设备的前后原版状态，不把“有电”写成“已排出成品”。
- 供货补货指当前来客的正常采购和原版人脉效果，暂不接夜间外出商店；能量阵列提供原版邻接读数，本次不开放自动改网格。买断后保留原版结局，不能用晨报规则伪造成功。
