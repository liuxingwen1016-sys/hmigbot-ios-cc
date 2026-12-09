---
name: i2h-verify-zh
description: 执行完整迁移验收、首轮功能验证或指定场景复检
---
## 调用约定（原 Claude Code frontmatter 迁移）

- **参数格式**：`[full | behavior | recheck] [--signed-hap PATH --device ID --run RECEIPT ...]`
  - 从用户请求中读取参数和选项。

从用户请求读取模式、参数和 CHECK 选择，按 `$i2h-verify` 执行。
使用中文汇报场景结果、完整 AC 分母、未运行项及其回执。
