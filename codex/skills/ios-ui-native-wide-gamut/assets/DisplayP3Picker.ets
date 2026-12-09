import { ColorMetrics, window } from '@kit.ArkUI'

export async function prepareDisplayP3Window(owner: window.Window): Promise<boolean> {
  if (!await owner.isSupportWideGamut()) {
    return false
  }
  await owner.setWindowColorSpace(window.ColorSpace.WIDE_GAMUT)
  return owner.getWindowColorSpace() === window.ColorSpace.WIDE_GAMUT
}

export interface I2HDisplayP3Color {
  red: number
  green: number
  blue: number
  alpha: number
}

export interface I2HDisplayP3Labels {
  unavailable: ResourceStr
  red: ResourceStr
  green: ResourceStr
  blue: ResourceStr
  alpha: ResourceStr
  apply: ResourceStr
  cancel: ResourceStr
}

@ComponentV2
export struct I2HDisplayP3Picker {
  @Require @Param initial: I2HDisplayP3Color
  @Require @Param wideGamutReady: boolean
  @Require @Param alphaEditable: boolean
  @Require @Param swatchSide: Length
  @Require @Param labels: I2HDisplayP3Labels
  @Local red: number = 0
  @Local green: number = 0
  @Local blue: number = 0
  @Local alpha: number = 1
  @Event onPreview: (color: I2HDisplayP3Color) => void = (_: I2HDisplayP3Color) => {}
  @Event onApply: (color: I2HDisplayP3Color) => void = (_: I2HDisplayP3Color) => {}
  @Event onCancel: () => void = () => {}

  aboutToAppear(): void {
    this.red = this.initial.red
    this.green = this.initial.green
    this.blue = this.initial.blue
    this.alpha = this.alphaEditable ? this.initial.alpha : 1
  }

  private draft(): I2HDisplayP3Color {
    return { red: this.red, green: this.green, blue: this.blue, alpha: this.alpha }
  }

  private validInput(): boolean {
    return [this.red, this.green, this.blue, this.alpha].every((value: number) =>
      Number.isFinite(value) && value >= 0 && value <= 1)
  }

  @Builder
  channel(label: ResourceStr, value: number, onChange: (value: number) => void) {
    Column() {
      Text(label)
      Slider({ value: value, min: 0, max: 1, step: 0.001 }).onChange(onChange)
    }
  }

  build() {
    Column() {
      if (this.wideGamutReady && this.validInput()) {
        Blank()
          .width(this.swatchSide)
          .height(this.swatchSide)
          .backgroundColor(ColorMetrics.colorWithSpace(ColorSpace.DISPLAY_P3, this.red, this.green, this.blue, this.alpha))
        this.channel(this.labels.red, this.red, (value: number) => { this.red = value; this.onPreview(this.draft()) })
        this.channel(this.labels.green, this.green, (value: number) => { this.green = value; this.onPreview(this.draft()) })
        this.channel(this.labels.blue, this.blue, (value: number) => { this.blue = value; this.onPreview(this.draft()) })
        if (this.alphaEditable) {
          this.channel(this.labels.alpha, this.alpha, (value: number) => { this.alpha = value; this.onPreview(this.draft()) })
        }
        Button(this.labels.apply).onClick(() => this.onApply(this.draft()))
      } else {
        Text(this.labels.unavailable)
      }
      Button(this.labels.cancel).onClick(() => this.onCancel())
    }
  }
}
