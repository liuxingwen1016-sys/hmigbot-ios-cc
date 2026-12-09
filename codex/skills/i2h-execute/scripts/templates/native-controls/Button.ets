// Single native capability. Styles are projected from the approved source contract.
@ComponentV2
export struct __SYMBOL__ {
  @Require @Param text: string
  @Require @Param isEnabled: boolean
  @Event onActivate: () => void = () => {}
  build() {
    Button({ type: ButtonType.Normal }) {
      Text(this.text)
__TEXT_STYLES__
    }
__STYLES__
      .enabled(this.isEnabled)
      .onClick(() => { if (this.isEnabled) this.onActivate() })
  }
}
