// Single native capability. Styles are projected from the approved source contract.
@ComponentV2
export struct __SYMBOL__ {
  @Require @Param options: Array<SelectOption>
  @Require @Param selectedIndex: number
  @Require @Param selectedLabel: string
  @Require @Param isEnabled: boolean
  @Event onSelect: (index: number, value: string) => void = () => {}
  build() {
    Select(this.options)
__STYLES__
      .selected(this.selectedIndex)
      .value(this.selectedLabel)
      .enabled(this.isEnabled)
      .onSelect((index: number, value: string) => this.onSelect(index, value))
  }
}
