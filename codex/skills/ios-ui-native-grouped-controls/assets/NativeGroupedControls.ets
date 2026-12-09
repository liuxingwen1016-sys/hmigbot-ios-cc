@Builder
function EmptyGroupContent() {
  Blank()
}

@ComponentV2
export struct I2HLabelledGroup {
  @Require @Param nodeId: string
  @Require @Param spacing: number
  @Require @Param inset: number
  @Require @Param cornerRadius: number
  @Require @Param surface: ResourceColor
  @BuilderParam label: () => void = EmptyGroupContent
  @BuilderParam content: () => void = EmptyGroupContent

  build() {
    Column({ space: this.spacing }) {
      this.label()
      this.content()
    }
    .id(this.nodeId)
    .width('100%')
    .alignItems(HorizontalAlign.Start)
    .padding(this.inset)
    .borderRadius(this.cornerRadius)
    .backgroundColor(this.surface)
  }
}

@ComponentV2
export struct I2HDisclosureRow {
  @Require @Param buttonId: string
  @Require @Param accessibleLabel: string
  @Require @Param accessibleState: string
  @Require @Param expanded: boolean
  @Require @Param actionEnabled: boolean
  @Require @Param headerColor: ResourceColor
  @Event onExpandedChange: (value: boolean) => void = (_: boolean) => {}
  @BuilderParam header: () => void = EmptyGroupContent
  @BuilderParam content: () => void = EmptyGroupContent

  build() {
    Column() {
      Button({ type: ButtonType.Normal, stateEffect: true }) {
        this.header()
      }
      .id(this.buttonId)
      .width('100%')
      .backgroundColor(this.headerColor)
      .enabled(this.actionEnabled)
      .accessibilityText(this.accessibleLabel)
      .accessibilityDescription(this.accessibleState)
      .onClick(() => this.onExpandedChange(!this.expanded))
      if (this.expanded) {
        this.content()
      }
    }
    .width('100%')
  }
}

@ComponentV2
export struct I2HStepperActions {
  @Require @Param decrementId: string
  @Require @Param incrementId: string
  @Require @Param decrementLabel: string
  @Require @Param incrementLabel: string
  @Require @Param decrementEnabled: boolean
  @Require @Param incrementEnabled: boolean
  @Require @Param spacing: number
  @Event onDecrement: () => void = () => {}
  @Event onIncrement: () => void = () => {}
  @BuilderParam decrementGlyph: () => void = EmptyGroupContent
  @BuilderParam incrementGlyph: () => void = EmptyGroupContent

  build() {
    Row({ space: this.spacing }) {
      Button({ type: ButtonType.Normal, stateEffect: true }) {
        this.decrementGlyph()
      }
      .id(this.decrementId)
      .enabled(this.decrementEnabled)
      .accessibilityText(this.decrementLabel)
      .onClick(() => this.onDecrement())
      Button({ type: ButtonType.Normal, stateEffect: true }) {
        this.incrementGlyph()
      }
      .id(this.incrementId)
      .enabled(this.incrementEnabled)
      .accessibilityText(this.incrementLabel)
      .onClick(() => this.onIncrement())
    }
  }
}
