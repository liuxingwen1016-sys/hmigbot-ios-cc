import deviceInfo from '@ohos.deviceInfo';
import { uiMaterial } from '@kit.ArkUI';
@Entry
@ComponentV2
struct ContextMenuExample {
  @Local count: number = 0;
  @Builder
  actions() {
    Menu() { MenuItem({ content: 'Save' }).onClick(() => { this.count++; }) }
  }
  build() {
    Column({ space: 20 }) {
      if (deviceInfo.apiAvailable('26.0.0')) {
        Text('Long press for preview').padding(32).backgroundColor('#C7E1D8')
          .bindContextMenu(this.actions, ResponseType.LongPress, { preview: MenuPreviewMode.IMAGE,
            systemMaterial: new uiMaterial.ImmersiveMaterial({ style: uiMaterial.ImmersiveStyle.THIN }) })
      } else {
        Text('Long press for preview').padding(32).backgroundColor('#C7E1D8')
          .bindContextMenu(this.actions, ResponseType.LongPress, { preview: MenuPreviewMode.IMAGE,
            backgroundBlurStyle: BlurStyle.COMPONENT_THIN })
      }
      Text(`Saved: ${this.count}`)
    }.width('100%').height('100%').justifyContent(FlexAlign.Center)
  }
}
