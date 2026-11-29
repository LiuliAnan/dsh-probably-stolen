# 水商逐客复盘｜槽 346，首周 33 次来访

> 更新：改为「逐客双向判断＋基础杂货周转」后，见[槽 350 的 28 位顾客、两笔同件周转和暂停点](WATER-MIXED-ACCEPTANCE.zh-CN.md)。下文保留旧槽 346 的历史证据。

这是对已完成的七天实机日志做的**事后逐客复盘**，不是把分析伪装成旧执行器当时就输出过。每一行绑定当日 `customer_id`，按到达顺序排列。需求以当前访客原话和当前平板为准；预算是原版面板读取，空白表示没看见，不等于 0。原始对话、预算、物品及派发后态见 [逐客 JSON](.local/water-mcp-live-02/K/guest-replay.json)。

- 共 33 次访客：**5 次卖水、1 次付租、1 次拒绝入会、26 次无交易离场**。无交易离场包括正常剧情对话。任何离场记录都不当作成交。
- **至少 4 次清楚说要水且未成交**：第 5 天还有两名水客，首瓶卖完就没水可报；第 6 天企业代表及下层区公民合计又有两次独立需求，试纸归零后无合格成品。第 4 天另有星际客，只能把需求列为未核实。
- 五次实际卖水都使用了自有整瓶备选；带空瓶的购买者没有得到原瓶续装。未把供货客、企业代表和企业废弃物管理员混为一类。
- 业务解释参考本地 Wiki `guides/customer-requests.md`（面板方向、兴趣、限制、种类多样）及 `wiki/corporate-representative.md`（求购一瓶）。当事客人和价格只采信实机，不从 Wiki 补写。


## 第 1 天

