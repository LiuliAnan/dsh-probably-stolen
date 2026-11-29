# 深空当铺 MCP · 本地知识库与验收

本目录是 AI 仓库内的独立 Python 包。DSH 原生 `/pawnshop` 的安装和使用以[原生 Skill 使用说明](../NATIVE-SKILL.zh-CN.md)为准。下文的 MCP 服务及本机自动路线是独立/历史入口，**不是**当前 DSH Skill 的模型调度方式。下文提到的「项目根目录」指本目录（包含 `pyproject.toml`）。

这是独立于 APIbridge Mod 的 Python 项目。目标是用本地 Wiki 给策略提供可追溯的知识，用 APIbridge 给策略提供现场状态，并分阶段验证原版自主经营到现金买断。**0.1.0 已实现检索、只读观察、干跑建议、证据校验，以及本地命名测试档的零售进销、首周与买断终点探针，以及原版水商开局净水成交；尚未完成无注资自主通关。**

## 分层

- **APIbridge**：保留游戏内原版动作和状态语义。本项目使用指定提交 `20b7ccfcd7a6926bd74ff17601d9e864854c9d35` 的 `host/client.py`，核对该文件指纹后加载。Mod 独立开发和配装；本项目不安装或更新游戏 DLL。MCP 走 stdio；调试网页单独启动并只监听本机。
- **本地 RAG**：从 `manifest.json` 查清单，把简中 Wiki/攻略原文按章节/原始行号索引为 SQLite FTS5；导航不进入正文向量/关键词库。搜索使用中文二元字符词、术语别名、标题/章节/正文 BM25，返回来源页、行范围、修订/抓取日期与原文哈希。只在本机重建索引，不发布镜像、向量或图片。
- **MCP stdio**：`kb_search`、`kb_get`、`route_rules`、`game_observe`、`game_plan`、`water_appearance`、`water_memory`；无任何写游戏工具。清单内的原生 API 名是参考能力，不是可以直接调用的 MCP 工具。离线时知识库仍可用，实况报告 unavailable。`prompts/list` 可发现水商提示词 `water_merchant`，正文在 `pawnshop_mcp/water-merchant.prompt.md`。
- **策略**：支持「普通学徒、无特性」和「普通水商、存款＋管道畅通」，均跳过开场、非无尽。水商干跑分开返回原版实况、路线规则和 SQLite Wiki 摘录，不把示例价格或知识库当作现场报价。MCP 干跑用同一会话、run、slot、同游戏日的可观察现金、产权、租金和当前报价判断预算，不作实际选择。操作员确认的零售 CLI 另有确定性技能，不调用模型。攻略说 12000 不代表可以点击买店，余额达标也不等于结局。多次查询并非原子快照，不得作为动作授权。
- **验收**：`verify-evidence` 检查提供的证据元数据和业务后态是否一致，**不能**鉴别造假的 JSON 或替代原始现场。游戏变更仅发生在明确的专用测试副本，需另外保存原始桥回执。

## 本机启动（PowerShell）

