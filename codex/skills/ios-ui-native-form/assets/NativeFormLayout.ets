@Builder
function EmptyFormContent() {}

@ComponentV2
export struct I2HFormSurface {
  @Require @Param sideInset: number
  @Require @Param groupGap: number
  @BuilderParam content: () => void = EmptyFormContent

  build() {
    Scroll() {
      Column({ space: this.groupGap }) {
        this.content()
      }
      .width('100%')
      .padding({ left: this.sideInset, right: this.sideInset })
    }
    .width('100%')
    .align(Alignment.Top)
  }
}

@ComponentV2
export struct I2HFormSection {
  @Require @Param fill: ResourceColor
  @Require @Param radius: number
  @BuilderParam content: () => void = EmptyFormContent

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
