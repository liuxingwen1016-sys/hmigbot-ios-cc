import deviceInfo from '@ohos.deviceInfo';
import { uiMaterial } from '@kit.ArkUI';
@Entry
@ComponentV2
struct GlassToolbarExample {
  @Local actionCount: number = 0;
  @Builder
  body() {
    Scroll() {
      Column({ space: 16 }) {
        ForEach(Array.from({ length: 30 }, (_: number, i: number) => i), (i: number) => {
          Text(`Content ${i + 1}`).width('100%').height(64)
        }, (i: number) => i.toString())
      }.width('100%')
    }.width('100%').height('100%')
  }
  build() {
    Stack() {
      if (deviceInfo.apiAvailable('26.0.0')) {
        Navigation() { this.body() }
          .title('Library', { barStyle: BarStyle.STACK, systemMaterial: new uiMaterial.ImmersiveMaterial({ style: uiMaterial.ImmersiveStyle.ULTRA_THIN }) })
          .titleMode(NavigationTitleMode.Mini)
          .menus([{ value: 'Add', action: () => { this.actionCount++ } }])
      } else {
        Navigation() { this.body() }
          .title('Library', { barStyle: BarStyle.STACK, backgroundBlurStyle: BlurStyle.COMPONENT_THIN })
          .titleMode(NavigationTitleMode.Mini)
          .menus([{ value: 'Add', action: () => { this.actionCount++ } }])
      }
    }.width('100%').height('100%')
  }
}
