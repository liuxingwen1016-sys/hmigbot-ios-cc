import deviceInfo from '@ohos.deviceInfo';
import { uiMaterial } from '@kit.ArkUI';
@Entry
@ComponentV2
struct AnchoredPopoverExample {
  @Local shown: boolean = false;
  @Builder
  popupBody() {
    Column({ space: 12 }) {
      Text('Anchored details')
      Button('Close').onClick(() => { this.shown = false; })
    }.padding(20)
  }
  build() {
    Column() {
      if (deviceInfo.apiAvailable('26.0.0')) {
        Button('Details').onClick(() => { this.shown = !this.shown; })
          .bindPopup(this.shown, { builder: this.popupBody, placement: Placement.Bottom, enableArrow: true,
            systemMaterial: new uiMaterial.ImmersiveMaterial({ style: uiMaterial.ImmersiveStyle.THIN }),
            onStateChange: (event) => { this.shown = event.isVisible; } })
      } else {
        Button('Details').onClick(() => { this.shown = !this.shown; })
          .bindPopup(this.shown, { builder: this.popupBody, placement: Placement.Bottom, enableArrow: true,
            backgroundBlurStyle: BlurStyle.COMPONENT_THIN,
            onStateChange: (event) => { this.shown = event.isVisible; } })
      }
    }.width('100%').height('100%').justifyContent(FlexAlign.Center)
  }
}
