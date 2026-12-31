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
        kept.push((index, width.pt()))
        tags = candidate
      } else if tags.len() > 1 and kept.last().at(1) < (resume-width * 0.85).pt() {
        // Keep the leading skills and try a longer alternative for the last slot.
        let alternative = tags.slice(0, -1) + (tag,)
        let revised = measure(skill-row(group.label, alternative.join(", "))).width
        if revised >= resume-width * 0.85 and revised <= resume-width * 0.95 {
          kept.last() = (index, revised.pt())
          tags = alternative
        }
      }
    }
    kept
  })
  [#metadata(rows) <rows>]
}
