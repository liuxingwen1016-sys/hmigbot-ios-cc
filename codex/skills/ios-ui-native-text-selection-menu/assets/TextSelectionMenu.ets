export interface TextSelectionAction {
  id: string
  title: ResourceStr
  icon?: ResourceStr
  available: boolean
}

function nativeID(id: string): TextMenuItemId {
  return TextMenuItemId.of('app.hmigbot.selection.' + id)
}

export function textSelectionMenu(readActions: () => TextSelectionAction[],
  onAction: (id: string, selection: TextRange) => boolean): EditMenuOptions {
  return {
    onCreateMenu: (suggested: TextMenuItem[]): TextMenuItem[] => {
      const items = suggested.slice()
      readActions().forEach((action: TextSelectionAction) => {
        const id = nativeID(action.id)
        if (action.id.length && action.available && !items.some((item: TextMenuItem) => item.id.equals(id))) {
          items.push({ id: id, content: action.title, icon: action.icon })
        }
      })
      return items
    },
    onMenuItemClick: (item: TextMenuItem, selection: TextRange): boolean => {
      const action = readActions().find((candidate: TextSelectionAction) =>
        candidate.id.length > 0 && item.id.equals(nativeID(candidate.id)))
      return action ? action.available && onAction(action.id, selection) : false
    }
  }
}
