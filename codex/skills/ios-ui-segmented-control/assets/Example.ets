import { CapsuleSegmentButtonV2, SegmentButtonV2Items } from '@kit.ArkUI';
@Entry
@ComponentV2
struct SegmentedControlExample {
  @Local selected: number = 0;
  @Local items: SegmentButtonV2Items = new SegmentButtonV2Items([
    { text: 'All' }, { text: 'Recent' }, { text: 'Saved' }
  ]);
  build() {
    Column({ space: 24 }) {
      CapsuleSegmentButtonV2({ items: this.items, selectedIndex: this.selected,
        $selectedIndex: (index: number) => { this.selected = index; } })
      Text(`Selection: ${this.selected}`)
    }.width('100%').height('100%').padding(24)
  }
}
