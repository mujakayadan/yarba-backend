#import "theme.typ": data, font, resume-size, resume-width, skill-row
#set text(font: font, size: resume-size)
#context {
  let rows = data.groups.map(group => {
    let kept = ()
    let tags = ()
    for (index, tag) in group.tags.enumerate() {
      let candidate = tags + (tag,)
      let width = measure(skill-row(group.label, candidate.join(", "))).width
      if tags.len() == 0 or width <= resume-width * 0.95 {
        kept.push(index)
        tags = candidate
      }
    }
    kept
  })
  [#metadata(rows) <rows>]
}
