import deviceInfo from '@ohos.deviceInfo';
import { uiMaterial } from '@kit.ArkUI';
@Entry
@ComponentV2
struct DetentSheetExample {
  @Local shown: boolean = false;
  @Builder
  sheetBody() {
    Column({ space: 20 }) {
      Text('Details').fontSize(24)
      Button('Close').onClick(() => { this.shown = false; })
    }.width('100%').padding(24)
  }
  build() {
    Column() {
      if (deviceInfo.apiAvailable('26.0.0')) {
        Button('Open details').onClick(() => { this.shown = true; })
          .bindSheet(this.shown, this.sheetBody, {
            detents: [SheetSize.MEDIUM, SheetSize.LARGE],
            systemMaterial: new uiMaterial.ImmersiveMaterial({ style: uiMaterial.ImmersiveStyle.THIN }),
            onDisappear: () => { this.shown = false; }
          })
      } else {
        Button('Open details').onClick(() => { this.shown = true; })
          .bindSheet(this.shown, this.sheetBody, {
            detents: [SheetSize.MEDIUM, SheetSize.LARGE], blurStyle: BlurStyle.COMPONENT_THIN,
            onDisappear: () => { this.shown = false; }
          })
      }
    }.width('100%').height('100%').justifyContent(FlexAlign.Center)
  }
}
