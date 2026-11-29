# 水商＋基础杂货周转｜槽 350 实机验收

2026-11-24（北京时间） · 游戏 100-REV13 / APIbridge 0.17.8 候选 · 普通水商、存款＋管道畅通

**通过：独立新档自然来客、非水采购与同件转卖、逐客双向判断、连续六次清柜与夜结。第 7 天主动暂停，未交租。** 不注资、不刷客、不造货、不加载旧档。启用 `--allow-staple-trading` 和整瓶销售备选；不把尚未完成验收的续装或长期盈利当作通过。

- 28 位来客都有独立判断，除最后触发暂停的企业废弃物管理员外均有离场证据；8 位双向客均有「顾客买／店卖」和「顾客卖／店买」两条记录。见下方逐客表及[逐客 JSON](.local/water-mcp-live-02/P/guest-replay.json)。
- 截至第 6 晚，杂货买入 2 笔实付 66，售出 1 笔实收 43，同实例转售累计毛利 10，未回收本金 33。毛利不含夜费、试纸、设备损耗等。
- 第 7 天早晨钱包 **617**，日结钱包和账本差额 0。已结算六天实际销售收入 199、采购支出 66、夜间净支出 66、租金 0。阶段详情在[原版结果](.local/water-mcp-live-02/P/run/00002-water-test-summary.json)。
- D7 开店后，第二件普通电子元件以 43 售出（617→660）；同实例对上 D6 成本 33。此后企业废弃物管理员只给接收 1／3／5 桶的选项，未接受任何桶，未执行 D7 夜结。该笔交易有原版回执，但不计入 D6 的夜结总账。
- APIbridge DLL 与 manifest 已还原，290 个既有存档文件哈希不变，另一个 Mod 也未变化，游戏已正常退出。[环境核验](.local/water-mcp-live-02/P/environment-final.json)。

## 同实例周转

| 商品 | 实付 | 实收 | 毛利 | 同一实例 |
|---|---:|---:|---:|---|
| 电子元件（普通） | [D1／33](.local/water-mcp-live-02/P/run/day-1/00241-water-staple-buy-verified.json) | [D2／43](.local/water-mcp-live-02/P/run/day-2/00195-water-staple-sell-verified.json) | +10 | `instance:45f829d887a34655b9b6a08019d34cf0:161` |
| 电子元件（普通） | [D6／33](.local/water-mcp-live-02/P/run/day-6/00145-water-staple-buy-verified.json) | [D7／43（未过夜）](.local/water-mcp-live-02/P/run/day-7/00091-water-staple-sell-verified.json) | +10 | `instance:45f829d887a34655b9b6a08019d34cf0:682` |

## 每日对账

| 日 | 售水实收 | 杂货实付 | 杂货实收 | 夜费 | 次晨现金 |
|---|---:|---:|---:|---:|---:|
| 1 | 40 | 33 | 0 | 11 | 546 |
| 2 | 33 | 0 | 43 | 11 | 611 |
| 3 | 33 | 0 | 0 | 11 | 633 |
| 4 | 25 | 0 | 0 | 11 | 647 |
| 5 | 25 | 0 | 0 | 11 | 661 |
| 6 | 0 | 33 | 0 | 11 | 617 |
| 7（营业中暂停） | 0 | 0 | 43 | 未结 | — |

## 逐客判断与对应操作

每行保留现场 `customer_id`、当事人原话／面板（缺失不猜）、执行器当时的计划和实际结果。原话如有多段，表内只节选一段；不是重新生成的动作。报价只有回执才等于成交。

### 第 1 天

