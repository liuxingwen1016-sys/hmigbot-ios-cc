export interface PageIndicatorItem {
  key: string
  accessibilityLabel: string
  accessibilityHint: string
}

@Component
export struct PageControl {
  @Require @Prop items: PageIndicatorItem[]
  @Require @Prop currentPage: number
  @Require @Prop hidesForSinglePage: boolean
  @Require @Prop pageActionsEnabled: boolean
  @Require @Prop hitWidth: Dimension
  @Require @Prop hitHeight: Dimension
  @Require @Prop spacing: number
  @Require @Prop layoutDirection: Direction
  @Require @BuilderParam indicator: (index: number, selected: boolean) => void
  @Require onPageRequested: (index: number) => void

  build() {
    if (this.items.length > 1 || (this.items.length === 1 && !this.hidesForSinglePage)) {
      Row({ space: this.spacing }) {
        ForEach(this.items, (item: PageIndicatorItem, index: number) => {
          Button({ type: ButtonType.Normal, stateEffect: false }) {
            this.indicator(index, index === this.currentPage)
          }
          .width(this.hitWidth)
          .height(this.hitHeight)
          .padding(0)
          .backgroundColor(Color.Transparent)
          .enabled(this.pageActionsEnabled)
          .accessibilityText(item.accessibilityLabel)
          .accessibilityTextHint(item.accessibilityHint)
          .accessibilitySelected(index === this.currentPage)
          .onClick(() => {
            if (index < this.items.length && index !== this.currentPage) {
              this.onPageRequested(index)
            }
          })
        }, (item: PageIndicatorItem, index: number) => `${item.key}:${index}`)
      }.direction(this.layoutDirection)
    }
  }
}
