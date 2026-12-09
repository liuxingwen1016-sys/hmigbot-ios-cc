---
name: ios-ui-search-presentation
description: iOS 迁移工具专用：源 searchable、searchToolbarBehavior(.minimized) 或 UISearchController 的收展/取消呈现时使用，迁为鸿蒙Search + 原工具栏可收展布局/焦点控制，组合近似。不用于仅过滤算法、独立完整搜索业务页、底部根标签栏。
metadata:
  type: domain
  domain: ui
  source_platform: ios
  origin: hmigbot-ios
  distribution: ios-only
  tags:
  - ios
  - arkui
  - system-style
---
# iOS 专用：可收展搜索

归属为 HMigBot iOS 工具独有的迁移配方；所用 HarmonyOS 能力本身不专属于 iOS。

源 searchable、searchToolbarBehavior(.minimized) 或 UISearchController 的收展/取消呈现时，读取已绑定的源原图、行为及运行配置。源码只使用标准控件也可能继承系统新外观；静态截图不证明动态交互。只在原任务写权内实施，公共容器由其原 owner 接线。

## 实施要点

1. 分开保存 query、搜索是否激活、焦点、建议和结果；按源明确取消是清空还是保留查询。搜索栏缩回按钮不能只将 Search.opacity 设为0而保留触摸/焦点。
2. 使用 Search 的输入/提交/清除事件接回原模型；收展后在已挂载的输入节点请求焦点，停止编辑再收起。示例展示状态结构；产品应验证实际键盘出现、返回与焦点恢复。
3. 保留原防抖/取消旧请求与提交时机；底部搜索不能覆盖安全区或与根 tab 竞争。iPad/macOS 的原搜索位置不照搬到手机。

按所选编译 SDK 声明和最低运行版本选路径。API 26.0.0 不等于所有 HarmonyOS 6；兼容版本低于26时，新构造器/参数放在 `deviceInfo.apiAvailable('26.0.0')` 的直接 if 分支中。编译 SDK 缺少声明时，生成无新接口导入的兼容文件。保留项目 V1/V2 状态模型，不为局部材质升级整个应用。

实施前读 [对应关系和验证](references/implementation.md)；[独立演示页](assets/Example.ets) 只作接线起点，接入时移除 @Entry、演示正文并使用现有文案、资源与状态。

## 验证与交付

激活、输入法组词、清除、提交、取消、返回、旧请求迟到；收起后没有隐藏输入节点拦截触摸。

在原 brief 记录源锚点/场景、实际实现 owner、SDK 路径、近似差异及 generated/compiled/behavior/visual 各项证据。编译不证明系统材质在目标设备的光学效果；未执行的视觉项保留未验证。
