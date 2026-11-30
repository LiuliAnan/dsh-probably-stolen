---
name: pawnshop
description: 在《深空当铺》按需查规则、观察现场和查看模型测试状态。
whenToUse: 用户明确要经营、观察或排查《深空当铺》。
---

- 查规则用 `pawnshop_lookup(kind="rules", query="具体问题")`，再用 `section` 查来源。缺现场时用 `pawnshop_round` 或其同日绑定的 `pawnshop_bridge_read`；它们不派发游戏动作。
- 版本 0.8.0-alpha 的普通会话只读，不支持旧 `pawnshop_keeper_execute`。专用 Gemini 测试会话的模拟动作不等于原版游戏写入，勿把任何夹具结果当成本局成交。
- 报告实收、成本证据／估计、售水与采购分别做了什么、为何拒绝、当前停点。未知结果不重发；用户叫停就只读。`pawnshop_report` 只记录建议，`pawnshop_update_notes` 是未证实的长期笔记。