| 客人 / 意图 | 当前需求或供货证据 | 对应操作与后态 |
|---|---|---|
| **拾荒客** `SELLNBUY` · [#1491698096](.local/water-mcp-live-02/K/run/day-1/00135-read-trade.inspect.json) | 囤水；平板预算 129；前柜两只确认为空的客瓶（450 / 750 mL） | 复测为基础水的自有 750 mL 整瓶上后柜；报价有效，实收 40；客瓶未灌。 [原版证据](.local/water-mcp-live-02/K/run/day-1/00177-water-sale-verified.json) |
| **拾荒客** `SELL` · [#-1194794444](.local/water-mcp-live-02/K/run/day-1/00192-read-trade.inspect.json) | 出售沿途拾到的杂货，整批采购可优惠；未看到货品明细或报价 | 不在水商采购范围；未进货，送客。 [原版证据](.local/water-mcp-live-02/K/run/day-1/00205-dispatch-effect.json) |
| **下层区化学家** `SELLNBUY` · [#-1577456116](.local/water-mcp-live-02/K/run/day-1/00210-read-trade.inspect.json) | 既卖自制品又收化学用品；前柜见药膏、药片；预算 75 | 不是来买饮用水；未进药、未推水，送客。 [原版证据](.local/water-mcp-live-02/K/run/day-1/00225-dispatch-effect.json) |
| **下层区公民** `SELL` · [#2039721260](.local/water-mcp-live-02/K/run/day-1/00230-read-trade.inspect.json) | 水霓虹灯牌引来的净水供货方，推销基础水，称整批优惠；前柜见瓶装水 | 不把广告招牌当购买意图，也不按卖家的品质宣称付款；本轮未开启付费供货试购，送客。 [原版证据](.local/water-mcp-live-02/K/run/day-1/00245-dispatch-effect.json) |

## 第 2 天

| 客人 / 意图 | 当前需求或供货证据 | 对应操作与后态 |
|---|---|---|
| **拾荒客** `SELLNBUY` · [#-6691680](.local/water-mcp-live-02/K/run/day-2/00140-read-trade.inspect.json) | 囤水；预算 137；客瓶同为 450 / 750 mL 空瓶 | 卖自有复测合格的 450 mL 基础水，实收 25；客瓶未灌。 [原版证据](.local/water-mcp-live-02/K/run/day-2/00182-water-sale-verified.json) |
| **奥丁·哈拉尔德森** `DIALOGUE` · [#1155734428](.local/water-mcp-live-02/K/run/day-2/00197-read-trade.inspect.json) | 谈非水务供货合作，留言称有货再联络，并留名片 | 完成原版对话，不承诺供货、不成交；当晚清柜保留名片。 [原版证据](.local/water-mcp-live-02/K/run/day-2/00225-dispatch-effect.json) |
| **拾荒客** `SELL` · [#-2041196424](.local/water-mcp-live-02/K/run/day-2/00230-read-trade.inspect.json) | 明说有水要卖；前柜见瓶装水，未对该货单实测水质 | 识别为供货线索，不当成买水客；本轮不采购，送客。 [原版证据](.local/water-mcp-live-02/K/run/day-2/00241-dispatch-effect.json) |
| **矿工** `SELLNBUY` · [#372477624](.local/water-mcp-live-02/K/run/day-2/00246-read-trade.inspect.json) | 卖矿石，整批折扣；询问烟或烈酒 | 不是卖水或买水交易；不买矿、不推水，送客。 [原版证据](.local/water-mcp-live-02/K/run/day-2/00260-dispatch-effect.json) |

## 第 3 天

| 客人 / 意图 | 当前需求或供货证据 | 对应操作与后态 |
|---|---|---|
| **口渴的星际客** `SELLNBUY` · [#-2024214800](.local/water-mcp-live-02/K/run/day-3/00163-read-trade.inspect.json) | 问有无基础水，优质水更好；预算 91；带空瓶 | 基础水满足明确要求，不把优质水偏好当硬门槛。卖 450 mL 自有整瓶，实收 25。 [原版证据](.local/water-mcp-live-02/K/run/day-3/00205-water-sale-verified.json) |
| **空间站游客** `BUY` · [#-493287320](.local/water-mcp-live-02/K/run/day-3/00220-read-trade.inspect.json) | 想要生锈废料，要求品类多样；兴趣：材料、简易自制、垃圾；预算 145 | 水不匹配；不拿重复商品凑多样，送客。 [原版证据](.local/water-mcp-live-02/K/run/day-3/00235-dispatch-effect.json) |
| **退休水商** `SELL` · [#-1198983928](.local/water-mcp-live-02/K/run/day-3/00240-read-trade.inspect.json) | 表示出售用不上的物品；虽叫退休水商，未见具体货单或价格 | 不凭职业名假设卖水或做出采购承诺，送客。 [原版证据](.local/water-mcp-live-02/K/run/day-3/00251-dispatch-effect.json) |
| **空间站工程师** `BUY` · [#-1168020752](.local/water-mcp-live-02/K/run/day-3/00256-read-trade.inspect.json) | 求电子元件，兼收材料和模组；面板还列节点、工具；预算 417 | 高预算也不能替代品类匹配，未把水报价，送客。 [原版证据](.local/water-mcp-live-02/K/run/day-3/00277-dispatch-effect.json) |
| **革命军战士** `BUY` · [#-1120176848](.local/water-mcp-live-02/K/run/day-3/00282-read-trade.inspect.json) | 来采购补给；面板是军需/医疗等；预算 162 | 非水商经营范围，送客。 [原版证据](.local/water-mcp-live-02/K/run/day-3/00295-dispatch-effect.json) |

## 第 4 天

| 客人 / 意图 | 当前需求或供货证据 | 对应操作与后态 |
|---|---|---|
| **口渴的星际客** `SELLNBUY` · [#-171604564](.local/water-mcp-live-02/K/run/day-4/00163-read-trade.inspect.json) | 基础水可接受、优质水更好；预算 104；带空瓶 | 卖当天复测的 450 mL 基础水，实收 36；同款不照抄上日成交价。 [原版证据](.local/water-mcp-live-02/K/run/day-4/00205-water-sale-verified.json) |
| **星际客** `SELLNBUY` · [#-592987940](.local/water-mcp-live-02/K/run/day-4/00220-read-trade.inspect.json) | 同一顾客 ID 下只核实了买卖面板和预算 108，没有绑定到该 ID 的需求原话 | 未报价，原版送客。不能用滚动对话为这次访客填确定需求；当天已无已验待售瓶。 [原版证据](.local/water-mcp-live-02/K/run/day-4/00226-dispatch-effect.json) |
| **空间站游客** `BUY` · [#620732372](.local/water-mcp-live-02/K/run/day-4/00229-read-trade.inspect.json) | 求本地纪念品，举例坏面板；种类多样；兴趣为材料等；预算 176 | 不是买水，未交易，送客。 [原版证据](.local/water-mcp-live-02/K/run/day-4/00243-dispatch-effect.json) |
| **水培农场主** `SELL` · [#-1084921040](.local/water-mcp-live-02/K/run/day-4/00248-read-trade.inspect.json) | 卖营养果，谈农产品和种子 | 非水务供应，不买，送客。 [原版证据](.local/water-mcp-live-02/K/run/day-4/00265-dispatch-effect.json) |

## 第 5 天

| 客人 / 意图 | 当前需求或供货证据 | 对应操作与后态 |
|---|---|---|
| **拾荒客** `SELLNBUY` · [#625686880](.local/water-mcp-live-02/K/run/day-5/00163-read-trade.inspect.json) | 囤水；预算 144；带空瓶 | 卖 450 mL 自有基础水整瓶，实收 44。 [原版证据](.local/water-mcp-live-02/K/run/day-5/00205-water-sale-verified.json) |
| **鉴定委员会成员** `DIALOGUE` · [#1600936344](.local/water-mcp-live-02/K/run/day-5/00220-read-trade.inspect.json) | 邀请开鉴定业务，入会费 85；有原版「不加入」选项 | 选「不加入」。原版对话响应已核实，未付款，客人离场。 [原版证据](.local/water-mcp-live-02/K/run/day-5/00249-dispatch-effect.json) |
| **星际客** `SELLNBUY` · [#-390892536](.local/water-mcp-live-02/K/run/day-5/00266-read-trade.inspect.json) | 缺水，称预算不多、能买多少就买多少；未见数字预算 | 今日已验成品已售完；未报价，送客。这是真实漏单线索，不是「没需求」。 [原版证据](.local/water-mcp-live-02/K/run/day-5/00280-dispatch-effect.json) |
| **下层区公民** `SELLNBUY` · [#917433000](.local/water-mcp-live-02/K/run/day-5/00285-read-trade.inspect.json) | 想要基础水，优质水也行；未见数字预算 | 今日已无合格待售水；未报价，送客。 [原版证据](.local/water-mcp-live-02/K/run/day-5/00297-dispatch-effect.json) |
| **中层区护士** `SELL` · [#392955736](.local/water-mcp-live-02/K/run/day-5/00302-read-trade.inspect.json) | 急售整批药品，口头称整批优惠 33% | 不因折扣进入无关品类，未采购，送客。 [原版证据](.local/water-mcp-live-02/K/run/day-5/00319-dispatch-effect.json) |

## 第 6 天

| 客人 / 意图 | 当前需求或供货证据 | 对应操作与后态 |
|---|---|---|
| **企业代表** `SELLNBUY` · [#-726972624](.local/water-mcp-live-02/K/run/day-6/00046-read-trade.inspect.json) | 明确求购一瓶水、立即需要；未见数字预算 | 试纸已耗尽、无已验成品。没有用大瓶原水充数；未报价，送客。 [原版证据](.local/water-mcp-live-02/K/run/day-6/00060-dispatch-effect.json) |
| **下层区公民** `SELLNBUY` · [#-2090465080](.local/water-mcp-live-02/K/run/day-6/00065-read-trade.inspect.json) | 求基础水或优质水；未见数字预算 | 确有需求，但没有可卖合格水；未报价，送客。 [原版证据](.local/water-mcp-live-02/K/run/day-6/00078-dispatch-effect.json) |
| **下层区公民** `BUY` · [#1998114180](.local/water-mcp-live-02/K/run/day-6/00083-read-trade.inspect.json) | 说想打听点事情；未见具体商品需求 | 需求未识别，不当成买水交易，送客。 [原版证据](.local/water-mcp-live-02/K/run/day-6/00094-dispatch-effect.json) |
| **乔治奥** `SELL` · [#763306616](.local/water-mcp-live-02/K/run/day-6/00099-read-trade.inspect.json) | 面板为出售；无同 ID 的具体原话、报价或货单 | 无法核实供货内容；未买，送客。 [原版证据](.local/water-mcp-live-02/K/run/day-6/00105-dispatch-effect.json) |
| **上层区公民** `BUY` · [#-1428753020](.local/water-mcp-live-02/K/run/day-6/00110-read-trade.inspect.json) | 面板为购买；无同 ID 的具体原话或报价 | 具体需求未知，未交易，送客。 [原版证据](.local/water-mcp-live-02/K/run/day-6/00116-dispatch-effect.json) |

## 第 7 天

| 客人 / 意图 | 当前需求或供货证据 | 对应操作与后态 |
|---|---|---|
| **冰矿工** `SELL` · [#-1183715484](.local/water-mcp-live-02/K/run/day-7/00046-read-trade.inspect.json) | 卖采冰所得的水，称整批更便宜；无独立水质/价格证明 | 可留作供货线索，但本轮不试购；不能仅凭宣称和折扣买整批，送客。 [原版证据](.local/water-mcp-live-02/K/run/day-7/00060-dispatch-effect.json) |
| **供货商** `SELL` · [#1592027868](.local/water-mcp-live-02/K/run/day-7/00065-read-trade.inspect.json) | 提供周期性店铺物资，口头说明溢价；未看到可确认的试纸/扫描仪货单 | 没有实测耗材报价，不算完成补货；未购买，送客。 [原版证据](.local/water-mcp-live-02/K/run/day-7/00079-dispatch-effect.json) |
| **可疑的顾客** `INFORMATION_DEALER` · [#-1937055912](.local/water-mcp-live-02/K/run/day-7/00084-read-trade.inspect.json) | 兜售信息，称要付费；未见本轮明确用途和价格 | 非水商交易，不买信息，送客。 [原版证据](.local/water-mcp-live-02/K/run/day-7/00097-dispatch-effect.json) |
| **雇佣兵** `BUY` · [#-1244120500](.local/water-mcp-live-02/K/run/day-7/00102-read-trade.inspect.json) | 想买装备，兼给安保建议；预算 300；原版还有品类限制 | 报价预算不代表可推销水；未交易，送客。 [原版证据](.local/water-mcp-live-02/K/run/day-7/00123-dispatch-effect.json) |
| **商人** `BUY` · [#1463149440](.local/water-mcp-live-02/K/run/day-7/00128-read-trade.inspect.json) | 广泛收货但不收违禁品；表示按市价折扣收；预算 263 | 没有已验待售水，也没有其他获准出清的品类；未报价，送客。 [原版证据](.local/water-mcp-live-02/K/run/day-7/00147-dispatch-effect.json) |
| **房东** `RENT` · [#1337116556](.local/water-mcp-live-02/K/run/day-7/00152-read-trade.inspect.json) | 到期收首期租金；按钮 200；对话里 209 指下一周，不是当次报价 | 执行原版「支付租金（200）」；现金 654→454，账本仅一笔已核实租款。 [原版证据](.local/water-mcp-live-02/K/run/day-7/native_PlayerStore_OnRentPaid_exact_wallet_debit_and_rent_reset) |

## 行为已修订的地方

新版水商执行器给每访单独记到访、当前原话/平板、库存与预算匹配、准备操作及结果。可用同一客人的明确求购或平板水兴趣识别非展柜引流的水客，但仍须核对水质、原版报价、容量、客瓶归属和同批库存；水质要求不清或明确至少要多瓶而现有逻辑只能处理一瓶时，不提交交易。同一顾客 ID 尚未录清需求时，不拿上一位访客的滚动对话充数。

首周最明确的经营改进是：**不要卖完一瓶就认为当天市场已经消化完**。要独立验证第二瓶能否安全补产/陈列、是否在下一名水客到来时仍有合格库存，以及补试纸或购扫描仪的真实成本。当前执行器仍只验证单日一笔水销售；逐客记录会把这种漏单暴露出来，不会将它误报成无需求。

**新版实机回归（槽 347）：** 独立新档两天共 8 次来访，8/8 在营业时都有逐客分析及核实的送客后态；其中囤水拾荒客购 750 mL、实收 40，口渴星际客购 450 mL、实收 25。其他来访按供货、非水或剧情分开处理。第 3 天早晨余额 593；原版 Mod 已恢复，283 个既有存档文件无变化。原始事件位于 `.local/water-mcp-live-02/M/run`，见 [逐客运行记录](.local/water-mcp-live-02/M/guest-replay.json)。场景中两笔依然使用明确启用的整瓶备选。

历史回放命令（源码目录）：

```powershell
.\.venv\Scripts\python.exe -X utf8 -m acceptance.water_guest_replay .local/water-mcp-live-02/K/run
```
