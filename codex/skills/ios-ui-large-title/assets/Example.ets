@Entry
@ComponentV2
struct LargeTitleExample {
  build() {
    Navigation() {
      Scroll() {
        Column({ space: 16 }) {
          ForEach(Array.from({ length: 40 }, (_: number, i: number) => i), (i: number) => {
            Text(`Row ${i + 1}`).width('100%').height(56)
          }, (i: number) => i.toString())
        }.width('100%')
      }.width('100%').height('100%')
    }.title('Library').titleMode(NavigationTitleMode.Free).width('100%').height('100%')
  }
}
