<!-- when: 选择旧版本回退 -->
<!-- topics: 版本守卫, 模糊回退, 自定义胶囊 -->

# 兼容回退与自定义胶囊

## 最快兼容路径

`barOverlap(true)` 起于 API 10；`barBackgroundBlurStyle(BlurStyle.COMPONENT_THICK)` 起于 API 11。这两项提供重叠模糊，但**不能独立产生有侧边距的悬浮胶囊和移动选中背景**。只有源允许此差异时，才把它作为已经满足的最终替代；否则它是明确记录的回退，仍需下述几何实现。

API 18 起可用 `barBackgroundEffect` 调整半径、饱和度、亮度与半透明底色，按需要选模糊路径，避免同时叠多套实时模糊。静态 `blur` 会模糊控件自身，不是动态透看底下内容的等价替代，不直接把背景模糊替换为 blur。

`assets/BlurTabsExample.ets` 只引用低版本的栏重叠与材质接口；样板采用 ComponentV2，所以其代码最低需要 API 12。真正 API 11 项目保留自己的 Component/State 体系，不为复制样板改变最低版本。

## 保留胶囊几何

源要求悬浮胶囊而原生 API 不可用时，由同一根 owner 用 `Stack` 叠放正文与公共底栏，内容 Tabs 隐藏自己的栏，公共栏含独立圆角、源对应的宽度与底部/侧边距。使用背景模糊和半透明 tint 组合。保留安全区，使末项滚动后能完整显示和点击，避免被固定栏永久遮挡。

独立选中胶囊只跟随已有 tabIndex；点击/程序跳转用属性动画或 UIContext.animateTo 移动同一背景。尊重系统减少动态效果和减少透明效果设置，改为轻量过渡或可读实色时记录该条件，不把无障碍回退当缺陷。

保留每标签导航栈、页面缓存和返回位置。标签栏视觉被替换不授权改变路由或生命周期。横滑若有源依据且 SDK >=23，可让 onContentDidScroll 只更新展示进度，待 onChange 再提交真实选中状态；先识别回调的 selectedIndex/index，避免同一帧两个可见页的回调互相覆盖。

## 分支选择

- 编译 SDK <26：只消费兼容样板；产物无 uiMaterial 或 barFloatingStyle 的新接口引用。
- 编译 SDK >=26 且最低版本 <26：新 API 调用与材质构造都进入`deviceInfo.apiAvailable('26.0.0')` 的直接 if 守卫，旧运行版本消费兼容链；旧设备模块加载仍须实测。
- 已有 HDS 项目：沿 HDS 原合同验证，不套标准 ArkUI 的字段名。

完整说明以 [Tabs 官方参考](https://developer.huawei.com/consumer/cn/doc/doccenter-references/api/ts-container-tabs/) 和选中 SDK 为准。不得把兼容模糊标为折射或液态形变完全相同。
