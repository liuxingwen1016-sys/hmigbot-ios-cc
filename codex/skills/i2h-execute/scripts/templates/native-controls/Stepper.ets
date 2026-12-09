// Single native capability. Styles are projected from the approved source contract.
@ComponentV2
export struct __SYMBOL__ {
  @Require @Param decrementLabel: string
  @Require @Param incrementLabel: string
  @Require @Param canDecrement: boolean
  @Require @Param canIncrement: boolean
  @Event onDecrement: () => void = () => {}
  @Event onIncrement: () => void = () => {}
  build() {
    Row() {
      Button(this.decrementLabel).enabled(this.canDecrement)
        .onClick(() => { if (this.canDecrement) this.onDecrement() })
      Button(this.incrementLabel).enabled(this.canIncrement)
        .onClick(() => { if (this.canIncrement) this.onIncrement() })
    }
__STYLES__
  }
}