| 来客／方向 | 当时看到 | 对应操作 | 原版结果 |
|---|---|---|---|
| 拾荒客 `SELLNBUY` <br>`customer:229918644` | 「明白了。」；起见预算 141；前柜 瓶装水（小）×1、瓶装水（标准）×1 | [按当前报价提交出售 · 品相、报价与预算匹配 · 预算 141 · 报价 40](.local/water-mcp-live-02/P/run/day-1/00179-water-customer-assessment.json)；[顾客卖／店买 · 不收 · 台面没有白名单内的单件商品 · 前柜 瓶装水（小） ×1、瓶装水（标准） ×1 · 现金预留 245](.local/water-mcp-live-02/P/run/day-1/00196-water-customer-assessment.json) | [售出瓶装水（标准） 40](.local/water-mcp-live-02/P/run/day-1/00184-water-sale-verified.json) |
| 拾荒客 `SELL` <br>`customer:-1276609408` | 「还有其他想买的吗？」；前柜 密封水配给包（小）×1、电子元件（普通）×1、一瓶净水药片×1、滤水器×1、止血绷带×1 | [顾客卖／店买 · 提交杂货买入 · 实际报价不超周转上限 · 电子元件（普通） · 报价 33 · 采购上限 33 · 现金预留 245](.local/water-mcp-live-02/P/run/day-1/00236-water-customer-assessment.json) | [买入电子元件（普通） 33](.local/water-mcp-live-02/P/run/day-1/00241-water-staple-buy-verified.json) |
| 下层区化学家 `SELLNBUY` <br>`customer:47762604` | 「你这里要是有化学用品的话，我全要了。」；前柜 南丁格尔软膏×1、咖啡因药片×2 | [顾客买／店卖 · 不卖 · 没有匹配且预算可覆盖的安全库存](.local/water-mcp-live-02/P/run/day-1/00290-water-customer-assessment.json)；[顾客卖／店买 · 不收 · 台面没有白名单内的单件商品 · 前柜 南丁格尔软膏 ×1、咖啡因药片 ×1、咖啡因药片 ×1 · 现金预留 245](.local/water-mcp-live-02/P/run/day-1/00297-water-customer-assessment.json) | [离场，无交易](.local/water-mcp-live-02/P/run/day-1/00301-read-trade.inspect.json) |
| 下层区公民 `SELL` <br>`customer:-349264840` | 「如果你能全买下，我就给你个跳楼价！」；前柜 瓶装水（标准）×3、瓶装水（大）×1 | [顾客卖／店买 · 不收 · 台面没有白名单内的单件商品 · 前柜 瓶装水（标准） ×1、瓶装水（大） ×1、瓶装水（标准） ×1、瓶装水（标准） ×1 · 现金预留 245](.local/water-mcp-live-02/P/run/day-1/00322-water-customer-assessment.json) | [离场，无交易](.local/water-mcp-live-02/P/run/day-1/00326-read-trade.inspect.json) |

### 第 2 天

