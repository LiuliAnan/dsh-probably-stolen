# Gemini 主控：本轮测试与复现

> 本文为 `0.8.0-alpha.4` 的历史离线证据；后续实机状态另见 [MODEL-LIVE.zh-CN.md](MODEL-LIVE.zh-CN.md)。


日期：2026-11-27（上海时间）。所采用的是 **DSH 核心记录的实际调用路由** `custom / gemini-3.8-flash-high`，不是本地 fixture 模型。当前实际模型连接、可见工具隔离及业务动作回路已接入 **离线回放**；**还没有接生产 APIbridge 的动作写入，不算实机经营、通关或盈利验证。**

## 0.8.0-alpha.4 已验证结果

| 用例 | 结果 | 可核对证据 |
|---|---|---|
| 三瓶水、报价较低 | 实际 Gemini 先查收购规则，再明确询价、买一瓶、入仓、送客 | `.local/model-qa-74697af9-2/results.json` |
| 同样三瓶水、报价过高 | 实际 Gemini 同样询价，但退回瓶子、送客，未买 | 同上 |
| 夜间清扫 | 实际 Gemini 收起报纸、另行勾选清洁、按现价结算，查到模拟「已打扫」报告 | 同上 |
| 指定模型未配置 | `NO_ADAPTER`，零模型换用、零动作 | `.local/model-qa-137074d2-7/results.json` |
| 模型已观察时暂停 | `operator_paused`，零后续动作 | `.local/model-qa-60a884eb-e/results.json` |

16 个 Node 回归、105 个 Python 回归和真实 DSH 宿主的本地 fixture smoke 都通过。独立游戏存档不变；已核保护槽 365/366 的 SHA-256，旧 B 档无第 10 天任务。本轮游戏未启动。测试包 `.local/dsh-probably-stolen-0.8.0-alpha.4.tgz`，SHA-256：`E855765B86788048E17D2B23187A4B6B1A59BAC6D3F9EC021A4B5BFF4D347816`。

## 已实现的路径

`DSH 本机面板 → 专用模型会话 → observe/lookup/act → 逐步模拟回执 → 模型看结果再决策`。专用测试会话只暴露 `pawnshop_observe`、`pawnshop_lookup`、`pawnshop_act`；没有 shell、任意 HTTP、子代理或旧整日执行工具。新包默认不注册旧 `pawnshop_keeper_execute`，即使往旧面板路径构造启动请求也拒绝。

写请求只能来自当前会话的真实模型工具事件，绑定当步的一次性观察编号。写意图先入日志，随后才调用回放适配器；旧票据和重复请求不会再次写入。未知回执冻结后续动作。停止先关闭新派发，再取消当前模型回合；不把停止当作回滚。`model-audit/*.jsonl` 记录模型标识、调用 ID、观察编号、动作、回执和来源编号，不复制会话正文或思考过程。DSH 自己的会话历史仍遵循其原有配置。

## 调试及回归

- 灰度回放曾命中与收水无关的酿酒条目。修正检索行为及提示词，新增两个可追溯规则卡 `water:supplier-appraisal`（水商 V1.2 第 11 页及原版交易文档）与 `shop:night-cleaning`（简中清洁攻略）。验收同时要求真实模型收到对应卡的具体步骤，而不只是标题或编号；可用 `section` 查来源摘录。
- 低价、高价共享同一卖水现场框架，原版实跑并没有当时的真实报价；测试的两个价格是模拟数据。收柜与勾选清扫、付清洁费分别调用不同工具动作。夜报是模拟文本，不冒充游戏原版回执。
- 配置缺失隔离用例（不注册该模型路由）应停在 `NO_ADAPTER`，没有模型替换或新动作；实际模型暂停测试在拿到观察后主动暂停，应无后续动作。单测另外覆盖未知回执、超时观察票据、同时多笔、重复、报价变动和在途回执处理。
- 包没有装进常用 DSH profile。`B` 档仍以第 9 天夜结后的 `STOP.json` 为界，没有 `day-10` 执行记录。

## 复现（PowerShell，插件源码根目录）

需要已有 `custom / gemini-3.8-flash-high`，从现有桌面 profile 生成仅含非密钥路由信息的临时 overlay；密钥由已配置的 DSH 凭据服务解析，不打印也不复制。`python` 需可导入 PyYAML。命令会调用真实模型并消耗正常模型用量；不会启动游戏。

```powershell
$py = 'D:/AI-Workspace/probably-stolen-mcp/.venv/Scripts/python.exe'
$cfg = 'D:/AI-Workspace/probably-stolen-mcp/config.json'
$overlay = Join-Path (Get-Location) ('.local/probe-overlay-' + [guid]::NewGuid().ToString('N') + '.json')
python -X utf8 scripts/make-gemini-probe-config.py "$HOME/.dsh/profiles/desktop/cordis.patch.yml" $overlay
$archive = Join-Path (Get-Location) '.local/dsh-probably-stolen-0.8.0-alpha.4.tgz'
node scripts/smoke-gemini.mjs 'D:/dsh/DeepSeek Harness.exe' $py $cfg $overlay $archive
# 可选：保持同样的专用 profile 隔离，再试一次「模型看到现场后暂停」
node scripts/smoke-gemini.mjs 'D:/dsh/DeepSeek Harness.exe' $py $cfg $overlay $archive --pause-after-observe
```

仅需单例时，在末尾加 `affordable`、`overpriced` 或 `cleanup`。运行结果 JSON 和审计日志写入唯一 `.local/model-qa-*`，不会覆盖旧记录。

## 生产接入仍需验收

将模拟动作适配器换成绑定独立命名测试档、原版状态及动作回执的 APIbridge 单步适配器。真实游戏应先试只读观察／单个受限动作，再验证一个完整营业日。流水只有能逐笔对应真实模型调用与原版后态，才能计入实机通过。
