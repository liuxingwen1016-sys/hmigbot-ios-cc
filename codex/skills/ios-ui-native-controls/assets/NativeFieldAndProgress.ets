@ComponentV2
export struct I2HNativeFieldAndProgress {
  @Require @Param value: string
  @Require @Param placeholder: string
  @Require @Param progress: number
  @Require @Param total: number
  @Event onValueChange: (value: string) => void = (_: string) => {}
  @Event onCommit: () => void = () => {}

  build() {
    Column() {
      TextInput({ text: this.value, placeholder: this.placeholder })
        .onChange((value: string) => this.onValueChange(value))
        .onSubmit(() => this.onCommit())
      if (this.total > 0) {
        Progress({ value: this.progress, total: this.total, type: ProgressType.Linear })
      } else {
        LoadingProgress()
      }
    }
  }
}
