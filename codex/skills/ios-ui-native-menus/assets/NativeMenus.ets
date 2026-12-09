export interface I2HMenuAction {
  id: string
  label: ResourceStr
  actionEnabled: boolean
  color: ResourceColor
  icon?: ResourceStr
}

export interface I2HMenuBranch extends I2HMenuAction {
  children?: I2HMenuAction[]
}

@ComponentV2
export struct I2HNativeActionMenu {
  @Require @Param anchorId: string
  @Require @Param anchorLabel: ResourceStr
  @Require @Param anchorEnabled: boolean
  @Require @Param items: I2HMenuBranch[]
  @Require @Param selectionMode: boolean
  @Require @Param selectedId: string
  @Event onItem: (id: string) => void = (_: string) => {}

  @Builder
  item(item: I2HMenuAction) {
    MenuItem({ content: item.label, startIcon: item.icon })
      .id(item.id)
      .enabled(item.actionEnabled)
      .contentFontColor(item.color)
      .selectIcon(this.selectionMode)
      .selected(this.selectionMode && item.id === this.selectedId)
      .onClick(() => {
        if (item.actionEnabled && (!this.selectionMode || item.id !== this.selectedId)) {
          this.onItem(item.id)
        }
      })
  }

  @Builder
  children(rows: I2HMenuAction[]) {
    Menu() {
      ForEach(rows, (item: I2HMenuAction) => {
        this.item(item)
      }, (item: I2HMenuAction) => item.id)
    }
  }

  @Builder
  options() {
    Menu() {
      ForEach(this.items, (item: I2HMenuBranch) => {
        if (item.children && item.children.length > 0) {
          MenuItem({ content: item.label, startIcon: item.icon, builder: () => this.children(item.children ?? []) })
            .id(item.id)
            .enabled(item.actionEnabled)
            .contentFontColor(item.color)
        } else {
          this.item(item)
        }
      }, (item: I2HMenuBranch) => item.id)
    }
  }

  build() {
    Button(this.anchorLabel)
      .id(this.anchorId)
      .enabled(this.anchorEnabled && this.items.length > 0)
      .bindMenu(this.options)
  }
}

export interface I2HEditAction {
  id: string
  label: ResourceStr
  icon?: ResourceStr
}

@ComponentV2
export struct I2HNativeInputEditMenu {
  @Require @Param fieldId: string
  @Require @Param textValue: string
  @Require @Param placeholder: ResourceStr
  @Require @Param extraActions: I2HEditAction[]
  @Event onText: (value: string) => void = (_: string) => {}
  @Event onAction: (id: string, selection: TextRange) => boolean = (_id: string, _selection: TextRange) => false

  private nativeId(id: string): TextMenuItemId {
    return TextMenuItemId.of('app.hmigbot.edit.' + id)
  }

  private menuItems(systemItems: TextMenuItem[]): TextMenuItem[] {
    const items = systemItems.slice()
    this.extraActions.forEach((action: I2HEditAction) => {
      const id = this.nativeId(action.id)
      if (action.id && !items.some((item: TextMenuItem) => item.id.equals(id))) {
        items.push({ id: id, content: action.label, icon: action.icon })
      }
    })
    return items
  }

  private runAction(item: TextMenuItem, selection: TextRange): boolean {
    const action = this.extraActions.find((extra: I2HEditAction) => item.id.equals(this.nativeId(extra.id)))
    return action ? this.onAction(action.id, selection) : false
  }

  build() {
    TextInput({ text: this.textValue, placeholder: this.placeholder })
      .id(this.fieldId)
      .onChange((value: string) => this.onText(value))
      .editMenuOptions({
        onCreateMenu: (items: TextMenuItem[]) => this.menuItems(items),
        onMenuItemClick: (item: TextMenuItem, selection: TextRange) => this.runAction(item, selection)
      })
  }
}
