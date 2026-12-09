// Single native capability. Styles are projected from the approved source contract.
@ComponentV2
export struct __SYMBOL__ {
  @Require @Param text: string
  build() {
    Text(this.text)
__STYLES__
  }
}
