# APIbridge 操作表｜给模型的接口提示词

这是《深空当铺》的接口操作层。游戏总纲回答「为什么做」；本表回答「哪条接口能观察、哪条是原版动作、怎么验收」。以下原版接口名来自本机 APIbridge 契约与水商执行器，不是全部都接入 DSH。按键、鼠标、屏幕坐标不是本插件调用方式。

## 01｜先分清三种能力

- **DSH 可直接调用**：`pawnshop_doctor`（心跳＋Wiki）、`pawnshop_round`（整轮归档观察）、`pawnshop_bridge_read`（定向白名单只读）、`pawnshop_lookup`（攻略）、`pawnshop_report`（决策摘要）、`pawnshop_update_notes`（会话笔记）。另有 `pawnshop_keeper_state` 查授权和当日摘要；只在缺现场证据时定向补读。此表供面板按需查看，不默认注入模型。
- **APIbridge 原版写动作**：DSH 只提供受限的 `pawnshop_keeper_execute` 按日执行（或右栏操作员按钮）。下文「执行器」列的是原版合同，不是模型可调用的工具列表，也不代表本日策略已编排该步骤。不得尝试直接调用这些名字、用终端或通用编辑工具绕过。原版观测接口被 Mod 声明，不代表当前窗口可用；更不代表 DSH 已接入该操作。
- **发现能力**：`pawnshop_bridge_read(resource="capabilities")` → `capabilities.list`，仅用于核对这个 Mod 返回的操作表。离线、未进档、开发模式、开局不符、对象过期或当前未暴露时，报告不可用，而不是按攻略生成虚构读数、按钮或报价。

## 02｜DSH 真能发的读取

- `pawnshop_doctor` 读本地 `Bridge.heartbeat()`（不是 `action.execute`）；分开报告进程、就绪、版本和 Wiki 索引。`pawnshop_round(topic, question)` 一轮读 `run`（前后复查）、`finance`、`business.inspect`，并尝试 `shop`、`trade.inspect`、可见 `items`、`shop.ledger`。结果为同档同日多次采样，不是原子快照。
- `pawnshop_bridge_read` 白名单：`heartbeat` → `Bridge.heartbeat()`；`capabilities` → `capabilities.list`；`run` / `finance` / `shop` → `state.query {resource, capture:"light"}`；`business` → `business.inspect`；`trade` → `trade.inspect`；`showcase` → `showcase.inspect`；`ledger` → `shop.ledger`；`inventory` / `containers` → 完整校验后的 `state.query {resource:"items" / "containers"}`，再返回有界摘要。
- 用法示例：`pawnshop_bridge_read({"resource":"trade","round_id":"<本轮号>"})`。已有实时轮次时，传该轮号绑定同一游戏会话、槽、run 和日，才会得到可用于 `pawnshop_report.source_ids` 的观察 ID。`heartbeat` / `capabilities` 只用于诊断，不绑定经营轮。缺少字段或 `projection_truncated` 不代表原版缺货；轻查询没有可派发动作版本。

## 03｜从盘点、开店到逐客成交

- 盘点 / 钱包：DSH `run` + `finance` + `ledger`；取游戏日、现金、当期租、欠租和账本差额。展示与容器：DSH `showcase` + `inventory` / `containers`；先找自有物品实例、目标容器及当前陈列/预计客流，不把可见候选当可移动、可售或有货的证明。
- 整理、摆货（执行器）：`storage.accepts` / `items.move.preview` 查准入；`items.move {item_id,container_id,...}` 或 `showcase.move` 上架／撤回。窗口未开时按原版 `storage.open`；整页整理 `storage.organize.preview` / `storage.organize.apply` 是另一套流程，不用批量搬动冒充。验收两端实例、归属、数量及陈列变化。
- 开关店 / 摇铃 / 客人面板（执行器）：`shop.control {action:"open" | "call" | "greet" | "close_trade" | "dismiss" | "close", customer_id?}`。先用 `trade.inspect` 找当前人、对白、报价和可用性；有对话或弹窗时先识别真实控件，不能无条件 `call`。回读店状态、当前人或原版确认面板；送客可能自动迎来下位，不能再盲摇一次。
- 买卖（执行器）：`trade.inspect` → 按原版需要以 `trade.stage` 暂放未拥有商品、`trade.select` 选择，或用 `items.move` 放自有货 → 重新读取稳定报价 → `trade.buy` / `trade.sell {customer_id,item_id,expected_price,item_token?}`。只有批发条件成立才用 `trade.wholesale {customer_id,expected_price}`。看钱包和原实例所有权后态，不把报价、`invoked` 或暂放算成交；酒、杂货也不绕过原版限制。
- 检查 / 议价（执行器）：用实际放大镜 `items.use` 打开该物品面板，再用 `inspection.read {item_id,...}` 按玩家可见部件鉴定；退出用 `inspection.close`。对质、议价、未知对话只从当前原版面板和按钮取，不能凭 Wiki 代猜藏起来的真假或读隐藏价格。

## 04｜水商：每个玩法步骤对应哪条原版接口

