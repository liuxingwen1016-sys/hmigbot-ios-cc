export interface I2HFormRowLayout {
  minHeight: Length
  left: Length
  right: Length
  top: Length
  bottom: Length
}

@Builder
function EmptyMeasuredRow() {}

@ComponentV2
export struct I2HMeasuredFormRow {
  @Require @Param layout: I2HFormRowLayout
  @BuilderParam content: () => void = EmptyMeasuredRow

  build() {
    Column() {
      this.content()
    }
    .width('100%')
    .constraintSize({ minHeight: this.layout.minHeight })
    .justifyContent(FlexAlign.Center)
    .alignItems(HorizontalAlign.Start)
    .padding({ left: this.layout.left, right: this.layout.right,
      top: this.layout.top, bottom: this.layout.bottom })
  }
}

@ComponentV2
export struct I2HMeasuredFormSection {
  @Require @Param fill: ResourceColor
  @Require @Param radius: Length
  @BuilderParam content: () => void = EmptyMeasuredRow

  build() {
    Column() {
      this.content()
    }
    .width('100%')
    .backgroundColor(this.fill)
    .borderRadius(this.radius)
    .clip(true)
  }
}
