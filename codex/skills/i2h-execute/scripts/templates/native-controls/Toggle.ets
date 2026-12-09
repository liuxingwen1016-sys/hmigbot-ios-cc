// Single native capability. Styles are projected from the approved source contract.
@ComponentV2
export struct __SYMBOL__ {
  @Require @Param checked: boolean
  @Require @Param isEnabled: boolean
  @Event onValueChange: (value: boolean) => void = () => {}
  build() {
    Toggle({ type: ToggleType.Switch, isOn: this.checked })
__STYLES__
      .enabled(this.isEnabled)
      .onChange((value: boolean) => this.onValueChange(value))
  }
}
