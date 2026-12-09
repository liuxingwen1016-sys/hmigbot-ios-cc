// Single native capability. Styles are projected from the approved source contract.
@ComponentV2
export struct __SYMBOL__ {
  @Require @Param selected: Date
  @Require @Param minimum: Date
  @Require @Param maximum: Date
  @Require @Param isEnabled: boolean
  @Event onDateChange: (value: Date) => void = () => {}
  build() {
    DatePicker({ start: this.minimum, end: this.maximum, selected: this.selected })
__STYLES__
      .enabled(this.isEnabled)
      .onDateChange((value: Date) => this.onDateChange(value))
  }
}