Windows Python 3.11+，SQLite 需含 FTS5。以下命令从项目根目录执行。源码回归也从本目录运行：`python -m unittest discover -s tests`（使用已安装本包的 Python）。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
Copy-Item config.example.json config.json  # 首次配置，已有文件不要覆盖
.\.venv\Scripts\python.exe -X utf8 -m pawnshop_mcp.cli index
.\.venv\Scripts\python.exe -X utf8 -m pawnshop_mcp.cli search '房东 现金买断 房契'
.\.venv\Scripts\python.exe -X utf8 -m pawnshop_mcp.cli observe heartbeat
```

`config.json` 的相对路径都从配置文件所在位置解析。`bridge_root` 指向独立 APIbridge 源码目录；只用知识库可留空。`bridge_data` 可选；通常不填，由官方宿主客户端定位。`.local`（索引、游戏观测、验收回执）、配置和虚拟环境均不进版本控制。使用其他宿主时，传 `PAWNSHOP_CONFIG` 为配置绝对路径。

在支持 stdio 的 MCP 客户端添加服务，**不要开启公网监听**。JSON 格式客户端的参考配置如下（仅参考，不会替你改全局设置）：

```json
{
  "mcpServers": {
    "probably-stolen": {
      "command": "D:/AI-Workspace/dsh-probably-stolen/mcp/.venv/Scripts/python.exe",
      "args": ["-X", "utf8", "-m", "pawnshop_mcp.server"],
      "env": {"PAWNSHOP_CONFIG": "D:/AI-Workspace/dsh-probably-stolen/mcp/config.json"}
    }
  }
}
```

## 安装版：一次运行完整水商首周

[产品边界、连续验收标准和实跑记录](WATER-PRODUCT.zh-CN.md)。

`pawnshop-mcp.exe` 是可独立安装的 stdio 服务；`pawnshop.exe water-run` 是同一包的本机执行器。**只读 MCP 不派发游戏动作；执行首周也不需要编辑器、MCP 客户端、API Key 或模型逐次发指令。** 游戏仍需启动在主菜单，并安装/启用已审核的 Mod；`bridge_root` 需指向包含匹配 `host/client.py` 的 APIbridge 目录。本包不会替你配装游戏，也不带 Wiki 原文；它读取单独下载的镜像。

从项目根目录可构建 wheel，之后可在任意工作目录安装和启动。以下示例固定经过检查的本机 Rev13 候选：

```powershell
python -m pip wheel --no-deps --wheel-dir .local/distribution .
python -m venv .local/water-app
$venv = (Resolve-Path .local/water-app).Path
$wheel = (Resolve-Path .local/distribution/probably_stolen_mcp-0.1.0-py3-none-any.whl).Path
& "$venv/Scripts/python.exe" -m pip install $wheel
$env:PAWNSHOP_CONFIG = (Resolve-Path config.json).Path
$env:PYTHONUTF8 = '1'
$game = 'E:/SteamLibrary/steamapps/common/Probably Stolen'
$sha = '84651B9F57B90407324205A6CC0DF6B970E55057CC7095DF34FD0844E0774958'
# 游戏应停在主菜单，无存档载入。此命令仅创建全新的命名测试档。
& "$venv/Scripts/pawnshop.exe" water-run --game-dir $game --expected-bridge-sha256 $sha --confirm-new-test
```

- 默认自动建立独立命名档；缺 SQLite 索引自动建立，索引或原版环境不符不建档。固定普通水商、「存款＋管道畅通」，运行七天，逐客判断，并启用有预算上限的普通杂货周转；默认不向水贩付款。若不同意在原瓶灌装未支持时采用整瓶出售备选，加 `--strict-customer-bottles`。可 `--no-staple-trading` 关闭杂货；`--days 2` 仅作快速验收。
- 默认审计在索引旁 `water-runs/<测试档名>`。使用 `--output` 可指定全新目录；网页 `pawnshop-trace` 可查看结构化策略理由、检测记忆、报价、回执与可解释余额。不要在执行中同时手动操作本档。遇到 `needs_review` 或后态不明则停止，不继续在原档或未知结果上重发；先从输出的 `audit` 查看原因。
- 若命令返回 `water_workflow_verified`，是指已选天数中的清柜、对账、要求的水源成交，以及七天模式的首租达到验收。**不代表原瓶灌装、可持续补货、盈利或全游戏通关。**
- Steam [《Water Trading Made Easy》中文摘要](pawnshop_mcp/steam-water-guide.md)也在安装包，客户端可读取 `pawnshop://guides/steam-water-trading`；它是单独标明来源的社区参考，Wiki SQLite 检索保持独立，不是同一个索引。

## MCP 水商提示词与离线知识

在客户端选择或读取 MCP 提示词 `water_merchant`（`prompts/get`，无必填参数），然后调用 `game_plan`：

```json
{"route": "water_merchant"}
```

正常情况下，结果包含六张水商规则卡与十三段带页名、原文、起止行和来源的 Wiki 摘录，可用 `kb_get` 复查相同的段落 ID。`WATER-06` 专门提供逐客判断和基础物品小额进销的证据索引。检索来自当前配置的本地 SQLite，而不是把攻略整段写死在提示词里。停游戏仍可取 Wiki，但计划为 `paused`；启动游戏且档案匹配后可返回 `water_route_review`。临近交租会改为 `rent_priority` 或 `rent_shortfall`。`game_observe(resource="inventory")` 读取可见物品，`game_observe(resource="containers")` 读取可见容器，各自核对会话与投影完整性；只有单个容器 `content_complete=true` 才能判断其是否为空。档案不匹配用 `outside_profile`，索引缺失提示 `unavailable`，段落漂移提示 `partial`；不把离线知识当实时状态。MCP 只读，游戏写入只由下方的命名新档本机执行器在确认后执行。

`water_appearance(item_id, item_token=None)` 读取当前可见容器的原版液体图层、颜色和标称，不耗试纸。明显深色或红色属于排除线索，标成基础水或更高时显示 `suspected_overlabel`；近蓝的深色 `ambiguous_dark_tint` 不自动排除。不输出实际档位或纯度。水商试购执行器先查此线索，跳过明显变色的候选，不付钱、不耗纸。颜色看着正常不能替代真正的水质检测；该工具不会自动对质。

