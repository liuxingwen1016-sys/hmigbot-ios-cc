import { common } from '@kit.AbilityKit'
import { systemShare } from '@kit.ShareKit'

export class I2HSystemSharePanel {
  private active?: systemShare.ShareController

  async present(context: common.UIAbilityContext, records: systemShare.SharedRecord[],
    options: systemShare.ShareControllerOptions, didDismiss: () => void): Promise<void> {
    if (this.active !== undefined) {
      throw new Error('Share panel is already presenting')
    }
    if (records.length === 0 || records.some((record: systemShare.SharedRecord) =>
      (record.content === undefined || record.content.length === 0) &&
      (record.uri === undefined || record.uri.length === 0))) {
      throw new Error('A share record needs content or a URI')
    }

    const data = new systemShare.SharedData(records[0])
    records.slice(1).forEach((record: systemShare.SharedRecord) => data.addRecord(record))
    const panel = new systemShare.ShareController(data)
    const dismiss = (): void => {
      panel.off('dismiss', dismiss)
      if (this.active === panel) {
        this.active = undefined
      }
      didDismiss()
    }
    panel.on('dismiss', dismiss)
    this.active = panel
    try {
      await panel.show(context, options)
    } catch (error) {
      if (this.active === panel) {
        this.active = undefined
        panel.off('dismiss', dismiss)
      }
      return Promise.reject(error)
    }
  }
}
