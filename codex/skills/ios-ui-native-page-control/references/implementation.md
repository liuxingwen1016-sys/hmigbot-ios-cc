# 分页与分页指示器

Spec 对照 UIPageControl 的页数、currentPage、hidesForSinglePage、方向、自定义指示器图片、普通或选中颜色、交互行为和可访问名称。按状态保存真实截图／树和显式样式来源。可见几何与点击区域分别取证。

Execute 让 Swiper 等真实分页内容和指示器共用业务当前页。手势或程序式切页更新当前索引，指示器仅在有效点击时请求切页。避开双回调，只有页面实际切换时提交源等效变更。使用项目资源提供普通、选中样式和每页读屏标签。源码允许拖动或连续跟踪时，要另接手势或提供受批准替代并取证。使用原生指示器的样式和行为均已同态证明时，可直接用 SDK 的原生配置。

用空列表、单页默认隐藏和显式显示、非第一页初始状态、点击和滑动双向更新、数据缩减时钳制、禁用、RTL、大字号和读屏测试。点击范围到最后一项均须可用。

- [Apple UIPageControl](https://developer.apple.com/documentation/uikit/uipagecontrol)
- [HarmonyOS Swiper](https://developer.huawei.com/consumer/en/doc/harmonyos-references/ts-container-swiper/)
