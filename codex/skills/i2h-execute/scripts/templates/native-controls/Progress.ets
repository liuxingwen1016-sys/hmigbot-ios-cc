// Single native capability. Styles are projected from the approved source contract.
@ComponentV2
export struct __SYMBOL__ {
  @Require @Param value: number
  @Require @Param total: number
  build() {
    Progress({ value: this.value, total: this.total, type: ProgressType.Linear })
__STYLES__
  }
}
