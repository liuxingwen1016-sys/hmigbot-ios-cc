import { formBindingData, FormExtensionAbility, formProvider } from '@kit.FormKit'

export default class PublicCardProvider extends FormExtensionAbility {
  private publicSnapshot(): formBindingData.FormBindingData {
    return formBindingData.createFormBindingData({ available: true })
  }

  onAddForm(): formBindingData.FormBindingData {
    return this.publicSnapshot()
  }

  async onUpdateForm(formId: string): Promise<void> {
    await formProvider.updateForm(formId, this.publicSnapshot())
  }
}
