# 模型主控：原版独立新档验收

`0.8.0-alpha.8` 的默认经营模型改为 DSH 内置账号路由 `deepseek-account / deepseek-flash`（DSH 目录名称 `DeepSeek-V4.1-Flash`），不再需要 Gemini overlay。已用绑定到实际 DeepSeek 账号服务的隔离 DSH profile 通过离线清洁回放，零游戏写入。普通桌面 DSH 模型设置未改，不自动换用其他模型。

以下实机历史验收日期：2026-11-27（中国标准时间）。使用 DSH `0.2.2-rc.5`、实际配置的 `custom / gemini-3.8-flash-high` 和游戏当前加载的 APIbridge `0.17.8`。没有改变全局默认模型或凭据；只给新建的独立命名档位放行。

## 已核验和未完成

| 包 | 验收档 | 原版证据 |
|---|---|---|
| `0.8.0-alpha.5` | `APIbridge-test-DSH-ModelQA-62eb7549ac`／槽 395 | 模型选择建账、开店、叫第一位顾客，3 步均有原版请求、回执和后态。测试结束后正常退出。 |
| `0.8.0-alpha.6` | `APIbridge-test-DSH-ModelQA-30ecd67fd7`／槽 396 | 19 步；模型用展示柜引流，将带「幽灵水」可见标签的 2 L 瓶装水以 72 卖给口渴的星际客，以 4、5 买两个空瓶，把报纸收进库存后送客；向拾荒客询价，以 31 买入试剂盒。停点现金 582，起始现金 550，差额 +32，是现金流，不计库存成本，不等同净利润。 |
| `0.8.0-alpha.7` | 代码与宿主回归 | 新增实机侧栏、同名物品关联、房租与议价信息、回执后自动**读**下一张观察票据，以及清扫价格、清柜、次日报告的本地测试。未用此包完成实机营业日。 |

首日验收在第二位顾客时遇到模型服务错误：DSH 记为 `AUTH`，原始状态 HTTP 403。最后一个游戏动作已核状态，无未决请求；控制目录已写 `STOP.json`，未启用旧策略，也没有清柜后继续关店。`alpha.6`、`alpha.7` 和此前已通过回放的 `alpha.4` 又在独立无写入的回放中拒绝首个模型请求。其中 `alpha.7`／`alpha.4` 会话日志给出 HTTP 400 `model_not_found`；不是末尾某条游戏动作的错误。没有替换模型、改密钥、重跑此现场。**仍未原版验证清洁服务、当晚结算以及次日报告；D3 三瓶好水、食物/日用品利润、试纸实际消耗与净水生产也未在此主控路线验收。**

槽 396 保留现场。保护槽 365、366 及旧 B 槽 394 的 SHA-256 与开跑前比对一致；旧 B 没有恢复。各案的审计摘要：

- `.local/model-native-62eb7549ac/verified-report.json`
- `.local/model-native-30ecd67fd7/verified-report.json`
- `.local/model-qa-1aa560d6-f/results.json`（`alpha.7` 实际模型无写入复检失败）
- `.local/model-qa-077b036a-0/results.json`（`alpha.4` 同路由复检失败）

## 决策和执行如何分开

1. 专用 DSH Agent 绑定确切的 `provider/model` 与 `session_id`，只暴露 `pawnshop_observe`、`pawnshop_lookup`、`pawnshop_act`。参考包可查攻略步骤，交易 UI 和 Wiki 文字都只是数据。规则不会生成经营动作；无默认策略接管。
2. APIbridge 的当前柜台、库存、交易面板、现金、房租、可见按钮和夜报被投影。原版可见水色不是纯度；历史测量带 provenance，液量/样品变化不能当作同一测量复用。同名件通过 `item_ref` 对应。读不到显示为未知；不补隐藏水质。夜间服务的项目与价格来自当前原版 UI，收柜和勾清洁是不同动作。
3. 每笔动作与主机模型工具事件关联，消费一次短期观察票据；只允许选择原版当前可见的候选项。Python 复核专用档、槽位、桥会话、运行 ID、模型任务、当前条件、报价和按钮版本；过期选择无派发。先落盘意图再请求，核对原版请求参数、回执和后态。未知结果锁住运行，不重发。
4. `alpha.7` 在核实动作后可附回新观察，省去一次单独的模型→观察往返；下一笔仍必须由新模型工具调用明确选择。停止先截断派发，再核在途回执；不承诺撤销原版已执行的动作。实时进程不会自行重启。

## 本机复现

关闭任何当前游戏后，在 PowerShell 执行。启动脚本会先用同一包、同一模型做零游戏写入的离线预检；预检失败时不会打开游戏或建档。通过后才启动游戏并新建独立档。这两阶段都消耗正常模型用量：

```powershell
& 'D:/AI-Workspace/dsh-probably-stolen/scripts/start-model-live.ps1' -Mode shift -Tag ([guid]::NewGuid().ToString('N').Substring(0,10))
```

把 `shift` 换成 `probe` 只做建账、开店、叫第一位客。脚本建一次性独立 DSH profile，使用既有 DSH 凭据引用。可以通过独立宿主侧栏「DeepSeek Flash 原版验收」操作，也可以由上述命令一次启动。现阶段仅限新档第一天；不提供直接恢复旧工作档、已冻结任务或多日自治。

本地回归：19 个 Node 测试、113 个 Python 测试，另有真实 DSH 宿主 + 本机夹具提供方（无游戏写入）的打包 smoke 通过。`alpha.7` 包 SHA-256：`D186FB23D69B42835C127122CE12EDEE38AE2B262AC1D1F6119CB9C6C7E6B50D`。当前包通过 `scripts/smoke-model.mjs` 做无游戏写入预检；核对旧 Gemini 档时为 `scripts/verify-model-live.py` 加 `--historical-gemini`。实机证据由 `scripts/verify-model-live.py` 逐笔交叉核对 DSH 工具 ID、观察、派发 ID、原版请求 ID、回执和后态；不将测试夹具的报价和夜报当作现场数据。

### DeepSeek-V4.1-Flash 离线验收（alpha.8）

- 实际 DSH 会话返回 `deepseek-account / deepseek-flash`；DSH 本机目录将此模型 ID 显示为 `DeepSeek-V4.1-Flash`。未改桌面默认模型或凭据。
- 低价水：实际模型查攻略、询价、买入、入仓并送客。高价水：询价、退回、送客，没有买入。证据：`.local/model-qa-5613a5ee-c/results.json`。
- 清洁：实际模型收柜后单独选清洁并结算，核验模拟清洁报告。证据：`.local/model-qa-165bb840-e/results.json`。模拟复检没有启动、恢复或写入游戏。
- 19 项 Node、113 项 Python 回归通过；保护槽 365/366/394 的 SHA-256 没变。当前打包 SHA-256：`FF4484C74C6DD4ED7E2E252191131A34D05FA20F1BCEE6122E02E92741CB7807`。
