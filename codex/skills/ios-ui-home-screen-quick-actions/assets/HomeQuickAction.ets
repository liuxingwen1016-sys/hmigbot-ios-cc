import { Want } from '@kit.AbilityKit'

export function readHomeQuickAction(want: Want, approvedIds: string[]): string | undefined {
  const value = want.parameters?.['homeQuickAction']
  if (typeof value === 'string' && approvedIds.includes(value)) {
    return value
  }
  return undefined
}
