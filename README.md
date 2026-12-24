# 深空当铺 · APIbridge + 水商 Skill + MCP

This Python MCP server connects an agent to a running game of Probably Stolen. The agent can look up rules, inspect the current state and request an action. The bridge then reads the result back from Unity. If a trade cannot be confirmed, the agent pauses for review.

[Gameplay skill](skills/pawnshop/SKILL.md) · [Unity bridge source](https://github.com/LiuliAnan/probably-stolen-apibridge) · [Measurements and design notes](https://liulianan.github.io/#agent)

## 组件与使用方式

**同一套水商 Skill 和 MCP 可以接入 Codex、Claude Code、DSH，或其他支持 stdio MCP 的 AI 宿主。** 安装核心不需要 DSH、Node.js、模型 API 密钥或另一套代理。

| 组件 | 职责 |
| --- | --- |
| **APIbridge Mod**（[独立仓库](https://github.com/LiuliAnan/probably-stolen-apibridge)，公开快照版本与实测构建可能不同） | 在游戏内读取可见状态并执行原版输入；受控游玩目前核验已安装的 0.17.8 构建。此仓库不安装或更新 DLL。 |
| **[水商 Skill](skills/pawnshop/SKILL.md)** | 告诉宿主模型怎么经营、什么时候查资料、如何解释报价和回执。选货、议价、净化、试纸预算、摆柜和关店由宿主模型决定。 |
| **`pawnshop` MCP** | `lookup` 查规则/攻略/API/价目表；`observe` 读当前现场并签发新票据；`act` 仅执行指定的一项原版操作并核验回执。Python 不接模型、不自动选择操作。 |
| **宿主适配** | [Codex / Claude Code](integrations/README.md) 用标准 stdio。只有[可选 DSH 适配](integrations/dsh/README.md) 处理 `/pawnshop`、4Router、DSH 上下文压缩和会话复盘。 |

## 安装并试用（不需要启动游戏）

在仓库根目录运行（Windows PowerShell，Python 3.11+）：

```powershell
python -m venv .venv
$py = (Resolve-Path '.venv/Scripts/python.exe').Path
& $py -m pip install .
if (-not (Test-Path -LiteralPath 'mcp/config.json')) {
    Copy-Item -LiteralPath 'mcp/config.example.json' -Destination 'mcp/config.json'
}
$config = (Resolve-Path 'mcp/config.json').Path
```

把 `skills/pawnshop/` 安装到宿主的 Skill 目录，并注册一个名为 `pawnshop` 的 **stdio** MCP。配置中的可执行文件与配置文件请用实际绝对路径；不要求宿主从仓库目录启动。通用进程命令：

```powershell
& $py -I -X utf8 -m pawnshop_skill_mcp.skill_mcp serve --config $config
```

相同入口也可写成 `pawnshop-mcp serve --config <绝对路径>`。`serve` 不带 `--live-root` 时**只查资料，不连接游戏**，即使注册时能发现 `observe`、`act`，它们也不会访问游戏。试用问题：「使用水商 Skill，查询 `api:stage_for_quote`，说明摆货询价是否付款，再查香烟的图鉴价。」

旧版如果用 `pip install ./mcp`，改为从仓库根安装。原 `pawnshop_mcp.server`（知识、只读观察及干跑）仍独立可用，命令改叫 `pawnshop-legacy-mcp`；不把它和当前水商 MCP 同时注册为 `pawnshop`。历史独立 DSH 插件保存在 `main` / `plugin-v0.8.0-alpha.8`，此分支的参考实现隔离在 `integrations/dsh/legacy/`。

## 查规则、逐项 API 和 RAG

- 不建索引也能按 ID 查 `api:tools`、`api:scope` 或 `api:<动作>`，例如 `api:stage_for_quote`；`guide-v1.2:index` 提供 V1.2 攻略按页摘录；`scope=prices` 可按中英文名查图鉴价。这些数据随 wheel 打包，图鉴价不等于当前同件报价。
- 模型可主动用 `lookup(kind="search")` 做关键词＋向量检索，也可 `kind="semantic"` 只用向量或 `kind="section"` 按确切 ID。知识库不能授予操作权限，也不会把颜色、攻略或旧报告冒充本次实测。
- 要接入完整的本地资料，先填写 `mcp/config.json` 的 `wiki`（离线 Wiki 路径）、`index`（Wiki SQLite 路径），再使用 `pawnshop index` 建 Wiki 索引。向量查询使用本地 CPU；只有建库缺权重时才下载固定版本。PDF、Wiki 镜像、索引、权重、存档及日志不发布。

```powershell
& $py -m pip install '.[rag]'
$env:PAWNSHOP_CONFIG = $config
& $py -X utf8 -m pawnshop_mcp.cli index
& $py -I -X utf8 scripts/build-pawnshop-rag.py --config $config `
    --pdf 'D:/资料/水商攻略-V1.2.pdf' --api-docs 'D:/APIbridge/docs'
```

构建需要 `pdftotext`，默认生成仓库 `.local/rag/index.sqlite` 和 `.local/rag-model/`。示例配置的 `rag_index` / `rag_model_cache` 与此对应，均相对配置文件解析；也可用 `serve --rag-index … --rag-model-cache …` 覆盖。若没配置这两项，服务从 Wiki `index` 所在目录的 `rag/index.sqlite` 和 `rag-model/` 查找，不依赖安装路径或当前工作目录。缺索引仍可查内置规则；缺向量模型会标明降级，不伪造命中。

## 显式授权实机操作

1. 配置 `bridge_root` 为匹配的 APIbridge 源码目录，另按 Mod 文档安装游戏内 DLL。保持游戏在原版主菜单。不要加载个人存档或开启原版开发模式。
2. 操作员手动建独立、具名水商测试档及新的控制目录：

   ```powershell
   $game = 'E:/SteamLibrary/steamapps/common/Probably Stolen'
   $control = Join-Path (Get-Location).Path ('.local/water-' + [guid]::NewGuid().ToString('N'))
   & $py -I -X utf8 -m pawnshop_skill_mcp.skill_mcp await-menu --config $config
   & $py -I -X utf8 -m pawnshop_skill_mcp.skill_mcp arm-new --config $config `
       --game $game --root $control --days 1 --confirm-named-test
   ```

3. 只给这次的宿主 MCP 配置追加 `--live-root <control 绝对路径>`，然后在同一个会话明确要求使用水商 Skill 经营该新档，并提供一次性授权码。MCP 只接受匹配的槽位、会话、检查过的原版构建和本进程新发的单次票据。旧 DSH 版授权不能迁移；启动或重连不会自动授权。
4. 回执未知立刻停，不重发。要从宿主外暂停：`pawnshop-mcp stop --root <control 绝对路径>`。已送达的原版回调无法撤回。控制目录保存独立于宿主的公开决策短摘要、选项、原版请求/回执和核验结果。不记录或要求模型隐藏思维过程；不要分享授权码、租约或包含它们的宿主日志。

## 开发与验证

安装 `.[rag]` 后在根目录运行 `python -m unittest discover -s test`；历史包回归在 `mcp/` 运行 `python -m unittest discover -s tests`。可选的 DSH 回归才需要 Node.js：`node --test test/*.test.js`。本次结果见[宿主解耦验收](docs/host-neutral-acceptance.zh-CN.md)。过往实机与策略记录见 [docs/history](docs/history/)（其中旧命令为当轮路径）。
