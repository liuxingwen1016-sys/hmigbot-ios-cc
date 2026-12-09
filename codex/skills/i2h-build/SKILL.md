---
name: i2h-build
description: Build, package, sign or install the HarmonyOS target. 用于编译、打包、签名和安装鸿蒙工程。
---
## 调用约定（原 Claude Code frontmatter 迁移）

- **流程使用的操作**：Bash(.migbot/bin/i2h-tool *)、Bash(.migbot/bin/i2h *)。权限与审批遵循当前 Codex 会话。

## Goal

Compile the HarmonyOS project to verify the migration results.

## Steps

### 1. Validate configuration

Run `.migbot/bin/i2h-tool validate` to check all required paths.

If it returns `{ok:false}`:
- List each failure to the user
- Suggest running `$i2h-init` to fix paths
- Stop

### 2. Run build

Run `.migbot/bin/i2h-tool build` to compile the project.

Stream the output to the user in real-time.

Report the final exit code:
- Exit 0: ✅ Build succeeded
- Non-zero: ❌ Build failed

### 3. Record the local build stage

Run `.migbot/bin/i2h mark-stage i2h-build` to record a local stage timestamp.

Report the build result using the compiler's exit status.

### 4. Show build artifacts

If build succeeded, show the HAP file location:
```
✅ Build completed successfully

HAP file: entry/build/default/outputs/default/entry-default-unsigned.hap

Next steps:
  - Install: hdc install <hap-file>
  - Run: hdc shell aa start -a EntryAbility -b <bundle-name>
```

If build failed, show error summary and suggest next steps:
```
❌ Build failed

Common issues:
  1. Missing dependencies: Check oh-package.json5
  2. Syntax errors: Review the error log above
  3. Path issues: Re-run $i2h-init

For detailed errors, check: entry/build/default/cache/default/*/compiler.log
```
