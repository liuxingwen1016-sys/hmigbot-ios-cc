import { healthService } from '@kit.HealthServiceKit'

export async function readAllowedActivityReport(): Promise<healthService.workout.ActivityReport> {
  return healthService.workout.readActivityReport()
}

export interface I2HActivityAxis {
  id: string
  label: ResourceStr
  valueLabel: string
  value: number
  goal: number
  diameter: number
  thickness: number
  color: ResourceColor
  track: ResourceColor
}

@ComponentV2
export struct I2HActivityRings {
  @Require @Param axes: I2HActivityAxis[]
  @Require @Param available: boolean
  @Require @Param unavailableLabel: ResourceStr

  private validAxes(): boolean {
    return this.available && (this.axes.length === 1 || this.axes.length === 3) &&
      this.axes.every((axis: I2HActivityAxis) => Number.isFinite(axis.value) && axis.value >= 0 &&
        Number.isFinite(axis.goal) && axis.goal > 0 && axis.thickness > 0 && axis.diameter > axis.thickness)
  }

  build() {
    Column() {
      if (this.validAxes()) {
        Stack() {
          ForEach(this.axes, (axis: I2HActivityAxis) => {
            Progress({ value: Math.min(axis.value, axis.goal), total: axis.goal, type: ProgressType.Ring })
              .id(axis.id)
              .width(axis.diameter)
              .height(axis.diameter)
              .color(axis.color)
              .backgroundColor(axis.track)
              .style({ strokeWidth: axis.thickness })
              .accessibilityText(axis.valueLabel)
          }, (axis: I2HActivityAxis) => axis.id)
        }
        ForEach(this.axes, (axis: I2HActivityAxis) => {
          Text(axis.label)
        }, (axis: I2HActivityAxis) => axis.id)
      } else {
        Text(this.unavailableLabel)
      }
    }
  }
}
