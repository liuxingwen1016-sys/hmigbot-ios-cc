@Component
export struct SplitNavigation {
  @Require @Prop mode: NavigationMode
  @Require @Prop sidebarWidth: Dimension
  @Require @Prop minDetailWidth: Dimension
  @Require @Prop sidebarPosition: NavBarPosition
  @Require @Prop sidebarHidden: boolean
  @Require pathStack: NavPathStack
  @Require @BuilderParam sidebar: () => void
  @Require @BuilderParam destination: (name: string, parameter: Object) => void

  build() {
    Navigation(this.pathStack) {
      this.sidebar()
    }
    .mode(this.mode)
    .navBarPosition(this.sidebarPosition)
    .navBarWidth(this.sidebarWidth)
    .minContentWidth(this.minDetailWidth)
    .hideNavBar(this.sidebarHidden)
    .navDestination(this.destination)
  }
}

// The business host owns selection and the compact navigation stack in both presentations.
@Component
export struct ThreeColumnNavigation {
  @Require @Prop showThreeColumns: boolean
  @Require @Prop sidebarWidth: Dimension
  @Require @Prop contentWidth: Dimension
  @Require @Prop columnSpacing: number
  @Require @Prop layoutDirection: Direction
  @Require @BuilderParam sidebar: () => void
  @Require @BuilderParam content: () => void
  @Require @BuilderParam detail: () => void
  @Require @BuilderParam compact: () => void

  build() {
    if (this.showThreeColumns) {
      Row({ space: this.columnSpacing }) {
        Column() {
          this.sidebar()
        }.width(this.sidebarWidth).height('100%')
        Column() {
          this.content()
        }.width(this.contentWidth).height('100%')
        Column() {
          this.detail()
        }.layoutWeight(1).height('100%')
      }.width('100%').height('100%').direction(this.layoutDirection)
    } else {
      this.compact()
    }
  }
}
