# iOS 安装包摘要探针

`ios_fast_traverse` 提供这组可选模板，用于测试机上已安装的 iOS DEBUG 构建。应用首次进入前台时按测试请求计算已安装 `.app` 的 SHA-256，并将回执写入自己的 Documents 目录。

## 接入测试构建

1. 将 `I2HBundleHashCore.h/.m` 和 `I2HBundleProbe.h/.m` 加入独立测试 target，编译两份 `.m`。使用 UIKit、Foundation 与系统 CommonCrypto。Release 编译排除探针类。
2. 保留本次签名测试构建的完整 `.app`。在 Mac 上用下方 CLI 对这份构建独立计算期望摘要。代码签名和预置描述文件属于摘要输入。
3. 启动测试构建时传入 `-I2HBundleProbeChallenge <本次随机值>`。探针通过 `+load` 注册，等到首次前台激活才处理。每次进程启动至多执行一次。再次测试需要新进程和新挑战值。
4. 通过设备测试工具导出本次的 `Documents/i2h_bundle_probe_receipt.json` 或 `Documents/i2h_bundle_probe_receipt_error.json`。保留导出原件、对应测试启动记录和构建摘要。

接收端需要独立确认设备、bundle ID、版本、build、测试启动时刻和 PID。核对挑战值与本次启动一致，并比对安装包摘要。检查 `probe_start_utc`、`probe_end_utc` 和两个前台标记。挑战不符、摘要不符、过期回执、前台丢失或摘要计算错误都应使这份证据不可用。成功回执描述一次启动的两次前台观测。截图前后各自的前台证据继续走原有采集协议。

## 摘要和主机验收

探针按安装工具中 `i2h-spec/scripts/ios_evidence_protocol.py` 的 `source_identity()` 计算摘要。按路径组件排序，逐文件加入 UTF-8 相对路径、NUL、原始文件字节和 NUL。目录、符号链接和非普通文件跳过。省略 `.git`、`.build`、`DerivedData`、`build`、`dist`、`node_modules` 中的内容。目录无法打开、枚举或文件读取失败时返回错误。

从已安装的项目根运行主机对照。驱动用当前模板重新编译 CLI，并读取同一安装树附带的 Python 协议。

```sh
python3 -B .agents/skills/ios_fast_traverse/templates/physical-bundle-probe/test_bundle_hash_core.py \
  --output-dir /path/to/probe-evidence
/path/to/probe-evidence/i2h_bundle_hash_cli /path/to/SignedTest.app
```

对照覆盖签名相关文件、Unicode、符号链接、目录与同前缀文件的排序，以及无效根目录。iPhoneOS SDK 可单独编译验证 DEBUG 和 Release 的差异。实际 iPhone 启动和回执关联以当次实测为准。
