@Entry
@ComponentV2
struct BackgroundExtensionExample {
  @Local selection: number = 0;
  build() {
    Row() {
      Stack() {
        Image($r('app.media.ios_style_landscape')).objectFit(ImageFit.Cover)
          .width('100%').height('100%').scale({ x: -1, y: 1 }).blur(20)
          .hitTestBehavior(HitTestMode.None).accessibilityLevel('no')
        Column({ space: 24 }) {
          Button('Library').onClick(() => { this.selection = 0; })
          Button('Saved').onClick(() => { this.selection = 1; })
        }.padding(12)
      }.width('30%').height('100%').clip(true)
      Stack({ alignContent: Alignment.BottomStart }) {
        Image($r('app.media.ios_style_landscape')).objectFit(ImageFit.Cover).width('100%').height('100%')
        Text(this.selection === 0 ? 'Library' : 'Saved').fontSize(28).padding(24)
      }.width('70%').height('100%')
    }.width('100%').height('100%')
  }
}
