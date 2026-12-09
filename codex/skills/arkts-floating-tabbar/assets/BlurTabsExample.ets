// Standalone V2 demonstration, API 12+. Contains no API 26 module references.
@Entry
@ComponentV2
struct BlurTabsExample {
  @Local private selectedIndex: number = 0

  build() {
    Tabs({ barPosition: BarPosition.End, index: this.selectedIndex }) {
      TabContent() { Text('Home').fontSize(28) }.tabBar('Home')
      TabContent() { Text('Library').fontSize(28) }.tabBar('Library')
      TabContent() { Text('Journal').fontSize(28) }.tabBar('Journal')
    }
    .barOverlap(true)
    .barBackgroundBlurStyle(BlurStyle.COMPONENT_THICK)
    .scrollable(false)
    .onChange((index: number) => { this.selectedIndex = index })
    .width('100%')
    .height('100%')
  }
}
