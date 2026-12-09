import deviceInfo from '@ohos.deviceInfo';
import { uiMaterial } from '@kit.ArkUI';
@Entry
@ComponentV2
struct GlassSwitchExample {
  @Local isOnValue: boolean = true;
  build() {
    Column({ space: 24 }) {
      if (deviceInfo.apiAvailable('26.0.0')) {
        Toggle({ type: ToggleType.Switch, isOn: this.isOnValue }).systemMaterial(new uiMaterial.Material())
          .onChange((value: boolean) => { this.isOnValue = value; })
      } else {
        Toggle({ type: ToggleType.Switch, isOn: this.isOnValue }).onChange((value: boolean) => { this.isOnValue = value; })
      }
      Text(`Value: ${this.isOnValue}`)
    }.width('100%').height('100%').padding(32).justifyContent(FlexAlign.Center)
  }
}
