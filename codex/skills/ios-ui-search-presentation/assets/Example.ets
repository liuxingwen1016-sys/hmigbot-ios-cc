@Entry
@ComponentV2
struct SearchPresentationExample {
  @Local active: boolean = false;
  @Local query: string = '';
  @Local submitted: string = '';
  private searchController: SearchController = new SearchController();
  build() {
    Column({ space: 24 }) {
      Row({ space: 8 }) {
        if (this.active) {
          Search({ value: this.query, placeholder: 'Search', controller: this.searchController })
            .layoutWeight(1).defaultFocus(true)
            .onChange((value: string) => { this.query = value; })
            .onSubmit((value: string) => { this.submitted = value; })
          Button('Cancel').onClick(() => {
            this.searchController.stopEditing(); this.active = false;
          })
        } else {
          Button('Search').onClick(() => { this.active = true; })
        }
      }.width('100%')
      Text(`Query: ${this.query}`)
      Text(`Submitted: ${this.submitted}`)
    }.padding(24).width('100%').height('100%')
  }
}
