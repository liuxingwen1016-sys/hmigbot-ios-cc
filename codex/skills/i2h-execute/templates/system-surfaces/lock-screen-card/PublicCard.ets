const publicCardStorage: LocalStorage = new LocalStorage()

@Entry(publicCardStorage)
@Component
struct PublicCard {
  @LocalStorageProp('available') available: boolean = false

  build() {
    Column() {
      Button($r('app.string.public_card_open'))
        .enabled(this.available)
        .onClick(() => {
          postCardAction(this, {
            action: 'router',
            abilityName: 'EntryAbility',
            params: { route: 'publicCard' }
          })
        })
    }.width('100%').height('100%').justifyContent(FlexAlign.Center)
  }
}