`water_memory(item_id, item_token=None)` 返回同一连续会话和液体批次的真实检测记录，明确区分历史样本与当前测量。纯分出到空瓶时，原瓶余水可保留记录（带纯度舍入误差）；接收瓶不自动获得它。补液、混水、净化、非执行器受控转移或读档断链后，旧结果只用于回顾，不能当成现测。自动水商路线只用它省已知原水的纸，不跳过新成品的终检。 [原版色类、样本规则与七天实机验收](WATER-COLOR-MEMORY.zh-CN.md)。

## 网页调试台（只读）

```powershell
Set-Location 'D:\AI-Workspace\probably-stolen-mcp'
.\.venv\Scripts\python.exe -X utf8 -m pawnshop_mcp.trace_web --port 8765
```

打开 `http://127.0.0.1:8765/`。默认在配置的 SQLite 所在目录下（本机为 `.local`）发现水商测试日志，旧档可回放，不用启动游戏。也可用 `--root` 指定专用审计目录。新测试的 `--output` 放在这个目录下，调试台约每 1.2 秒更新选中的记录。顶部状态是网页连接和审计进度，不代表游戏仍在运行。

- **看水商执行**：选测试槽，按游戏日、事件类型、关键词过滤。 新版可按客人名字或 `customer_id` 搜索来访、需求分析、操作及原版后态。杂货事件标明「顾客买／店卖」或「顾客卖／店买」，分别展示报价、实收实付、在库本金与同实例毛利；[逐客复盘](WATER-CUSTOMERS.zh-CN.md)带七天历史对照；[水商＋杂货验收](WATER-MIXED-ACCEPTANCE.zh-CN.md)列出新版实际的逐客判断和同件周转。点记录可展开原始 JSON，按同一请求查看派发意图、原版回执和后态；`invoked` 不等于成功。
- **看 MCP 规划**：在该 MCP 服务的 `env` 内加 `"PAWNSHOP_TRACE": "1"`（保留原来的 `PAWNSHOP_CONFIG`），重启 MCP 后调用 `game_plan`。网页的「MCP 只读规划」会显示规则、SQLite 来源和观测状态；只有会话、档号和 run 三项一致才合并到水商档的时间轴。关闭开关不删旧记录。未开启记录的历史测试不会补造模型决策。
- **权限与边界**：只监听 `127.0.0.1`，网页不连游戏，也不能重发动作。MCP 调试记录与原始游戏回执都留在本机。展示的是可核对的执行证据和规则决策，不是模型内部思维链。停止调试台用 `Ctrl+C`。

## 复跑

```powershell
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -X utf8 acceptance\stdio_smoke.py config.json
# 游戏主菜单已开启 APIbridge 时，额外验证在线握手
.\.venv\Scripts\python.exe -X utf8 acceptance\stdio_smoke.py config.json --require-live
# 专用测试档载入且已就绪时再验证当前局和干跑策略
.\.venv\Scripts\python.exe -X utf8 acceptance\stdio_smoke.py config.json --require-live-run
.\.venv\Scripts\python.exe -X utf8 -m pawnshop_mcp.cli verify-evidence <证据文件.json>
```

回归用例覆盖买断、房租、营业许可、啤酒、展柜、预算、净水、料斗、保险、鉴伪、委托、游戏内废料处置与剧情；命中以期望**来源页**为准，不是对全部游戏问答准确率的测量。[基础与终点验收](ACCEPTANCE.zh-CN.md) 和[自然零售验收](RETAIL-ACCEPTANCE.zh-CN.md) 分开记载原版成交、付费进销、含租盈亏与同档买断。

[水商路线](WATER-ROUTE.zh-CN.md)已在独立新档完成开局原水售卖、龙头直供、打印补瓶、试纸耗尽后停产、七晚清柜与夜结及原版首租；在线 MCP 读到第 8 天现金 443，详见[水商实机验收](WATER-ACCEPTANCE.zh-CN.md)。实机售水启用了整瓶出售备选，不算顾客原瓶续装。补给、付费批次和可持续盈利分别验收。

## 命名测试档操作员探针

`shift-probe` 和 `terminal-probe` 是受限本机 CLI，不属于 MCP 工具。只在 APIbridge 0.17.8 候选、简中游戏、核实的命名新游/分叉档运行。实机候选已经退回本机原安装；复验先单独备份并安装验收文档所列候选，测试结束恢复。**不要对原档、已经尝试过的测试档或未知结果重发。**

