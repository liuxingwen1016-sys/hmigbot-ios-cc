// Single native capability. Styles are projected from the approved source contract.
@ComponentV2
export struct __SYMBOL__ {
  @Require @Param value: string
  @Require @Param placeholder: string
  @Require @Param isEnabled: boolean
  @Event onValueChange: (value: string) => void = () => {}
  @Event onCommit: () => void = () => {}
  build() {
    TextInput({ text: this.value, placeholder: this.placeholder })
__STYLES__
      .type(InputType.Password)
      .showPasswordIcon(false)
      .enabled(this.isEnabled)
      .onChange((value: string) => this.onValueChange(value))
      .onSubmit(() => this.onCommit())
  }
}