| 来客／方向 | 当时看到 | 对应操作 | 原版结果 |
|---|---|---|---|
| 维护工人 `BUY` <br>`customer:234543288` | 「还有别的事吗？」；兴趣 材料、工具、能量电池、电子元件（普通）、43、市场与商人、-零售加价 (+15%)、-多样化买家加成 (+15%)；限制 种类多样；起见预算 103 | [顾客买／店卖 · 提交杂货出售 · 报价够预算且覆盖售价下限 · 电子元件（普通） · 兴趣 材料、工具、能量电池、电子元件（普通）、43、市场与商人、-零售加价 (+15%)、-多样化买家加成 (+15%) · 限制 种类多样 · 预算 103 · 报价 43 · 售价下限 35](.local/water-mcp-live-02/P/run/day-2/00190-water-customer-assessment.json) | [售出电子元件（普通） 43](.local/water-mcp-live-02/P/run/day-2/00195-water-staple-sell-verified.json) |
| 奥丁·哈拉尔德森 `DIALOGUE` <br>`customer:1762262444` | 「拿着这张卡片，有货了给我打电话。」 | [不交易并送客 · 剧情对话已完成，无买卖要求](.local/water-mcp-live-02/P/run/day-2/00236-water-customer-assessment.json) | [离场，无交易](.local/water-mcp-live-02/P/run/day-2/00239-read-trade.inspect.json) |
| 下层区公民 `SELLNBUY` <br>`customer:-1817404520` | 「明白了。」；起见预算 185；前柜 瓶装水（标准）×1、瓶装水（大）×1 | [按当前报价提交出售 · 品相、报价与预算匹配 · 要求 基础水 · 预算 185 · 报价 33](.local/water-mcp-live-02/P/run/day-2/00277-water-customer-assessment.json)；[顾客卖／店买 · 不收 · 台面没有白名单内的单件商品 · 前柜 瓶装水（标准） ×1、瓶装水（大） ×1 · 要求 基础水 · 现金预留 245](.local/water-mcp-live-02/P/run/day-2/00294-water-customer-assessment.json) | [售出瓶装水（小） 33](.local/water-mcp-live-02/P/run/day-2/00282-water-sale-verified.json) |
| 拾荒客 `SELL` <br>`customer:1791653432` | 「嘿，我有些水要卖。」；前柜 瓶装水（标准）×5 | [顾客卖／店买 · 不收 · 台面没有白名单内的单件商品 · 前柜 瓶装水（标准） ×1、瓶装水（标准） ×1、瓶装水（标准） ×1、瓶装水（标准） ×1、瓶装水（标准） ×1 · 现金预留 245](.local/water-mcp-live-02/P/run/day-2/00318-water-customer-assessment.json) | [离场，无交易](.local/water-mcp-live-02/P/run/day-2/00322-read-trade.inspect.json) |
| 水贩 `SELL` <br>`customer:1526593556` | 「全盘收下，我保证不会让你吃亏。」；前柜 瓶装水（大）×3、桶装水×1 | [顾客卖／店买 · 不收 · 台面没有白名单内的单件商品 · 前柜 瓶装水（大） ×1、瓶装水（大） ×1、瓶装水（大） ×1、桶装水 ×1 · 现金预留 245](.local/water-mcp-live-02/P/run/day-2/00343-water-customer-assessment.json) | [离场，无交易](.local/water-mcp-live-02/P/run/day-2/00347-read-trade.inspect.json) |

### 第 3 天

| 来客／方向 | 当时看到 | 对应操作 | 原版结果 |
|---|---|---|---|
| 口渴的星际客 `SELLNBUY` <br>`customer:-1584890744` | 「明白了。」；起见预算 90；前柜 瓶装水（小）×1、瓶装水（标准）×1 | [按当前报价提交出售 · 品相、报价与预算匹配 · 要求 基础水 · 预算 90 · 报价 33](.local/water-mcp-live-02/P/run/day-3/00200-water-customer-assessment.json)；[顾客卖／店买 · 不收 · 台面没有白名单内的单件商品 · 前柜 瓶装水（小） ×1、瓶装水（标准） ×1 · 要求 基础水 · 现金预留 245](.local/water-mcp-live-02/P/run/day-3/00217-water-customer-assessment.json) | [售出瓶装水（小） 33](.local/water-mcp-live-02/P/run/day-3/00205-water-sale-verified.json) |
| 下层区公民 `SELLNBUY` <br>`customer:1664016324` | 「来点基础水，或者优质水也行。」；限制 拒绝违禁品；起见预算 164；前柜 瓶装水（标准）×1、瓶装水（大）×1 | [不交易并送客 · 合格水库存为零 · 要求 基础水 · 限制 拒绝违禁品 · 预算 164](.local/water-mcp-live-02/P/run/day-3/00240-water-customer-assessment.json)；[顾客卖／店买 · 不收 · 台面没有白名单内的单件商品 · 前柜 瓶装水（标准） ×1、瓶装水（大） ×1 · 要求 基础水 · 现金预留 245](.local/water-mcp-live-02/P/run/day-3/00253-water-customer-assessment.json) | [离场，无交易](.local/water-mcp-live-02/P/run/day-3/00257-read-trade.inspect.json) |
| 退休水商 `SELL` <br>`customer:1427548616` | 「嘿，我有些东西用不上了。」；前柜 净水器×1、水分收集器×1、水质检测试剂盒×2、一瓶净水药片×2、滤水器×3 | [顾客卖／店买 · 不收 · 台面没有白名单内的单件商品 · 前柜 净水器 ×1、水分收集器 ×1、水质检测试剂盒 ×1、水质检测试剂盒 ×1、一瓶净水药片 ×1、一瓶净水药片 ×1、滤水器 ×1、滤水器 ×1、滤水器 ×1 · 现金预留 245](.local/water-mcp-live-02/P/run/day-3/00276-water-customer-assessment.json) | [离场，无交易](.local/water-mcp-live-02/P/run/day-3/00280-read-trade.inspect.json) |
| 下层区长者 `BUY` <br>`customer:1899201224` | 「在这地方除了拾荒和犯罪，就没有别的活路了。」；兴趣 食物；起见预算 125 | [顾客买／店卖 · 不卖 · 没有匹配且预算可覆盖的安全库存 · 兴趣 食物 · 预算 125](.local/water-mcp-live-02/P/run/day-3/00316-water-customer-assessment.json) | [离场，无交易](.local/water-mcp-live-02/P/run/day-3/00320-read-trade.inspect.json) |
| 拾荒客 `SELL` <br>`customer:2108957904` | 「上面标着“幽灵水”。怪吓人的。」；前柜 瓶装水（标准）×3、瓶装水（大）×1 | [顾客卖／店买 · 不收 · 台面没有白名单内的单件商品 · 前柜 瓶装水（标准） ×1、瓶装水（标准） ×1、瓶装水（标准） ×1、瓶装水（大） ×1 · 现金预留 245](.local/water-mcp-live-02/P/run/day-3/00341-water-customer-assessment.json) | [离场，无交易](.local/water-mcp-live-02/P/run/day-3/00345-read-trade.inspect.json) |

