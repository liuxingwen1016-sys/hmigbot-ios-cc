export interface I2HGaugeStyle {
  circular: boolean
  width: Length
  height: Length
  stroke: Length
  startAngle: number
  endAngle: number
  color: ResourceColor
  trackColor: ResourceColor
}

@ComponentV2
export struct I2HValueGauge {
  @Require @Param nodeId: string
  @Require @Param title: ResourceStr
  @Require @Param valueLabel: ResourceStr
  @Require @Param minLabel: ResourceStr
  @Require @Param maxLabel: ResourceStr
  @Require @Param unavailableLabel: ResourceStr
  @Require @Param accessibleValue: string
  @Require @Param minValue: number
  @Require @Param maxValue: number
  @Require @Param reading: number
  @Require @Param style: I2HGaugeStyle

  private validReading(): boolean {
    return Number.isFinite(this.minValue) && Number.isFinite(this.maxValue) &&
      Number.isFinite(this.reading) && this.maxValue > this.minValue &&
      this.reading >= this.minValue && this.reading <= this.maxValue
  }

  build() {
    Column() {
      Text(this.title)
      if (this.validReading()) {
        if (this.style.circular) {
          Gauge({ value: this.reading, min: this.minValue, max: this.maxValue })
            .value(this.reading)
            .startAngle(this.style.startAngle)
            .endAngle(this.style.endAngle)
            .strokeWidth(this.style.stroke)
            .colors(this.style.color)
            .width(this.style.width)
            .height(this.style.height)
        } else {
          Progress({ value: this.reading - this.minValue, total: this.maxValue - this.minValue,
            type: ProgressType.Linear })
            .color(this.style.color)
            .backgroundColor(this.style.trackColor)
            .style({ strokeWidth: this.style.stroke })
            .width(this.style.width)
        }
        Text(this.valueLabel)
        Row() {
          Text(this.minLabel)
          Blank()
          Text(this.maxLabel)
        }
        .width(this.style.width)
      } else {
        Text(this.unavailableLabel)
      }
    }
    .id(this.nodeId)
    .accessibilityText(this.accessibleValue)
  }
}

export interface I2HColorPickerLabels {
  open: ResourceStr
  cancel: ResourceStr
  confirm: ResourceStr
  red: ResourceStr
  green: ResourceStr
  blue: ResourceStr
  alpha: ResourceStr
}

export interface I2HColorPickerLayout {
  panelSpacing: number
  swatchSize: Length
  swatchRadius: Length
}

@ComponentV2
export struct I2HSrgbColorPicker {
  @Require @Param nodeId: string
  @Require @Param color: number
  @Require @Param supportsOpacity: boolean
  @Require @Param liveUpdates: boolean
  @Require @Param labels: I2HColorPickerLabels
  @Require @Param layout: I2HColorPickerLayout
  @Local shown: boolean = false
  @Local red: number = 0
  @Local green: number = 0
  @Local blue: number = 0
  @Local alpha: number = 255
  @Event onPreview: (argb: number) => void = (_: number) => {}
  @Event onCommit: (argb: number) => void = (_: number) => {}
  @Event onCancel: () => void = () => {}

  private draftColor(): number {
    return ((this.alpha << 24) | (this.red << 16) | (this.green << 8) | this.blue) >>> 0
  }

  private argbCss(argb: number): string {
    return '#' + (argb >>> 0).toString(16).padStart(8, '0')
  }

  private openPanel(): void {
    this.red = (this.color >>> 16) & 255
    this.green = (this.color >>> 8) & 255
    this.blue = this.color & 255
    this.alpha = this.supportsOpacity ? this.color >>> 24 : 255
    this.shown = true
  }

  private preview(): void {
    if (this.liveUpdates) {
      this.onPreview(this.draftColor())
    }
  }

  @Builder
  channel(label: ResourceStr, reading: number, onChange: (reading: number) => void) {
    Column() {
      Text(label)
      Slider({ value: reading, min: 0, max: 255, step: 1 })
        .onChange(onChange)
    }
  }

  @Builder
  editor() {
    Column({ space: this.layout.panelSpacing }) {
      Blank()
        .width(this.layout.swatchSize)
        .height(this.layout.swatchSize)
        .borderRadius(this.layout.swatchRadius)
        .backgroundColor(this.argbCss(this.draftColor()))
      this.channel(this.labels.red, this.red, (reading: number) => { this.red = reading; this.preview() })
      this.channel(this.labels.green, this.green, (reading: number) => { this.green = reading; this.preview() })
      this.channel(this.labels.blue, this.blue, (reading: number) => { this.blue = reading; this.preview() })
      if (this.supportsOpacity) {
        this.channel(this.labels.alpha, this.alpha, (reading: number) => { this.alpha = reading; this.preview() })
      }
      Row() {
        Button(this.labels.cancel).onClick(() => { this.shown = false; this.onCancel() })
        Button(this.labels.confirm).onClick(() => { this.shown = false; this.onCommit(this.draftColor()) })
      }
    }
    .width('100%')
  }

  build() {
    Button() {
      Row() {
        Text(this.labels.open)
        Blank()
          .width(this.layout.swatchSize)
          .height(this.layout.swatchSize)
          .borderRadius(this.layout.swatchRadius)
          .backgroundColor(this.argbCss(this.supportsOpacity ? this.color : this.color | 0xFF000000))
      }
    }
    .id(this.nodeId)
    .onClick(() => this.openPanel())
    .bindSheet(this.shown, this.editor(), {
      onWillDismiss: (action: DismissSheetAction) => {
        if (this.shown) {
          this.shown = false
          this.onCancel()
        }
        action.dismiss()
      }
    })
  }
}
