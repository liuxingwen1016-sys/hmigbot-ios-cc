# 授权数据、运动目标与活动环

源为实际 HKActivityRingView 时，识别设备配对、当前日期、Move、Exercise、Stand 及各自显示单位和目标。确认鸿蒙读取权益和初始化后，只读取用户授权的 Health Service Kit 数据。由业务层核对量纲、本地日期和源语义后提供真实显示轴。华为 activeHours 表示活动小时数，iOS Stand 表示符合其站立定义的小时数。需要两者对应时须记录差异及项目批准。未授权、未知目标和缺少源义务的轴使用真实不可用状态。

样例支持经批准的一环或三环、真实读数和目标以及可访问标签。按源证据提供颜色、直径和线宽。超过目标时可读值仍由调用方传入，跨圈绘制和系统表面依同态源证据选择。

- [Apple Activity rings](https://developer.apple.com/design/human-interface-guidelines/activity-rings)
- [华为 Health Service Kit 实时三环数据](https://developer.huawei.com/consumer/cn/doc/harmonyos-guides-v5/health-three-ring-read-V5/)
- [华为运动健康权限](https://developer.huawei.com/consumer/cn/doc/harmonyOS-guides/health-permission-description/)