- `shift-probe`：由原版主菜单 `saves.new_options` 和 `saves.new_test` 建立普通学徒测试档。保留真实建档回执；传 `--new-game-receipt`、`--game-dir`、`--expected-bridge-sha256`、`--confirm-named-test-shift`。`--day` 为 1–7，第 2 天起需同会话、上次已验及账本延续，不能从中间任意手工状态启动。`--allow-staple-purchases` 才启用有限采购；默认只是尝试卖允许名单商品，不保证成交。`--retail` 在开门前按分类陈列，用原版可见预算、拒收原因和单件报价按件结算；开启采购后用实际售价历史设上限并保留租金和安全余额。无法确认事件、钱物、原版保险或租金储备就停止。
- `terminal-probe`：需 `--duplicate-receipt`、`--fork-receipt`、`--game-dir`、`--expected-bridge-sha256`、`--confirm-named-test-buyout`。只验证当前分叉测试档中可达的当次房东买断选择。一条 lineage 只允许尝试一次。截取终局后不会自动关闭结局页。
- `acceptance.run_water_route`：原版普通水商，固定「存款＋管道畅通」，默认连续两天取水、复测、展柜引流、销售、关店前清柜及夜结。`--days 5` 加测龙头余水、自有空瓶/打印和次晨盘点；`--days 7` 额外观察首次原版房租，试纸耗尽时后续班次不生产未测水。加 `--allow-staple-trading` 运行完整的「水商主业＋基础杂货周转」策略，读取双向客的两边需求，保护房租和夜费缓冲；不加只跑原有水线对照。仅源码目录可运行；不属于 MCP 工具。
- 这些探针用独立文件记录派发前意图、请求回执和领域后态。`needs_review` 是停止信号，不是授权继续；不要删除审计目录绕过限制。确切复跑参数用 `python -m pawnshop_mcp.cli shift-probe --help` 或 `terminal-probe --help`。

### 连续首周实机复跑（源码目录）

仅在已安装并核对候选的原版主菜单运行。从未使用过的 `APIbridge-test-*` 名称开始；检查建档回执里的槽号，不把人工操作混进自动测试。失败时使用日志判因，不删除目录或重发。

```powershell
$game = 'E:/SteamLibrary/steamapps/common/Probably Stolen'
$sha = '279C24FE8F54AFBEA2171C059DF7171A31D1F136C4831E596F0A7587EC0D5793'
.\.venv\Scripts\python.exe -X utf8 -m acceptance.new_named_run --name APIbridge-test-MyRetail-01 --output .local/my-retail/new --game-dir $game --expected-bridge-sha256 $sha --confirm-named-test
.\.venv\Scripts\python.exe -X utf8 -m acceptance.run_retail_week --new-game-receipt .local/my-retail/new/00005-new-receipt.json --game-dir $game --expected-bridge-sha256 $sha --confirm-named-test-retail-week
.\.venv\Scripts\python.exe -X utf8 -m acceptance.retail_journal .local/shift-probes/<实际槽号>
```

同档自动跨天绑定会话、原版建档回执、候选和策略指纹。它不能在不同游戏进程间自主恢复。验收器独立核对账本及同实例进销；结束前未达成的项目仍报告未通过。

### 水商实机复跑（源码目录）

与零售一样，先校验候选、从主菜单为本轮创建未使用过的测试档；不得指定现有存档或重放已派发请求。

```powershell
$game = 'E:/SteamLibrary/steamapps/common/Probably Stolen'
$sha = '279C24FE8F54AFBEA2171C059DF7171A31D1F136C4831E596F0A7587EC0D5793'
.\.venv\Scripts\python.exe -X utf8 -m acceptance.new_named_run --profile water-merchant --name APIbridge-test-MyWater-01 --output .local/my-water/new --game-dir $game --expected-bridge-sha256 $sha --confirm-named-test
.\.venv\Scripts\python.exe -X utf8 -m acceptance.run_water_route --new-game-receipt .local/my-water/new/00005-new-receipt.json --output .local/my-water/run --game-dir $game --expected-bridge-sha256 $sha --confirm-named-test-water --allow-bottled-fallback --allow-staple-trading --days 7
```

上例显式允许整瓶出售并观察首期租约；如只要两天基线，省略 `--days`。省略 `--allow-bottled-fallback` 时，发现顾客有空瓶或空满不明则跳过该次出售、保留店里的瓶和水。整瓶出售不算原瓶续装。默认不向水贩付款。附加 `--probe-vendor-purchase` 才额外启用自然来访水贩的单件试购（最多 40 信用点，并保留租金和至少 45 信用点）。主验收退出码核对所选天数的关店前清柜和账本，以及开局原水/龙头水的成交；`--days 7` 还要求账本恰有一笔已核实房租，不代表七天每天都卖出水；水贩试购状态单列在 `water-test-summary`，到店不保证有合格原水或报价。测试绝不把试购当作同批再售或盈利。
