# 宿主解耦验收 · 2026-11-30

- **安装版**：在独立 Python 3.12 venv 安装 `probably-stolen-mcp 0.2.0` wheel；从仓库外启动，标准 MCP SDK 可发现 `lookup` / `observe` / `act`。无游戏配置时，查到了 PDF V1.2 策展规则、`api:stage_for_quote`、香烟图鉴价；`observe` / `act` 不访问游戏。另用已有本地索引和向量权重走真实冷启动，全文＋向量和纯向量均返回命中。
- **授权与经营回归**：项目 Python 244 项、历史 Python 105 项、Node 25 项通过。覆盖旧宿主授权不能复用、单次票据、原版回执未知不重发、逐件水商报价与证据等；槽位 430、431 的历史审计重新验证通过。这些不是此次新一轮实机成交。
- **Codex / Claude Code**：隔离目录验证了各自的 CLI 注册；Claude Code 的 stdio 连接状态为 `Connected`。没有在这两种宿主中启动模型经营会话，常用全局配置未修改。
- **可选 DSH**：隔离 Headless profile 使用 `4router / deepseek-v4.1-flash` 完成只读 `--api-guide` 测试；Skill 已注入，5 次 `lookup`，0 次游戏工具调用。未改常用 DSH profile，未重新开游戏或改动 APIbridge Mod、DLL 或游戏存档。
