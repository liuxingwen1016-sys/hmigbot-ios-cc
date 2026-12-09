@Entry
@ComponentV2
struct GlassButtonExample {
  @Local pressed: boolean = false;
  @Local count: number = 0;
  build() {
    Column({ space: 24 }) {
      Button('Action', { type: ButtonType.Capsule })
        .fontColor('#183C39').backgroundColor('#55FFFFFF')
        .backgroundBlurStyle(BlurStyle.COMPONENT_THIN)
        .border({ width: 1, color: '#AAFFFFFF' })
        .scale({ x: this.pressed ? 0.96 : 1, y: this.pressed ? 0.96 : 1 })
        .onTouch((event: TouchEvent) => {
          if (event.type === TouchType.Down) { this.pressed = true; }
          if (event.type === TouchType.Up || event.type === TouchType.Cancel) { this.pressed = false; }
        })
        .onClick(() => { this.count++; })
      Text(`Actions: ${this.count}`)
    }.width('100%').height('100%').justifyContent(FlexAlign.Center)
      .linearGradient({ angle: 135, colors: [['#B7E3D8', 0], ['#F5D3C6', 1]] })
  }
}