- 识别原水与空瓶（执行器）：`items.detail` 读当前可达实例的普通提示、容积、外观和历史样本。外观不是纯度；历史样本不是本次测量。水龙头在当前支持情况下有 `water.fill {item_id,item_token,expected_state_version}`，排空 `water.drain` 同样仅限原版可达自有容器，旧已验收路线也可将自有容器对原版龙头走 `items.targets` → `items.use`。复查该实例实际体积和液体类型，不合版本就停。
- 用试纸（执行器）：核当前一次性试纸和目标瓶，`items.targets {item_id,target_item_id,...}` → `items.use` → `tools.read {tool_item_id,item_id}`。读取目标绑定的原版纯度和等级；按原版 `tools.close {kind:"water_strip"}` 清面板。AquaScan 是先实际对该瓶 `items.use` 再 `water.inspect {item_id,item_token?}`、最后 `water.close`；`water.inspect` 不是盲扫或免耗材读水质。
- 净化、倒水（执行器）：对真实设备、滤器或自有空瓶先 `items.targets` 预检，再 `items.use {item_id,target_item_id,...}`；参数按原版行为的工具/源与目标方向，不能反过来。专用净水机先用 `machines.inspect` 核槽、电量和原版控件，移动物料再按正常夜结。`liquid.transfer {item_id,target_item_id,amount_ml?}` 有两端自有、原版量具等限制，并非通用倒液。核处理后量、耗损与成品读数，两端不对不算成功。
- 印瓶（执行器）：`machines.inspect {item_id,...}` 看电池与输出；`state.query {resource:"actions"}` 获取当下原版打印按钮，`action.execute {action_id,expected_state_version}`。核自有新增空瓶、电量下降及无未明现金差额，再移输出。贴标用标签机 `items.use` 打开绑定，再 `labels.inspect {item_id}` → `labels.set {item_id,quote_id,category,index}` → `labels.close`；复查原版标签和原液。不要按记忆填 `quote_id` 或档位。
- 整瓶销售与原瓶续装：整瓶销售遵循该客的 `trade.sell` 和结算。**当前水商执行器对直接向顾客拥有的瓶续装标为不支持**；`liquid.transfer` 不能绕过所有权。没有原版顾客瓶实例、注入量、实收和自有空瓶仍在的证据，就标「续装未验／未执行」，不要拿整瓶销售顶替。

## 05｜弹窗、夜结、租金与终局

- 原版窗口动作（执行器）：`state.query {resource:"texts" / "actions"}` 或完整快照定位当前唯一可用控件；用同次完整动作投影的 `state_version` 作为 `expected_state_version` 传 `action.execute {action_id,expected_state_version}`。控件、版本、物品 token、报价只对本次观察有效；禁用、歧义、跨档和缺前置时暂停。轻量 `state.query` 不能提供动作版本，DSH 的定向读取也不是派发凭证。
- 过夜（执行器）：原版关店 → 当前 `actions` 的床铺动作 → `business.inspect.night_services` 确认服务选择与费用 → 当前「结束营业」按钮 `action.execute` → `run.day_counter`、`shop.report`、`shop.ledger` 和晨间货物复核。不要把关店、打开床铺菜单、提前跨日当成过夜成功。夜间外出走独立的 `afterhours.inspect` → `afterhours.open` / 选包 → `afterhours.select` 取得当前 `quote_id` → `afterhours.travel` → 原版返店/确认；这些未接入 DSH，不能从可去地点推断已抵达。
- 交租／许可／买断（执行器）：读 `trade.inspect` 的来客、`business.inspect` 的义务和状态、`finance` / `shop.ledger` 的金额，再由当前原版对白按钮 `action.execute`。不虚构 `rent.pay` / `buyout.buy`。交租核扣款和租账；许可核实际授予，不混同房契；买断核当次扣款、产权、账本、房契及原版可见结局。营业许可购买未用买断专项来代验。确切结局字段视 Mod 版本而定；候选 0.17.8 在结局可见时提供 `business.inspect.ending`，冷载不显示旧结局。

## 06｜模型怎样交接动作而不假装已执行

- 用 `pawnshop_report`：事实引用真实读到的字段；下一步只报一条建议，写「执行器原版操作名 + 需要重新查的参数 + 前置 + 原版后态」。例如「只读核对当前租金与唯一的支付按钮；若由操作者执行，重取 actions 与同档当日报价后仅按当前正确按钮；验收钱包实际扣款、租款账目和下期义务」。本插件不派发，不把 `handoff` 记作成功。
- `invoked` 只说明按了原版回调，不证明结果。结果未知、通信超时、看不到账或出现旧版本时，保留同一个 `request_id` 追溯回执和游戏后态，不重复下单、耗材、付款或推进。只在执行器能证明确实未派发后，才由操作者重新观察并另作决定。检测、钱、物和控制对象不靠 Wiki 补齐。
- 本地来源：APIbridge `docs/API.zh-CN.md`、`docs/api/TRADING-API.zh-CN.md`、`TOOLS-API.zh-CN.md`、`PRODUCTION-API.zh-CN.md`、`AFTERHOURS-API.zh-CN.md`；水商执行器 `pawnshop_mcp/water_route.py`、`shift.py`，以及 0.17.8 现金买断专项验收。其余原版分支需要对应版本和实况验证，不从本表推导已支持。
