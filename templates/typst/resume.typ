#import "theme.typ": data, style, font, sans, ink, accent, masthead
#let tight = data.compact
#set page(paper: "us-letter", margin: (x: 40pt, y: if tight { 32pt } else { 40pt }))
#set text(font: font, size: if sans { 10pt } else { 11pt }, fill: rgb("#202529"))
#set par(leading: if tight { 3pt } else { 4.5pt }, spacing: if tight { 3pt } else { 5pt })
#set block(spacing: if tight { 3pt } else { 5pt })
#set list(indent: 4pt, body-indent: 5pt, spacing: if tight { 1pt } else { 3pt })

#let section-title(title) = block(width: 100%, sticky: true, breakable: false,
  above: if tight { 8pt } else { 13pt }, below: 5pt, inset: (bottom: 3pt),
  stroke: (bottom: (if style == "modern" { 1pt } else { 0.5pt }) + accent),
  text(size: 12pt, weight: "bold", fill: rgb(ink),
    if style == "classic" { smallcaps(title) } else { title }))

#let entry-row(label, detail) = grid(columns: (1fr, 28%), gutter: 7pt,
  label, align(right, text(size: 9pt, fill: accent, detail)))

#let entry(item, project, education) = {
  let title = strong(if item.url == "" { item.title } else { link(item.url, underline(item.title)) })
  let extra = (item.subtitle, item.meta).filter(s => s != "").join(" · ")
  let courses = education and item.bullets.len() > 0
  let bullets = if courses { () } else { item.bullets }
  block(breakable: false, sticky: item.description != "" or bullets.len() > 0,
    above: if tight { 5pt } else { 8pt }, below: 3pt, {
      set block(spacing: 2pt)
      if project and extra != "" { title += [ — #emph(extra)] }
      entry-row(title, item.period)
      if (not project and extra != "") or item.location != "" {
        entry-row(if project { [] } else { emph(extra) }, item.location)
      }
      if courses { [Relevant Coursework: #item.bullets.join(", ")] }
    })
  if item.description != "" { block(item.description) }
  if bullets.len() > 0 { list(..bullets) }
}

#masthead(data.header)
#for section in data.sections {
  section-title(section.title)
  if section.layout == "summary" {
    block(section.text)
  } else if section.layout == "grouped_tags" {
    for group in section.groups {
      block[#strong(group.label.trim(":")): #group.tags_text]
    }
  } else {
    let education = section.layout == "timeline" and lower(section.title).contains(regex("education|coursework|academic"))
    for item in section.entries {
      entry(item, section.layout == "bullets", education)
    }
  }
}
