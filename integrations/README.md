# 宿主接入：同一个水商 Skill + stdio MCP

先完成[核心安装](../README.md)。下列命令使用绝对路径变量 `$py` 和 `$config`；不要把本机路径、授权码、租约或带 `--live-root` 的个人配置提交到 Git。宿主自己选择模型；核心没有默认提供商。

## Codex

1. 把 `skills/pawnshop/` 复制到使用该技能的项目 `.agents/skills/pawnshop/`，也可用用户级 `~/.agents/skills/pawnshop/`。如果已有同名 Skill，先确认要替换的是旧版本。
2. 注册 MCP（会写入 Codex 的配置；这里只是示例）：

   ```powershell
   codex mcp add pawnshop -- $py -I -X utf8 -m pawnshop_skill_mcp.skill_mcp serve --config $config
   ```

3. 新会话选 `pawnshop` Skill，先问一个只读攻略或 API 问题，确认 `pawnshop.lookup` 对应的工具正常。

## Claude Code

1. 把相同的 `skills/pawnshop/` 复制到项目 `.claude/skills/pawnshop/` 或个人 `~/.claude/skills/pawnshop/`。
2. 从目标项目运行（`--scope local` 只给你的这个项目使用）：

   ```powershell
   claude mcp add --transport stdio --scope local pawnshop -- $py -I -X utf8 -m pawnshop_skill_mcp.skill_mcp serve --config $config
   ```

3. 启用 Skill，先查询 `api:stage_for_quote`。宿主为工具添加的前缀不是 MCP 原始工具名。

## 其他 stdio 宿主

按宿主支持的格式注册。常见 JSON 形式为：

```json
{
  "mcpServers": {
    "pawnshop": {
      "command": "D:/path/to/venv/Scripts/python.exe",
      "args": ["-I", "-X", "utf8", "-m", "pawnshop_skill_mcp.skill_mcp", "serve", "--config", "D:/private/config.json"]
    }
  }
}
```

如果宿主没有文件 Skill 功能，可把同一份 `SKILL.md` 作为会话指导说明加载，不再维护第二份游戏规则。启用实机时，按主文档完成建档授权后，仅给当前 MCP 配置追加 `--live-root`。不要改成 HTTP 或公网服务。

## DSH（可选）

见 [DSH 专用安装、只读自测和实机启动](dsh/README.md)。路由和压缩策略只在 DSH 适配层生效。
