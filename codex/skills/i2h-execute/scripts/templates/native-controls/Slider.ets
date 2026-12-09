// Single native capability. Styles are projected from the approved source contract.
@ComponentV2
export struct __SYMBOL__ {
  @Require @Param value: number
  @Require @Param minimum: number
  @Require @Param maximum: number
  @Require @Param step: number
  @Require @Param isEnabled: boolean
  @Event onValueChange: (value: number, mode: SliderChangeMode) => void = () => {}
  build() {
    Slider({ value: this.value, min: this.minimum, max: this.maximum, step: this.step })
__STYLES__
      .enabled(this.isEnabled)
      .onChange((value: number, mode: SliderChangeMode) => this.onValueChange(value, mode))
  }
}