### 第 4 天

| 来客／方向 | 当时看到 | 对应操作 | 原版结果 |
|---|---|---|---|
| 拾荒客 `SELLNBUY` <br>`customer:2129224808` | 「明白了。」；起见预算 126；前柜 瓶装水（小）×1、瓶装水（标准）×1 | [按当前报价提交出售 · 品相、报价与预算匹配 · 预算 126 · 报价 25](.local/water-mcp-live-02/P/run/day-4/00207-water-customer-assessment.json)；[顾客卖／店买 · 不收 · 台面没有白名单内的单件商品 · 前柜 瓶装水（小） ×1、瓶装水（标准） ×1 · 现金预留 245](.local/water-mcp-live-02/P/run/day-4/00224-water-customer-assessment.json) | [售出瓶装水（小） 25](.local/water-mcp-live-02/P/run/day-4/00212-water-sale-verified.json) |
| 下层区公民 `BUY` <br>`customer:586654960` | 「我需要几块能量电池，以防供电没那么快恢复。」；兴趣 能量电池；起见预算 198 | [顾客买／店卖 · 不卖 · 没有匹配且预算可覆盖的安全库存 · 兴趣 能量电池 · 预算 198](.local/water-mcp-live-02/P/run/day-4/00258-water-customer-assessment.json) | [离场，无交易](.local/water-mcp-live-02/P/run/day-4/00262-read-trade.inspect.json) |
| 中层区护士 `SELL` <br>`customer:1330640100` | 「整批收下可以便宜33%。」；前柜 奥克西莫注射器×2、避孕药×4、医疗用品（普通）×1 | [顾客卖／店买 · 不收 · 台面没有白名单内的单件商品 · 前柜 奥克西莫注射器 ×1、奥克西莫注射器 ×1、避孕药 ×1、避孕药 ×1、避孕药 ×1、避孕药 ×1、医疗用品（普通） ×1 · 现金预留 245](.local/water-mcp-live-02/P/run/day-4/00284-water-customer-assessment.json) | [离场，无交易](.local/water-mcp-live-02/P/run/day-4/00288-read-trade.inspect.json) |

### 第 5 天

