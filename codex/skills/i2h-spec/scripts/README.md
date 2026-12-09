
## 指定 Xcode 编译成员证据

`ui_evidence.py` 可接收同一次成功 iOS 构建的 `--compiled-file-list` 和 `--compiled-build-log`。文件列表来自所选 Xcode target、配置、目标和架构的 `Objects-normal/<arch>/*.SwiftFileList`。Spec 复核成功构建日志对该列表的引用，保存双份摘要，记录列表中 Swift 文件以及日志确认的所选 target 的 Objective-C/C/C++ 输入。页面携带 `compiler_membership`，Plan 延续到源义务。未被证据覆盖的文件保持 `UNCONFIRMED`。证据说明文件输入归属，条件块、生成源码、跨 target 及接口实际调用各自复核。[Xcode 构建配置](https://developer.apple.com/documentation/xcode/configuring-the-build-settings-of-a-target/)
