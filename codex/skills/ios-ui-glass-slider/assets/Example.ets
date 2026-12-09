import deviceInfo from '@ohos.deviceInfo';
import { uiMaterial } from '@kit.ArkUI';
@Entry
@ComponentV2
struct GlassSliderExample {
  @Local value: number = 40;
  build() {
    Column({ space: 24 }) {
      if (deviceInfo.apiAvailable('26.0.0')) {
        Slider({ value: this.value, min: 0, max: 100, step: 1 }).systemMaterial(new uiMaterial.Material())
          .onChange((value: number) => { this.value = value; })
      } else {
        Slider({ value: this.value, min: 0, max: 100, step: 1 }).onChange((value: number) => { this.value = value; })
      }
      Text(`Value: ${this.value}`)
    }.width('100%').height('100%').padding(32).justifyContent(FlexAlign.Center)
  }
}