| 来客／方向 | 当时看到 | 对应操作 | 原版结果 |
|---|---|---|---|
| 拾荒客 `SELLNBUY` <br>`customer:-310737376` | 「完美。」；起见预算 134；前柜 瓶装水（小）×1、瓶装水（标准）×1 | [按当前报价提交出售 · 品相、报价与预算匹配 · 预算 134 · 报价 25](.local/water-mcp-live-02/P/run/day-5/00212-water-customer-assessment.json)；[顾客卖／店买 · 不收 · 台面没有白名单内的单件商品 · 前柜 瓶装水（小） ×1、瓶装水（标准） ×1 · 现金预留 245](.local/water-mcp-live-02/P/run/day-5/00229-water-customer-assessment.json) | [售出瓶装水（小） 25](.local/water-mcp-live-02/P/run/day-5/00217-water-sale-verified.json) |
| 鉴定委员会成员 `DIALOGUE` <br>`customer:-1217169904` | 「再见。」 | [拒绝入会 · not_a_water_route_commitment](.local/water-mcp-live-02/P/run/day-5/00256-water-customer-assessment.json) | [离场，无交易](.local/water-mcp-live-02/P/run/day-5/00278-read-trade.inspect.json) |
| 患病的拾荒客 `SELLNBUY` <br>`customer:-584162860` | 「但那该死的东西太贵了。」；起见预算 175；前柜 瓶装水（标准）×1 | [不交易并送客 · 合格水库存为零 · 要求 优质水 · 预算 175](.local/water-mcp-live-02/P/run/day-5/00308-water-customer-assessment.json)；[顾客卖／店买 · 不收 · 台面没有白名单内的单件商品 · 前柜 瓶装水（标准） ×1 · 要求 优质水 · 现金预留 245](.local/water-mcp-live-02/P/run/day-5/00320-water-customer-assessment.json) | [离场，无交易](.local/water-mcp-live-02/P/run/day-5/00324-read-trade.inspect.json) |

### 第 6 天

| 来客／方向 | 当时看到 | 对应操作 | 原版结果 |
|---|---|---|---|
| 下层区公民 `BUY` <br>`customer:1090927016` | 「店里有日用品的现货吗？」；兴趣 日用品；限制 种类多样；起见预算 112 | [顾客买／店卖 · 不卖 · 没有匹配且预算可覆盖的安全库存 · 兴趣 日用品 · 限制 种类多样 · 预算 112](.local/water-mcp-live-02/P/run/day-6/00073-water-customer-assessment.json) | [离场，无交易](.local/water-mcp-live-02/P/run/day-6/00077-read-trade.inspect.json) |
| 乔治奥 `SELL` <br>`customer:-538959892` | 「瞻仰吧！来自远古外星文明的遗物……」；前柜 “远古外星遗物”×4 | [顾客卖／店买 · 不收 · 台面没有白名单内的单件商品 · 前柜 “远古外星遗物” ×1、“远古外星遗物” ×1、“远古外星遗物” ×1、“远古外星遗物” ×1 · 现金预留 245](.local/water-mcp-live-02/P/run/day-6/00102-water-customer-assessment.json) | [离场，无交易](.local/water-mcp-live-02/P/run/day-6/00106-read-trade.inspect.json) |
| 打捞船飞行员 `SELL` <br>`customer:-497366752` | 「还有其他想买的吗？」；前柜 电子元件（普通）×3、线缆×2、废金属×2 | [顾客卖／店买 · 提交杂货买入 · 实际报价不超周转上限 · 电子元件（普通） · 报价 33 · 采购上限 33 · 现金预留 245](.local/water-mcp-live-02/P/run/day-6/00140-water-customer-assessment.json) | [买入电子元件（普通） 33](.local/water-mcp-live-02/P/run/day-6/00145-water-staple-buy-verified.json) |

### 第 7 天

