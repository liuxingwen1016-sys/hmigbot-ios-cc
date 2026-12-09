// Standalone demonstration, compile SDK 26+. Replace contents/resources when integrating.
import { uiMaterial } from '@kit.ArkUI'
import { deviceInfo } from '@kit.BasicServicesKit'

@Entry
@ComponentV2
struct FloatingTabsExample {
  @Local private selectedIndex: number = 0

  @Builder
  private label(index: number, title: string) {
    Text(title)
      .fontSize(16)
      .fontColor(this.selectedIndex === index ? '#276B54' : '#655A51')
      .height('100%')
      .width('100%')
      .textAlign(TextAlign.Center)
  }

  @Builder
  private page(title: string) {
    Scroll() {
      Column({ space: 16 }) {
        Text(title).fontSize(28)
        ForEach([0, 1, 2, 3, 4, 5, 6, 7, 8, 9], (item: number) => {
          Text(`Content ${item}`)
            .width('100%')
            .height(96)
            .backgroundColor(item % 2 === 0 ? '#CEDDCB' : '#F0D5BB')
        }, (item: number) => item.toString())
      }
      .width('100%')
      .padding({ left: 16, right: 16, top: 24, bottom: 120 })
    }
    .height('100%')
    .width('100%')
  }

  @Builder
  private compatibleTabs() {
    Tabs({ barPosition: BarPosition.End, index: this.selectedIndex }) {
      TabContent() { this.page('Home') }.tabBar(this.label(0, 'Home'))
      TabContent() { this.page('Library') }.tabBar(this.label(1, 'Library'))
      TabContent() { this.page('Journal') }.tabBar(this.label(2, 'Journal'))
    }
    .barOverlap(true)
    .barBackgroundBlurStyle(BlurStyle.COMPONENT_THICK)
    .scrollable(false)
    .onChange((index: number) => { this.selectedIndex = index })
    .width('100%')
    .height('100%')
  }

  build() {
    // API 26 objects are created only in the native branch, never at module load.
    Stack() {
      if (deviceInfo.apiAvailable('26.0.0')) {
        Tabs({ barPosition: BarPosition.End, index: this.selectedIndex }) {
          TabContent() { this.page('Home') }.tabBar(this.label(0, 'Home'))
          TabContent() { this.page('Library') }.tabBar(this.label(1, 'Library'))
          TabContent() { this.page('Journal') }.tabBar(this.label(2, 'Journal'))
        }
        .vertical(false)
        .barOverlap(true)
        .barFloatingStyle({
          adaptToHandedness: false,
          systemMaterial: new uiMaterial.ImmersiveMaterial({
            style: uiMaterial.ImmersiveStyle.THIN,
            applyShadow: true,
            interactive: true,
            lightEffect: { color: Color.White }
          })
        })
        .scrollable(false)
        .onChange((index: number) => { this.selectedIndex = index })
        .width('100%')
        .height('100%')
      } else {
        this.compatibleTabs()
      }
    }
    .width('100%')
    .height('100%')
  }
}
