import { InsightIntentExecutor, insightIntent, UIExtensionContentSession } from '@kit.AbilityKit'

export default class PreviewExecutor extends InsightIntentExecutor {
  async onExecuteInUIExtensionAbility(name: string, parameters: Record<string, Object>,
    session: UIExtensionContentSession): Promise<insightIntent.ExecuteResult> {
    if (name !== 'PlayMusic') {
      return { code: 1 }
    }
    session.loadContent('pages/IntentPreview')
    return { code: 0 }
  }
}