| 来客／方向 | 当时看到 | 对应操作 | 原版结果 |
|---|---|---|---|
| 维护工人 `BUY` <br>`customer:698883952` | 「还有别的事吗？」；兴趣 材料、工具、能量电池、电子元件（普通）、43、市场与商人、-零售加价 (+15%)、-多样化买家加成 (+15%)；限制 种类多样；起见预算 112 | [顾客买／店卖 · 提交杂货出售 · 报价够预算且覆盖售价下限 · 电子元件（普通） · 兴趣 材料、工具、能量电池、电子元件（普通）、43、市场与商人、-零售加价 (+15%)、-多样化买家加成 (+15%) · 限制 种类多样 · 预算 112 · 报价 43 · 售价下限 35](.local/water-mcp-live-02/P/run/day-7/00086-water-customer-assessment.json) | [售出电子元件（普通） 43](.local/water-mcp-live-02/P/run/day-7/00091-water-staple-sell-verified.json) |
| 冰矿工 `SELL` <br>`customer:-782271644` | 「整批都收下，我就给你个好价。」；前柜 瓶装水（大）×1、瓶装水（标准）×1 | [顾客卖／店买 · 不收 · 台面没有白名单内的单件商品 · 前柜 瓶装水（大） ×1、瓶装水（标准） ×1 · 现金预留 245](.local/water-mcp-live-02/P/run/day-7/00126-water-customer-assessment.json) | [离场，无交易](.local/water-mcp-live-02/P/run/day-7/00130-read-trade.inspect.json) |
| 供货商 `SELL` <br>`customer:-1153359104` | 「我每周都会来拜访你的店铺。」；前柜 基础绷带×2、能量电池×1、模组提取器（基础）×1、水质检测试剂盒×2、一瓶净水药片×2、水培营养片药瓶×2、水罐×1、滤水器×2、助熔剂（基础）×4、3D打印耗材×2、韧棉织物×1 | [顾客卖／店买 · 把报价品退回前柜 · 报价、拒收或周转约束未通过 · 助熔剂（基础） · 报价 6 · 采购上限 4 · 现金预留 245](.local/water-mcp-live-02/P/run/day-7/00160-water-customer-assessment.json) | [离场，无交易](.local/water-mcp-live-02/P/run/day-7/00174-read-trade.inspect.json) |
| 可疑的顾客 `INFORMATION_DEALER` <br>`customer:256955928` | 「但这可不是免费的。」 | [不交易并送客 · 信息不在周转试收范围](.local/water-mcp-live-02/P/run/day-7/00190-water-customer-assessment.json) | [离场，无交易](.local/water-mcp-live-02/P/run/day-7/00193-read-trade.inspect.json) |
| 企业废弃物管理员 `DIALOGUE` <br>`customer:-290510024` | 「每接收一桶，我付你100信用点。」；前柜 放射性废料×5 | [复核未知选项 · no_mapped_safe_choice](.local/water-mcp-live-02/P/run/day-7/00214-water-customer-assessment.json) | [未观察到离场](.local/water-mcp-live-02/P/run/day-7/00212-read-trade.inspect.json) |

## 边界与对照

- 同一试验中的非水成交可复现为：从拾荒客收购普通电子元件，第二天只增加一件杂货到原有水展柜，随后由被材料吸引的维护工人按原版报价买走。首日的下层区化学家说想收化学用品，但库存无匹配项；未把上一位残留的水引流副标题当作这位的需求。
- 槽 349 曾以 25 收进一卷厕纸（钱包 590→565），闭店后睡袋的原版操作因过期快照被拒；未重发，也不计入槽 350 的周转。改为睡袋操作状态连续两次稳定后再派发，其中仍没有绕过原版版本检查。
- 槽 348 的先行测试跑到 D8 并交首租，钱包 413；该档尚未把低价材料纳入白名单，没有杂货成交，不与槽 350 的结果合并。
- 试纸不足时不生产未测成品。原版买回客瓶再续装、持续补给、盈利覆盖所有固定成本和最终结局未随本轮验收。杂货路线不采购水瓶、试纸、机器等水务物资。
- MCP `game_plan(route="water_merchant")` 的 WATER-06 引用本地 SQLite 的顾客需求面板和图鉴基价；规则只作为经营判断依据，写动作仍走原版命名档执行器。
