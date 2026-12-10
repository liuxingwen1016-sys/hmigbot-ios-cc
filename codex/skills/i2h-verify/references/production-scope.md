# CHECK-1 显式生产范围

用于工程顶层还保存源码归档、构建证据等材料的情况。始终把真实鸿蒙工程顶层作为 `--project-root`，不能用 `entry` 子目录伪装为工程根，不能整体排除 `spec` 或关闭生产符号链接检查。

## 启用范围合同

在当前工程建立 `.migbot/verify-production-scope.json`：

```json
{
  "schema_version": 1,
  "mode": "configured-modules",
  "project_root": "/当前鸿蒙工程的真实绝对路径",
  "extra_source_roots": []
}
```

`project_root` 必须与当前工程解析后的真实根目录一致。此文件存在即明确启用，正常扫描、调用器与正式 Verify 不必各自重复选择模块。无文件且未传可选参数时，继续旧协议。

范围从顶层 `build-profile.json5.modules` 完整读取所有 `name/srcPath`，核对每个模块的真实 `src/main/module.json5`，扫描整个模块内的生产 ETS 候选。不是只查 `entry` 或任意几个文件，也不是编译图已验证的声明。原构建、第三方、测试和工具保留目录排除继续适用，`build_graph_verified` 仍为 false。

- 本地生产 `dependencies` 中的 `file:` 或相对目录递归纳入，配置和缺失状态参与摘要。
- registry 第三方依赖保留原边界；工程内不透明 HAR 单独绑定，不冒充已分析其编译代码。
- 额外的工程内共享源码目录可加入 `extra_source_roots`，只扩大范围，不取代任何已配置模块。
- 不支持的本地依赖、工程外路径、缺失/重复模块和不完整配置保持输入阻断。
- 生产目录、文件及其路径祖先中的符号链接仍拒绝；生产范围之外的归档材料无需删除。

不要用该设置宣称尚未生成的功能已完成，它定义的是当前可检查生产文件的来源范围。

## 正常命令

```sh
python3 -B .agents/skills/i2h-verify/scripts/check1_runner.py \
  --project-root . --output-dir spec/verify/check1
```

扫描器也支持同一入口：

```sh
python3 -B .agents/skills/i2h-verify/scripts/ios_static_analyzer.py . \
  --json --output spec/verify/check1/raw-result.json
```

需要自定义合同位置时，两入口均可传 `--production-scope <工程相对路径>`。已有标准活动合同时拒绝选择另一文件；不能靠换参数避开活动范围。自定义文件仍须完整覆盖配置模块。

返回码不变：0=本轮完整无 ERROR，1=真实规则 FAIL，2=输入/执行/输出失败。调用器为每次执行保留原件和退出码，原有报告另存，不能复用旧 PASS 掩盖失败。

## 正式消费与恢复

报告顶层 `project_root` 保持工程根。版本化 `source_scope` 绑定合同路径/摘要、模块、实际源码根、配置内容及缺失状态、完整文件集合及字节摘要。扫描前后检查范围、配置和文件变化；任一变化不通过。

正式 Verify 仍消费 `spec/verify/check1/check1_result.json` 和 `static-analysis-sha256`。重放读取报告绑定的当前范围，核对配置与完整集合再重扫，不能只改旧模块报告的 root 字段、删文件或删模块来充完整。陈旧字节、模块变化、错根、缺配置、链接和非完整输入保持拒绝。

旧协议原件按原语义保留；启用新活动合同后，旧报告不能覆盖新范围。CHECK-1 局部 PASS 不替代 Execute、编译、签名、设备或完整 Verify 通过。

## 提前检查

Execute 期间可使用同一范围合同，将 `--output-dir` 指到本轮独立先行报告目录。输入应在检查窗口保持一致。最终由原 Verify 按规范位置、摘要和当前范围重放；提前报告不会自动写阶段完成标记。CHECK-2 的包身份/配置及其正式身份链继续使用原独立入口。
