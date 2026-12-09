@Entry
@ComponentV2
struct GlassMorphExample {
  @Local expanded: boolean = false;
  build() {
    Column({ space: 24 }) {
      Stack() {
        if (this.expanded) {
          Column() { Text('Details').padding(24) }
            .width(280).height(200).backgroundColor('#AAE4F0EC').borderRadius(28)
            .geometryTransition('details-shape').transition(TransitionEffect.OPACITY)
        } else {
          Column() { Text('Details').padding(12) }
            .width(120).height(52).backgroundColor('#AAE4F0EC').borderRadius(26)
            .geometryTransition('details-shape').transition(TransitionEffect.OPACITY)
        }
      }.width('100%').height(240)
      Button('Toggle details').onClick(() => {
        this.getUIContext().animateTo({ duration: 280, curve: Curve.EaseInOut }, () => {
          this.expanded = !this.expanded;
        });
      })
    }.width('100%').height('100%').justifyContent(FlexAlign.Center)
  }
}
